"""Literal supplier offer totals from visible native PDF rows, not own forms."""
import io
import json
import re
import subprocess
import sys
import time
from decimal import Decimal, InvalidOperation

from .monetary_formula import literal
from .matching import terms, delivery_tail

TITLE=re.compile(r"^(?:технико[- ]?)?коммерческое предложение(?:\s+№\s*([\w./-]+))?(?:\s+от\s+\d{2}\.\d{2}\.\d{4})?$",re.I)
CUE=re.compile(r"\b(?:ткп|кп|коммерческ\w*\s+предложени\w*|предложени\w*\s+поставщик\w*|(?:два|две)\s+предложени\w*)\b",re.I)
MONEY=re.compile(r"стоимост|цен[ауы]|сумм|итог|сколько",re.I)
TOTAL=re.compile(r"^(?:итого|всего)(?:\s*[,()]?\s*(?:в том числе|с учетом|с|включая|без)\s+ндс(?:\s+\d+\s*%)?\)?)?\s*[:=]\s*(\d[\d \u00a0]*(?:[,.]\d{1,2})?)\s*(руб(?:\.|лей)?|₽)?$",re.I)
INC=re.compile(r"(?:в том числе|с учетом|с|включая)\s+ндс",re.I)
EXC=re.compile(r"без\s+ндс",re.I)
RUB=re.compile(r"\bруб|₽",re.I)
DELIVERY=re.compile(r"доставк|самовывоз",re.I)
DELIVERY_TIME=re.compile(r"срок\w*\s+(?:поставк\w*|доставк\w*|изготовлен\w*)",re.I)
STOP=terms("сравни сравнить два две коммерческих коммерческие предложения предложение по цене стоимость ценам цену комплектации комплектность на поставку какой какая сколько сумма всего и условия условие условиям условиях доставку доставки доставка поставки")
def norm(s): return " ".join(str(s or "").casefold().replace("ё","е").split())
def compact(s): return re.sub(r"[^\w]","",norm(s))
def gate(q):
    return not delivery_tail(q) and bool(CUE.search(q) and (MONEY.search(q) or DELIVERY.search(q) or DELIVERY_TIME.search(q) or re.search(r"сравн",q,re.I)))

def amount(s):
    try:
        a=literal(s)
        return a if a>=0 else None
    except (ValueError,InvalidOperation): return None

def clean(row): return [" ".join(str(v or "").split()) for v in row]
def table_text(row): return " ".join(" | ".join(row).strip(" |").split())
def fmt(a): return format(a.normalize(),"f")

def scan(data):
    import pypdfium2 as pdf
    import pdfplumber
    from .extraction import pdf_native_needs_raster
    lines=[]; tables=[]; geometry=[]
    with pdf.PdfDocument(data) as book, pdfplumber.open(io.BytesIO(data)) as pl:
        if len(book)>16: raise ValueError("offer page bound")
        for i in range(len(book)):
            page=book[i]; tp=page.get_textpage()
            try:
                raw=tp.get_text_bounded()
                if not raw.strip() or pdf_native_needs_raster(tp):
                    raise ValueError("unproved page text")
                for n,t in enumerate(raw.splitlines(),1):
                    t=" ".join(t.split())
                    if t: lines.append((f"Стр. {i+1} · {n}" if "\n" in raw else f"Стр. {i+1}",t))
                if re.search(r"наименование|стоимост|количество|единиц|кол-во",raw,re.I):
                    for k,physical in enumerate(pl.pages[i].find_tables(),1):
                        t=physical.extract()
                        if len(t)>500 or any(len(r)>60 for r in t): raise ValueError("table bound")
                        tables.append([(f"Стр. {i+1} · таблица {k} · строка {n}",clean(r)) for n,r in enumerate(t,1)])
                        geometry.append([row.cells for row in physical.rows])
            finally:
                tp.close(); page.close()
    return analyze(lines,tables,geometry)

def analyze(lines,tables,geometry=()):
    titles=[(ref,text,TITLE.fullmatch(norm(text))) for ref,text in lines if TITLE.fullmatch(norm(text))]
    if len(titles)!=1: return None
    title_ref,title,m=titles[0]
    found=[]; detail=[]
    for ref,text in lines:
        hit=TOTAL.fullmatch(norm(text))
        if hit:
            a=amount(hit[1]); tax="inc" if INC.search(text) else "ex" if EXC.search(text) else ""
            if a is not None and tax:
                refs=[(ref,text)]
                # Currency must be printed on the total or independently
                # repeated with the identical amount and tax in a money sentence.
                if not hit[2]:
                    corroboration=[]
                    for ref2,t2 in lines:
                        if re.match(r"^[cс]тоимость\b",norm(t2)) and RUB.search(t2) and (INC.search(t2) if tax=="inc" else EXC.search(t2)):
                            nums=re.findall(r"\d[\d \u00a0]*(?:[,.]\d{1,2})?\s*(?=руб|₽)",norm(t2))
                            if len(nums)==1 and amount(nums[0])==a: corroboration.append((ref2,t2))
                    if not corroboration: continue
                    refs+=corroboration[:1]
                found.append((a,tax,refs))
    for table in tables:
        for h,(href,header) in enumerate(table):
            labels=[norm(v) for v in header]
            gross=[i for i,v in enumerate(labels) if re.search(r"стоимост\w*.*\bс\s+ндс",v) and RUB.search(v) and "единиц" not in v]
            net=[i for i,v in enumerate(labels) if re.search(r"стоимост\w*.*\bбез\s+ндс",v) and RUB.search(v) and "единиц" not in v]
            vat=[i for i,v in enumerate(labels) if re.search(r"сумма\s+ндс",v) and RUB.search(v)]
            if not len(gross)==len(net)==len(vat)==1 or len({gross[0],net[0],vat[0]})!=3: continue
            for ref,row in table[h+1:]:
                if len(row)!=len(header) or not re.fullmatch(r"(?:итого|всего)[:.]?",norm(row[0])): continue
                a,b,c=(amount(row[i]) for i in (gross[0],net[0],vat[0]))
                if None not in (a,b,c) and a==b+c:
                    refs=[(href,table_text(header)),(ref,table_text(row))]
                    found.extend([(a,"inc",refs),(b,"ex",refs)])
    offers={}
    for a,tax,refs in found:
        offers.setdefault(tax,{}).setdefault(fmt(a),[]).extend(refs)
    # Conflicting totals in one tax category cannot be silently resolved.
    amounts={k:{"value":next(iter(v)), "refs":next(iter(v.values()))} for k,v in offers.items() if len(v)==1}
    conflict=any(len(v)>1 for v in offers.values())
    # Generic product evidence: use physical table item descriptions or native
    # subject lines. No inferred equivalence or guessed missing specifications.
    for ref,text in lines:
        if re.search(r"\b(?:одно|двух|дву)стен\w*\b",norm(text)) and len(text)<260:
            detail.append((ref,text))
        elif DELIVERY.search(text) and len(text)<300 and re.match(r"^(?:\d+\s+)?(?:доставк|самовывоз)",norm(text)):
            detail.append((ref,text))
    # A delivery row is included only when an exact sum column contains all
    # priced rows and their printed amounts reconcile to the explicit total.
    delivery_included=False
    if "inc" in amounts:
        gross=Decimal(amounts["inc"]["value"])
        for table,boxes in zip(tables,geometry):
            for h,(href,head) in enumerate(table):
                cols=[j for j,v in enumerate(head) if re.fullmatch(r"сумма[, .]*(?:руб[.]?)?",norm(v))]
                if len(cols)!=1 or not boxes[h][cols[0]]: continue
                col=cols[0]; span=boxes[h][col]; width=span[2]-span[0]
                if width<=0: continue
                priced=[]; total_rows=[]; bad=False
                for ri,(ref,row) in enumerate(table[h+1:],h+1):
                    if len(boxes[ri])!=len(row): bad=True; break
                    matches=[]
                    for j,(v,box) in enumerate(zip(row,boxes[ri])):
                        if not box or amount(v) is None: continue
                        overlap=max(0,min(span[2],box[2])-max(span[0],box[0]))
                        if overlap>=width*.95 and box[2]-box[0]<=width*1.8 and span[0]<=(box[0]+box[2])/2<=span[2]:
                            matches.append((j,amount(v)))
                    if len(matches)>1: bad=True; break
                    if not matches: continue
                    j,a=matches[0]
                    if row[0].isdigit() and any(v for k,v in enumerate(row) if k not in (0,j)):
                        priced.append((a,ref,row))
                    elif a==gross and not any(v for k,v in enumerate(row) if k!=j):
                        total_rows.append((ref,row))
                    else: bad=True; break
                if not bad and len(priced)==2 and len({r[2][0] for r in priced})==2 and len([r for r in priced if DELIVERY.search(table_text(r[2]))])==1 and len(total_rows)==1 and sum(r[0] for r in priced)==gross:
                    delivery_included=True
                    amounts["inc"]["refs"] += [(href,table_text(head)),*((r,table_text(row)) for _,r,row in priced),*((r,table_text(row)) for r,row in total_rows)]

    return dict(title=title,number=m[1] or "",titleRef=(title_ref,title),amounts=amounts,conflict=conflict,
                detail=detail[:8], deliveryIncluded=delivery_included,
                native="\n".join(text for _,text in lines)[:100000])

def select(q,records):
    if re.search(r"оплач|оплат|платеж|задолж|перечисл|по договору|по контракту",q,re.I):
        return "clarify","Предложение поставщика не подтверждает оплату или договорную цену.",[]
    ids=re.findall(r"№\s*([\w./-]+)",q)
    if ids:
        wanted_ids={norm(v) for v in ids}
        records=[r for r in records if norm(r["number"]) in wanted_ids]
    else:
        # Exact filename/title descriptor selects only a verified quote whose
        # identifier is also present in the visible native original.
        named=[]
        for r in records:
            stem=r["name"].rsplit(".",1)[0]
            desc=re.sub(r"^(?:ткп|кп)\s*[- ]?\s*","",norm(stem))
            if len(compact(desc))>=4 and compact(desc) in compact(q) and compact(desc) in compact(r["native"]):
                named.append(r)
        if named: records=named
        elif re.search(r"\b(?:ткп|кп)\s+[\w-]+",norm(q)) and not re.search(r"\b(?:ткп|кп)\s+(?:по|на|с|без|от)\b",norm(q)):
            records=[]
    compare=bool(re.search(r"сравн",q,re.I))
    if compare:
        dim=re.compile(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*(м[23²³]|мм|л|квт)(?!\w)",re.I)
        dimensions=dim.findall(q)
        subject=re.sub(r"№\s*[\w./-]+"," ",q)
        wanted=terms(dim.sub(" ",subject))-STOP-terms("кп ткп ндс без")
        def matches(r):
            return wanted<=terms(r["native"]) and all(re.search(r"(?<!\d)"+re.escape(n)+r"\s*"+re.escape(u)+r"(?!\w)",r["native"],re.I) for n,u in dimensions)
        records=[r for r in records if matches(r)]
        tax="ex" if EXC.search(q) else "inc"
        if len(records)!=2 or any(r["conflict"] or tax not in r["amounts"] for r in records):
            return "clarify","Уточните два предложения с однозначными итогами в одинаковом налоговом разрезе.",[]
        parts=[]
        for r in records:
            product=next((v for _,v in r["detail"] if not DELIVERY.search(v)),"")
            shipping=next((v for _,v in r["detail"] if DELIVERY.search(v)),"")
            details="; ".join(v for v in (product,shipping) if v)
            parts.append(f'{r["name"]}: {r["amounts"][tax]["value"]} руб. {"без" if tax=="ex" else "с"} НДС'+(f"; {details}" if details else ""))
        return "answer","Прямое сравнение цены без сверки комплектации и условий доставки некорректно.\n"+"\n".join(parts),records
    if len(records)!=1 or records[0]["conflict"]:
        return "clarify","Уточните номер или точное название предложения поставщика.",[]
    r=records[0]
    tax="ex" if EXC.search(q) else "inc"
    if tax not in r["amounts"]:
        return "clarify","В оригинале не установлен однозначный итог в запрошенном налоговом разрезе.",records
    a=r["amounts"][tax]["value"]
    text=f'По предложению поставщика: {a} руб. {"без" if tax=="ex" else "с"} НДС.'
    if DELIVERY.search(q):
        d=[t for _,t in r["detail"] if DELIVERY.search(t)]
        if r["deliveryIncluded"] and tax=="inc": text+=" Доставка включена в итог: "+"; ".join(d[:1])+"."
        elif d: text+=" Включение доставки в итог не установлено. Условия: "+"; ".join(d[:1])+"."
        else: text+=" Однозначные условия доставки не установлены."
    return "answer",text,records

def raster_total_rows(doc):
    """Locate a printed OCR total only; never infer a cell relation or tax."""
    from .extraction import pdf_page_number
    coverage=doc.get("pdf_coverage",{})
    if not doc.get("ocr") or not coverage or doc.get("shared"):return None
    labels=[r for r in doc.get("lines",[]) if TITLE.fullmatch(norm(r["text"]))]
    totals=[r for r in doc.get("lines",[]) if TOTAL.fullmatch(norm(r["text"]))]
    if len(labels)!=1 or len(totals)!=1:return None
    title,total=labels[0],totals[0]
    page=pdf_page_number(total["ref"])
    if (page is None or page!=pdf_page_number(title["ref"]) or page in coverage.get("incomplete",[])
            or page>coverage.get("completed",0) or any(r["ref"] in doc.get("uncertain",[]) for r in (title,total))):
        return None
    page_rows=[r for r in doc["lines"] if pdf_page_number(r["ref"])==page]
    rows=[]
    for i,r in enumerate(page_rows):
        if r is total or r is title or DELIVERY.search(r["text"]) or DELIVERY_TIME.search(r["text"]) or re.search(r"рубл\w*\s+(?:с|без)\s+ндс",r["text"],re.I):
            rows.append(r)
            # Preserve the next physical line of a timing condition instead
            # of treating a clipped sentence as a complete deadline.
            if DELIVERY_TIME.search(r["text"]) and len(r["text"])>30 and i+1<len(page_rows):
                following=page_rows[i+1]
                from .contract_clause import _consecutive
                if _consecutive(r["ref"],following["ref"]):rows.append(following)
    return page,title,total,list({r["ref"]:r for r in rows}.values())[:12]


def raster_excerpt(doc,data,remaining):
    from . import extraction
    from .evidence import ref
    original=raster_total_rows(doc)
    if not original or remaining<5:return None
    page,title,total,rows=original
    fresh=extraction.parse_worker("pdf",data,page,page,timeout=min(18,remaining))
    coverage=fresh.get("pdf_coverage",{})
    if coverage.get("first")!=page or coverage.get("completed")!=page or coverage.get("incomplete"):return None
    verified={r["text"] for r in fresh["lines"] if r["ref"] not in fresh.get("uncertain",[])}
    if title["text"] not in verified or total["text"] not in verified:return None
    selected=[r for r in rows if r["text"] in verified and r["ref"] not in doc.get("uncertain",[])]
    sources=[dict(**ref(doc,r["ref"]),text=r["text"],provisional=True,sourceStatus=doc["status"]) for r in selected]
    return dict(name=doc["name"],native=" ".join(r["text"] for r in doc["lines"]),total=total["text"],rows=[r["text"] for r in selected if r not in (title,total)],sources=sources)


def raster_comparison(query,records):
    compare=bool(re.search(r"сравн",query,re.I))
    time_query=bool(DELIVERY_TIME.search(query))
    if not records or (not time_query and len(records)!=(2 if compare else 1)):return None
    explicit_ids=set(re.findall(r"(?<![\w-])\d{3,}(?:-\d+)?(?![\w-])",query))
    if explicit_ids:
        # Each requested identifier must uniquely select a separate document;
        # 16010 must not match 16010-1. Filename selects a source, not a value.
        selected=[]
        for ident in sorted(explicit_ids):
            matching=[r for r in records if re.search(r"(?<![\w-])"+re.escape(ident)+r"(?![\w-])",r["name"])]
            if len(matching)!=1:return None
            selected+=matching
        if len({r["name"] for r in selected})!=len(records):return None
    plain=re.sub(r"(?<![\w-])\d{3,}(?:-\d+)?(?![\w-])"," ",query) if explicit_ids else query
    wanted=terms(plain)-STOP-terms("условия условие доставка доставки доставку сроки срок поставки поставщика поставщиков оборудования сравни предложения предложениях предложению предложениями поставщиков и ндс")
    # Digits supplied by the user must occur in the authorized document text
    # or literal filename; a request for another product must not match.
    if any(not wanted <= terms(r["native"]+" "+r["name"].rsplit(".",1)[0]) for r in records):return None
    headings=[]
    details=[]
    for r in records:
        headings.append(r["name"]+": «"+r["total"]+"»")
        if r["rows"]:details.append(r["name"]+": "+"; ".join("«"+x+"»" for x in r["rows"]))
    if time_query:
        timing=list(dict.fromkeys(x for r in records for x in r["rows"] if DELIVERY_TIME.search(x) and len(x)>30))
        first="Срок доставки не установлен однозначно. Изготовление не равно доставке."
        if timing:first+=" Распознанное условие: «"+timing[0][:155]+"»."
        lines=[first,*details]
        return dict(kind="clarify",answer="\n\n".join(lines),sources=[s for r in records for s in r["sources"]])
    return dict(kind="clarify",answer="Распознанные итоги (два чтения совпали):\n"+"\n".join(headings)
                +"\nЭто не подтверждённое сравнение комплектации, НДС или доставки."
                +"\n\n"+"\n".join(details),
                sources=[s for r in records for s in r["sources"]])


def readout(con,graph):
    if not gate(graph.query) or graph.blocked or graph.conflicts: return None
    from .shared_library import source_bytes
    from .evidence import current_document,ref
    from .extraction import parser_environment
    from fastapi import HTTPException
    replaced={d.get("replaces") for d in graph.p["docs"] if d.get("replaces")}
    candidates=[d for d in [*graph.docs,*graph.pending] if d.get("scope")=="project" and d["id"] not in replaced and d["name"].lower().endswith(".pdf")
                and current_document(graph.p["id"],d) and any(TITLE.fullmatch(norm(v["text"])) for v in d["lines"])]
    if not candidates: return None
    ids=re.findall(r"№\s*([\w./-]+)",graph.query)
    if ids:
        candidates=[d for d in candidates if any((m:=TITLE.fullmatch(norm(v["text"]))) and norm(m[1]) in {norm(v) for v in ids} for v in d["lines"])]
        if not candidates: return dict(kind="clarify",answer="Предложение с таким номером не найдено в оригиналах.",sources=[])
    if len(candidates)>6: return dict(kind="clarify",answer="Уточните конкретные предложения поставщиков.",sources=[])
    records=[]; incomplete=False; raster=[]
    deadline=time.monotonic()+55
    for d in candidates:
        try:
            data=source_bytes(con,graph.p,d)
            remaining=deadline-time.monotonic()
            if len(data)>8_000_000 or remaining<2: raise ValueError("size or deadline")
            proc=subprocess.run([sys.executable,"-m","server.supplier_quote"],input=data,capture_output=True,timeout=min(20,remaining),env=parser_environment())
            if proc.returncode or len(proc.stdout)>2_000_000: raise ValueError("native worker")
            r=json.loads(proc.stdout)
            if r is None: raise ValueError("identity")
            # Require exact indexed text at the same physical native refs.
            mapped={v["ref"]:v["text"] for v in d["lines"]}
            uncertain=set(d.get("uncertain",[]))
            r["name"]=d["name"]; r["sources"]=[]
            edges=[r["titleRef"],*r["detail"],*(x for a in r["amounts"].values() for x in a["refs"])]
            for loc,t in dict(edges).items():
                if mapped.get(loc)!=t or loc in uncertain: raise ValueError("unproven row")
                r["sources"].append({**ref(d,loc),"text":t,"provisional":True,"sourceStatus":d["status"]})
            records.append(r)
        except (ValueError,OSError,subprocess.SubprocessError,HTTPException,TypeError,KeyError):
            incomplete=True
            try:
                # Hidden native text is not a source. A bounded second
                # raster read can independently reproduce a visible total.
                raw=source_bytes(con,graph.p,d)
                recovered=raster_excerpt(d,raw,deadline-time.monotonic())
                if recovered:raster.append(recovered)
            except (ValueError,OSError,subprocess.SubprocessError,HTTPException,TypeError,KeyError):
                pass
    if incomplete:
        if len(raster)==len(candidates):
            result=raster_comparison(graph.query,raster)
            if result:return result
        return dict(kind="clarify",answer="Не удалось надёжно проверить все предложения по оригиналам. Уточните документ.",sources=[])
    kind,text,selected=select(graph.query,records)
    return dict(kind=kind,answer=text,sources=[s for r in selected for s in r["sources"]])

if __name__=="__main__":
    if sys.platform=="win32":
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,20,4)
    else:
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(20,22))
    raw=sys.stdin.buffer.read(8_000_001)
    if len(raw)>8_000_000: raise ValueError("size")
    sys.stdout.write(json.dumps(scan(raw),ensure_ascii=False))