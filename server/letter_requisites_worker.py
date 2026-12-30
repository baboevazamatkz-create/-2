"""Bounded local raster OCR for two separate contract party columns.

Only called by the server after a current, scoped bilateral contract has been
selected. The worker reads one physical page, returns OCR rows with coordinates
to its parent, and does not persist or log page contents.
"""
import csv
import io
import json
import os
import subprocess
import sys
import time
from hashlib import sha256

from .extraction import DATA

METHODS=(6,4)


def png(image):
    out=io.BytesIO()
    image.convert("RGB").save(out,format="PNG")
    return out.getvalue()


def rows_for(image,region,method,deadline):
    x0,y0,x1,y1=region
    crop=image.crop(region)
    remaining=deadline-time.monotonic()
    if remaining<1 or not (DATA/"rus.traineddata").is_file():
        raise ValueError("OCR unavailable")
    proc=subprocess.run(
        ["tesseract","stdin","stdout","--tessdata-dir",str(DATA),"-l","rus",
         "--psm",str(method),"-c","tessedit_create_tsv=1"],
        input=png(crop),capture_output=True,timeout=min(13,remaining),check=True,
        env={**os.environ,"OMP_THREAD_LIMIT":"1"}
    )
    groups={}
    for row in csv.DictReader(io.StringIO(proc.stdout.decode("utf-8")),delimiter="\t"):
        if row["level"]!="5" or not row["text"].strip():
            continue
        left,top,width,height=[int(row[k]) for k in ("left","top","width","height")]
        if not 0<width<=crop.width or not 0<height<=crop.height:
            continue
        if left<0 or top<0 or left+width>crop.width or top+height>crop.height:
            raise ValueError("Invalid OCR geometry")
        loc=(x0+left,y0+top,x0+left+width,y0+top+height)
        key=tuple(row[k] for k in ("page_num","block_num","par_num","line_num"))
        groups.setdefault(key,[]).append((row["text"].strip(),float(row["conf"]),loc))
    result=[]
    for words in groups.values():
        bbox=[min(w[2][0] for w in words),min(w[2][1] for w in words),
              max(w[2][2] for w in words),max(w[2][3] for w in words)]
        # A clipped word at the centre gutter or outside margin is not
        # exact evidence. Retain the flag rather than repair a character.
        clipped=min(bbox[0]-x0,bbox[1]-y0,x1-bbox[2],y1-bbox[3])<5
        # Tesseract may omit a word that traverses the crop edge. Check
        # actual dark pixels at both vertical boundaries over this row,
        # not only the recognized bounding boxes.
        top,bottom=max(0,bbox[1]-y0-2),min(crop.height,bbox[3]-y0+2)
        if bottom>top:
            strips=[crop.crop((0,top,4,bottom)),crop.crop((crop.width-4,top,crop.width,bottom))]
            clipped=clipped or any(sum(strip.convert("L").histogram()[:120])>=max(7,(bottom-top)*.25) for strip in strips)
        # Retain confidence of exact numeric tokens separately. A faint «Р/с»
        # label must not depress a clearly read, checksum-valid account number.
        numeric={w[0]:round(w[1],1) for w in words if w[0].isascii() and w[0].isdigit() and len(w[0]) in {9,20}}
        result.append({"text":" ".join(w[0] for w in words),"bbox":bbox,
                       "confidence":round(min(w[1] for w in words),1),"clipped":clipped,"numericConfidence":numeric})
    if len(result)>70:
        raise ValueError("Too many OCR rows")
    return result


def column_regions(image):
    """Find one physical low-ink gutter; never infer a party from position.

    Page scans can be shifted horizontally. Examine only the upper legal
    block, before the much less predictable financial/signature area.
    A run must be wide enough for both clipping guards and have substantial
    ink on both sides. Small noise does not defeat a genuinely blank gutter.
    If none is established, keep the old conservative centre split and
    allow the parent to refuse any clipped/ambiguous reading.
    """
    width,height=image.size
    y0=round(.025*height)
    mid=width/2
    pad=max(4,round(.005*width))
    upper=image.crop((0,y0,width,round(.45*height))).convert("L")
    # RGB-to-grey threshold 150 is deliberately more sensitive than the
    # actual crop-edge clipping threshold 120. Histogram work is bounded
    # by the existing physical page limit (2700 px).
    ink=[sum(upper.crop((x,0,x+1,upper.height)).histogram()[:150])
         for x in range(width)]
    noise=max(3,round(.011*upper.height))
    lo,hi=round(.34*width),round(.66*width)
    min_gap=max(2*pad+4,round(.013*width))
    gaps=[];start=None
    for x in range(lo,hi+1):
        if x<hi and ink[x]<=noise:
            if start is None:
                start=x
            continue
        if start is not None:
            a,b=start,x
            radius=round(.10*width)
            # Require text-like density, not just a single separator line.
            left=sum(v>2*noise for v in ink[max(0,a-radius):a])
            right=sum(v>2*noise for v in ink[b:min(width,b+radius)])
            if b-a>=min_gap and min(left,right)>=max(8,round(.012*width)):
                gaps.append((a,b))
            start=None
    center=mid
    if not any(a+pad<=mid<=b-pad for a,b in gaps) and gaps:
        a,b=max(gaps,key=lambda g:(g[1]-g[0],-abs((g[0]+g[1])/2-mid),-g[0]))
        center=(a+b)/2
    return {
        "left":(round(.05*width),y0,round(center-pad),round(.67*height)),
        "right":(round(center+pad),y0,round(.95*width),round(.67*height))
    }


def extract(raw,page):
    import pypdfium2 as pdf
    deadline=time.monotonic()+48
    with pdf.PdfDocument(raw) as doc:
        if not 1<=page<=min(len(doc),260):
            raise ValueError("Page unavailable")
        target=doc[page-1]
        try:
            image=target.render(scale=min(3,2700/max(target.get_size()))).to_pil().convert("RGB")
        finally:
            target.close()
    width,height=image.size
    if not (600<=width<=2700 and 800<=height<=2700 and width<height):
        raise ValueError("Unsupported page geometry")
    # Independently read both regions; neither left nor right is assumed to
    # be the recipient. The parent must prove exact names in both headings.
    regions=column_regions(image)
    result={"page":page,"pageSize":[width,height],"pageDigest":sha256(png(image)).hexdigest(),
            "columns":{},"policy":"separate-party-columns-v2"}
    for side,region in regions.items():
        result["columns"][side]={"region":list(region),"passes":{
            str(method):rows_for(image,region,method,deadline) for method in METHODS}}
    return result


def main():
    if sys.platform=="linux":
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(45,48))
    elif sys.platform=="win32":
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,48,4)
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        raw=sys.stdin.buffer.read(50*1024*1024+1)
        if len(raw)>50*1024*1024:
            raise ValueError("File too large")
        result=extract(raw,int(sys.argv[1]))
        print(json.dumps(result,ensure_ascii=False))
    except (ValueError,IndexError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        print('{"error":"party-column-ocr-unavailable"}')


if __name__=="__main__":
    main()
