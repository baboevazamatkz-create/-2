"""Bounded direct certificate-number lookup from original source rows, not filenames."""
import re
from . import matching
from .evidence import current_document, norm, ref

QUESTION = re.compile(
    r"^(?:(?:какой|каков|назови(?:те)?|укажи(?:те)?|покажи(?:те)?|какой у нас)\s+)?"
    r"номер\s+(?:сертификата(?:\s+(?:качества|соответствия))?|паспорта качества|документа о качестве)"
    r"(?:\s+(?:для|на|по)\s+|\s+)?(?P<material>.*?)\s*[?.!]*$", re.I)
TITLE = re.compile(
    r"\b(?:сертификат(?:\s+(?:качества|соответствия))?|паспорт качества|документ\s+(?:о\s+)?качеств[еа])"
    r"\s*[:.,—–-]*\s*(?:№|номер|n[°oо]?)\s*[:.]?\s*"
    r"(?P<id>[a-zа-я0-9][a-zа-я0-9./_\-–]{1,49})", re.I)
DIM = re.compile(r"(?<![\w./-])(?:диаметр\w*\s*[:=]?\s*|[ø⌀фφ]\s*)?(?P<n>\d+(?:[.,]\d+)?)\s*мм\b",re.I)
GLYPH = re.compile(r"(?<![\w./-])[ø⌀фφ]\s*(?P<n>\d+(?:[.,]\d+)?)(?![\w./-])",re.I)
PAGE = re.compile(r"^(Стр\. \d+) · (\d+)$",re.I)
STOP = matching.terms("материал продукция изделие номер качество сертификат паспорт документ диаметр размер толщина")
def dims(value):
    return {m["n"].replace(",",".") for pat in (DIM, GLYPH) for m in pat.finditer(norm(value))}

# Exact dictionary of common material noun/adjective variants. Do not apply
# fuzzy similarity to serial numbers or generic unrelated steel products.
def material_terms(text):
    roots={"арматурный":"арматур","арматурная":"арматур","арматурное":"арматур",
           "бетонный":"бетон","бетонная":"бетон","стальной":"сталь","стальная":"сталь","стал":"сталь"}
    result=set()
    for t in matching.terms(text):
        t=roots.get(t,t)
        if t.isalpha() and len(t)>=5:
            t=re.sub(r"(?:ого|ому|ыми|ими|ый|ий|ая|яя|ую|юю|ое|ее|ые|ие|ым|им|ых|их)$","",t)
        result.add(t)
    return result

def neighbors(a,b):
    x,y=PAGE.match(a["ref"]),PAGE.match(b["ref"])
    if x or y:
        return bool(x and y and x[1]==y[1] and int(y[2])==int(x[2])+1)
    # For native paragraphs exact source order, never cross a sheet/table boundary.
    x,y=re.fullmatch(r"(Абзац |Текст · )(\d+)",a["ref"]),re.fullmatch(r"(Абзац |Текст · )(\d+)",b["ref"])
    return bool(x and y and x[1]==y[1] and int(y[2])==int(x[2])+1)

def windows(rows):
    for i,row in enumerate(rows):
        yield [row]
        if i+1<len(rows) and neighbors(row,rows[i+1]):
            yield [row,rows[i+1]]

def lookup(graph):
    m=QUESTION.fullmatch(norm(graph.query).strip())
    if not m:
        return None
    # Queries about certificate requirements, validity, issuance, or unrelated values
    # must retain their ordinary semantic/task paths.
    tail=m["material"].strip(" .?!")
    if re.search(r"\b(?:нужен|требуется|действует|проверить|выдать|стоимост\w*|период|срок)\b",tail):
        return None
    requested_dims=dims(tail)
    material_text=DIM.sub(" ",GLYPH.sub(" ",tail))
    names={t for t in material_terms(material_text)-STOP if any(c.isalpha() for c in t)}
    if tail and not (names or requested_dims):
        return None
    if graph.blocked or graph.conflicts:
        return None
    replaced={d.get("replaces") for d in graph.p["docs"]}
    docs=[d for d in graph.docs+graph.pending if d["kind"]=="certificate" and d["id"] not in replaced
          and not d.get("shared") and current_document(graph.p["id"],d)]
    choices=[]; named_candidates=[]; unreadable=not docs
    for doc in docs:
        cov=doc.get("pdf_coverage") or {}
        if doc.get("warnings") or cov.get("incomplete") or (cov.get("total") and cov.get("completed")!=cov["total"]):
            unreadable=True
        rows=doc.get("lines",[])
        # Match the requested material and dimension in the same literal source
        # neighborhood. Never accept a dimension in the filename or a batch serial.
        found=[]
        for group in windows(rows[:2000]):
            text=" ".join(r["text"] for r in group)
            if (names or requested_dims) and names<=material_terms(text) and requested_dims<=dims(text):
                found=group;break
        # Filename may only nominate a document for a visibly tentative
        # readout. It does not establish any material, dimension or number.
        name_only=bool((names or requested_dims) and not found and names<=material_terms(doc.get("name",""))
                       and requested_dims<=dims(doc.get("name","")))
        if (names or requested_dims) and not found and not name_only:
            continue
        headers={}
        for group in windows(rows[:24]):
            text=" ".join(r["text"] for r in group)
            for h in TITLE.finditer(text):
                number=h["id"].strip(".,")
                if any(c.isdigit() for c in number):
                    headers.setdefault(number.casefold(),(number,group))
        if len(headers)!=1:
            unreadable=True
            continue
        number,header=next(iter(headers.values()))
        byref={r["ref"]:r for r in header+found}
        if name_only:
            named_candidates.append((doc,number,list(byref.values())))
        else:
            choices.append((doc,number,list(byref.values())))
    if not choices and len(named_candidates)==1:
        doc,number,rows=named_candidates[0]
        return "clarify",("В файле, подобранном по названию, прочитан номер "+number+". "
                           "Соответствие запрошенному материалу не подтверждено текстом."),[
            dict(**ref(doc,r["ref"]),text=r["text"],provisional=True,sourceStatus=doc["status"]) for r in rows]
    if not choices and len(named_candidates)>1:
        choices=named_candidates
    if len(choices)!=1:
        answer=("Найдено несколько подходящих сертификатов. Уточните партию или изготовителя."
                if choices else "Номер сертификата не найден в читаемом тексте. Проверьте оригинал или загрузите более чёткую копию." if unreadable
                else "Сертификат для указанного материала и размера не найден в источниках проекта.")
        refs=[dict(**ref(d,rs[0]["ref"]),provisional=bool(d.get("ocr") or d["status"]!="confirmed"),sourceStatus=d["status"]) for d,_,rs in choices if rs]
        return "clarify",answer,refs
    doc,number,rows=choices[0]
    provisional=bool(doc.get("ocr") or doc["status"]!="confirmed" or doc.get("warnings"))
    answer="Номер по тексту сертификата: "+number+"."
    if provisional: answer+=" Автоматически прочитано; сверка оригинала необходима."
    refs=[dict(**ref(doc,r["ref"]),text=r["text"],provisional=provisional,sourceStatus=doc["status"]) for r in rows]
    return "answer",answer,refs
