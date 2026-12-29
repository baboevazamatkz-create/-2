"""Independent high-resolution reread of existing numeric OCR word boxes.

The token's source word rectangle is a visual candidate, never a quantity or
unit. Render that exact page/word at different scales and OCR segmentations;
return every raw reading including disagreements. No punctuation is inserted,
no recognized digit is normalized or selected as truth.
"""
import json
import math
import re
import struct
import subprocess
import sys
import time
from hashlib import sha256

from .extraction import DATA, MAX_BYTES, PDF_MAX_PAGES, parser_environment
from .projects import require
from . import pdf_tables as vt

MAX_WORDS=4
MAX_WORD_PIXELS=300_000
MAX_PIXELS=1_200_000
WORK_SECONDS=16
WORKER_TIMEOUT=22
MAX_META=16_000


def numeric_like(value):
    return (isinstance(value,str) and 1<=len(value)<=18 and any(c.isdigit() for c in value)
            and sum(c.isdigit() or c in '.,+-− ' for c in value)>=len(value)/2)


def compare_spelling(value):
    # Comparison only: raw candidate text is never rewritten. Decimal sign
    # variants compare alike, but 245 and 24,5 remain distinct readings.
    return value.strip().replace(',','.') if re.fullmatch(r'[+−-]?\d+(?:[.,]\d+)?',value.strip()) else value.strip()


def candidates(inspection):
    """Mint handles only from the current visual OCR response, not arbitrary
    storage coordinates or inferred cell/quantity values.
    """
    result=[]
    if inspection.get('status')!='unverified':return result
    for t in inspection.get('tables',[]):
        if t.get('status')!='unverified':continue
        for pass_name,rows in [('initial',t.get('rows',[])),('alternate',t.get('alternate_rows',[]))]:
            for row in rows:
                if row.get('status')!='unverified':continue
                for i,word in enumerate(row.get('words',[]),1):
                    if word.get('status')=='unverified' and numeric_like(word.get('text')) and valid_bbox(word.get('bbox')):
                        result.append(dict(id=f"{row['ref']} · слово {i}",row_ref=row['ref'],table_ref=t['ref'],
                                           pass_name=pass_name,text=word['text'],bbox=word['bbox'],confidence=word.get('confidence')))
    return result


def valid_rect(box):
    return (isinstance(box,(list,tuple)) and len(box)==4 and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in box)
            and 0<=box[0]<box[2]<=100_000 and 0<=box[1]<box[3]<=100_000)


def valid_bbox(box):
    return (valid_rect(box) and box[2]-box[0]<=180 and box[3]-box[1]<=80
            and (box[2]-box[0])*(box[3]-box[1])<=6_000)


def visual_match(wanted,text):
    # Only a lexical hint for picking visual snippets/word boxes; the exact
    # construction mark selector is unaffected. Russian 'профиля' and
    # 'профиль' share a stem after folding a terminal soft sign.
    from .matching import terms
    fold=lambda v:v[:-1] if len(v)>=4 and v.isalpha() and v.endswith('ь') else v
    return bool({fold(v) for v in wanted}&{fold(v) for v in terms(text)})


def selected_ids(inspection,wanted=None,*,suspicious_only=True):
    """Choose a few independent *word* candidates, not quantity columns.

    A technical question can restrict the read to its visible matching row
    bands. With no row context only suspicious OCR alternatives/confidence
    are considered. The whole page is never reread word by word.
    """
    from .pdf_grid_regions import area,overlap

    bands={}
    if wanted:
        for table in inspection.get('tables',[]):
            bands[table['ref']]=[row['bbox'] for row in table.get('rows',[])
                                if valid_rect(row.get('bbox'))
                                if visual_match(wanted,row.get('text',''))]
        # A missing material row is not authority to inspect other numbers.
        if not any(bands.values()):return []
    def near(entry):
        if not wanted:return True
        box=entry['bbox']
        for band in bands.get(entry['table_ref'],[]):
            if min(box[3],band[3])-max(box[1],band[1])>=.25*(box[3]-box[1]):return True
        return False
    groups=[]
    for entry in candidates(inspection):
        if not near(entry):continue
        matches=[g for g in groups if g[0]['table_ref']==entry['table_ref']
                 and overlap(g[0]['bbox'],entry['bbox'])>=.55*min(area(g[0]['bbox']),area(entry['bbox']))]
        if matches:matches[0].append(entry)
        else:groups.append([entry])
    ranked=[]
    for group in groups:
        # Same visible location may have distinct raw alternatives. A
        # discrepancy/low confidence only prioritizes another OCR attempt.
        readings={compare_spelling(e['text']) for e in group}
        scores=[e['confidence'] for e in group if isinstance(e.get('confidence'),(int,float)) and math.isfinite(e['confidence'])]
        low=min(scores,default=0)
        suspicious=len(readings)>1 or low<75
        if suspicious_only and not suspicious:continue
        representative=next((e for e in group if e['pass_name']=='initial'),group[0])
        score=(100 if len(readings)>1 else 0)+(75-low if low<75 else 0)
        ranked.append((score,representative))
    ranked.sort(key=lambda v:(-v[0],v[1]['bbox'][1],v[1]['bbox'][0]))
    if wanted:
        # The same material can appear in independently detected neighboring
        # specifications. Reserve one eligible reread per matching region
        # before spending the four-word budget on additional words from any
        # one region. This is only fair candidate coverage, not a quantity
        # column, a match to a structural mark, or a cross-region join.
        first=[];rest=[];seen=set()
        for pair in ranked:
            table=pair[1]['table_ref']
            if table in seen:rest.append(pair)
            else:first.append(pair);seen.add(table)
        ranked=first+rest
    return [e['id'] for _,e in ranked[:MAX_WORDS]]


def enhance(data,inspection,wanted=None,*,suspicious_only=True):
    """Best effort read-only addition; never erase the initial inspection."""
    from fastapi import HTTPException

    ids=selected_ids(inspection,wanted,suspicious_only=suspicious_only)
    if not ids:return inspection
    try:
        result=reread(data,inspection,ids)
    except HTTPException as exc:
        if exc.status_code!=422:raise
        return {**inspection,'warnings':[*inspection.get('warnings',[]),str(exc.detail)]}
    return {**inspection,'numeric_checks':result,'warnings':[*inspection.get('warnings',[]),
            'Повторно прочитаны только выбранные числовые слова (не более четырёх); остальные OCR-чтения не подтверждены.']}


def reread(data,inspection,ids):
    """Bounded local worker on existing OCR candidate IDs only."""
    page=inspection.get('page');digest=sha256(data).hexdigest()
    require(inspection.get('source_sha256')==digest and inspection.get('status')=='unverified'
            and isinstance(page,int) and 1<=page<=PDF_MAX_PAGES and 0<len(data)<=MAX_BYTES,'Источник OCR изменился',409)
    require(isinstance(ids,list) and 1<=len(ids)<=MAX_WORDS and all(isinstance(i,str) for i in ids) and len(set(ids))==len(ids),
            'Нужно выбрать до четырёх распознанных числовых слов',422)
    all_candidates=candidates(inspection)
    by_id={entry['id']:entry for entry in all_candidates}
    require(len(by_id)==len(all_candidates) and set(ids)<=set(by_id),'Нет распознанного слова в этой редакции OCR',422)
    items=[by_id[i] for i in ids]
    meta=json.dumps({'page':page,'source_sha256':digest,'words':items},ensure_ascii=False).encode()
    require(len(meta)<=MAX_META,'Слишком большой запрос OCR',422)
    try:
        proc=subprocess.run([sys.executable,'-m','server.pdf_numeric'],input=struct.pack('>I',len(meta))+meta+data,
                            capture_output=True,check=False,timeout=WORKER_TIMEOUT,env=parser_environment())
        if proc.returncode or len(proc.stdout)>500_000:raise ValueError('Не удалось перечитать числа')
        result=json.loads(proc.stdout)
        if 'error' in result:require(False,result['error'],422)
        returned=result.get('words',[])
        require(result.get('page')==page and result.get('source_sha256')==digest and result.get('status')=='unverified'
                and len(returned)==len(ids) and {r.get('id') for r in returned}==set(ids)
                and all(r.get('status')=='unverified' and all(r.get(k)==by_id[r['id']][k] for k in ('text','bbox','table_ref','row_ref'))
                        and len(r.get('readings',[]))<=3 and all(v.get('status')=='unverified' for v in r.get('readings',[])) for r in returned),
                'Некорректный результат числового OCR',409)
        return result
    except (subprocess.SubprocessError,OSError,ValueError):
        require(False,'Повторное OCR чисел не завершено. Сверьте исходный фрагмент.',422)


def read_words(data,page_number,words):
    import pypdfium2 as pdf
    from PIL import ImageOps

    deadline=time.monotonic()+WORK_SECONDS
    results=[];used=0
    if not 1<=len(words)<=MAX_WORDS:raise ValueError('Недопустимое количество слов')
    with pdf.PdfDocument(data) as doc:
        if not 1<=page_number<=min(len(doc),PDF_MAX_PAGES):raise ValueError('Нет страницы PDF')
        page=doc[page_number-1]
        try:
            w,h=page.get_size()
            if not 1<=w<=100_000 or not 1<=h<=100_000:raise ValueError('Недопустимая страница PDF')
            for word in words:
                if not numeric_like(word.get('text')) or not valid_bbox(word.get('bbox')):raise ValueError('Недопустимое числовое слово')
                a,b,c,d=word['bbox']
                if not 0<=a<c<=w or not 0<=b<d<=h:raise ValueError('Слово за пределами страницы')
                result={**word,'status':'unverified','readings':[],
                        'warning':'НЕ ПРОВЕРЕНО: совпадение OCR не доказывает цифру или десятичный знак.'}
                # High-DPI renders independently, not upsamples of the old
                # OCR image. One line and one isolated-word segmentation at
                # different target glyph heights preserve alternate readings.
                for psm,height,margin_hint in ((7,55,2.0),(8,72,3.0),(13,96,2.0)):
                    margin=min(3.5,max(margin_hint,(d-b)*.08))
                    crop=(max(0,a-margin),max(0,b-margin),min(w,c+margin),min(h,d+margin))
                    crop_box=[round(v,3) for v in crop]
                    cap=min(MAX_WORD_PIXELS,MAX_PIXELS-used)
                    if cap<1000 or deadline-time.monotonic()<1:
                        result['warning']+=' Лимит повторного OCR.';break
                    # PDFium crop only; do not allocate a full-page high-DPI bitmap.
                    scale=min(16,max(2,height/(d-b)))
                    rendered=vt.render_region(page,w,h,crop,scale,cap)
                    if rendered is None:
                        result['warning']+=' Фрагмент не помещается в лимит.';break
                    image,fx,fy,_,_=rendered;used+=image.width*image.height
                    # Keep original pixels; synthetic margins are whitespace
                    # only, not erased punctuation, numeric whitelist or a
                    # reconstruction of the token.
                    reading=vt.tsv(ImageOps.expand(image,border=20,fill=255),psm,deadline,3)
                    if reading is None:
                        result['readings'].append({'psm':psm,'render_scale':round(min(fx,fy),3),'text':'','confidence':None,'status':'unverified','crop_bbox':crop_box,'warning':'OCR не завершено'})
                        continue
                    text,conf=vt.reading(reading)
                    result['readings'].append({'psm':psm,'render_scale':round(min(fx,fy),3),'text':text[:100],
                                               'confidence':round(conf,1) if conf is not None else None,'status':'unverified','crop_bbox':crop_box})
                values={compare_spelling(word['text']),*(compare_spelling(r['text']) for r in result['readings'] if r['text'])}
                if len(values)>1:result['warning']+=' Чтения расходятся; не выбирать число без сверки.'
                if not any(r['text'] for r in result['readings']):result['warning']+=' Число не прочитано повторно.'
                results.append(result)
        finally:page.close()
    return dict(page=page_number,source_sha256=sha256(data).hexdigest(),status='unverified',words=results)


if __name__=='__main__':
    if sys.platform=='linux':
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(18,20))
    elif sys.platform=='win32':
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,20,4)
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        size=struct.unpack('>I',sys.stdin.buffer.read(4))[0]
        if not 1<=size<=MAX_META:raise ValueError('Недопустимый запрос OCR')
        meta=json.loads(sys.stdin.buffer.read(size));raw=sys.stdin.buffer.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES or sha256(raw).hexdigest()!=meta['source_sha256'] or not (DATA/'rus.traineddata').is_file():raise ValueError('Источник или OCR недоступен')
        print(json.dumps(read_words(raw,meta['page'],meta['words']),ensure_ascii=False))
    except (ValueError,KeyError,IndexError,OSError,struct.error):
        print(json.dumps({'error':'Не удалось выполнить повторное OCR числового слова.'},ensure_ascii=False))
