"""Literal design-package codes from adjacent, physical PDF title-cover rows.

This is a document label readout, not a work-to-drawing or sheet relation.
Never take a code from a filename, unrelated reference list, or OCR guess.
"""
import re
from .evidence import current_document, mentioned, norm, ref

QUESTION = re.compile(
    r"^(?:(?:подскажи|скажи|назови|укажи|найди|сообщи)(?:те)?\s+)?"
    r"(?:(?:какой|каков)\s+)?(?:шифр|номер|обозначение)\s+"
    r"(?:комплекта\s+чертежей|чертежа|чертежей|рабочей документации|проектной документации|раздела)"
    r"(?:\s+(?P<title>.*?))?[?.!]*$", re.I)
PROJECT_QUESTION = re.compile(
    r"^(?:(?:подскажи|скажи|назови|покажи|укажи)(?:те)?\s+)?(?:какой|каков)?\s*"
    r"(?:шифр|обозначение)\s+проекта(?:\s+(?:в|по|из)\s+"
    r"(?:(?:рабоч\w*|проектн\w*)\s+)?(?:чертеж\w*|документаци\w*|файл\w*|pdf))?"
    r"(?:\s+(?P<title>.*?))?[?.!]*$",re.I
)


def requested(query):
    match=QUESTION.fullmatch(norm(query).strip()) or PROJECT_QUESTION.fullmatch(norm(query).strip())
    if not match:return False
    tail=match["title"] or ""
    from .technical_pages import mark_tokens
    return bool(re.search(r"\.pdf\b",tail,re.I) or not (WORK_REQUEST.search(tail) or mark_tokens(tail)))


PAGE_ROW = re.compile(r"^Стр\. ([12]) · (\d+)$")
CONTEXT = re.compile(r"\b(?:рабочая документация|проектная документация|основной комплект рабочих чертежей|working documentation|design documentation)\b", re.I)
CODE = re.compile(r"(?:(?:шифр|обозначение)(?:\s+(?:комплекта|проекта|чертежа))?\s*[:№]\s*)?"
                  r"([A-Za-zА-Яа-яЁё0-9][A-Za-zА-Яа-яЁё0-9./-]{3,63})", re.I)
STOP = {"в", "на", "по", "из", "и", "раздел", "раздела", "файл", "файла"}
EXCLUDED_TITLE = re.compile(r"\b(?:договор|контракт|свидетельство|телефон|сертификат|реестр|приложение|ведомость ссылочных|инвентарный|лист|проектировщик)\b", re.I)
WORK_REQUEST = re.compile(r"\b(?:для|лист\w*|редакци\w*|работ\w*|монтаж\w*|армирован\w*|выполнен\w*|марки|позици\w*)\b",re.I)


def title_tokens(value):
    tokens = set()
    for word in re.findall(r"[a-zа-я]{2,}", norm(value)):
        if word in STOP:
            continue
        # Fold common grammatical endings only, not approximate similarity.
        if len(word) >= 6 and re.fullmatch(r"[а-я]+", word):
            word = re.sub(r"(?:иями|ями|ами|ого|его|ому|ему|ыми|ими|ых|их|ый|ий|ая|яя|ое|ее|ые|ие|ую|юю|ия|ие|ии|ов|ев|ам|ям|ах|ях)$", "", word)
        if len(word) >= 3:
            tokens.add(word)
    return tokens


def code_value(text):
    m = CODE.fullmatch(text.strip())
    if not m:
        return None
    value = m[1]
    # Must look like a structured identifier, not a date, amount, number,
    # page marker or arbitrary single word. Return exact original spelling.
    if value.lower().endswith((".pdf",".docx",".dwg",".xlsx")) or not (any(c.isalpha() for c in value) and any(c.isdigit() for c in value) and ('-' in value or '/' in value)):
        return None
    return value


def cover_rows(doc):
    pages = {}
    uncertain = set(doc.get("uncertain", []))
    for row in doc.get("lines", [])[:300]:
        m = PAGE_ROW.fullmatch(row.get("ref", ""))
        if not m or row["ref"] in uncertain:
            continue
        pages.setdefault(int(m[1]), {})[int(m[2])] = row
    return pages


def candidates(doc, wanted):
    found = []
    title_seen = False
    for page, rows in cover_rows(doc).items():
        # Require explicit document-cover context in the same physical page,
        # rather than an arbitrary standalone ID in a technical drawing.
        if not any(CONTEXT.search(r["text"]) for r in rows.values()):
            continue
        for i, title in rows.items():
            text = title["text"]
            ts = title_tokens(text)
            if (not 2 <= len(ts) <= 18 or len(text) > 180 or code_value(text)
                    or CONTEXT.fullmatch(text.strip()) or EXCLUDED_TITLE.search(text)):
                continue
            if wanted and not wanted <= ts:
                continue
            title_seen = True
            for j in (i-1, i+1):
                row = rows.get(j)
                if row is None:
                    continue
                code = code_value(row["text"])
                if code:
                    found.append((code,row,title))
    return title_seen, found


def source(doc, row):
    return dict(**ref(doc,row["ref"]),text=row["text"],sourceStatus=doc["status"],
                provisional=bool(doc["status"]!="confirmed" or doc.get("ocr") or doc.get("warnings")))


def lookup(graph):
    m = QUESTION.fullmatch(norm(graph.query).strip()) or PROJECT_QUESTION.fullmatch(norm(graph.query).strip())
    if not m or graph.blocked or graph.conflicts:
        return None
    tail = (m["title"] or "").strip(" ?.!«»\"'«»")
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    docs = [d for d in graph.docs+graph.pending if d["kind"]=="design" and d["scope"]=="project"
            and d["status"] in {"review","confirmed"} and not d.get("shared") and d["id"] not in replaced
            and d["name"].lower().endswith(".pdf") and current_document(graph.p["id"],d)]
    named = [d for d in docs if mentioned(d["name"],tail)]
    if re.search(r"\.pdf\b",tail,re.I):
        if not named:
            return "clarify","Указанный проектный PDF не найден в источниках объекта.",[]
        docs = named
        for d in named:
            tail = tail.replace(norm(d["name"])," ")
    tail = tail.strip(" ?.!«»\"'")
    # A linked work/member/sheet question is not a package-cover lookup.
    from .technical_pages import mark_tokens
    if WORK_REQUEST.search(tail) or mark_tokens(tail):
        return None
    wanted = title_tokens(tail)
    if tail and not wanted and not named:
        return None
    if not wanted and not named and len(docs)>1:
        return "clarify","Уточните название комплекта или один проектный PDF: источников несколько.",[]
    matches = []; unclear=[]
    for d in docs:
        seen, rows = candidates(d,wanted)
        bycode={}
        for code,row,title in rows:
            bycode.setdefault(code,(row,title))
        if len(bycode)==1:
            code,(row,title)=next(iter(bycode.items()));matches.append((d,code,row,title))
        elif len(bycode)>1:
            unclear.append(d)
            for code,(row,title) in list(bycode.items())[:3]:
                matches.append((d,code,row,title))
        elif seen:
            unclear.append(d)
    if len(matches)==1 and not unclear:
        d,code,row,title=matches[0]; sources=[source(d,row),source(d,title)]
        answer='Шифр по титульному листу: '+code+'.'
        if any(s['provisional'] for s in sources):answer+=' Автоматически прочитано; сверьте оригинал.'
        return 'answer',answer,sources
    if matches:
        pairs=[source(d,row) for d,_,row,_ in matches[:5]]
        return 'clarify','Найдено несколько подходящих комплектов или расходящиеся шифры. Уточните один исходный проектный PDF.',pairs
    # Do not fall back to a filename or a reference list if the explicit
    # title cannot be linked to a readable adjacent cover code.
    if docs:
        return 'clarify','Шифр не найден однозначно на читаемом титульном листе. Уточните название комплекта или сверьте оригинал.',[]
    return None
