"""Preparation-only data from one scoped design cover, never execution evidence."""
import re
from collections import OrderedDict
from threading import Lock
from . import mapped_fields, matching, party_names
from .documents import design_cover
from .evidence import acceptable, current_document, norm, ref

PAGE_ONE = re.compile(r"Стр\. 1(?: · [1-9]\d*)?")
PROJECT_TITLE = re.compile(r"^(?:реконструкция|строительство|капитальный ремонт|техническое перевооружение|модернизация|расширение)\b", re.I)
CODE = re.compile(r"(?=.{4,50}$)(?=.*\d)(?=.*[-/])[А-ЯЁA-Z0-9][А-ЯЁA-Z0-9./-]+", re.I)
# A literal cover issuer is only a candidate for the organization that
# prepared documentation. No reconstruction of short names, INN or address.
LEGAL_PREFIX = re.compile(r"^(?:" + "|".join(sorted(party_names.FULL, key=len, reverse=True)) + r"|" + party_names.SHORT + r")(?=\s|$)", re.I)
ADDRESS_CAPTION = re.compile(r"^наименование проектной документации,?\s+почтовый или строительный адрес объекта капитального строительства$")
DESIGNER_CAPTION = re.compile(r"^лицо,? осуществляющее подготовку проектной документации$")
CONSTRUCTION_CAPTION = re.compile(r"^лицо,? осуществляющее строительство$")


def safe(text, limit=240):
    return bool(3 <= len(text) <= limit and text.isprintable() and acceptable(text))


def scoped_cover(graph, excluded):
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    # An unreadable or competing design is not discarded to select a convenient cover.
    candidates = [d for d in graph.p["docs"] if d["id"] != excluded and d["id"] not in replaced
                  and d["kind"] == "design" and d["status"] in {"review", "confirmed"}
                  and mapped_fields.project_scope(graph, d)]
    if len(candidates) != 1:
        return None
    d = candidates[0]
    if (d.get("shared") or
            not d["name"].lower().endswith(".pdf") or not design_cover(d)
            or not current_document(graph.p["id"], d)):
        return None
    coverage = d.get("pdf_coverage", {})
    if coverage.get("completed", 0) < 1 or 1 in coverage.get("incomplete", []):
        return None
    rows = [r for r in d["lines"] if PAGE_ONE.fullmatch(r["ref"])][:20]
    # No uncertain OCR row is transferred as a name or designation.
    if not rows or not any(re.fullmatch(r"(?:рабочая|проектная)\s+документация[.:]?", r["text"].strip(), re.I) for r in rows):
        return None
    return d, rows


_VERIFIED = OrderedDict()
_LOCK = Lock()

def verify_pending(con, p, doc, refs):
    """Pending visible cover assertions must replay against the original page."""
    from . import extraction, shared_library
    from .projects import require
    expected = {r["ref"]:r["value"] for r in refs}
    raw=shared_library.source_bytes(con,p,doc)
    key=(doc["digest"],tuple(sorted(expected.items())))
    with _LOCK:
        if key in _VERIFIED:
            _VERIFIED.move_to_end(key)
            return
    try:
        parsed=extraction.parse_worker("pdf",raw,1,1,timeout=60)
        replay={r["ref"]:" ".join(r["text"].split()) for r in parsed["lines"] if PAGE_ONE.fullmatch(r["ref"])}
    except (ValueError,TypeError,KeyError):
        replay={}
    require(expected and all(loc in replay and replay[loc]==value for loc,value in expected.items()),
            "Титульный лист не перепроверен по оригиналу. Повторите чтение.",409)
    with _LOCK:
        _VERIFIED[key]=True
        while len(_VERIFIED)>32:
            _VERIFIED.popitem(last=False)


def context(graph, template):
    data = scoped_cover(graph, template["id"])
    if not data:
        return []
    doc, rows = data
    root = graph.blocks.get(graph.site) or next((b for b in graph.blocks.values() if b["type"] == "project"), None)
    wanted = matching.terms(root["name"]) if root else set()
    # Generic role/object words do not independently establish identity.
    distinctive = wanted - matching.terms("проект объект строительство реконструкция площадка участок здание")
    if not distinctive:
        return []
    def text(row):
        return " ".join(row["text"].split())
    def usable(row):
        return row["ref"] not in doc.get("uncertain", []) and safe(text(row))
    titles = [r for r in rows if usable(r) and PROJECT_TITLE.match(text(r)) and wanted <= matching.terms(text(r))]
    if len(titles) != 1:
        return []
    result = []
    def add(key, value, locations, **extra):
        references = [dict(**ref(doc,r["ref"]), key=key, value=text(r), sourceDigest=doc["digest"], sourceState=doc["status"])
                      for r in locations]
        result.append(dict(**ref(doc,locations[0]["ref"]), key=key, value=value, basisType="plan",
                           sourceType="cover", references=references, sourceDigest=doc["digest"], **extra))
    add("Объект", text(titles[0]), [titles[0]], partialAddress=True)
    codes = [r for r in rows if usable(r) and CODE.fullmatch(text(r))]
    if len(codes) == 1:
        add("Обозначение РД", text(codes[0]), [codes[0]])
    # Bounded two-line legal header, exactly as read. Permit nested opening
    # quotes found in real Russian legal names, but no OCR spelling repair.
    issuers = []
    for i, row in enumerate(rows[:4]):
        if not usable(row) or not LEGAL_PREFIX.match(text(row)):
            continue
        value = text(row)
        if party_names.legal_name(value):
            issuers.append((value, [row]))
        elif LEGAL_PREFIX.fullmatch(value) and i+1 < len(rows):
            next_row = rows[i+1]
            name = text(next_row)
            if (usable(next_row) and len(name)<=120 and re.fullmatch(r'[«"][\w .,()«"«»/—–-]{2,118}[»"]',name)
                    and not re.search(r"\d|@|\b(?:инн|огрн|директор|адрес|телефон)\b",name,re.I)):
                issuers.append((value+" "+name,[row,next_row]))
    if len(issuers) == 1:
        add("Проектировщик", issuers[0][0], issuers[0][1])
    return result


def allowed_hint(h, item):
    """Only exact semantic captions; marked partial object title is explicit."""
    if h.get("placement") == "label_cell" or not h.get("outputSlot"):
        return False
    label = norm(h["label"]).strip(" :.,()")
    if item.get("sourceType") == "contract":
        # User-selected own general contractor and an exact independent
        # contract legal-name match, not a guessed formal legal role. This is
        # a tentative diagram identity in an exact generic header only.
        return bool(item.get("diagramRole") == "Генподрядчик"
                    and CONSTRUCTION_CAPTION.fullmatch(label)
                    and set(h.get("participantRoles",[])) == {"Генподрядчик","Подрядчик"})
    if item["key"] == "Объект":
        return bool(
            (item.get("partialAddress") and ADDRESS_CAPTION.fullmatch(label))
            or (h.get("canonical") == "Объект" and h.get("confidence") in {"exact","semantic"}
                and len(h.get("choices",[])) == 1 and not h.get("participantRoles")
                and not re.search(r"адрес|местоположен",label))
        )
    if item["key"] == "Проектировщик":
        return bool(h.get("canonical") == "Проектировщик" and h.get("confidence") in {"exact","semantic"}
                    and h.get("participantRoles") == ["Проектировщик"] and len(h.get("choices",[])) == 1
                    and (DESIGNER_CAPTION.fullmatch(label) or label == "проектировщик"))
    if item["key"] == "Обозначение РД":
        # The literal document designation is allowed only in an expressly
        # labelled design-document identifier, never an executed-work drawing.
        return bool(not h.get("participantRoles") and h.get("sourceRole") != "actual"
                    and re.fullmatch(r"(?:обозначение|шифр|номер)\s+(?:рд|рабочей документации|проектной документации)", label))
    # A cover is not proof that specific work was executed under its drawing.
    return False


def fits(hint, text, metrics):
    # Only expandable physical rows (or flow) may wrap a bounded marked cover
    # value. Fixed-height or unknown geometry remains appendix-only.
    if len(text) > 260:
        return False
    if metrics.get("flow"):
        return len(text) <= 180
    width = metrics.get("widthTwips",0)
    size = metrics.get("fontHalfPoints",22)
    if not width or width<2600 or size <= 0 or metrics.get("exactHeightTwips") is not None:
        return False
    occupied = len(hint["label"])+3 if hint["placement"] in {"inline","caption_inline"} else 0
    capacity = (width-260)//max(135,int(size*6.5))
    return capacity > 15 and len(text)+occupied <= 5*capacity
