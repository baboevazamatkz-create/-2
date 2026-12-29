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
        result.append({"text":" ".join(w[0] for w in words),"bbox":bbox,
                       "confidence":round(min(w[1] for w in words),1),"clipped":clipped})
    if len(result)>70:
        raise ValueError("Too many OCR rows")
    return result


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
    regions={
        "left":(round(.05*width),round(.025*height),round(.495*width),round(.67*height)),
        "right":(round(.505*width),round(.025*height),round(.95*width),round(.67*height))
    }
    result={"page":page,"pageSize":[width,height],"pageDigest":sha256(png(image)).hexdigest(),
            "columns":{},"policy":"separate-party-columns-v1"}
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
