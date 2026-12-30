"""Read-only visual fields in skewed single-page quality passports.

File names only scope the candidate. Corrected images are OCR alternatives,
not evidence by themselves; only repeated literal field readings are returned.
The original file and its index are never rewritten.
"""
import io
import json
import re
import subprocess
import sys
import time
import os
from datetime import datetime

from .evidence import current_document, norm, ref

PASSPORT=re.compile(r"\bпаспорт\w*\b",re.I)
NUMBER=re.compile(r"\bпаспорт(?:а|у|е|ом)?(?:\s+качества)?\s*(?:№|номер)\s*[:|]?\s*(\d{1,12})\b",re.I)
ASK_NUMBER=re.compile(r"\b(?:номер|дата)\b",re.I)
ASK_PRODUCT=re.compile(r"\b(?:марк\w*|количеств\w*|сколько)\b",re.I)
MARK=re.compile(r"(?<![\w-])([а-яёa-z]{1,6}\s*\d{1,4}(?:[.-]\d{1,6}){1,5})(?![\w-])",re.I)
DATE=re.compile(r"\bдата\s+(?:выдачи\s+)?паспорта\s*[|.:\]\[_ ]*(\d{1,2}\.\d{1,2}\.\d{4})\b",re.I)
LABEL_MARK=re.compile(r"\b(?:маркировка|марка)\s+изделия\s*[|.:\]\[_ ]*",re.I)
QTY=re.compile(r"\bколичество\s*[,.:]?\s*шт\.?\s*[|.:\]\[_ ]*(\d{1,8})\b",re.I)


def requested(query):
    from .matching import creation
    return bool(PASSPORT.search(query) and (ASK_NUMBER.search(query) or ASK_PRODUCT.search(query))
                and not creation(query) and not re.search(r"\b(?:удали\w*|отправ\w*|подпиши\w*|утверд\w*|опубликуй\w*)\b",query,re.I))


def code(value):
    return re.sub(r"\s+","",value.casefold())


def fields(lines):
    result={}
    def add(key,value,line):
        result.setdefault(key,{}).setdefault(value,line.strip())
    for line in lines:
        for m in NUMBER.finditer(line):add("number",m[1],line)
        m=DATE.search(line)
        if m:
            try: value=datetime.strptime(m[1],"%d.%m.%Y").strftime("%d.%m.%Y")
            except ValueError:pass
            else:add("date",value,line)
        m=LABEL_MARK.search(line)
        if m:
            found=MARK.match(line[m.end():].lstrip())
            if found:add("mark",code(found[1]),line)
        m=QTY.search(line)
        if m and int(m[1])>0:add("quantity",str(int(m[1])),line)
    return {k:{"value":next(iter(v)),"row":next(iter(v.values()))} for k,v in result.items() if len(v)==1}


def agreement(first,second):
    return {k:dict(value=v["value"],readings=[v["row"],second[k]["row"]])
            for k,v in first.items() if k in second and v["value"]==second[k]["value"]}


def angles(image):
    import numpy as np
    from PIL import ImageOps
    reduced=ImageOps.grayscale(image)
    reduced.thumbnail((850,850))
    scores=[]
    for i in range(-12,13):
        angle=i/4
        pixels=np.asarray(reduced.rotate(angle,fillcolor=255))<150
        projection=np.sum(pixels,axis=1)
        score=float(np.mean(np.sort(projection)[-min(20,len(projection)):]))
        scores.append((score,angle))
    scores.sort(reverse=True)
    best=scores[0][1]
    direction=-1 if best<0 else 1 if best>0 else -1
    candidates=[best,best+direction*.25,best+direction*.5,best+direction*.75]
    return tuple(dict.fromkeys(a for a in candidates if -3.5<=a<=3.5))


def agreement_many(reads):
    result={}
    for key in ("number","date","mark","quantity"):
        found=[v[key] for v in reads if key in v]
        if len(found)>=2 and len({v["value"] for v in found})==1:
            result[key]=dict(value=found[0]["value"],readings=[v["row"] for v in found[:2]])
    return result


def prepare(image,angle):
    import numpy as np
    from PIL import Image
    oriented=image.rotate(angle,fillcolor=255,resample=Image.Resampling.BICUBIC)
    pixels=np.array(oriented)
    rows=np.where((pixels<190).sum(axis=1)>pixels.shape[1]*.4)[0]
    cols=np.where((pixels<190).sum(axis=0)>pixels.shape[0]*.29)[0]
    # Very broad dark regions are not table rulings. No broad masking.
    if len(rows)>pixels.shape[0]*.12 or len(cols)>pixels.shape[1]*.12:
        return oriented
    for r in rows:pixels[max(0,r-1):r+2,:]=255
    for c in cols:pixels[:,max(0,c-1):c+2]=255
    return Image.fromarray(pixels)


def scan(data):
    from PIL import ImageOps
    import pypdfium2 as pdf
    from .extraction import DATA
    with pdf.PdfDocument(data) as book:
        if len(book)!=1:return {}
        page=book[0]
        try:
            w,h=page.get_size()
            if not 1<=min(w,h) or max(w,h)>10000:return {}
            image=ImageOps.grayscale(page.render(scale=min(2,2200/max(w,h))).to_pil().copy())
        finally:page.close()
    reads=[]
    deadline=time.monotonic()+28
    for angle in angles(image):
        out=io.BytesIO()
        prepare(image,angle).save(out,format="PNG")
        remaining=deadline-time.monotonic()
        if remaining<2:break
        try:
            proc=subprocess.run(["tesseract","stdin","stdout","--tessdata-dir",str(DATA),"-l","rus","--psm","6"],
                                input=out.getvalue(),capture_output=True,check=True,timeout=min(10,remaining),env={**os.environ,"OMP_THREAD_LIMIT":"1"})
            reads.append(fields(proc.stdout.decode("utf8").splitlines()))
        except (subprocess.SubprocessError,OSError,UnicodeError):
            continue
        if len(agreement_many(reads))==4:break
    return agreement_many(reads)


def readout(con,graph):
    if not requested(graph.query) or graph.blocked or graph.conflicts:return None
    from .shared_library import source_bytes
    from .extraction import parser_environment
    from fastapi import HTTPException
    q=graph.query
    named_number=re.search(r"\bпаспорт\w*\s*№\s*(\d{1,12})\b",q,re.I)
    marks={code(m[1]) for m in MARK.finditer(q)}
    docs=[d for d in graph.docs+graph.pending if d["scope"]=="project" and not d.get("shared")
          and d["name"].lower().endswith(".pdf") and current_document(graph.p["id"],d)
          and (PASSPORT.search(d["name"]) or any(PASSPORT.search(r["text"]) for r in d.get("lines",[])[:8]))]
    # The document's printed number is verified below; filename only narrows.
    if named_number:
        docs=[d for d in docs if re.search(r"№\s*"+re.escape(named_number[1])+r"(?!\d)",d["name"]) or
              any(re.search(r"№\s*"+re.escape(named_number[1])+r"(?!\d)",r["text"]) for r in d.get("lines",[])[:10])]
    if marks:
        docs=[d for d in docs if marks <= {code(m[1]) for m in MARK.finditer(d["name"])} or
              any(marks <= {code(m[1]) for m in MARK.finditer(r["text"])} for r in d.get("lines",[]))]
    if not docs:return None
    if len(docs)!=1:return dict(kind="clarify",answer="Найдено несколько паспортов. Уточните номер или марку изделия.",sources=[])
    d=docs[0]
    try:
        data=source_bytes(con,graph.p,d)
        if len(data)>8_000_000:raise ValueError("passport limit")
        proc=subprocess.run([sys.executable,"-m","server.passport_visual"],input=data,capture_output=True,
                            timeout=35,env=parser_environment())
        if proc.returncode or len(proc.stdout)>100000:raise ValueError("visual read")
        extracted=json.loads(proc.stdout)
    except (ValueError,KeyError,OSError,subprocess.SubprocessError,HTTPException):
        extracted={}
    if named_number and extracted.get("number",{}).get("value")!=named_number[1]:extracted={}
    if marks and extracted.get("mark",{}).get("value") not in marks:extracted={}
    labels={"number":"Номер паспорта","date":"Дата выдачи","mark":"Маркировка изделия","quantity":"Количество, шт"}
    keys=[]
    if ASK_NUMBER.search(q):keys.extend(k for k in ("number","date") if k in extracted)
    if ASK_PRODUCT.search(q):keys.extend(k for k in ("mark","quantity") if k in extracted)
    if not keys:
        return dict(kind="clarify",answer="Подходящий файл паспорта найден. Видимые поля не удалось прочитать одинаково двумя способами; значения из названия файла не выдаю за данные оригинала.",sources=[dict(**ref(d,"Стр. 1"),provisional=True,sourceStatus=d["status"])])
    answer="Предварительно прочитано на оригинале паспорта:\n"+"\n".join(labels[k]+": "+extracted[k]["value"].upper() if k=="mark" else labels[k]+": "+extracted[k]["value"] for k in dict.fromkeys(keys))
    answer+="\nДва локальных OCR-чтения совпали. Сверьте оригинал; это не подтверждение фактического монтажа."
    return dict(kind="clarify",answer=answer,sources=[dict(**ref(d,"Стр. 1"),text="\n".join(extracted[k]["readings"][0] for k in dict.fromkeys(keys)),provisional=True,sourceStatus=d["status"])])


if __name__=="__main__":
    if sys.platform=="win32":
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,32,4)
        sys.stdout.reconfigure(encoding="utf-8")
    else:
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(32,34))
    data=sys.stdin.buffer.read(8_000_001)
    if len(data)>8_000_000:raise ValueError("input limit")
    print(json.dumps(scan(data),ensure_ascii=False))

