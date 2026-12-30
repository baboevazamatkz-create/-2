"""Source-backed native completion-act/cost-certificate readouts.

A KS-2 act and KS-3 certificate are not estimates, payment records, contract
price, or each other's totals. Only visible monetary columns and explicit
document-level total labels in the actual form qualify.
"""
import calendar
from datetime import date, datetime
from decimal import InvalidOperation
import io
import json
import re
import subprocess
import sys
import time
import zipfile

from .execution_grid import _merges, label, MAX_COLS, MAX_ROWS, period
from .monetary_formula import Evaluator, bounded

FORM_MARK = re.compile(r"(?:унифицированная\s+форма\s*(?:№|n)?\s*|^форма\s*(?:№|n)?\s*)кс[-– ]?([23])\b")
TITLE2 = re.compile(r"\bакт\s+о приемке выполненных работ\b")
TITLE3 = re.compile(r"\bсправка о стоимости выполненных работ(?: и затрат)?\b")
ACTUAL = re.compile(r"выполнен(?:о|ные|ных)|фактическ")
MONEY = re.compile(r"стоимост\w*")
RUB = re.compile(r"(?:\bруб(?:\.|л(?:ь|я|ей))?\b|₽)")
RATE = re.compile(r"цен[аыу]|за ед\b|единичн|единиц|тариф|по смете|сметн|план|остаток|оплачен|к оплате")
TAX_INC = re.compile(r"(?:с(?: учетом)?|включая|в том числе)\s+ндс\b")
TAX_EX = re.compile(r"без\s+ндс\b")
TOTAL2 = re.compile(r"^(?:всего|итого)\s+по акту(?:\s*[,(:-]?\s*(?:с(?: учетом)?|без|включая)\s+ндс\)?)?$")
TOTAL3 = re.compile(r"^(?:(?:всего|итого)\s+работ и затрат(?:,?\s+включаемых в стоимость работ)?(?:\s*[,(:-]?\s*(?:с(?: учетом)?|без|включая)\s+ндс\)?)?|(?:всего|итого)\s+(?:с(?: учетом)?|без|включая)\s+ндс)$")
VAT_REQUEST = re.compile(r"(?:сумм[ауе]?|размер|сколько)\s+ндс\b")
VAT_LABEL = re.compile(r"^(?:сумма\s+ндс|ндс)(?:\s*[,:(]?\s*\d{1,2}(?:[.,]\d+)?\s*%\)?)?$")
DATE = re.compile(r"\b(?:\d{2}[./]\d{2}[./]\d{4}|\d{4}-\d{2}-\d{2})\b")
FORM_QUERY = re.compile(r"\bкс[-– ]?([23])\b")
ACT_NO = re.compile(r"\bкс[-– ]?[23]\s*№\s*([\w/-]+)|\b(?:акт[ауе]?|справк[ауеи])\s*№\s*([\w/-]+)")
PAYMENT = re.compile(r"оплач|оплат|платеж|перечисл|задолжен|аванс|к оплате|по договору|по контракту|по смете|планов")


def form_types(query):
    q=label(query)
    forms={int(m[1]) for m in FORM_QUERY.finditer(q)}
    if re.search(r"\bакт(?:а|у|е|ом)?\s+о приемке выполненных работ",q): forms.add(2)
    if re.search(r"\bсправк[аеуи]\s+о стоимости выполненных работ",q): forms.add(3)
    return forms


def gate(query):
    q=label(query)
    monetary=re.search(r"стоимост|сумм|цен[аыу]|итог|рубл|денег|оплач|оплат|платеж",q)
    if not monetary and re.search(r"объем|количеств|метров|штук|тонн|сколько выполнено работ",q):
        return False
    actual_cost=re.search(r"(?:стоимост\w*|сумм\w*)\s+выполненных работ|фактическ\w*\s+стоимост",q)
    return bool((form_types(q) or actual_cost) and (monetary or re.search(r"сколько|всего",q)))


def day(value):
    if isinstance(value,datetime):
        return value.date()
    if isinstance(value,date):
        return value
    raw=str(value or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}",raw):
            return date.fromisoformat(raw)
        if re.fullmatch(r"\d{2}[./]\d{2}[./]\d{4}",raw):
            d,m,y=map(int,re.split(r"[./]",raw))
            return date(y,m,d)
    except ValueError:
        pass
    return None


def range_text(bounds):
    return "–".join(date.fromisoformat(d).strftime("%d.%m.%Y") for d in bounds) if bounds else ""


def dates_in(text):
    return [day(m[0]) for m in DATE.finditer(str(text))]


def kind_for(text):
    q=label(text)
    if re.search(r"с начала (?:проведения |выполнения )?работ",q):
        return "cumulative"
    if re.search(r"с начала (?:текущего )?года",q):
        return "annual"
    if re.search(r"за отчетный период",q):
        return "report"
    return None


def tax_for(text):
    q=label(text)
    if TAX_INC.search(q): return "inc"
    if TAX_EX.search(q): return "ex"
    return "unspecified"


def scale_for(text):
    q=label(text)
    if not RUB.search(q): return None
    if re.search(r"\bмлн\.?\s*руб",q): return 1000000
    if re.search(r"\bтыс\.?\s*руб|тысяч\w*\s+руб",q): return 1000
    return 1


class VisibleSheet:
    def __init__(self, z,sheet,cached):
        from .extraction import xlsx_visibility
        from openpyxl.utils import get_column_letter
        self.title=sheet.title
        self.max_row=sheet.max_row or MAX_ROWS
        self.max_col=sheet.max_column or MAX_COLS
        if self.max_row>MAX_ROWS or self.max_col>MAX_COLS:
            raise ValueError("sheet extent")
        self.hrows,self.hcols,self.formulas,self.default_hidden,self.visible_rows=xlsx_visibility(z,sheet._worksheet_path)
        self.merge=_merges(z,sheet._worksheet_path)
        self.cells={}; self.opaque=set(); self.cache={}
        for row in sheet.iter_rows(max_row=self.max_row,max_col=self.max_col):
            for cell in row:
                if cell.value is None: continue
                a=(cell.row,cell.column)
                if not self.visible(a): continue
                if str(cell.number_format).replace(" ","")==";;;" or (isinstance(cell.value,(int,float)) and "%" in str(cell.number_format)):
                    self.opaque.add(a); continue
                if len(str(cell.value))>1600:
                    self.opaque.add(a); continue
                self.cells[a]=cell.value
        if self.formulas:
            for row in cached.iter_rows(max_row=self.max_row,max_col=self.max_col):
                for cell in row:
                    if cell.value is not None and (cell.row,cell.column) in self.formulas and self.visible((cell.row,cell.column)):
                        self.cache[cell.row,cell.column]=cell.value
        self.column_letter=get_column_letter

    def visible(self,a):
        r,c=a
        return (1<=r<=self.max_row and 1<=c<=self.max_col and r not in self.hrows and c not in self.hcols
                and (not self.default_hidden or r in self.visible_rows))

    def anchor(self,r,c):
        return self.merge.get((r,c),(r,c,r))[:2]

    def at(self,r,c):
        if not self.visible((r,c)): return None
        a=self.anchor(r,c)
        if a in self.formulas or a in self.opaque: return None
        return self.cells.get(a)

    def extent(self,r,c):
        return [j for j in range(c,self.max_col+1) if self.anchor(r,j)==(r,c)]

    def row_ref(self,r):
        return f"{self.title} · строка {r}"

    def addr(self,a):
        return f"{self.column_letter(a[1])}{a[0]}"

    def raw_text(self,r,c):
        return label(self.cells.get((r,c))) if (r,c) not in self.formulas else ""

    def visible_texts(self):
        return [(r,c,label(v)) for (r,c),v in self.cells.items() if (r,c) not in self.formulas and isinstance(v,str)]


def identity(sheet):
    found=[]
    for r,c,text in sheet.visible_texts():
        if r>150: continue
        m=FORM_MARK.search(text)
        if m: found.append((int(m[1]),r))
        if TITLE2.search(text): found.append((2,r))
        if TITLE3.search(text): found.append((3,r))
    types={f[0] for f in found}
    if len(types)!=1: return None
    return next(iter(types)),sorted({r for _,r in found})


def periods_and_number(s,before):
    periods=[]; numbers=[]; issued=[]
    for r,c,text in s.visible_texts():
        if r>=before: continue
        if re.search(r"\bотчетный период\b",text):
            ds=dates_in(text)
            if len(ds)==2 and all(ds) and ds[0]<=ds[1]:
                periods.append((ds[0],ds[1],[r]))
            if text=="отчетный период":
                columns=s.extent(r,c)
                for k in range(r+1,min(r+4,before)):
                    left=[j for j in columns if s.raw_text(k,j)=="с"]
                    right=[j for j in columns if s.raw_text(k,j)=="по"]
                    if len(left)==len(right)==1 and left[0]<right[0]:
                        for h in range(k+1,min(k+3,before)):
                            a,b=day(s.at(h,left[0])),day(s.at(h,right[0]))
                            if a and b and a<=b:
                                periods.append((a,b,[r,k,h])); break
        if text in {"дата составления","дата"}:
            k=r+1
            if text=="дата":
                if s.raw_text(k,c)!="составления": continue
                k+=1
            else:
                k=max(k,s.merge.get((r,c),(r,c,r))[2]+1)
            value=day(s.at(k,c))
            if value:
                issued.append((value,[r,k]))
        if text in {"номер документа","номер"}:
            k=r+1
            if text=="номер":
                if s.raw_text(k,c)!="документа": continue
                k+=1
            else:
                k=max(k,s.merge.get((r,c),(r,c,r))[2]+1)
            raw=s.at(k,c)
            if raw is not None and re.fullmatch(r"[\w/-]{1,30}",str(raw).strip()) and not day(raw):
                numbers.append((str(raw).strip(),[r,k]))
    distinct={(a,b) for a,b,_ in periods}
    period_value=list(next(iter(distinct))) if len(distinct)==1 else []
    period_refs=sorted({h for a,b,rows in periods for h in rows}) if period_value else []
    distinct_n={n for n,_ in numbers}
    number=next(iter(distinct_n)) if len(distinct_n)==1 else ""
    number_refs=sorted({h for n,rows in numbers for h in rows}) if number else []
    issue_dates={d for d,_ in issued}
    issue_date=next(iter(issue_dates)).isoformat() if len(issue_dates)==1 else ""
    issue_refs=sorted({h for d,rows in issued for h in rows}) if issue_date else []
    return [d.isoformat() for d in period_value],period_refs,number,number_refs,issue_date,issue_refs


def headers(s,form,marker):
    out=[]
    for r,c,text in s.visible_texts():
        if r<min(marker) or not MONEY.search(text) or not RUB.search(text) or RATE.search(text):
            continue
        scale=scale_for(text)
        if form==2:
            parents=[]
            for k in range(max(1,r-3),r+1):
                value=label(s.at(k,c))
                if ACTUAL.search(value) and not RATE.search(value):
                    parents.append(k)
            # A one-row amount header can be directly tied to the typed act
            # if the same visible header also identifies item name and unit.
            if not parents:
                neighbors=" ".join(s.raw_text(r,j) for j in range(1,s.max_col+1))
                if not (re.search(r"наименование работ",neighbors) and re.search(r"единица измерения|ед\.? изм",neighbors)):
                    continue
                parents=[r]
            end=s.merge.get((r,c),(r,c,r))[2]
            out.append(dict(start=min(parents),end=end,col=c,group=s.extent(r,c),
                            kind="report",scale=scale,refs=sorted({*parents,r}),label=text))
        else:
            if not ACTUAL.search(text): continue
            group=s.extent(r,c)
            for k in range(r,min(r+4,s.max_row+1)):
                for j in group:
                    leaf=s.raw_text(k,j)
                    kind=kind_for(leaf)
                    if kind and not RATE.search(leaf):
                        end=s.merge.get((k,j),(k,j,k))[2]
                        out.append(dict(start=r,end=end,col=j,group=s.extent(k,j),kind=kind,
                                        scale=scale,refs=sorted({r,k}),label=leaf))
    # Duplicate physical header observations do not create extra totals.
    return list({(h["start"],h["col"],h["kind"]):h for h in out}.values())


def _proof(s,h,row,lastrow):
    target=(row,h["col"])
    permitted=lambda a: (s.visible(a) and a not in s.opaque and h["end"]<a[0]<=lastrow and a[1] in h["group"])
    continuation=lambda a: s.anchor(*a)!=a and s.anchor(*a) in s.cells
    evaluator=Evaluator(s.cells,s.formulas,permitted,continuation,s.cache)
    try:
        amount,used=evaluator.evaluate(target)
        amount=bounded(amount*h["scale"])
        if len({a[0] for a in used})>20:
            raise ValueError("proof row bound")
        proof={}
        for a in used:
            proof.setdefault(a[0],[]).append({"cell":s.addr(a),"value":str(s.cells[a])[:220],
                                               "formula":a in s.formulas})
        return format(amount.normalize(),"f"),proof,bool(target in s.formulas)
    except (ValueError,InvalidOperation,KeyError,TypeError):
        return None,{row:[{"cell":s.addr(target),"value":str(s.cells.get(target,""))[:220],
                           "formula":target in s.formulas}]},bool(target in s.formulas)


def scan(data, include_vat=False):
    from openpyxl import load_workbook
    records=[]; recognized=False; incomplete=False
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos=z.infolist()
        if len(infos)>1500 or sum(i.file_size for i in infos)>60_000_000 or any("vbaproject" in i.filename.lower() for i in infos):
            raise ValueError("office bounds")
        book=load_workbook(io.BytesIO(data),read_only=True,data_only=False,keep_links=False)
        cache=load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
        try:
            if len(book.worksheets)>20: raise ValueError("sheet bound")
            for sheet in book.worksheets:
                if sheet.sheet_state!="visible": continue
                try:
                    s=VisibleSheet(z,sheet,cache[sheet.title])
                except ValueError:
                    incomplete=True; continue
                ident=identity(s)
                if not ident: continue
                form,marker=ident; recognized=True
                hs=headers(s,form,marker)
                total_rx=TOTAL2 if form==2 else TOTAL3
                for r,c,text in s.visible_texts():
                    vat_row=include_vat and bool(VAT_LABEL.fullmatch(text))
                    if not total_rx.fullmatch(text) and not vat_row: continue
                    prior=[h for h in hs if h["end"]<r and h["col"]>c]
                    if not prior: continue
                    start=max(h["start"] for h in prior)
                    for h in prior:
                        if h["start"]!=start or s.anchor(r,h["col"])!=(r,h["col"]): continue
                        # The amount must be an explicit physical cell of this row,
                        # not a neighboring subtotal, blank label-merge or other column.
                        if (r,h["col"]) not in s.cells and (r,h["col"]) not in s.formulas: continue
                        bounds,period_refs,number,number_refs,issued,issue_refs=periods_and_number(s,start)
                        lastrow=min((x["start"]-1 for x in hs if x["start"]>start),default=s.max_row)
                        amount,proof,formula=_proof(s,h,r,lastrow)
                        refs=sorted({*marker,*h["refs"],*period_refs,*number_refs,*issue_refs,r,*proof})
                        records.append(dict(form=form,kind=h["kind"],tax="vat" if vat_row else tax_for(text),title=text,
                                            header=h["label"],amount=amount,formula=formula,proof=proof,
                                            cell=s.addr((r,h["col"])),row=s.row_ref(r),period=bounds,number=number,issued=issued,
                                            refs=[s.row_ref(hh) for hh in refs],sheet=s.title))
                        if len(records)>=100:
                            return dict(records=records,recognized=recognized,incomplete=True)
        finally:
            book.close(); cache.close()
    return dict(records=records,recognized=recognized,incomplete=incomplete)


def _requested_period(q):
    # Explicit period intervals, not a single issue date after "от".
    date_span=re.search(r"\bс\s+(\d{2}[./]\d{2}[./]\d{4})\s+по\s+(\d{2}[./]\d{2}[./]\d{4})",q)
    if date_span:
        a,b=day(date_span[1]),day(date_span[2])
        return [a.isoformat(),b.isoformat()] if a and b and a<=b else []
    single=re.search(r"\bза\s+(\d{2}[./]\d{2}[./]\d{4})\b",q)
    if single:
        value=day(single[1])
        return [value.isoformat()]*2 if value else []
    year=re.search(r"\bза\s+((?:19|20)\d{2})\s+год",q)
    if year:
        y=int(year[1])
        return [date(y,1,1).isoformat(),date(y,12,31).isoformat()]
    if not re.search(r"\b(?:за|в|с|отчетный период)\s+(?:январ|феврал|март|апрел|ма[йяе]|июн|июл|август|сентябр|октябр|ноябр|декабр)",q):
        return None
    ms=period(q)
    lookup={s:i for i,s in enumerate(("янв","фев","мар","апр","май","июн","июл","авг","сен","окт","ноя","дек"),1)}
    if not ms: return None
    try:
        if len(ms)==1 and ms[0][0] in lookup and ms[0][1]:
            m,y=lookup[ms[0][0]],int(ms[0][1])
            return [date(y,m,1).isoformat(),date(y,m,calendar.monthrange(y,m)[1]).isoformat()]
        months=r"(?:январ\w*|феврал\w*|март\w*|апрел\w*|ма[йяе]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*)"
        if len(ms)==2 and re.search(months+r"(?:\s+\d{4})?\s*(?:[-–]|\bпо\b)\s*"+months,q):
            a,b=lookup[ms[0][0]],lookup[ms[1][0]]
            y2=int(ms[1][1])
            y1=int(ms[0][1]) if ms[0][1] else y2
            begin,end=date(y1,a,1),date(y2,b,calendar.monthrange(y2,b)[1])
            return [begin.isoformat(),end.isoformat()] if begin<=end else []
    except (ValueError,KeyError):
        pass
    return []


def select(query,records,incomplete=False):
    q=label(query); forms=form_types(q)
    if len(forms)!=1:
        return "clarify","Уточните, нужен итог акта КС-2 или справки КС-3. Их нельзя складывать.",[]
    if TAX_INC.search(q) and TAX_EX.search(q):
        return "clarify","Уточните, какой итог нужен: с НДС или без НДС.",[]
    vat_requested=bool(VAT_REQUEST.search(q))
    if PAYMENT.search(q):
        return "clarify","КС-2 и КС-3 отражают стоимость выполненных работ, а не оплату или цену договора. Уточните показатель.",[]
    form=next(iter(forms)); chosen=[r for r in records if r["form"]==form]
    issue=re.search(r"\bот\s+(\d{2}[./]\d{2}[./]\d{4})\b",q)
    if issue:
        issued=day(issue[1])
        chosen=[r for r in chosen if issued and r["issued"]==issued.isoformat()]
    requested=_requested_period(q)
    if requested is not None:
        filtered=[r for r in chosen if r["period"]==requested and r["kind"]=="report"]
        if not filtered:
            printed=sorted({range_text(r["period"]) for r in chosen if r["period"]})
            detail="; ".join(printed[:3])
            return "clarify",("Отдельный запрошенный месяц или интервал в форме не подтверждён."
                              +(f" Отчётный период в оригинале: {detail}." if detail else "")),chosen[:3]
        chosen=filtered
    wanted_kind=kind_for(q)
    if wanted_kind:
        chosen=[r for r in chosen if r["kind"]==wanted_kind]
    wanted_tax="vat" if vat_requested else tax_for(q)
    if wanted_tax!="unspecified":
        chosen=[r for r in chosen if r["tax"]==wanted_tax]
    else:
        chosen=[r for r in chosen if r["tax"]!="vat"]
    no=ACT_NO.search(q)
    if no:
        number=(no[1] or no[2]).casefold()
        chosen=[r for r in chosen if r["number"].casefold()==number]
    if incomplete or len(chosen)!=1:
        return "clarify","Уточните номер акта/справки, отчётный период и показатель с НДС или без НДС. Единственный итог не установлен.",chosen[:3]
    r=chosen[0]
    if r["amount"] is None:
        return "clarify",f'В форме есть строка «{r["title"]}» ({r["cell"]}), но её числовое значение безопасно не подтверждено.',chosen
    kinds={"report":"за отчётный период","annual":"с начала года","cumulative":"с начала работ"}
    detail=(f"; период формы {range_text(r['period'])}" if r["period"] else "")
    proof="по формуле оригинала" if r["formula"] else "по оригиналу"
    number=f" № {r['number']}" if r["number"] else ""
    return "answer",f'КС-{form}{number}: {r["amount"]} руб. ({r["title"]}, {kinds[r["kind"]]}{detail}, {proof}, {r["cell"]}).',chosen


def _run(data,timeout=20,include_vat=False):
    from .extraction import parser_environment
    proc=subprocess.run([sys.executable,"-m","server.completion_cost"]+(["--vat"] if include_vat else []),input=data,capture_output=True,
                        timeout=timeout,env=parser_environment())
    if proc.returncode or len(proc.stdout)>3_000_000: raise ValueError("completion parser")
    return json.loads(proc.stdout)


def _hint(d):
    return any(FORM_MARK.search(label(v.get("text"))) or TITLE2.search(label(v.get("text"))) or TITLE3.search(label(v.get("text")))
               for v in d.get("lines",[])[:600])


def readout(con,graph):
    if not gate(graph.query): return None
    from fastapi import HTTPException
    from .evidence import current_document,ref
    from .shared_library import source_bytes
    if graph.blocked or graph.conflicts: return None
    records=[]; incomplete=False
    replaced={d.get("replaces") for d in graph.p["docs"] if d.get("replaces")}
    scoped=[d for d in [*graph.docs,*graph.pending] if d.get("scope")=="project" and d["id"] not in replaced
            and current_document(graph.p["id"],d)]
    candidates=[d for d in scoped if str(d.get("name","")).lower().endswith(".xlsx")]
    query=graph.query
    named=[d for d in candidates if re.search(r"(?<!\w)"+re.escape(d["name"])+r"(?!\w)",query,re.I)]
    if named:
        candidates=named
        for d in named: query=re.sub(re.escape(d["name"])," ",query,flags=re.I)
    else:
        candidates=[d for d in candidates if _hint(d)]
    if not candidates and any(not str(d.get("name","")).lower().endswith(".xlsx") and _hint(d) for d in scoped):
        return None
    if len(candidates)>6: incomplete=True
    deadline=time.monotonic()+35
    for d in candidates[:6]:
        try:
            data=source_bytes(con,graph.p,d)
            remaining=deadline-time.monotonic()
            if len(data)>8_000_000 or remaining<2:
                incomplete=True; continue
            parsed=_run(data,timeout=min(remaining,20),include_vat=bool(VAT_REQUEST.search(label(query))))
            incomplete |= parsed["incomplete"]
            lines={v["ref"]:v["text"] for v in d["lines"]}
            for r in parsed["records"]:
                if any(loc not in lines for loc in r["refs"]):
                    incomplete=True; continue
                r["sources"]=[]
                for loc in r["refs"]:
                    row=loc.rsplit(" ",1)[-1]
                    r["sources"].append({**ref(d,loc),"text":lines[loc],"provisional":True,"sourceStatus":d["status"],
                                         "cellProof":r["proof"].get(row,[])})
                records.append(r)
        except (ValueError, OSError, subprocess.SubprocessError, HTTPException, KeyError, TypeError):
            incomplete=True
    kind,answer,matches=select(query,records,incomplete)
    sources=list({(s["doc"],s["ref"]):s for r in matches for s in r["sources"]}.values())
    if len(sources)>40:
        return dict(kind="clarify",answer="Уточните конкретный акт или справку: найдено несколько наборов исходных строк.",sources=[])
    return dict(kind=kind,answer=answer,sources=sources)


if __name__=="__main__":
    if sys.platform=="win32":
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000,40,4)
    else:
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(1_500_000_000,1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU,(40,42))
    data=sys.stdin.buffer.read(8_000_001)
    if len(data)>8_000_000: raise ValueError("input bound")
    sys.stdout.write(json.dumps(scan(data,include_vat=sys.argv[1:]==["--vat"]),ensure_ascii=False))