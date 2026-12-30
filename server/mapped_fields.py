"""Bind unambiguous *derived* form slots to current, reviewed project evidence.

A completed specimen provides geometry only. A semantic label is never proof of
a value or of signing authority. Reuse the evidence graph and pin its sources;
keep ambiguous, planned/actual-sensitive and unreviewed values blank.
"""
import re
from collections import Counter

from . import form_fields, matching
from .evidence import acceptable, norm, unique
from .documents import SITES
from .quantities import row_name

IDENTITY = {"Объект", "Договор"} | form_fields.ORG_FIELDS
WORK = {
    "Работы", "Материал", "Партия", "Сертификат", "Чертёж", "Редакция", "Лист",
    "Исполнительная схема", "Протокол", "Участок", "Конструкция", "Оси", "Отметка",
    "Опора", "Требуется",
}
DESIGN = {"Чертёж", "Редакция", "Лист"}


def work_subject(query, title):
    """A bare request to create a document is not a factual work selector."""
    tail = matching.delivery_tail(query)
    if not tail:
        return []
    # Work topic after the deliverable, not words in the form's title or
    # filename. A title can itself contain a preposition ("акт на ...").
    title_terms = matching.terms(title)
    aosr = "аоср" in norm(title) or "скрытых работ" in norm(title)
    subjects = []
    for match in re.finditer(r"\s+(?:на|для|по)\s+", tail):
        prefix = tail[: match.start()].strip()
        if not (
            title_terms and title_terms == matching.terms(prefix)
            or aosr and re.fullmatch(r"аоср|акт(?: освидетельствования)? скрытых работ", prefix)
        ):
            continue
        subject = tail[match.end():]
        if re.match(r"(?:объект\w*|образц\w*|бланк\w*|форм\w*|шаблон\w*|имеющ\w*)\b", subject):
            continue
        subject = re.split(
            r"\s+по\s+(?:объекту|образцу|бланку|форме|шаблону|имеющимся|журналу\s+(?:кс[- ]?6а?|(?:уч[её]та\s+)?выполненных работ))\b|\s+с пропусками\b" if aosr else r"\s+по\s+(?:объекту|образцу|бланку|форме|шаблону|имеющимся)\b|\s+с пропусками\b",
            subject, maxsplit=1,
        )[0].strip(" ,.;")
        subjects.append(subject)
    if len(subjects) != 1:
        return []
    noise = matching.terms("работы работа")
    wanted = matching.terms(subjects[0]) - noise
    if len(wanted) < 2:
        return []
    return wanted


def project_scope(graph, doc):
    # Explicit single site or, if the graph has no site card, the project root.
    attached = set(doc["blocks"])
    sites = {k for k, b in graph.blocks.items() if b["type"] in SITES}
    roots = {k for k, b in graph.blocks.items() if b["type"] == "project"}
    return doc["scope"] == "project" and (
        attached & sites == {graph.site} if graph.site else
        not sites and len(roots) == 1 and attached == roots
    )


def jobs_for(graph, title):
    wanted = work_subject(graph.query, title)
    if not wanted:
        return []
    noise = matching.terms("работы работа")
    # The chosen physical record must describe this whole work, not a more
    # extensive composite task that merely contains the requested terms.
    return [r for r in matching.select_jobs(graph, wanted)
            if project_scope(graph, r.doc)
            and not re.search(r"\b(?:не|отменен\w*)\b", norm(r.one("Работы")))
            and (matching.terms(row_name(r)) - noise) <= wanted]


def _trusted(opts, key, excluded):
    """Ignore neither conflicts nor non-verbatim competitors."""
    if not opts or any(
        not f.get("original") or f.get("confidence") != "text"
        or f.get("effective") != "confirmed" or f["doc"] == excluded
        or f.get("key") != key or not acceptable(f["value"])
        or not f["value"].isprintable() or len(f["value"]) > 400
        for f in opts
    ):
        return []
    return opts if unique(opts) else []


def _contract(graph, key, template):
    if len(graph.contract_ids) != 1:
        return []
    vals = graph.contractual(key)
    docs = {d["id"]: d for d in graph.docs}
    if not vals or any(f["doc"] not in docs or not project_scope(graph, docs[f["doc"]]) for f in vals):
        return []
    # A pending contract/amendment could change parties or identity; don't
    # auto-fill a supposedly certain legal identity while it competes.
    for doc in graph.pending:
        if doc["id"] == template or doc["scope"] != "project" or doc["kind"] not in {"contract", "amendment"}:
            continue
        numbers = {f["value"] for f in doc["facts"] if f["key"] == "Договор"}
        if doc["kind"] == "amendment" and numbers and not numbers & graph.contract_ids:
            continue
        if doc["kind"] == "contract" and numbers != graph.contract_ids:
            return []
        if any(f["key"] == key and norm(f["value"]) not in {norm(v["value"]) for v in vals}
               for f in doc["facts"]):
            return []
    root = next((b for b in graph.blocks.values() if b["type"] == "project"), None)
    site = graph.blocks.get(graph.site) or root
    if key == "Объект" and (not site or any(norm(f["value"]) != norm(site["name"]) for f in vals)):
        return []
    if key in form_fields.ORG_FIELDS:
        cards = [b for b in graph.blocks.values() if b["type"] == "organization" and b["kind"] == key]
        if key == "Генподрядчик" and graph.company:
            cards = [graph.blocks[graph.company]]
        if cards and (len(cards) != 1 or any(norm(f["value"]) != norm(cards[0]["name"]) for f in vals)):
            return []
    return _trusted(vals, key, template)


def _own_card(graph, key, template):
    """Same bound own-organization identity, not inferred authority."""

    own = graph.p.get("own") or graph.company
    card = graph.blocks.get(own)
    if not card or card["type"] != "organization" or card["kind"] != key:
        return []
    if graph.contractual(key) or len(graph.contract_ids) > 1:
        return []
    candidates = [r for r in graph.rows("card") if r.doc["scope"] == "organization"
                  and own in r.doc["blocks"] and r.valid()]
    if len(candidates) != 1:
        return []
    if any(d["id"] != template and (d["kind"] == "card" and own in d["blocks"]
            or d["kind"] in {"contract", "amendment"} and project_scope(graph,d))
           for d in graph.pending):
        return []
    vals = candidates[0].get(key)
    if not vals or any(norm(f["value"]) != norm(card["name"]) for f in vals):
        return []
    return _trusted(vals, key, template)


def eligible(template):
    """Only uniquely meaningful output slots with compatible source semantics."""
    field_map = template["tableDerived"].get("fieldMap", [])
    counts = Counter(h.get("canonical") for h in field_map)
    for hint in field_map:
        key = hint.get("canonical")
        label = norm(hint["label"])
        if (not key or counts[key] != 1 or hint.get("confidence") not in {"exact", "semantic"}
                or len(hint.get("choices", [])) != 1 or hint.get("placement") == "label_cell"
                or hint.get("participantRoles") not in ([], [key])
                or not hint.get("outputSlot")):
            continue
        # A number is not a combined number/date, an address, a legal requisites
        # block, a participant's name/signature or a test result.
        if key == "Договор" and re.search(r"\b(?:дат\w*|реквизит\w*)\b", label):
            continue
        if key == "Объект" and re.search(r"\b(?:адрес\w*|местоположени\w*)\b", label):
            continue
        if key in form_fields.ORG_FIELDS and re.search(r"\b(?:представител\w*|реквизит\w*|подпис\w*|адрес\w*|директор\w*|банк\w*|инн|кпп|огрн|бик)\b", label):
            continue
        if key == "Протокол" and re.search(r"\bрезультат\w*\b", label):
            continue
        if key in DESIGN and re.search(r"\b(?:выполнен\w*|проведен\w*)\b", label):
            # A design document alone cannot prove a printed assertion
            # that the work was carried out according to that document.
            continue
        if key == "Требуется" and hint.get("confidence") != "exact":
            continue
        if hint.get("sourceRole") == "planned" and key not in DESIGN:
            continue
        if hint.get("sourceRole") == "actual" and key in DESIGN:
            # Design identifiers are not proof of actual performance.
            continue
        if key in IDENTITY or key in WORK:
            yield hint


def resolve(graph, template, job, links):
    result = {}
    if graph.blocked or graph.conflicts:
        return result
    from . import block_register
    for hint in eligible(template):
        key = hint["canonical"]
        register_field=block_register.hinted_value(graph,hint)
        if register_field:
            result[hint["field"]]=register_field
            continue
        if key in IDENTITY:
            options = _contract(graph, key, template["id"]) or _own_card(graph,key,template["id"])
            registered = block_register.participant(graph, key)
            if registered:
                options = registered
        elif key in WORK and job:
            related = links.get(key, [])
            if key == "Требуется":
                exact = {(r.doc["id"], f["id"])
                         for r in graph.rows("standard")
                         if r.valid() and norm(r.one("Работы")) == norm(job.one("Работы"))
                         for f in r.get(key)}
                related = [f for f in related if (f["doc"], f["id"]) in exact]
            options = _trusted(related, key, template["id"])
        else:
            # Dates (start/end qualifiers), amounts, grouped quantities, personal
            # data, authority, signatures and composite labels remain manual.
            continue
        if options:
            result[hint["field"]] = options
    # Role-specific requisites may map to several distinct slots of a complex
    # original form. Use only an unambiguous labelled, physical output slot.
    from . import block_register
    for hint in template['tableDerived'].get('fieldMap',[]):
        if (hint.get('confidence') not in {'exact','semantic'} or not hint.get('outputSlot')
                or hint.get('placement')=='label_cell' or not hint.get('canonical')):
            continue
        if hint['field'] not in result:
            options=block_register.hinted_value(graph,hint)
            if options:
                result[hint['field']]=options
    return result if not graph.conflicts else {}
