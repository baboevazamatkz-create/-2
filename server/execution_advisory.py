"""AOSR appendix proof from an explicitly requested, visible execution journal.

Never populate an act's actual fields or Evidence. A named work alone is not
proof of completion. Numeric advice requires an explicit, unique period or
physical column in the same request; overlapping columns are not added.
"""
from collections import OrderedDict
import re
import subprocess
from threading import Lock
import time

from . import execution_grid as grid, matching, mapped_fields
from .evidence import Evidence, acceptable, current_document, ref, norm
from .shared_library import source_bytes
from fastapi import HTTPException

POLICY="native-execution-aosr-v1"
_REQUEST=re.compile(r"(?:аоср|акт(?:\s+освидетельствования)?\s+скрытых работ)\s+(?:на|для|по)\s+(.+?)\s+по\s+журналу\s+(кс[- ]?6а?|(?:учета\s+)?выполненных работ)(.*)")
_ACTION=re.compile(r"^(?:устройств[оа]|монтаж[а]?|установк[аи]|выполнени[ея])\s+")
_ROW_ACTION=re.compile(r"^(?:устройств\w*|монтаж\w*|установк\w*|выполнени\w*|демонтаж\w*|разборк\w*|ремонт\w*|укладк\w*)\b")
_UNSAFE=re.compile(r"\b(?:не|или|либо|затем|также|кроме|отменен\w*|плюс|составь|подготовь|подпиши)\b|[;!?]")
_cache=OrderedDict()
_lock=Lock()


def request(query):
    tail=matching.delivery_tail(query)
    m=_REQUEST.fullmatch(grid.label(tail))
    if not m: return None
    work=m[1].strip(" ,.;")
    suffix=m[3].strip(" ,.;")
    if not 3<=len(work)<=180 or _UNSAFE.search(work): return None
    periods=grid.period(suffix); cols=[x[1].upper() for x in grid.COLUMN.finditer(suffix)]
    left=grid.MONTH.sub(" ",grid.COLUMN.sub(" ",suffix))
    left=re.sub(r"\b(?:за|года?|период)\b"," ",left).strip(" ,.;")
    if left or len(periods)>1 or len(cols)>1: return None
    return {"work":work,"journalKind":"ks6" if m[2].startswith("кс") else "completed","period":periods[0] if periods else None,
            "column":cols[0] if cols else ""}


def identity(text):
    return {re.sub(r"(?<=...)(?:ый|ий)$","",w).rstrip("ь") for w in matching.terms(text)}


def dimensions(text):
    return {re.sub(r"\s+","",m[0]).replace(",",".").replace("²","2").replace("³","3") for m in grid.DIMENSION.finditer(grid.label(text))}


def matches(work,name):
    w=grid.label(work); n=grid.label(name)
    if _UNSAFE.search(n) or not acceptable(name) or not name.isprintable() or len(name)>240:
        return False
    if identity(w)==identity(n) and len(identity(w))>=2 and dimensions(w)==dimensions(n):
        return True
    # "Устройство <item>" is the request's action, not a different literal
    # journal identity. Never strip an explicit, potentially opposing action
    # from the actual row (e.g. demolition vs installation).
    stripped=_ACTION.sub("",w,count=1)
    return (stripped!=w and not _ROW_ACTION.search(n) and len(identity(stripped))>=2
            and identity(stripped)==identity(n) and dimensions(stripped)==dimensions(n))


def title_matches(text,spec):
    q=grid.label(text)
    if not grid.JOURNAL_TITLE.fullmatch(q): return False
    return spec["journalKind"]!="ks6" or bool(re.search(r"кс[- ]?6а?\b",q))


def candidates(graph):
    spec=request(graph.query)
    if not spec or graph.blocked or graph.conflicts: return []
    replaced={d.get("replaces") for d in graph.p["docs"] if d.get("replaces")}
    return sorted((d for d in graph.docs+graph.pending
                   if not d.get("shared") and d["id"] not in replaced
                   and d["kind"] in {"record","journal","other"} and d["name"].lower().endswith(".xlsx")
                   and mapped_fields.project_scope(graph,d) and current_document(graph.p["id"],d)
                   and any(title_matches(v["text"],spec) for v in d["lines"])),
                  key=lambda d:d["id"])


def keys(docs):
    return [[d[k] for k in ("id","revision","digest","status")] for d in docs]


def native(con,graph,doc,timeout):
    raw=source_bytes(con,graph.p,doc)  # Always recheck original digest.
    if len(raw)>8_000_000: raise ValueError("journal size")
    key=(graph.p["id"],doc["id"],doc["digest"],POLICY)
    with _lock:
        result=_cache.get(key)
        if result is not None:
            _cache.move_to_end(key)
            return result
    result=grid._run(raw,timeout=min(12,timeout))
    with _lock:
        _cache[key]=result
        while len(_cache)>8: _cache.popitem(last=False)
    return result


def collect(con,graph):
    spec=request(graph.query)
    docs=candidates(graph)
    if not spec or not docs or len(docs)>6: return None
    records=[]; deadline=time.monotonic()+25
    for doc in docs:
        try:
            remaining=deadline-time.monotonic()
            if remaining<2: return None
            parsed=native(con,graph,doc,remaining)
            if parsed["incomplete"]: return None
            indexed={x["ref"]:x["text"] for x in doc["lines"]}
            uncertain=set(doc.get("uncertain",[]))
            for row in parsed["records"]:
                if not row.get("journalRefs") or not matches(spec["work"],row["name"]): continue
                locs=[row["ref"],*row["headers"],*row["journalRefs"]]
                if not any(title_matches(indexed.get(loc,""),spec) for loc in row["journalRefs"]): continue
                if any(loc not in indexed or loc in uncertain or not acceptable(indexed[loc]) or not indexed[loc].isprintable() for loc in locs):
                    return None
                refs=[dict(**ref(doc,loc),key="Строка исходного журнала",
                           value=indexed[loc],sourceDigest=doc["digest"],
                           sourceState=doc["status"],proofPolicy=POLICY) for loc in dict.fromkeys(locs)]
                records.append((doc,row,refs))
        except (ValueError,OSError,subprocess.SubprocessError,KeyError,TypeError,HTTPException):
            return None
    if len(records)!=1: return None
    doc,row,refs=records[0]
    cols=row["cols"]
    if spec["column"]:
        cols=[c for c in cols if c["column"]==spec["column"]]
    if spec["period"]:
        m,y=spec["period"]
        cols=[c for c in cols if y and any(m==n and y==z for n,z in grid.period(c["header"]))]
    selected=None
    if (spec["column"] or spec["period"]) and len(cols)==1 and cols[0]["amount"]:
        c=cols[0]
        selected={"column":c["column"],"header":c["header"],"amount":list(c["amount"])}
    return {"policy":POLICY,"query":graph.query,"site":graph.site,"company":graph.company,
            "candidates":keys(docs),"doc":doc["id"],"name":doc["name"],"ref":row["ref"],
            "work":row["name"],"unit":row["unit"],"references":refs,
            "selected":selected,"candidateColumns":[c["column"] for c in cols]}


def current(graph,proof):
    if not proof or proof.get("policy")!=POLICY or proof.get("query")!=graph.query:
        return False
    if proof.get("site")!=graph.site or proof.get("company")!=graph.company:
        return False
    return proof.get("candidates")==keys(candidates(graph)) and bool(request(graph.query))


def prepare(con,p,draft,order):
    """Called only from artifact materialization, never from pure assembly."""
    old=order.get("executionJournalProof")
    from .mapped_participants import aosr_title
    eligible=(draft["type"]=="aosr" or draft["type"]=="custom" and aosr_title(draft["title"]))
    eligible=eligible and bool(draft.get("mappedPlan")) and not draft.get("activeRecord") and request(draft["query"])
    proof=None
    if eligible:
        graph=Evidence(p,draft["query"],draft["activeBlock"],draft["activeCompany"])
        # Old identity can be reused only after exact source bytes are checked
        # again in verification; preparation is idempotent and cheap.
        proof=collect(con,graph)
    if proof==old: return False
    if proof: order["executionJournalProof"]=proof
    else: order.pop("executionJournalProof",None)
    return True


def attach(plan,proof,graph):
    if not plan or not current(graph,proof): return plan
    item={"key":"Строка журнала выполнения работ","value":proof["work"],
          "basisType":"execution-advisory","sourceType":"execution",
          "doc":proof["doc"],"name":proof["name"],"ref":proof["ref"],
          "references":proof["references"]}
    lines=[f'Журнал выполнения работ: {proof["name"]} · {proof["ref"]}.',
           f'Наименование в исходной строке: {proof["work"]}.']
    if proof["selected"]:
        c=proof["selected"]; a,u,factor=c["amount"]
        item["value"] += f' · колонка {c["column"]}: {a} {u} (для сверки)'
        calculation=(f' (исходная единица: {proof["unit"]}, коэффициент {factor})' if factor!=1 else '')
        lines.append(f'В указанной колонке {c["column"]} ({c["header"]}) количество соответствует {a} {u}{calculation}. Это сведения журнала для сверки, не заполнение фактического поля акта.')
    else:
        lines.append("Объём в акт не перенесён: период или колонка журнала не определены однозначно.")
    return {**plan,"context":[*plan["context"],item],"appendix":[*plan["appendix"],*lines],
            "executionProof":proof}


def verify(con,graph,proof):
    return current(graph,proof) and collect(con,graph)==proof