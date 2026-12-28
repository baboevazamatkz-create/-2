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
WORK_SECONDS = 34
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
    from .pdf_grid_regions import area,overlap
    strong_raster=any(c['support']>=12 and not any(overlap(c['bounds'],v['bounds'])>.9*area(c['bounds']) for v in closed) for c in raster)
    if use_vector is True or use_vector=='auto' and not strong_raster:
        try:
            vh,vv=rg.vector_segments(data,page_number,page.get_size(),mask)
        except Exception:  # optional geometry parser must not erase raster candidates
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


def inspection_regions(closed, irregular):
    """Prefer a larger independently supported region over a tiny strict
    fragment, but retain exact closed-cell geometry when the bounds agree.
    Never unite two adjacent tables into a synthetic one.
    """
    from .pdf_grid_regions import area,overlap

    chosen=[{**c,'mode':'closed'} for c in closed]
    for c in irregular:
        box=c['bounds']; over=[v for v in chosen if overlap(box,v['bounds'])>.55*min(area(box),area(v['bounds']))]
        if not over:
            chosen.append(c)
        elif len(over)==1 and over[0]['mode']=='closed' and area(box)>1.4*area(over[0]['bounds']) and overlap(box,over[0]['bounds'])>.9*area(over[0]['bounds']):
            chosen.remove(over[0]);chosen.append(c)
    # Prioritize independently supported irregular table crops; an irrelevant
    # small closed drawing grid should not consume their OCR budget.
    chosen.sort(key=lambda c:(c['mode']!='region',-c.get('support',0),c['bounds'][1],c['bounds'][0]))
    return chosen[:MAX_TABLES]


HEADER_TERMS=(r'наимен\w*',r'обознач\w*',r'кол(?:ичество|[ .-]*во)?\b',r'масс\w*',r'объ[её]м\w*',
              r'ед(?:иниц\w*|[ .]*изм)?\b',r'материал\w*',r'примеч\w*',r'марк\w*',r'поз(?:иция)?\b',
              r'material\w*',r'description\w*',r'unit\w*',r'qty\b',r'quantity\w*',r'volume\w*',r'weight\w*',r'position\w*',r'plan\b',r'actual\b')
TITLE_TERMS=r'спецификац\w*|ведомост\w*|specification\w*|schedule\s+of'


def region_kind(rows):
    text=' '.join(row['text'] for row in rows[:5]).casefold()
    labels=sum(bool(re.search(r'(?<!\w)'+pat,text)) for pat in HEADER_TERMS)
    title=bool(re.search(TITLE_TERMS,text))
    if title or labels>=2:return 'table-like'
    # A grid with unrecognizable heading remains a possible region only if
    # it contains actual text-and-number rows. Blank/drawing-only geometry
    # cannot be offered as a specification.
    useful=sum(bool(re.search('[а-яa-z]{3,}',r['text'],re.I) and re.search(r'\d',r['text'])) for r in rows)
    return 'unclassified' if labels and useful>=1 or useful>=2 else ''


def grid_suppressed(image):
    """Remove dominant long horizontal/vertical raster strokes from a copy.
    Complex/merged grid lines may be partial. This is OCR preprocessing only;
    no table structure is established from this altered image.
    """
    import numpy as np
    from PIL import Image

    pixels=np.asarray(image).copy()
    dark=pixels<140
    horizontal=np.flatnonzero(dark.mean(axis=1)>.48)
    vertical=np.flatnonzero(dark.mean(axis=0)>.42)
    # Remove confirmed long projections plus their antialiased stroke margins.
    # Bound thickness to 2 pixels; preserve all other glyph pixels.
    for off in (-2,-1,0,1,2):
        pixels[np.clip(horizontal+off,0,pixels.shape[0]-1),:]=255
        pixels[:,np.clip(vertical+off,0,pixels.shape[1]-1)]=255
    return Image.fromarray(pixels)


def irregular_rows(image, page_number, table_no, fx,fy,xoff,yoff,deadline,number_checks,*,psm=6,reread=False):
    """Read raw OCR line/word boxes from a region without claiming cells.

    The OCR line assignment is only a visual excerpt. It may include several
    columns or split one row, so never return qty/unit or row associations.
    """
    from PIL import Image,ImageOps

    clean=grid_suppressed(image)
    words=tsv(clean,psm,deadline,10)
    if words is None:return [],number_checks,'OCR области не завершено'
    groups=defaultdict(list)
    for word in words:groups[word['group']].append(word)
    ordered=sorted(groups.values(),key=lambda ws:min((w['bounds'][1],w['bounds'][0]) for w in ws))
    rows=[]; used=0; limited=False
    def bbox(bounds):return [round((bounds[0]+xoff)/fx,3),round((bounds[1]+yoff)/fy,3),
                             round((bounds[2]+xoff)/fx,3),round((bounds[3]+yoff)/fy,3)]
    for n,ws in enumerate(ordered,1):
        if n>60 or used+len(ws)>200:
            limited=True;break
        ws=sorted(ws,key=lambda w:w['bounds'][0]);used+=len(ws)
        value=' '.join(w['text'] for w in ws)
        coords=(min(w['bounds'][0] for w in ws),min(w['bounds'][1] for w in ws),max(w['bounds'][2] for w in ws),max(w['bounds'][3] for w in ws))
        row=dict(ref=f'Стр. {page_number} · визуальная область {table_no} · OCR-строка {n}',
                 bbox=bbox(coords),text=value[:500],confidence=round(min(w['confidence'] for w in ws),1),
                 status='unverified',warning='OCR-строка не доказывает соответствие столбцов',words=[])
        for word in ws:
            entry=dict(text=word['text'],bbox=bbox(word['bounds']),confidence=round(word['confidence'],1),status='unverified')
            value=word['text']
            if (reread and number_checks<MAX_NUMBER_CHECKS and deadline-time.monotonic()>=2
                and len(value)<=18 and any(c.isdigit() for c in value)
                and sum(c.isdigit() or c in '.,+-− ' for c in value)>=len(value)/2):
                number_checks+=1
                a,b,c,d=word['bounds']
                # Exact word box plus tiny margin, clipped to region. This
                # is a separate reading, not proof or a corrected quantity.
                tile=clean.crop((max(0,a-2),max(0,b-2),min(clean.width,c+2),min(clean.height,d+2)))
                if tile.height>60:tile=tile.resize((max(1,round(tile.width*48/tile.height)),48),Image.Resampling.LANCZOS)
                again=tsv(ImageOps.expand(tile,border=24,fill=255),7,deadline,3)
                if again is not None:
                    alt,conf=reading(again);entry['second_reading']=alt[:100]
                    entry['second_confidence']=round(conf,1) if conf is not None else None
                    if alt!=value:entry['warning']='Повторное чтение отличается; не выбирайте число без оригинала'
                else:entry['warning']='Повторное чтение не завершено'
            row['words'].append(entry)
        if row['confidence']<75:row['warning']+='; низкая уверенность OCR'
        if len(row['text'])<len(' '.join(w['text'] for w in ws)):row['warning']+='; текст ограничен'
        rows.append(row)
    return rows,number_checks,'Часть строк/слов не прочитана: лимит выдачи' if limited else ''


def render_region(page,w,h,coords,max_scale,pixel_cap):
    """Exact PDFium crop preflight; no rendered pixel budget overrun."""
    x0,y0,x1,y1=coords
    rw,rh=x1-x0,y1-y0
    if min(rw,rh)<=0 or pixel_cap<=0:return None
    scale=min(max_scale,3200/max(rw,rh),math.sqrt(pixel_cap/(rw*rh)))
    crop=(x0,h-y1,w-x1,y0)
    def projected(s):
        return (math.ceil(w*s)-math.ceil(x0*s)-math.ceil((w-x1)*s),
                math.ceil(h*s)-math.ceil(y0*s)-math.ceil((h-y1)*s))
    dims=projected(scale)
    if min(dims)<=0:return None
    if dims[0]*dims[1]>pixel_cap:
        scale*=math.sqrt(pixel_cap/(dims[0]*dims[1]))*.999
        dims=projected(scale)
    if min(dims)<=0 or dims[0]*dims[1]>pixel_cap:return None
    image=bitmap_image(page,scale,crop)
    if image.width*image.height>pixel_cap:return None
    return image,math.ceil(w*scale)/w,math.ceil(h*scale)/h,math.ceil(x0*scale),math.ceil(y0*scale)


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
            closed,irregular,warnings,_=region_geometry(data,page_number,page,base,use_vector='auto')
            regions=inspection_regions(closed,irregular)
            result['warnings'].extend(warnings)
            if not regions:
                result['warnings'].append('Подходящая замкнутая или повторяющаяся сетка не найдена. Это не доказывает отсутствие таблиц; сверьте оригинал.')
                return result
            if not (DATA/'rus.traineddata').is_file():
                result['warnings'].append('OCR недоступен: не установлен русский язык.')
                return result
            if len(closed)+len(irregular)>MAX_TABLES and len(regions)==MAX_TABLES:
                result['warnings'].append('Ограничено первыми четырьмя найденными сетками; остальные не прочитаны.')
            used_cells=used_pixels=used_preview=number_checks=0
            alternates=[]
            for table_no,region in enumerate(regions[:MAX_TABLES],1):
                if time.monotonic()+1>=deadline or used_cells+sum(map(len,region.get('rows',[])))>MAX_CELLS:
                    result['warnings'].append('Часть таблиц не прочитана: лимит времени или числа ячеек.')
                    break
                l,t,r,b=region['bounds']
                # Add a tiny region margin for the original preview, but
                # map only visible interior cells into the OCR bitmap.
                region_only=region['mode']=='region'
                margin=min(60*sy,max(8,(b-t)/max(1,region.get('bands',1))*2.0)) if region_only else 3
                # A heading margin must never include the neighboring table.
                top=max(0,t-margin)
                side=min(20*sx,max(3,(r-l)*.035)) if region_only else 3
                left=max(0,l-side);right=min(base.width,r+side);bottom=min(base.height,b+3)
                for other in regions:
                    a0,a1,a2,a3=other['bounds']
                    if other is region:continue
                    if a3<=t and min(r,a2)>max(l,a0):top=max(top,min(t,a3+1))
                    if a1>=b and min(r,a2)>max(l,a0):bottom=min(bottom,max(b,a1-1))
                    if a2<=l and min(b,a3)>max(t,a1):left=max(left,min(l,a2+1))
                    if a0>=r and min(b,a3)>max(t,a1):right=min(right,max(r,a0-1))
                px0,py0=left/sx,top/sy
                px1,py1=right/sx,bottom/sy
                # First pass all independently supported regions. Leave
                # space for tighter rerenders before reading incidental
                # closed grids that overlap none of those regions.
                remaining_pixels=MAX_TOTAL_PIXELS-used_pixels
                reserve=min(remaining_pixels,len(alternates)*3_000_000) if not region_only else 0
                cap=min(3_000_000 if region_only else MAX_REGION_PIXELS,remaining_pixels-reserve)
                if cap<500_000 and not region_only and alternates:
                    result['warnings'].append(f'Сетка {table_no}: пропущена из-за лимита площади и повторного чтения областей.')
                    continue
                rendered=render_region(page,w,h,(px0,py0,px1,py1),6 if region_only else 8,cap)
                if rendered is None:
                    result['warnings'].append('Часть таблиц не прочитана: лимит площади OCR.')
                    continue
                original,fx,fy,xoff,yoff=rendered
                used_pixels+=original.width*original.height
                source_bbox=lambda box:[round(box[0]/sx,3),round(box[1]/sy,3),round(box[2]/sx,3),round(box[3]/sy,3)]
                if region_only:
                    rows,number_checks,notice=irregular_rows(original,page_number,table_no,fx,fy,xoff,yoff,deadline,number_checks)
                    kind=region_kind(rows)
                    if notice:result['warnings'].append(f'Область {table_no}: '+notice)
                    table=dict(ref=f'Стр. {page_number} · визуальная область {table_no}',bbox=source_bbox(region['bounds']),
                               preview_bbox=[round(px0,3),round(py0,3),round(px1,3),round(py1,3)],
                               status='unverified',mode='region',detected_type=kind,rows=rows,cells=[])
                    preview=io.BytesIO();original.save(preview,format='PNG');raw_preview=preview.getvalue()
                    if used_preview+len(raw_preview)<=MAX_PREVIEW_BYTES:
                        used_preview+=len(raw_preview);table['preview_png']=base64.b64encode(raw_preview).decode('ascii')
                    else:result['warnings'].append(f'Область {table_no}: изображение превышает лимит предпросмотра.')
                    if kind:result['tables'].append(table)
                    # Rerender a tighter physical crop independently; a tiny
                    # glyph-scale change can alter a decimal OCR reading.
                    # Keep both raw segmentations, never choose one.
                    tight_margin=min(45*sy,max(6,(b-t)/max(1,region.get('bands',1))*1.35))
                    tight_top=max(py0,(t-tight_margin)/sy,0)
                    alternates.append((table,table_no,(px0,tight_top,px1,py1)))
                    continue
                clean=Image.new('L',original.size,255)
                pixels=[]; source_cells=[]; edge_ink=[]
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
                        if not alternates and number_checks<MAX_NUMBER_CHECKS and deadline-time.monotonic()>=2:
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
                row_text=[{'text':' '.join(c['text'] for c in source_cells if c['row']==n)} for n in sorted({c['row'] for c in source_cells})]
                kind=region_kind(row_text)
                # A small grid drawn for dimensions or axes is not a
                # specification. Keep a closed grid with useful text/number
                # rows as unclassified if OCR could not identify its header.
                if not kind and sum(bool(re.search('[а-яa-z]{2,}',r['text'],re.I) and re.search(r'\d',r['text'])) for r in row_text)>=2:
                    kind='unclassified'
                if not kind:
                    result['warnings'].append(f'Сетка {table_no}: нет распознанных признаков таблицы; не выдана как таблица.')
                    continue
                preview=io.BytesIO(); original.save(preview,format='PNG')
                raw_preview=preview.getvalue()
                table=dict(ref=f'Стр. {page_number} · визуальная таблица {table_no}',bbox=source_bbox(region['bounds']),
                           status='unverified',mode='closed',detected_type=kind,cells=source_cells)
                if used_preview+len(raw_preview)<=MAX_PREVIEW_BYTES:
                    used_preview+=len(raw_preview)
                    table['preview_png']=base64.b64encode(raw_preview).decode('ascii')
                else:
                    result['warnings'].append(f'Визуальная таблица {table_no}: изображение превышает лимит предпросмотра; откройте оригинал.')
                result['tables'].append(table)
            for table,table_no,coords in alternates:
                remaining_pixels=MAX_TOTAL_PIXELS-used_pixels
                if deadline-time.monotonic()<3 or remaining_pixels<500_000:
                    result['warnings'].append(f'Область {table_no}: независимое повторное OCR не выполнено из-за лимита времени или площади.')
                    continue
                rendered=render_region(page,w,h,coords,6,min(3_000_000,remaining_pixels))
                if rendered is None:
                    result['warnings'].append(f'Область {table_no}: повторный фрагмент не помещается в лимит площади.')
                    continue
                original,fx,fy,xoff,yoff=rendered;used_pixels+=original.width*original.height
                rows,number_checks,notice=irregular_rows(original,page_number,table_no,fx,fy,xoff,yoff,deadline,number_checks,psm=11,reread=False)
                if rows:
                    for row in rows:row['ref']=row['ref'].replace('OCR-строка','повторная OCR-строка')
                    table['alternate_rows']=rows
                    table['alternate_warning']='Независимое OCR с иной сегментацией и масштабом; совпадение не подтверждает число, различия не разрешены.'
                    if not table['detected_type']:
                        kind=region_kind(rows)
                        if kind:
                            table['detected_type']=kind;result['tables'].append(table)
                if notice:result['warnings'].append(f'Область {table_no}, повторное чтение: '+notice)
            for table,table_no,_ in alternates:
                if not table['detected_type']:
                    result['warnings'].append(f'Область {table_no}: нет распознанных признаков таблицы; не выдана как таблица.')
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
        result=detect_page_regions(data,int(sys.argv[1])) if len(sys.argv)==3 and sys.argv[2]=='--geometry' else inspect_page(data,int(sys.argv[1]))
        print(json.dumps(result,ensure_ascii=False))
    except (ValueError,IndexError,OSError):
        print(json.dumps({'error':'Нет запрошенной страницы или PDF не прочитан.'},ensure_ascii=False))
