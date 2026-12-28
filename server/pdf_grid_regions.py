"""Visible line geometry for irregular, connected engineering-PDF table regions.

A region is only a candidate crop. It is not a table/cell assertion. Work in
page-raster coordinates, then require visual text evidence before showing its
OCR. Do not reuse these regions as approved quantities or facts.
"""
from bisect import bisect_left, bisect_right
from statistics import median

MAX_LINES = 2200
TOL = 4
MIN_RUN = 16
MAX_CANDIDATES = 24


def relaxed_segments(mask):
    """Collect long continuous visible strokes, without rejecting other grids
    merely because an unrelated drawing stroke is noisy/attached.
    """
    import numpy as np

    groups, active = [], []
    for coord, row in enumerate(mask):
        active = [g for g in active if coord-g[1] <= 2]
        runs = np.diff(row, prepend=False, append=False).nonzero()[0]
        for a, b in zip(runs[::2], runs[1::2]):
            if b-a < MIN_RUN:
                continue
            a,b=int(a),int(b-1)
            matches=[g for g in active if abs(g[2]-a)<=TOL and abs(g[3]-b)<=TOL]
            if matches:
                # A thick or forked stroke remains one approximate segment.
                # Its width is validated below; never manufacture continuity
                # across a gap along the actual line direction.
                g=min(matches,key=lambda v:abs(v[2]-a)+abs(v[3]-b))
                g[1]=coord; g[2]=min(a,g[2]); g[3]=max(b,g[3])
            else:
                g=[coord,coord,a,b]; groups.append(g); active.append(g)
                if len(groups)>MAX_LINES:
                    return []
    return [((a+b)/2,lo,hi) for a,b,lo,hi in groups if b-a<=8]


def _merge_segments(segments):
    """Join collinear overlapping/adjacent visible pieces; tolerate only a
    tiny raster quantization gap, never bridge between neighboring tables.
    """
    merged=[]
    for coord,lo,hi in sorted(segments):
        found=next((g for g in reversed(merged) if abs(g[0]-coord)<=1.5
                    and lo<=g[2]+1.5 and hi>=g[1]-1.5),None)
        if found:
            found[1]=min(lo,found[1]);found[2]=max(hi,found[2])
        else:
            merged.append([coord,lo,hi])
        if len(merged)>MAX_LINES:
            return []
    # A later piece may connect two previous groups. One bounded second pass
    # handles that case without transitive unlimited raster gap closing.
    final=[]
    for coord,lo,hi in sorted(merged):
        found=next((g for g in reversed(final) if abs(g[0]-coord)<=1.5
                    and lo<=g[2]+1.5 and hi>=g[1]-1.5),None)
        if found:
            found[1]=min(lo,found[1]);found[2]=max(hi,found[2])
        else:final.append([coord,lo,hi])
    return [tuple(g) for g in final]


def vector_segments(data, page_number, page_size, mask):
    """Optional vector edge coordinates, corroborated by visible pixels.

    Native CAD paths help when anti-aliasing breaks long raster runs. Edge
    metadata alone (possibly invisible) is not proof of a drawn line.
    """
    import io
    import pdfplumber
    import numpy as np

    w,h=page_size
    with pdfplumber.open(io.BytesIO(data),pages=[page_number]) as doc:
        sheet=doc.pages[0]
        if abs(sheet.width-w)>2 or abs(sheet.height-h)>2:
            return [],[]
        sx,sy=mask.shape[1]/w,mask.shape[0]/h
        ox,oy=sheet.bbox[:2]
        horizontal=[]; vertical=[]
        for edge in sheet.edges:
            ori=edge.get('orientation')
            if ori=='h':
                coord=((edge['top']+edge['bottom'])/2-oy)*sy
                lo,hi=(edge['x0']-ox)*sx,(edge['x1']-ox)*sx
                view=mask
            elif ori=='v':
                coord=((edge['x0']+edge['x1'])/2-ox)*sx
                lo,hi=(edge['top']-oy)*sy,(edge['bottom']-oy)*sy
                view=mask.T
            else:continue
            center=round(coord);a=max(0,round(lo));b=min(view.shape[1],round(hi)+1)
            if b-a<MIN_RUN or not 0<=center<view.shape[0]:continue
            # Demand near-continuous rendered ink along the segment. A few
            # anti-aliasing pixels are allowed, but a hidden/occluded or
            # diagonal path cannot supply an artificial table border.
            support=view[max(0,center-2):min(view.shape[0],center+3),a:b].any(axis=0)
            if support.mean()<.93:continue
            gaps=np.diff(support,prepend=True,append=True).nonzero()[0]
            if len(gaps) and max((int(y-x) for x,y in zip(gaps[::2],gaps[1::2])),default=0)>3:continue
            target=horizontal if ori=='h' else vertical
            target.append((coord,max(0,lo),min(view.shape[1]-1,hi)))
            if len(horizontal)+len(vertical)>MAX_LINES:return [],[]
        return _merge_segments(horizontal),_merge_segments(vertical)


def _unique(values,tol=2):
    result=[]
    for value in sorted(values):
        if not result or value-result[-1]>tol:result.append(value)
    return result


def _span_groups(lines):
    """Similar repeated line extents, independent of connected components."""
    groups=[]
    for pos,lo,hi in sorted(lines,key=lambda v:(v[1],v[2],v[0])):
        if hi-lo<3*MIN_RUN:continue
        choices=[g for g in groups if abs(g[0]-lo)<=TOL and abs(g[1]-hi)<=TOL]
        if choices:
            min(choices,key=lambda g:abs(g[0]-lo)+abs(g[1]-hi))[2].append(pos)
        else:groups.append([lo,hi,[pos]])
    result=[]
    for lo,hi,ps in groups:
        unique=_unique(ps)
        if len(unique)>=3:result.append((lo,hi,unique))
    return result


def _crossings(lines,left,right,a,b):
    # Full-height dividers through the gap, not just line endpoints near the
    # two horizontal boundaries. This splits vertically stacked tables even
    # when their x extents are identical and their gap is small.
    mid=(a+b)/2
    return _unique([x for x,y0,y1 in lines if left-TOL<=x<=right+TOL
                    and y0<=a+min(TOL,(b-a)/4) and y1>=b-min(TOL,(b-a)/4)
                    and y0<=mid<=y1])


def _span_candidates(groups,orthogonal,swapped=False):
    """Find row/column bands with repeated extents and crossed dividers.

    This remains valid with connected drawing/page borders, horizontal or
    vertical merges, and partial interior grid strokes. A gap in the actual
    dividers splits the region; do not merge neighboring specifications.
    """
    accepted=[]
    orthogonal=sorted(orthogonal); orthogonal_coords=[s[0] for s in orthogonal]
    for lo,hi,positions in groups:
        relevant=orthogonal[bisect_left(orthogonal_coords,lo-TOL):bisect_right(orthogonal_coords,hi+TOL)]
        chains=[]; chain=[positions[0]]; counts=[]
        for a,b in zip(positions,positions[1:]):
            cross=_crossings(relevant,lo,hi,a,b)
            if (b-a>=5 and len(cross)>=3 and any(lo+TOL<x<hi-TOL for x in cross)):
                chain.append(b); counts.append(len(cross))
            else:
                if len(chain)>=3:chains.append((chain,counts))
                chain=[b];counts=[]
        if len(chain)>=3:chains.append((chain,counts))
        for chain,counts in chains:
            # The candidate is valid only as a rough region. Long common
            # extents may cover just a fragment of an irregular table; allow
            # later containment to select a larger independently supported box.
            a,b=chain[0],chain[-1]
            if b-a<2*MIN_RUN:continue
            bbox=(a,lo,b,hi) if swapped else (lo,a,hi,b)
            score=(len(chain)-1)*min(8,median(counts))
            accepted.append(dict(bounds=bbox,support=round(score,2),bands=len(chain)-1,
                                 mode='region',axis='column' if swapped else 'row'))
    return accepted


def area(box):return max(0,box[2]-box[0])*max(0,box[3]-box[1])


def overlap(a,b):return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))


def rank_candidates(candidates,page_shape):
    """Suppress repeated detections/fragments, never unite distinct crops."""
    h,w=page_shape
    candidates=[c for c in candidates if area(c['bounds'])>500 and
                0<=c['bounds'][0]<c['bounds'][2]<=w+TOL and 0<=c['bounds'][1]<c['bounds'][3]<=h+TOL]
    candidates.sort(key=lambda c:(c['support'],area(c['bounds'])),reverse=True)
    candidates=candidates[:120]
    # Remove a broad candidate enclosing *two disjoint* independently
    # supported boxes; otherwise it could mix vertically adjacent tables.
    bad=set()
    for i,c in enumerate(candidates):
        box=c['bounds']; inner=[v for j,v in enumerate(candidates) if j!=i
              and area(v['bounds'])<.83*area(box) and overlap(box,v['bounds'])>=.95*area(v['bounds'])
              and v['support']>=.3*c['support']]
        if any(overlap(a['bounds'],b['bounds'])<.05*min(area(a['bounds']),area(b['bounds']))
               and area(a['bounds'])+area(b['bounds'])>.55*area(box) for j,a in enumerate(inner) for b in inner[j+1:]):
            bad.add(i)
    candidates=[c for i,c in enumerate(candidates) if i not in bad]
    # Prefer strong full extents over their internal fragment, but don't merge
    # below the detector's independently observed boundaries.
    candidates.sort(key=lambda c:(c['support']*min(4,(area(c['bounds'])/max(1,w*h))**.25*4),area(c['bounds'])),reverse=True)
    picked=[]
    for c in candidates:
        if any(overlap(c['bounds'],v['bounds'])>.65*min(area(c['bounds']),area(v['bounds'])) for v in picked):continue
        picked.append(c)
        if len(picked)>=MAX_CANDIDATES:break
    return picked


def _expand_span(c,groups,orthogonal,swapped=False):
    """Recover a merged outer column/row when repeated wider visible
    strokes and both outer dividers support it. Never widen from a single
    page-border stroke or infer a missing boundary.
    """
    x0,y0,x1,y1=c['bounds']
    lo,a,hi,b=(y0,x0,y1,x1) if swapped else (x0,y0,x1,y1)
    best=(lo,hi,0)
    for left,right,positions in groups:
        if (left>lo+TOL or right<hi-TOL or right-left<=hi-lo+TOL
                or right-left>2.5*(hi-lo)):continue
        inside=[p for p in positions if a-TOL<=p<=b+TOL]
        if len(inside)<3 or max(inside)-min(inside)<.65*(b-a):continue
        def outer(at):
            return any(abs(x-at)<=TOL and min(b,y1)-max(a,y0)>=.7*(b-a) for x,y0,y1 in orthogonal)
        if not outer(left) or not outer(right):continue
        if right-left>best[1]-best[0]:best=(left,right,len(inside))
    left,right,n=best
    if n:
        c={**c,'bounds':(a,left,b,right) if swapped else (left,a,right,b),
           'support':max(c['support'],float(n-1)*3)}
    return c


def regions(horizontal,vertical,page_shape):
    if not horizontal or not vertical:return []
    hg,vg=_span_groups(horizontal),_span_groups(vertical)
    candidates=_span_candidates(hg,vertical)+_span_candidates(vg,horizontal,True)
    candidates=[_expand_span(_expand_span(c,hg,vertical),vg,horizontal,True) for c in candidates]
    return rank_candidates(candidates,page_shape)
