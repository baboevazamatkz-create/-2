"""Bounded read-only visual table inspection on one physical PDF page.

Only rendered pixels are used. CAD glyph encodings and hidden native text are
not evidence here. Grid cells and OCR readings are provisional; no facts,
items, source roles or quantities are inferred, written or confirmed.
"""
import base64
import io
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from hashlib import sha256

from .extraction import DATA, MAX_BYTES, PDF_MAX_PAGES, parser_environment
from .projects import require

MAX_PAGE_PIXELS = 3000
MAX_GRID_SEGMENTS = 1000
MAX_TABLES = 4
MAX_CELLS = 120
MAX_REGION_PIXELS = 6_000_000
MAX_TOTAL_PIXELS = 12_000_000
MAX_PREVIEW_BYTES = 2_000_000
WORK_SECONDS = 28
WORKER_TIMEOUT = 40
MAX_NUMBER_CHECKS = 8
MIN_LINE = 24
GRID_TOL = 3


def axis_segments(mask):
    """Long continuous dark-pixel runs; collapse neighboring stroke widths.

    Do not close gaps artificially: a broken or touching grid is ambiguous.
    Each segment is (fixed coordinate, first, last), in raster pixel indices.
    A noisy page is bounded, not silently truncated to an apparent table.
    """
    import numpy as np

    candidates, active = [], []
    for y, row in enumerate(mask):
        active = [c for c in active if y-c[1] <= GRID_TOL]
        delta = np.diff(row, prepend=False, append=False)
        runs = delta.nonzero()[0]
        for a, b in zip(runs[::2], runs[1::2]):
            if b - a < MIN_LINE:
                continue
            a, b = int(a), int(b - 1)
            # A thin stroke may extend across several pixel rows.
            matches = [c for c in active if abs(a-c[2]) <= GRID_TOL and abs(b-c[3]) <= GRID_TOL]
            if len(matches) > 1:
                return None
            if matches:
                c = matches[0]
                c[1] = y
                c[2] = min(a, c[2])
                c[3] = max(b, c[3])
            else:
                c = [y,y,a,b]
                candidates.append(c); active.append(c)
                if len(candidates) > MAX_GRID_SEGMENTS:
                    return None
    return [((a+b)/2, lo, hi) for a,b,lo,hi in candidates if b-a <= 8]


def grid_regions(horizontal, vertical):
    """Find independent connected grids with physically closed row bands.

    Full-width horizontal bands and vertical dividers ending at actual band
    boundaries are required. Horizontally merged cells are represented by
    their real span; vertically merged/broken/overlapping grids are rejected.
    No text is used to choose a material or number column.
    """
    if horizontal is None or vertical is None:
        return [], ['Слишком много или неоднозначные линии на странице; таблицы не сопоставлены.']
    offset = len(horizontal)
    roots = list(range(offset + len(vertical)))

    def root(n):
        while roots[n] != n:
            roots[n] = roots[roots[n]]
            n = roots[n]
        return n

    for h, (y, left, right) in enumerate(horizontal):
        for v, (x, top, bottom) in enumerate(vertical):
            if left-GRID_TOL <= x <= right+GRID_TOL and top-GRID_TOL <= y <= bottom+GRID_TOL:
                roots[root(h)] = root(offset+v)
    components = defaultdict(lambda: [[], []])
    for i, line in enumerate(horizontal):
        components[root(i)][0].append(line)
    for i, line in enumerate(vertical):
        components[root(offset+i)][1].append(line)
    regions, skipped = [], 0
    for hs, vs in components.values():
        if len(hs) < 3 or len(vs) < 3:
            continue  # not even a two-row, two-column grid candidate
        hs.sort(); vs.sort()
        ys = [y for y, _, _ in hs]
        left, right = vs[0][0], vs[-1][0]
        top, bottom = ys[0], ys[-1]
        # An attached drawing stroke, partial border, vertical merge or
        # multiple nearly coincident lines makes this component ambiguous.
        if (any(abs(a-left) > GRID_TOL or abs(b-right) > GRID_TOL for _,a,b in hs)
                or any(b-a <= 2*GRID_TOL+2 for a,b in zip(ys,ys[1:]))
                or any(not any(abs(a-y) <= GRID_TOL for y in ys)
                       or not any(abs(b-y) <= GRID_TOL for y in ys) for _,a,b in vs)):
            skipped += 1
            continue
        rows = []
        for a,b in zip(ys, ys[1:]):
            xs = sorted(x for x, y0, y1 in vs if y0 <= a+GRID_TOL and y1 >= b-GRID_TOL)
            if (len(xs) < 2 or abs(xs[0]-left) > GRID_TOL or abs(xs[-1]-right) > GRID_TOL
                    or any(x1-x0 <= 2*GRID_TOL+2 for x0,x1 in zip(xs,xs[1:]))):
                rows = []
                break
            rows.append([(x0,a,x1,b) for x0,x1 in zip(xs,xs[1:])])
        if not rows or not any(len(row) >= 2 for row in rows) or sum(map(len, rows)) > MAX_CELLS:
            skipped += 1
            continue
        regions.append(dict(bounds=(left,top,right,bottom), rows=rows))
    # Do not allow even detached yet overlapping accepted grids. They could
    # describe independent views placed over the same physical content.
    def overlap(a,b):
        return min(a[2],b[2])-max(a[0],b[0]) > GRID_TOL and min(a[3],b[3])-max(a[1],b[1]) > GRID_TOL
    bad = {i for i,a in enumerate(regions) for j,b in enumerate(regions)
           if i != j and overlap(a['bounds'],b['bounds'])}
    regions = [r for i,r in enumerate(regions) if i not in bad]
    warnings = []
    if skipped or bad:
        warnings.append('Некоторые сетки имеют неполные, пересекающиеся или неоднозначные границы; эти клетки не сопоставлены.')
    regions.sort(key=lambda r:(r['bounds'][1],r['bounds'][0]))
    return regions,warnings


def bitmap_image(page, scale, crop=(0,0,0,0)):
    # Render only visible page paint, never interactive form fields/annotations.
    bitmap = page.render(scale=scale,crop=crop,grayscale=True,may_draw_forms=False,
                         draw_annots=False,no_smoothpath=True,limit_image_cache=True)
    try:
        return bitmap.to_pil().copy().convert('L')
    finally:
        bitmap.close()


def region_geometry(data, page_number, page, base, *, use_vector=True):
    """Inspect independent line-span regions, retaining strict cell grids.

    Vector geometry is optional and corroborated with the same page pixels.
    The helper runs only inside the bounded inspection worker in the app.
    """
    import numpy as np
    from . import pdf_grid_regions as rg

    mask=np.asarray(base)<225
    strict_h,strict_v=axis_segments(mask),axis_segments(mask.T)
    closed,warnings=grid_regions(strict_h,strict_v)
    relaxed_h,relaxed_v=rg.relaxed_segments(mask),rg.relaxed_segments(mask.T)
    raster=rg.regions(relaxed_h,relaxed_v,mask.shape)
    vh,vv=[],[]
    if use_vector:
        try:
            vh,vv=rg.vector_segments(data,page_number,page.get_size(),mask)
        except (ValueError,OSError,IndexError,KeyError,TypeError,AttributeError):
            warnings.append('Векторная геометрия недоступна; использованы только пиксели страницы.')
    vector=rg.regions(vh,vv,mask.shape)
    # Do not unite crops by content or approximate adjacency; rank independent
    # raster/vector candidates and suppress only overlapping fragments.
    regions=rg.rank_candidates(raster+vector,mask.shape)
    return closed,regions,warnings,dict(raster=raster,vector=vector,
                                        segment_counts=[len(relaxed_h),len(relaxed_v),len(vh),len(vv)])


def detect_page_regions(data,page_number):
    """Local geometry-only diagnostic; no OCR, no original-document output."""
    import pypdfium2 as pdf
    with pdf.PdfDocument(data) as doc:
        if not 1<=page_number<=min(len(doc),PDF_MAX_PAGES):raise ValueError('Нет запрошенной страницы PDF')
        page=doc[page_number-1]
        try:
            w,h=page.get_size()
            if not 1<=w<=100_000 or not 1<=h<=100_000:raise ValueError('Недопустимый размер страницы PDF')
            base=bitmap_image(page,min(3,MAX_PAGE_PIXELS/max(w,h)))
            sx,sy=base.width/w,base.height/h
            closed,regions,warnings,details=region_geometry(data,page_number,page,base)
            def convert(c):
                a,b,d,e=c['bounds']
                return {**{k:v for k,v in c.items() if k not in {'bounds','rows'}},
                        'bbox':[round(a/sx,2),round(b/sy,2),round(d/sx,2),round(e/sy,2)]}
            return dict(page=page_number,page_size=[w,h],closed=[convert(c) for c in closed],
                        regions=[convert(c) for c in regions],warnings=warnings,
                        raster=[convert(c) for c in details['raster']],vector=[convert(c) for c in details['vector']],
                        segment_counts=details['segment_counts'])
        finally:page.close()


def tsv(image, psm, deadline, max_seconds):
    remaining = deadline-time.monotonic()
    if remaining < 1:
        return None
    out = io.BytesIO(); image.save(out,format='PNG')
    try:
        proc = subprocess.run(['tesseract','stdin','stdout','--tessdata-dir',str(DATA),'-l','rus',
                               '--psm',str(psm),'-c','tessedit_create_tsv=1'],
                              input=out.getvalue(),capture_output=True,check=True,
                              timeout=min(max_seconds,remaining),env={**os.environ,'OMP_THREAD_LIMIT':'1'})
        rows = []
        for line in proc.stdout.decode('utf-8').splitlines()[1:]:
            fields = line.split('\t',11)
            if len(fields) != 12 or fields[0] != '5' or not fields[11].strip():
                continue
            x,y,w,h = map(int,fields[6:10]); conf = float(fields[10])
            text = fields[11].strip()
            if (not 0 <= conf <= 100 or len(text) > 200 or not 0 <= x < x+w <= image.width
                    or not 0 <= y < y+h <= image.height):
                return None
            rows.append(dict(bounds=(x,y,x+w,y+h), group=tuple(fields[1:5]),text=text,confidence=conf))
            if len(rows)>4000:
                return None
        return rows
    except (subprocess.SubprocessError,OSError,UnicodeError,ValueError):
        return None


def reading(words):
    groups = defaultdict(list)
    for word in words:
        groups[word['group']].append(word)
    ordered = sorted(groups.values(),key=lambda ws:min((w['bounds'][1],w['bounds'][0]) for w in ws))
    text = '\n'.join(' '.join(w['text'] for w in sorted(ws,key=lambda w:w['bounds'][0])) for ws in ordered)
    return text,min((w['confidence'] for w in words),default=None)


def assign_words(words, cells):
    """Associate OCR words only when their full box fits exactly one cell."""
    assigned = [[] for _ in cells]
    crossing = set()
    for word in words:
        x0,y0,x1,y1 = word['bounds']
        containing = [i for i,(a,b,c,d) in enumerate(cells) if a<=x0 and b<=y0 and x1<=c and y1<=d]
        if len(containing)==1:
            assigned[containing[0]].append(word)
        else:
            for i,(a,b,c,d) in enumerate(cells):
                if a<x1 and b<y1 and c>x0 and d>y0:
                    crossing.add(i)
    return assigned,crossing


def inspect_page(data, page_number):
    import numpy as np
    import pypdfium2 as pdf
    from PIL import Image,ImageOps

    deadline = time.monotonic()+WORK_SECONDS
    with pdf.PdfDocument(data) as doc:
        if not 1<=page_number<=min(len(doc),PDF_MAX_PAGES):
            raise ValueError('Нет запрошенной страницы PDF')
        page = doc[page_number-1]
        try:
            w,h = page.get_size()
            if not 1<=w<=100_000 or not 1<=h<=100_000:
                raise ValueError('Недопустимый размер страницы PDF')
            result = dict(page=page_number,total=len(doc),page_size=[w,h],coordinate_system='rendered-page-top-left-pdf-units',
                          source_sha256=sha256(data).hexdigest(),status='unverified',tables=[],warnings=[])
            # All parsing/Raster/OCR is confined to this single worker. No
            # full-page high-resolution rendering, even on oversized sheets.
            base = bitmap_image(page,min(3,MAX_PAGE_PIXELS/max(w,h)))
            sx,sy = base.width/w,base.height/h
            mask = np.asarray(base)<225
            regions,warnings = grid_regions(axis_segments(mask),axis_segments(mask.T))
            result['warnings'].extend(warnings)
            if not regions:
                result['warnings'].append('Замкнутая сетка таблицы не найдена. Это не доказывает отсутствие таблиц; сверьте оригинал.')
                return result
            if not (DATA/'rus.traineddata').is_file():
                result['warnings'].append('OCR недоступен: не установлен русский язык.')
                return result
            if len(regions)>MAX_TABLES:
                result['warnings'].append('Ограничено первыми четырьмя найденными сетками; остальные не прочитаны.')
            used_cells=used_pixels=used_preview=number_checks=0
            for table_no,region in enumerate(regions[:MAX_TABLES],1):
                if time.monotonic()+1>=deadline or used_cells+sum(map(len,region['rows']))>MAX_CELLS:
                    result['warnings'].append('Часть таблиц не прочитана: лимит времени или числа ячеек.')
                    break
                l,t,r,b=region['bounds']
                # Add a tiny region margin for the original preview, but
                # map only visible interior cells into the OCR bitmap.
                px0,py0=max(0,l-3)/sx,max(0,t-3)/sy
                px1,py1=min(base.width,r+4)/sx,min(base.height,b+4)/sy
                rw,rh=px1-px0,py1-py0
                scale=min(8,3400/max(rw,rh),math.sqrt(MAX_REGION_PIXELS/(rw*rh)))
                crop=(px0,h-py1,w-px1,py0)
                # PDFium crops by ceil() pixel margins. Use that same offset
                # for exact cell-to-rendered-pixel mapping (not just scale).
                xoff,yoff=math.ceil(px0*scale),math.ceil(py0*scale)
                fx,fy=math.ceil(w*scale)/w,math.ceil(h*scale)/h
                projected=math.ceil(rw*scale)*math.ceil(rh*scale)
                if used_pixels+projected>MAX_TOTAL_PIXELS:
                    result['warnings'].append('Часть таблиц не прочитана: лимит площади OCR.')
                    break
                original=bitmap_image(page,scale,crop)
                used_pixels+=original.width*original.height
                clean=Image.new('L',original.size,255)
                pixels=[]; source_cells=[]; edge_ink=[]
                source_bbox=lambda box:[round(box[0]/sx,3),round(box[1]/sy,3),round(box[2]/sx,3),round(box[3]/sy,3)]
                for row_no,row in enumerate(region['rows'],1):
                    for col_no,(x0,y0,x1,y1) in enumerate(row,1):
                        # Strip grid strokes using the coarse geometry.
                        # The margin is intentionally conservative: if ink
                        # intersects it, do not present a clean OCR reading.
                        pad=3.5
                        bounds=(max(0,math.ceil((x0+pad)/sx*fx-xoff)),max(0,math.ceil((y0+pad)/sy*fy-yoff)),
                                min(original.width,math.floor((x1-pad)/sx*fx-xoff)),min(original.height,math.floor((y1-pad)/sy*fy-yoff)))
                        a,c,d,e=bounds
                        ref=f'Стр. {page_number} · визуальная таблица {table_no} · строка {row_no} · ячейка {col_no}'
                        source_cells.append(dict(ref=ref,row=row_no,column=col_no,bbox=source_bbox((x0,y0,x1,y1)),
                                                 text='',confidence=None,status='unverified',warning=''))
                        pixels.append(bounds)
                        if d<=a or e<=c:
                            edge_ink.append(True)
                            continue
                        tile=original.crop(bounds)
                        arr=np.asarray(tile)<180
                        edge_ink.append(bool(arr[0].any() or arr[-1].any() or arr[:,0].any() or arr[:,-1].any()))
                        clean.paste(tile,(a,c))
                used_cells+=len(source_cells)
                if not any(d>a and e>c for a,c,d,e in pixels):
                    result['warnings'].append('Найденная сетка слишком мелкая для OCR; проверьте оригинал.')
                    continue
                words=tsv(clean,11,deadline,11)
                if words is None:
                    result['warnings'].append(f'Визуальная таблица {table_no}: OCR не завершено; клетки остаются непрочитанными.')
                    words=[]
                assigned,crossing=assign_words(words,pixels)
                for i,cell in enumerate(source_cells):
                    value,conf=reading(assigned[i])
                    cell['text']=value[:500]; cell['confidence']=round(conf,1) if conf is not None else None
                    reasons=[]
                    if not value:
                        reasons.append('пустая или непрочитанная ячейка')
                    if conf is not None and conf<75:
                        reasons.append('низкая уверенность OCR')
                    if edge_ink[i] or i in crossing:
                        reasons.append('штрих касается границы; текст может быть неполным')
                    if len(value)>500:
                        reasons.append('текст ограничен 500 символами')
                    # A second isolated cell reading may disagree on a decimal
                    # digit. Never resolve the disagreement automatically, and
                    # never call a matching OCR pair proof of the value.
                    if (len(value)<=18 and any(c.isdigit() for c in value)
                            and sum(c.isdigit() or c in '.,+-− ' for c in value)>=len(value)/2
                            and i not in crossing and pixels[i][2]>pixels[i][0] and pixels[i][3]>pixels[i][1]):
                        if number_checks<MAX_NUMBER_CHECKS and deadline-time.monotonic()>=2:
                            number_checks+=1
                            a,c,d,e=pixels[i]
                            tile=original.crop((a,c,d,e))
                            # Independent scale and isolation: huge glyphs and
                            # table context can repeat the same OCR digit error.
                            # Retain both readings even if they agree.
                            ink=tile.point(lambda v:255 if v<180 else 0).getbbox()
                            if ink:
                                tile=tile.crop(ink)
                                if tile.height>60:
                                    tile=tile.resize((max(1,round(tile.width*48/tile.height)),48),Image.Resampling.LANCZOS)
                            again=tsv(ImageOps.expand(tile,border=24,fill=255),7,deadline,3)
                            if again is not None:
                                alt,alt_conf=reading(again)
                                cell['second_reading']=alt[:100]
                                cell['second_confidence']=round(alt_conf,1) if alt_conf is not None else None
                                if alt!=value:
                                    reasons.append('повторное чтение числа отличается; не выбирайте значение без сверки')
                            else:
                                reasons.append('повторное чтение числа не завершено')
                        else:
                            reasons.append('число прочитано только один раз')
                    cell['warning']='; '.join(reasons)
                preview=io.BytesIO(); original.save(preview,format='PNG')
                raw_preview=preview.getvalue()
                table=dict(ref=f'Стр. {page_number} · визуальная таблица {table_no}',bbox=source_bbox(region['bounds']),
                           status='unverified',cells=source_cells)
                if used_preview+len(raw_preview)<=MAX_PREVIEW_BYTES:
                    used_preview+=len(raw_preview)
                    table['preview_png']=base64.b64encode(raw_preview).decode('ascii')
                else:
                    result['warnings'].append(f'Визуальная таблица {table_no}: изображение превышает лимит предпросмотра; откройте оригинал.')
                result['tables'].append(table)
            result['warnings'].append('НЕ ПРОВЕРЕНО: сетка и OCR — только визуальные подсказки. Не устанавливают проектный или фактический объём работ. Сверьте ячейки с оригиналом.')
            return result
        finally:
            page.close()


def inspect(data,page):
    """Reusable bounded page-selective engine for UI or a future planner."""
    require(1<=page<=PDF_MAX_PAGES and 0<len(data)<=MAX_BYTES,'Нет запрошенной страницы PDF',422)
    try:
        proc=subprocess.run([sys.executable,'-m','server.pdf_tables',str(page)],input=data,capture_output=True,
                            timeout=WORKER_TIMEOUT,check=False,env=parser_environment())
        if proc.returncode or len(proc.stdout)>4_000_000:
            raise ValueError('Не удалось прочитать визуальные таблицы страницы')
        result=json.loads(proc.stdout)
        if 'error' in result:
            require(False,result['error'],422)
        if result.get('page')!=page or result.get('source_sha256')!=sha256(data).hexdigest() or result.get('status')!='unverified':
            raise ValueError('Некорректный результат визуального чтения')
        return result
    except (subprocess.SubprocessError,OSError,ValueError):
        require(False,'Визуальное чтение не завершено. Проверьте оригинал страницы.',422)


if __name__=='__main__':
    if sys.platform=='linux':
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(35,38))
    elif sys.platform=='win32':
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,38,4)
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        data=sys.stdin.buffer.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:
            raise ValueError('Слишком большой PDF')
        print(json.dumps(inspect_page(data,int(sys.argv[1])),ensure_ascii=False))
    except (ValueError,IndexError,OSError):
        print(json.dumps({'error':'Нет запрошенной страницы или PDF не прочитан.'},ensure_ascii=False))
