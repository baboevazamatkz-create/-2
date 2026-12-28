"""Bounded visual drawing-note search on one already-selected physical page.

A matched OCR word locates a local text line, not a construction element,
quantity or geometry-derived volume. Re-render its original pixels at two
higher resolutions; preserve the coarse and both independent OCR readings.
Never assume a note belongs to the requested mark merely by sharing its page.
"""
import json
import math
import struct
import subprocess
import sys
import time
from collections import defaultdict
from hashlib import sha256
from statistics import median

from .extraction import DATA, MAX_BYTES, PDF_MAX_PAGES, parser_environment
from .projects import require
from . import pdf_tables as vt
from .pdf_numeric import valid_rect, visual_match
from .pdf_grid_regions import area, overlap

MAX_NOTES=2
MAX_TERMS=12
MAX_COARSE_EDGE=3000
MAX_CROP_PIXELS=1_500_000
MAX_TOTAL_CROP_PIXELS=4_000_000
WORK_SECONDS=16
WORKER_TIMEOUT=22
MAX_META=8_000


def local_runs(words):
    """Split OCR lines at large physical gaps instead of trusting Tesseract
    grouping across an engineering sheet's distant labels or table columns.
    """
    groups=defaultdict(list)
    for word in words:groups[word['group']].append(word)
    output=[]
    for ws in groups.values():
        ws=sorted(ws,key=lambda w:w['bounds'][0])
        if not ws:continue
        height=median(w['bounds'][3]-w['bounds'][1] for w in ws)
        gap=max(12,3*height)
        run=[ws[0]]
        for word in ws[1:]:
            a,b,c,d=word['bounds'];x0,y0,x1,y1=run[-1]['bounds']
            vertical=max(0,min(d,y1)-max(b,y0))
            if a-x1>gap or vertical<.2*min(d-b,y1-y0):
                output.append(run);run=[word]
            else:run.append(word)
        output.append(run)
    return output


def bounds(words):
    return (min(w['bounds'][0] for w in words),min(w['bounds'][1] for w in words),
            max(w['bounds'][2] for w in words),max(w['bounds'][3] for w in words))


def candidates(words,wanted,excluded,sx,sy):
    """Local visible line with lexical anchor outside recognized grid boxes.
    Exclude likely table regions; an exact query stem is only a routing cue.
    """
    found=[]
    for run in local_runs(words):
        text=' '.join(w['text'] for w in run)
        if len(run)<2 or not visual_match(wanted,text):continue
        q=bounds(run);box=(q[0]/sx,q[1]/sy,q[2]/sx,q[3]/sy)
        if not valid_rect(box):continue
        # A word/line inside a repeated grid is not a separate drawing note.
        if any(overlap(box,region)>=.5*area(box) for region in excluded):continue
        matching_count=sum(visual_match({term},text) for term in wanted)
        numbers=sum(any(c.isdigit() for c in w['text']) for w in run)
        confidence=min(w['confidence'] for w in run)
        glyph=median((w['bounds'][3]-w['bounds'][1])/sy for w in run)
        # A number in a note is not a quantity: it could be a date, mark,
        # diameter or dimension. It only helps prioritize a possible excerpt.
        score=matching_count*100+min(numbers,4)*5+min(len(run),12)
        found.append(dict(text=text[:500],bbox=box,confidence=round(confidence,1),score=score,glyph=glyph))
    found.sort(key=lambda r:(-r['score'],r['bbox'][1],r['bbox'][0]))
    distinct=[]
    for c in found:
        if any(overlap(c['bbox'],d['bbox'])>.65*min(area(c['bbox']),area(d['bbox'])) for d in distinct):continue
        distinct.append(c)
    return distinct


def wanted_terms(terms):
    return (isinstance(terms,list) and 1<=len(terms)<=MAX_TERMS and len(set(terms))==len(terms)
            and all(isinstance(t,str) and 2<=len(t)<=40 for t in terms))


def read_notes(data,page_number,terms):
    import pypdfium2 as pdf
    from PIL import ImageOps

    if not wanted_terms(terms):raise ValueError('Недопустимые поисковые признаки')
    wanted=set(terms);deadline=time.monotonic()+WORK_SECONDS
    with pdf.PdfDocument(data) as doc:
        if not 1<=page_number<=min(len(doc),PDF_MAX_PAGES):raise ValueError('Нет страницы PDF')
        page=doc[page_number-1]
        try:
            w,h=page.get_size()
            if not 1<=w<=100_000 or not 1<=h<=100_000:raise ValueError('Недопустимая страница PDF')
            result=dict(page=page_number,source_sha256=sha256(data).hexdigest(),status='unverified',notes=[],warnings=[])
            base=vt.bitmap_image(page,min(2.4,MAX_COARSE_EDGE/max(w,h)))
            sx,sy=base.width/w,base.height/h
            # Same bounded coarse raster, no optional expensive CAD parser.
            # This only excludes obvious repeated grid regions, not determine
            # the semantic membership of a note or table.
            closed,irregular,_,_=vt.region_geometry(data,page_number,page,base,use_vector=False)
            excluded=[(c['bounds'][0]/sx,c['bounds'][1]/sy,c['bounds'][2]/sx,c['bounds'][3]/sy) for c in closed+irregular]
            words=vt.tsv(base,11,deadline,9)
            if words is None:
                result['warnings'].append('OCR страницы для поиска надписей не завершено.')
                return result
            matches=candidates(words,wanted,excluded,sx,sy)
            if not matches:
                result['warnings'].append('Надпись с поисковым признаком вне распознанных сеток не найдена. Это не доказывает её отсутствие.')
                return result
            if len(matches)>MAX_NOTES:result['warnings'].append('Ограничено двумя подходящими надписями; остальные не прочитаны.')
            used=0
            for n,c in enumerate(matches[:MAX_NOTES],1):
                a,b,x,y=c['bbox'];gh=c['glyph']
                mx=min(8,max(3,gh*.45));my=min(5,max(1,gh*.27))
                crop=(max(0,a-mx),max(0,b-my),min(w,x+mx),min(h,y+my))
                note=dict(ref=f'Стр. {page_number} · визуальная надпись {n}',bbox=[round(v,3) for v in c['bbox']],
                          text=c['text'],confidence=c['confidence'],status='unverified',readings=[],
                          warning='Надпись вне распознанной сетки; совпадение поискового слова не доказывает связь с маркой и не устанавливает объём.')
                # Two independent renders of original pixels, not a crop of
                # the pixel-limited coarse page. We intentionally never
                # normalize decimal/unit glyphs, calculate or choose a value.
                for target_height in (45,68):
                    cap=min(MAX_CROP_PIXELS,MAX_TOTAL_CROP_PIXELS-used)
                    if cap<1000 or deadline-time.monotonic()<1:
                        note['warning']+=' Лимит повторного OCR.';break
                    scale=min(8,max(3,target_height/max(gh,.1)))
                    rendered=vt.render_region(page,w,h,crop,scale,cap)
                    if rendered is None:
                        note['warning']+=' Фрагмент не помещается в лимит.';break
                    original,fx,fy,xoff,yoff=rendered;used+=original.width*original.height
                    # Padding is only whitespace, no glyph repair or erasure.
                    pad=10
                    reread=vt.tsv(ImageOps.expand(original,border=pad,fill=255),7,deadline,3)
                    if reread is None:
                        note['readings'].append(dict(ref=f"{note['ref']} · повторное OCR {len(note['readings'])+1}",
                            text='',confidence=None,status='unverified',render_scale=round(min(fx,fy),3),crop_bbox=[round(v,3) for v in crop],warning='OCR не завершено'))
                        continue
                    text,confidence=vt.reading(reread)
                    note['readings'].append(dict(ref=f"{note['ref']} · повторное OCR {len(note['readings'])+1}",
                        text=text[:500],confidence=round(confidence,1) if confidence is not None else None,
                        status='unverified',render_scale=round(min(fx,fy),3),crop_bbox=[round(v,3) for v in crop]))
                if len({c['text'],*(r['text'] for r in note['readings'] if r['text'])})>1:
                    note['warning']+=' Чтения расходятся; сохранены дословно, не выбирается правильный вариант.'
                result['notes'].append(note)
            result['warnings'].append('НЕ ПРОВЕРЕНО: надписи на чертеже, числа и единицы измерения необходимо сверить с исходным листом. Расчёт объёма не выполнен.')
            return result
        finally:page.close()


def inspect(data,page_number,terms):
    """Source-bound isolated note OCR. Does not edit or store document data."""
    terms=sorted(terms) if isinstance(terms,(set,tuple,list)) else []
    require(1<=page_number<=PDF_MAX_PAGES and 0<len(data)<=MAX_BYTES and wanted_terms(terms),'Недопустимый запрос чтения надписей',422)
    digest=sha256(data).hexdigest();meta=json.dumps(dict(page=page_number,terms=terms,source_sha256=digest),ensure_ascii=False).encode()
    require(len(meta)<=MAX_META,'Запрос надписей слишком велик',422)
    try:
        proc=subprocess.run([sys.executable,'-m','server.pdf_notes'],input=struct.pack('>I',len(meta))+meta+data,
                            capture_output=True,check=False,timeout=WORKER_TIMEOUT,env=parser_environment())
        if proc.returncode or len(proc.stdout)>256_000:raise ValueError('Не удалось прочитать надпись')
        result=json.loads(proc.stdout)
        if 'error' in result:require(False,result['error'],422)
        require(result.get('page')==page_number and result.get('source_sha256')==digest and result.get('status')=='unverified'
                and isinstance(result.get('notes'),list) and len(result['notes'])<=MAX_NOTES
                and all(n.get('status')=='unverified' and valid_rect(n.get('bbox')) for n in result['notes']),
                'Некорректный результат чтения надписей',409)
        return result
    except (subprocess.SubprocessError,OSError,ValueError,TypeError,AttributeError):
        require(False,'Визуальное чтение надписей не завершено. Сверьте исходный лист.',422)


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
        length=struct.unpack('>I',sys.stdin.buffer.read(4))[0]
        if not 1<=length<=MAX_META:raise ValueError('Недопустимый запрос')
        meta=json.loads(sys.stdin.buffer.read(length));data=sys.stdin.buffer.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES or sha256(data).hexdigest()!=meta['source_sha256'] or not (DATA/'rus.traineddata').is_file():raise ValueError('Источник или OCR недоступен')
        print(json.dumps(read_notes(data,meta['page'],meta['terms']),ensure_ascii=False))
    except (ValueError,KeyError,IndexError,OSError,TypeError,struct.error):
        print(json.dumps({'error':'Не удалось выполнить OCR надписей.'},ensure_ascii=False))
