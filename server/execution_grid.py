"""Literal quantities from visible native execution journals, not design estimates."""
import io
import json
import re
import subprocess
import sys
import time
import zipfile

from .estimate_grid import scaled_amount, monetary_number_format
from .matching import terms

MAX_ROWS, MAX_COLS, MAX_RECORDS = 5000, 120, 1000
DIMENSION = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?\s*(?:мм[²³23]?|см[²³23]?|м[²³23]?|квт|кв)(?!\w)")
NAME = re.compile(r"(?:наименование(?: видов| выполненных)? работ|вид(?:ы)? работ|описание работ|конструктивные элементы и виды\s*работ)")
UNIT = re.compile(r"(?:единица измерения|ед\.? изм\.?|единицы измерения)")
ACTUAL = re.compile(r"выполнен(?:о|ные|ных|ных работ)|фактическ\w*")
QUANTITY = re.compile(r"количество|кол-во|объем")
EXCLUDED = re.compile(r"стоимост|цен[аыу]|сумм|руб|остаток|план|по смете|нарастающ|оплачен|норматив")
COLUMN = re.compile(r"\b(?:колонк[ауеи]|столбец|столбц[ае])\s+([a-z]{1,3})\b",re.I)
MONTH = re.compile(r"\b(январ\w*|феврал\w*|март\w*|апрел\w*|ма[йяе]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*)(?:\s+(\d{4}))?")
STOP = terms("какой какая какое каков какова сколько фактический фактических фактически фактического общий итоговый объем объём количество выполнено выполненных выполненные работ работы работу по в на из за с и journal журнал кс 6 покажи укажи составляет составляет ли было сделано есть года год период месяц учета учёта отчетный отчётный файле файл журнале")
GENERIC = terms("монтаж монтажных монтажные работы строительные строительных общестроительные исполнительные выполненных работы все всего")
JOURNAL_TITLE = re.compile(r"(?:унифицированная\s+форма\s*№?\s*кс[- ]?6а?|журнал\s+(?:учета\s+)?выполненных работ|общий журнал работ)")
SUMMARY = re.compile(r"^(?:итого|всего|в т\.ч\.|раздел|подраздел)\b")


def label(value):
    s = str(value or "").casefold().replace("ё", "е")
    return " ".join(re.sub(r"(?<=[а-я])-\s*\n\s*(?=[а-я])", "", s).split()).strip(" :.")


def period(query):
    return [(("май" if m[1][:2]=="ма" and not m[1].startswith("мар") else m[1][:3]), m[2] or "") for m in MONTH.finditer(label(query))]


def periodic_code(query):
    """A rate-code quantity for a named period means recorded execution,
    unless the user explicitly asks for planning/price or comparison."""
    q=label(query)
    return bool(re.search(r"\b(?:сколько|объем\w*|количеств\w*)\b",q)
                and RATE_CODE.search(q) and MONTH.search(q)
                and not re.search(r"план\w*|смет\w*|проектн\w*|остаток|сравн\w*|стоимост|цен[аыу]|сумм|рубл|срок|платеж|договор",q))


def gate(query):
    q = label(query)
    return (bool(re.search(r"\b(?:сколько|объем\w*|количеств\w*)\b", q))
            and bool(re.search(r"фактическ|выполнен|журнал\s+учета|\bкс[- ]?6\b", q) or periodic_code(query))
            and not re.search(r"стоимост|цен[аыу]|сумм|рубл|срок|платеж|договор", q))


def _merges(z, path):
    from lxml.etree import iterparse
    from openpyxl.utils.cell import range_boundaries
    out = {}
    with z.open(path.lstrip("/")) as stream:
        for _, node in iterparse(stream, events=("end",), resolve_entities=False,
                                 load_dtd=False, no_network=True):
            if node.tag.endswith("}mergeCell"):
                a, b, c, d = range_boundaries(node.get("ref"))
                if c > MAX_COLS or d > MAX_ROWS or (c-a+1)*(d-b+1) > 12000:
                    raise ValueError("oversize merge")
                for r in range(b, d+1):
                    for col in range(a, c+1):
                        if (r,col) in out or len(out) >= 35000:
                            raise ValueError("ambiguous merges")
                        out[r,col] = (b,a,d)
            node.clear()
    return out


def _amount(value, unit):
    result = scaled_amount(value, unit)
    if result:
        return format(result[0].normalize(), "f"), result[1], result[2]
    if value is not None and not isinstance(value,bool) and re.fullmatch(r"0(?:[.,]0+)?", str(value).strip()):
        identity = scaled_amount("1", unit)
        if identity:
            return "0", identity[1], identity[2]
    return None


CODE_HEADER=re.compile(r"^(?:номер\s+(?:единичной\s+)?расценки|код\s+расценки|шифр\s+расценки|обоснование|код\s+позиции)$",re.I)
RATE_CODE=re.compile(r"(?<![\w-])((?:ФЕР|ГЭСН|ТЕР|ФССЦ|ТСН|ФСБЦ|ФСЭМ|ГЭСНм|ФЕРм|ТЕРм)\s*\d{1,4}(?:[-.]\d{1,5}){1,6})(?![\w-])",re.I)


def code_identity(value):
    return re.sub(r"\s+","",str(value).casefold()).replace("–","-").replace("—","-")


def scan(data):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
    from .extraction import xlsx_visibility
    records = []
    incomplete = False
    recognized = False
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        if (len(infos)>1500 or sum(i.file_size for i in infos)>60_000_000
                or any("vbaproject" in i.filename.lower() for i in infos)):
            raise ValueError("office bounds")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            if len(book.worksheets)>20:
                raise ValueError("sheet bounds")
            for sheet in book.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                if (sheet.max_row or 0)>MAX_ROWS or (sheet.max_column or 0)>MAX_COLS:
                    incomplete = True
                    continue
                hidden_r, hidden_c, formulas, default_hidden, visible_r = xlsx_visibility(z,sheet._worksheet_path)
                merge = _merges(z,sheet._worksheet_path)
                cells = {}
                opaque = set(formulas)
                max_r = 0
                for row in sheet.iter_rows(max_row=sheet.max_row or MAX_ROWS,
                                           max_col=sheet.max_column or MAX_COLS):
                    for cell in row:
                        if cell.value is None:
                            continue
                        r,c = cell.row,cell.column
                        max_r=max(max_r,r)
                        if r in hidden_r or c in hidden_c or (default_hidden and r not in visible_r):
                            continue
                        if str(cell.number_format).replace(" ","")==";;;" or monetary_number_format(cell.value,cell.number_format):
                            opaque.add((r,c))
                            continue
                        if (r,c) not in opaque and len(str(cell.value))<=1600:
                            cells[r,c]=cell.value
                def value(r,c):
                    if r in hidden_r or c in hidden_c or (default_hidden and r not in visible_r):
                        return None
                    a,b,_ = merge.get((r,c),(r,c,r))
                    return cells.get((a,b))
                journal_rows={r for (r,c),v in cells.items() if isinstance(v,str) and JOURNAL_TITLE.fullmatch(label(v))}
                active=None
                for r in range(1,max_r+1):
                    if r in hidden_r or (default_hidden and r not in visible_r):
                        continue
                    raw={c:label(cells.get((r,c))) for c in range(1,(sheet.max_column or MAX_COLS)+1)}
                    names=[c for c,v in raw.items() if NAME.fullmatch(v)]
                    units=[c for c,v in raw.items() if UNIT.fullmatch(v)]
                    if names or units:
                        active=None
                    if len(names)==len(units)==1:
                        nc,uc=names[0],units[0]
                        codes=[c for c,v in raw.items() if CODE_HEADER.fullmatch(v)]
                        cc=codes[0] if len(codes)==1 else None
                        depth=max(merge.get((r,nc),(r,nc,r))[2],merge.get((r,uc),(r,uc,r))[2],r)
                        if depth-r>4:
                            continue
                        # Non-merged one-line headers and physically merged multi-line headers.
                        cols=[]
                        for c in raw:
                            if c in (nc,uc):
                                continue
                            chain=list(dict.fromkeys(label(value(h,c)) for h in range(r,depth+1) if value(h,c) is not None))
                            if not chain or not ACTUAL.search(" ".join(chain)) or EXCLUDED.search(" ".join(chain)):
                                continue
                            if not QUANTITY.search(chain[-1]):
                                continue
                            if any((h,c) in opaque for h in range(r,depth+1)):
                                continue
                            cols.append((c, " / ".join(chain)))
                        if cols:
                            recognized=True
                            active=(nc,uc,depth,cols,r,cc)
                        continue
                    if not active or r<=active[2]:
                        continue
                    nc,uc,depth,cols,headrow,cc=active
                    name=cells.get((r,nc)); unit=cells.get((r,uc))
                    if (r,nc) in opaque and unit and any(cells.get((r,c)) is not None for c,_ in cols):
                        incomplete=True
                    if not isinstance(name,str) or not name.strip() or SUMMARY.match(label(name)):
                        continue
                    if not isinstance(unit,str) or not unit.strip():
                        continue
                    vals=[]
                    for c,head in cols:
                        raw_amount=cells.get((r,c))
                        vals.append({"column":get_column_letter(c),"header":head,
                                     "amount":_amount(raw_amount,unit) if (r,c) not in opaque else None})
                    raw_code=cells.get((r,cc)) if cc is not None else None
                    code=RATE_CODE.search(str(raw_code or "").strip())
                    records.append({"name":name,"unit":unit,"ref":f"{sheet.title} · строка {r}","cols":vals,
                                    **({"code":code_identity(code[1])} if code else {}),
                                    "headers":[f"{sheet.title} · строка {h}" for h in range(headrow,depth+1) if any(cells.get((h,c)) is not None for c in range(1,(sheet.max_column or MAX_COLS)+1))], "journalRefs":sorted({f"{sheet.title} · строка {h}" for h in journal_rows if h<headrow})})
                    if len(records)>=MAX_RECORDS:
                        return {"records":records,"incomplete":True,"recognized":recognized}
        finally:
            book.close()
    return {"records":records,"incomplete":incomplete,"recognized":recognized}


def _run(data, timeout=35):
    from .extraction import parser_environment
    proc=subprocess.run([sys.executable,"-m","server.execution_grid"],input=data,capture_output=True,
                        timeout=timeout,env=parser_environment())
    if proc.returncode or len(proc.stdout)>3_000_000:
        raise ValueError("execution grid parser failed")
    return json.loads(proc.stdout)


def select(query, records, incomplete=False):
    if re.search(r"остаток|остал|по смете|планов", label(query)):
        return "clarify","Уточните, нужен фактический объём, остаток или плановый объём.",[]
    p=period(query)
    requested_cols={m[1].upper() for m in COLUMN.finditer(query)}
    q=MONTH.sub(" ",label(query))
    q=COLUMN.sub(" ",q)
    q=re.sub(r"\b(?:по|в|из)\s+кс[- ]?6а?\b"," ",q)
    codes={code_identity(m[1]) for m in RATE_CODE.finditer(q)}
    q=RATE_CODE.sub(" ",q)
    if codes:
        q=re.sub(r"\b(?:по\s+)?(?:расценк\w*|код\w*|шифр\w*|обосновани\w*)\b"," ",q)
    subject=terms(q)-STOP-GENERIC
    if len(codes)>1 or (not codes and len(subject)<2):
        return "clarify","Уточните конкретный вид работ и период. Разные единицы измерения нельзя складывать.",[]
    # Russian soft-sign nominatives and oblique forms can differ only by the sign.
    def identity(words):
        return {re.sub(r"(?<=...)(?:ый|ий)$","",w).rstrip("ь") for w in words}
    def dims(text):
        return {re.sub(r"\s+","",m[0]).replace(",",".").replace("²","2").replace("³","3") for m in DIMENSION.finditer(label(text))}
    matches=[rec for rec in records if (not codes or rec.get("code") in codes)
             and identity(subject) <= identity(terms(rec["name"])) and dims(q)<=dims(rec["name"])]
    if incomplete or len(matches)!=1:
        return "clarify","Не удалось однозначно определить строку выполненных работ. Уточните вид работ, журнал или период.",matches[:4]
    row=matches[0]
    candidates=row["cols"]
    if requested_cols:
        candidates=[c for c in candidates if c["column"] in requested_cols]
    if p:
        candidates=[c for c in candidates if all(any(m==n and (not y or y==z) for n,z in period(c["header"])) for m,y in p)]
    # A journal can repeat the same month in multiple layout columns.
    # If every matched literal quantity and unit is identical, answer the
    # common reading without summing. Unequal/empty values still require
    # clarification. The caller has already proved one exact physical row.
    if p and len(candidates)>1 and all(c["amount"] for c in candidates):
        values={(c["amount"][0],c["amount"][1]) for c in candidates}
        periods={tuple(period(c["header"])) for c in candidates}
        if len(values)==1 and len(periods)==1:
            amount,unit=next(iter(values))
            cols=", ".join(c["column"] for c in candidates)
            return "answer",f"В журнале выполненных работ указано: {amount} {unit} ({candidates[0]['header']}). Значение одинаковое в колонках {cols}; не суммируется.",matches
    if len(candidates)!=1 or not candidates[0]["amount"]:
        readings=[f'{c["header"]} ({c["column"]}): {c["amount"][0]} {c["amount"][1]}' for c in candidates if c["amount"]]
        detail="; ".join(readings[:4])
        return "clarify",("Уточните период или колонку фактического объёма. "
                          + (f"В журнале указано: {detail}. Их нельзя складывать." if detail else "Однозначного числового значения в журнале нет.")),matches
    col=candidates[0]; amount,unit,_=col["amount"]
    return "answer",f'В журнале выполненных работ указано: {amount} {unit} ({col["header"]}, колонка {col["column"]}).',matches


def _hint(doc):
    # Extracted visible lines only route candidates. Original bytes still prove rows.
    lines=[label(line.get("text")) for line in doc.get("lines",[])[:500]]
    return any(ACTUAL.search(line) and any(QUANTITY.search(v) for v in lines[max(0,i-4):i+5])
               for i,line in enumerate(lines))


def readout(con,graph):
    if not gate(graph.query):
        return None
    from .shared_library import source_bytes
    from .evidence import ref, current_document
    from fastapi import HTTPException
    if graph.blocked or graph.conflicts:
        return None
    records=[]; incomplete=False; recognized=False
    replaced={d.get("replaces") for d in graph.p["docs"] if d.get("replaces")}
    candidates=[d for d in [*graph.docs,*graph.pending] if d.get("scope")=="project"
                and d["id"] not in replaced and current_document(graph.p["id"],d)
                and d.get("kind") in {"record","journal","other"} and str(d.get("name","")).lower().endswith(".xlsx")]
    query=graph.query
    # An explicitly named workbook is a scope restriction, not evidence.
    named=[d for d in candidates if re.search(r"(?<!\w)"+re.escape(d["name"])+r"(?!\w)",query,re.I)]
    if named:
        candidates=named
        for d in named:
            query=re.sub(re.escape(d["name"])," ",query,flags=re.I)
    else:
        candidates=[d for d in candidates if d["kind"] in {"record","journal"} or _hint(d)]
    if not candidates:
        return None
    if len(candidates)>8:
        incomplete=True
    deadline=time.monotonic()+35
    for doc in candidates[:8]:
        try:
            data=source_bytes(con,graph.p,doc)
            if len(data)>8_000_000:
                incomplete=True; continue
            remaining=deadline-time.monotonic()
            if remaining<2:
                incomplete=True; break
            parsed=_run(data,timeout=min(remaining,15))
            incomplete |= parsed["incomplete"]
            recognized |= parsed["recognized"]
            lines={v["ref"]:v["text"] for v in doc.get("lines",[]) if "ref" in v and "text" in v}
            for rec in parsed["records"]:
                if rec["ref"] not in lines or any(h not in lines for h in rec["headers"]):
                    incomplete=True; continue
                rec["sources"]=[{**ref(doc,loc),"text":lines[loc],"provisional":True,
                                 "sourceStatus":doc["status"]} for loc in [rec["ref"],*rec["headers"]]]
                records.append(rec)
        except (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError, HTTPException):
            incomplete=True
    if not recognized and not records and not incomplete:
        return None  # Not a native execution-grid question; leave ordinary evidence lookup intact.
    kind,answer,matches=select(query,records,incomplete)
    return {"kind":kind,"answer":answer,"sources":list({(s["doc"],s["ref"]):s for m in matches for s in m["sources"]}.values())[:8]}


if __name__=="__main__":
    if sys.platform=="win32":
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,32,4)
    else:
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(32,34))
    data=sys.stdin.buffer.read(8_000_001)
    if len(data)>8_000_000:
        raise ValueError("input limit")
    sys.stdout.write(json.dumps(scan(data),ensure_ascii=False))