"""Reusable stationery plus explicit user-authored text; not evidence or a signed letter."""

from .evidence import acceptable
from .projects import require

BODY = "Текст письма"
MARKER = "ЧЕРНОВИК · текст принят пользователем, факты не подтверждены, не подписано"
# Only contract/party context, never arbitrary quantities, dates or signers.
CONTEXT = {
    "Объект",
    "Договор",
    "Генподрядчик",
    "Заказчик",
    "Застройщик",
    "Технический заказчик",
    "Проектировщик",
    "Подрядчик",
    "Субподрядчик",
    "Поставщик",
}


def text(value):
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    require(
        len(value) <= 6000
        and all(c == "\n" or c.isprintable() for c in value)
        and not any(marker in value for marker in ("{{", "}}", "[[", "]]", "⟦", "⟧"))
        and acceptable(value),
        "Текст письма содержит недопустимые метки или символы.",
    )
    return value


def eligible(graph, doc):
    own = graph.p.get("own")
    orgs = [
        b["id"]
        for b in graph.blocks.values()
        if b["type"] == "organization" and b["id"] in doc["blocks"]
    ]
    bodies = [s for s in doc.get("slots", []) if s["key"] == BODY]
    return (
        bool(own)
        and own == graph.company
        and orgs == [own]
        and doc["scope"] == "organization"
        and doc["kind"] == "letter_form"
        and len(bodies) == 1
        and bodies[0]["part"] == "word/document.xml"
    )


def assertion(value):
    return {
        "id": "request",
        "doc": "request",
        "ref": "Текст принят пользователем · не источник фактов",
        "kind": "request",
        "name": "Текст принят пользователем",
        "version": 1,
        "key": BODY,
        "value": MARKER + "\n\n" + value,
    }


def _native_candidates(graph):
    """Only native, pending, explicitly classified own letterheads."""
    from .evidence import current_document
    from .documents import ordinary_stationery

    if graph.blocked or graph.conflicts:
        return []
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    return [
        d for d in graph.pending
        if d["status"] == "review" and not d.get("shared")
        and d["kind"] == "letter_form" and d["scope"] == "organization"
        and ordinary_stationery(d)
        and d["id"] not in replaced
        and d["name"].lower().endswith(".docx")
        and graph.p.get("own") and graph.company == graph.p["own"]
        and [b["id"] for b in graph.blocks.values()
             if b["type"] == "organization" and b["id"] in d["blocks"]] == [graph.p["own"]]
        and current_document(graph.p["id"], d)
    ]


def recognized_layouts(graph, selected=""):
    """Separate, local automatic draft layout; never a confirmed document."""
    candidates = _native_candidates(graph)
    if selected:
        candidates = [d for d in candidates if d["id"] == selected]
    elif len(candidates) != 1:
        return []
    return [
        d for d in candidates
        if d.get("letterLayout") == {
            "revision": d["revision"], "digest": d["digest"],
            "blocks": sorted(d["blocks"]), "own": graph.p["own"],
        }
        and eligible(graph, d)
    ]


def suggestion(graph):
    from .evidence import current_document

    if recognized_layouts(graph) or any(
        eligible(graph, d) and current_document(graph.p["id"], d) for d in graph.docs
    ):
        return None
    docs = _native_candidates(graph)
    if len(docs) != 1:
        return None
    doc = docs[0]
    body = [s for s in doc.get("slots", []) if s["key"] == BODY]
    if not body:
        body = [s for s in doc.get("slots", []) if s.get("plainBody") and not s["key"]]
    if len(body) != 1 or body[0]["part"] != "word/document.xml":
        return None
    slot = body[0]
    return dict(
        id=doc["id"], revision=doc["revision"], digest=doc["digest"],
        title=doc["name"], query=graph.query, slot=slot["id"], ref=slot.get("ref", slot["id"]),
        layoutOnly=True,
    )


def recognize_layout(graph):
    """Select a uniquely supported stationery layout for an ordinary draft only."""
    from .projects import uid

    candidate = suggestion(graph)
    if not candidate:
        return None
    doc = next(d for d in graph.pending if d["id"] == candidate["id"])
    slot = next(s for s in doc["slots"] if s["id"] == candidate["slot"])
    slot["key"] = BODY
    doc["revision"] = uid()
    doc["letterLayout"] = dict(
        revision=doc["revision"], digest=doc["digest"],
        blocks=sorted(doc["blocks"]), own=graph.p["own"],
    )
    return doc


def _sample_candidates(graph):
    from .letter_sample import possible
    from .evidence import current_document

    if graph.blocked or graph.conflicts or not graph.p.get("own") or graph.company != graph.p["own"]:
        return []
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    return [
        d for d in graph.pending + graph.docs
        if not d.get("shared") and d["id"] not in replaced
        and d["scope"] == "organization"
        and [b["id"] for b in graph.blocks.values()
             if b["type"] == "organization" and b["id"] in d["blocks"]] == [graph.p["own"]]
        and current_document(graph.p["id"], d) and possible(d)
    ]


def _named_sample(graph, docs):
    from .evidence import mentioned
    # Exact filename, not fuzzy title or another project's document.
    found = [d for d in docs if mentioned(d["name"], graph.query)]
    return found[0] if len(found) == 1 else None


def sample_options(graph):
    from .evidence import ref
    result=[]
    for d in _sample_candidates(graph)[:8]:
        loc=next((r["ref"] for r in d.get("layout",[]) if r["ref"].startswith("Абзац") and r["text"]), "Оригинал")
        result.append({**ref(d,loc), "provisional":d["status"]=="review"})
    return result


def _member_list(docs):
    return sorted((d["id"], d["revision"], d["digest"]) for d in docs)


def derived_layouts(graph, selected=""):
    docs = _sample_candidates(graph)
    members = [list(x) for x in _member_list(docs)]
    named = _named_sample(graph, docs)
    if not selected and named:
        selected = named["id"]
    result = []
    for d in docs:
        if selected and d["id"] != selected:
            continue
        meta = d.get("letterDerived")
        if not meta or (
            meta["revision"] != d["revision"] or meta["digest"] != d["digest"]
            or meta["own"] != graph.p.get("own") or meta["blocks"] != sorted(d["blocks"])
            or meta.get("companyName","") != graph.blocks[graph.p["own"]]["name"]
            or not selected and meta["members"] != members
            or not selected and meta.get("explicit") and (
                not _named_sample(graph,docs) or _named_sample(graph,docs)["id"] != d["id"]
            )
        ):
            continue
        # These are not actual extracted facts. Never put this projection in
        # graph.docs or any search/index/share path.
        result.append(dict(d, kind="letter_form", layout=meta["layout"], slots=meta["slots"],
                           facts=[], derivedLayout=True))
    return result


def recognize_sample(graph, load_original):
    from . import letter_sample

    docs = _sample_candidates(graph)
    named = _named_sample(graph, docs)
    if not named and (_native_candidates(graph) or any(eligible(graph,d) for d in graph.docs)):
        return None
    if derived_layouts(graph):
        return None
    if not 1 <= len(docs) <= 12 and not named:
        return None
    chosen = [named] if named else docs
    if sum(d["size"] for d in chosen) > 48 * 1024 * 1024:
        return None
    inspected = []
    for d in chosen:
        raw = load_original(d)
        sample = letter_sample.safe_inspect(raw)
        if sample is None:
            if named or letter_sample.raw_letter_state(raw) != "nonletter":
                return None
            continue
        inspected.append((d,raw,sample))
    if not inspected:
        return None
    company_name=graph.blocks[graph.p["own"]]["name"]
    if len({letter_sample.equivalence(s,company_name) for _,_,s in inspected}) != 1:
        return None
    # Identical stationery geometry/branding (including any top image hash) permit
    # use of a representative; never select based on its old content.
    doc, raw, sample = min(inspected,key=lambda x:x[0]["id"])
    derived = letter_sample.derive(raw, preserve_logo=len(inspected)>1, company_name=company_name)
    if not derived:
        return None
    doc["letterDerived"] = dict(
        revision=doc["revision"], digest=doc["digest"], own=graph.p["own"],
        blocks=sorted(doc["blocks"]), members=[list(x) for x in _member_list(docs)],
        fingerprint=derived["fingerprint"], logoRetained=derived["logoRetained"],
        brandRetained=derived["brandRetained"], companyName=company_name,
        explicit=bool(named),
        layout=derived["layout"], slots=derived["slots"],
    )
    return doc

def named_derived(graph):
    docs = _sample_candidates(graph)
    named = _named_sample(graph, docs)
    if named and derived_layouts(graph, named["id"]):
        return named["id"]
    return ""

def requested_sample(graph):
    return _named_sample(graph, _sample_candidates(graph))
