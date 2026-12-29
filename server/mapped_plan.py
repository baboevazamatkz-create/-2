"""A requested work and its project plan are not evidence of completed work.

This advisory layer is separate from confirmed fields and journal suggestions.
It uses exact, uniquely scoped records, not a ranked excerpt or a guessed
quantity. Never substitutes a plan into an actual-volume cell.
"""
import re
import json
from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from . import estimate_grid, draft_suggestions, mapped_fields, mapped_provisional, matching, provisional, mapped_cover, mapped_participants, letter_addressee, party_names
from .documents import is_original_fact, series
from .evidence import acceptable, current_document, norm, ref
from .quantities import show, volume

SOURCE_KINDS = {"design", "estimate"}
SCOPE_KEYS = ("Работы", "Конструкция", "Фундамент", "Участок", "Оси", "Отметка", "Опора")
PLAN_KEYS = ("Материал", "Чертёж", "Лист", "Редакция", "Объём")
ALLOWANCE = re.compile(r"\b(?:запас\w*|резерв\w*|потер\w*|нахл[её]ст\w*|отход\w*)\b|[+]\s*\d+(?:[.,]\d+)?\s*%", re.I)
UNSAFE = re.compile(r"\b(?:не|без|если|когда|после|кроме|фактически|отмен\w*|"
                    r"выполнен\w*|заверш\w*|подпис\w*|согласован\w*)\b", re.I)


def requested_phrase(query, title):
    """Recover the complete work phrase verbatim (normal spacing only)."""
    wanted = mapped_fields.work_subject(query, title)
    tail = matching.delivery_tail(query)
    raw = " ".join(query.strip(" .!?,").split())
    # norm folds case/ё, not arbitrary characters. If offsets are not exact,
    # decline rather than manufacturing a different user quotation.
    if not wanted or not tail or len(norm(raw)) != len(raw) or not norm(raw).endswith(tail):
        return ""
    original_tail = raw[-len(tail):]
    candidates = []
    for m in re.finditer(r"\s+(?:на|для|по)\s+", tail):
        prefix = tail[:m.start()].strip()
        if not (matching.terms(title) == matching.terms(prefix)
                or ("аоср" in norm(title) or "скрытых работ" in norm(title))
                and re.fullmatch(r"аоср|акт(?: освидетельствования)? скрытых работ", prefix)):
            continue
        phrase = re.split(r"\s+по\s+(?:объекту|образцу|бланку|форме|шаблону|имеющимся|журналу\s+(?:кс[- ]?6а?|(?:уч[её]та\s+)?выполненных работ))\b|\s+с пропусками\b" if ("аоср" in norm(title) or "скрытых работ" in norm(title)) else r"\s+по\s+(?:объекту|образцу|бланку|форме|шаблону|имеющимся)\b|\s+с пропусками\b",
                          original_tail[m.end():], maxsplit=1, flags=re.I)[0].strip(" ,.;")
        if mapped_provisional.terms(phrase) != wanted:
            continue
        candidates.append(phrase)
    if len(candidates) != 1:
        return ""
    phrase = candidates[0]
    if not (3 <= len(phrase) <= 180 and acceptable(phrase) and phrase.isprintable()
            and re.fullmatch(r"[\w №.,+()/\-–—]+", phrase)
            and not re.search(r"[;:!?]|\.\s|(?:\d{2}[-.]\d{2}[-.]\d{2,4})", phrase)
            and not UNSAFE.search(norm(phrase))):
        return ""
    return phrase


def _pair_values(facts):
    by_key = {}
    for f in facts:
        by_key.setdefault(f["key"], []).append(f)
    return {k: v[0]["value"] for k, v in by_key.items() if len(v) == 1}


def _exact_subject(vals, wanted):
    work = vals.get("Работы", "")
    if not work or UNSAFE.search(norm(work)):
        return False
    name = " ".join(filter(None, (work, vals.get("Конструкция"),
                     "фундамент " + vals["Фундамент"] if vals.get("Фундамент") else "")))
    scope = " ".join([name, *(vals.get(k, "") for k in SCOPE_KEYS[3:])])
    return mapped_provisional.terms(name) <= wanted <= mapped_provisional.terms(scope)


def _groups(doc):
    """Potentially competing records, including unreadable/pending ones.

    A bare list of multiple works without row grouping is never a source of a
    per-work amount. Use it only to veto a competing selection.
    """
    groups = {}
    for f in doc["facts"]:
        groups.setdefault(f.get("group", ""), []).append(f)
    common = groups.get("", [])
    if len(groups) <= 1:
        return list(groups.values())
    return [group + [f for f in common if f["key"] not in set(SCOPE_KEYS) | set(PLAN_KEYS) | {"Единица"}]
            for name, group in groups.items() if name] + ([common] if any(f["key"] == "Работы" for f in common) else [])


def _possible(facts, wanted):
    vals = _pair_values(facts)
    if _exact_subject(vals, wanted):
        return True
    # A group with competing values cannot prove an exact name/identifier.
    # Do not discard it solely because one alternative is inconvenient.
    if not any(sum(f["key"] == key for f in facts) > 1 for key in SCOPE_KEYS):
        return False
    for f in facts:
        if f["key"] == "Работы" and not UNSAFE.search(norm(f["value"])):
            scope = " ".join(v["value"] for v in facts if v["key"] in SCOPE_KEYS)
            if mapped_provisional.terms(f["value"]) <= wanted <= mapped_provisional.terms(scope):
                return True
    return False


def _reference(doc, fact):
    return dict(**ref(doc, fact["ref"]), key=fact["key"], value=fact["value"],
                sourceDigest=doc["digest"], sourceState=doc["status"])


def _native_matches(row, wanted):
    # A literal marked section and requested work words must coincide.
    # A material line, price adjustment or neighboring section never
    # competes as the same work. Unknown code can veto but not populate.
    ids = {estimate_grid.mark(t) for t in wanted if estimate_grid.MARK.fullmatch(t)}
    if len(ids) != 1 or row["section"]["mark"] not in ids or row["rowType"] in {"resource","adjustment"}:
        return False
    names = wanted - {t for t in wanted if estimate_grid.MARK.fullmatch(t)}
    work = mapped_provisional.terms(row["workName"])
    return len(names) >= 2 and names <= work


# The section mark cannot make a combined work row a single-member
# quantity. Other alphanumeric tokens must be demonstrably nonstructural
# (literal unit, cost norm code or explicit material/grade/model context),
# not ignored just because their letters differ from the section mark.
MATERIAL_MARK_CONTEXT = re.compile(
    r"(?:\b(?:марки?|класс(?:а)?|модел[ьи]|типа?|код)\s+"
    r"(?:материал[а]?|бетон[а]?|стал[ьи]|арматур[ы]?|кабел[ья]|издели[ея]|ресурс[а]?)"
    r"|\b(?:материал(?:а|ом)?|ресурс(?:а)?|класс(?:а)?)"
    r"|\b(?:из|с использованием|с применением)\s+"
    r"(?:материал[а]?|бетон[а]?|стал[ьи]|арматур[ы]?|кабел[ья]|издели[ея]))"
    r"\s*[:№=-]?\s*$",re.I)
GRADE_CONTEXT = re.compile(r"\b(?:бетон\w*|стал[ьи]|сталью|арматур\w*)\s*$",re.I)
GRADE_MARK = re.compile(r"[вbмmсcаa]\d{2,4}",re.I)
NORM_CODE = re.compile(r"(?:фер|тер|гэсн|оер|фссц|фсбц|тссц|сцм)[рмп]?\d+",re.I)


def _nonstructural_mark(text, match):
    token=estimate_grid.mark(match[0])
    before=norm(text[max(0,match.start()-100):match.start()])
    after=text[match.end():]
    if token in {"м2","м3","m2","m3"} and (
            re.search(r"\d(?:[.,]\d+)?\s*$",before) or re.search(r"\b(?:в|единица)\s*$",before)):
        return True
    if (NORM_CODE.fullmatch(token) and re.match(r"[-‑–]\d",after)
            or re.fullmatch(r"гост\d{3,}",token)
            or re.fullmatch(r"сп\d+",token) and re.match(r"\.\d+",after)):
        return True
    if MATERIAL_MARK_CONTEXT.search(before):
        return True
    return bool(GRADE_MARK.fullmatch(token) and GRADE_CONTEXT.search(before))


def _conflicting_native_marks(name, section_mark):
    for match in estimate_grid.MARK.finditer(name):
        if estimate_grid.mark(match[0]) == section_mark:
            continue
        if _nonstructural_mark(name,match):
            continue
        # A second mark, even separated only by comma, remains a possible
        # different element/section. Do not distribute the combined amount.
        return True
    return False


def _native_eligible(row, wanted):
    name = row["workName"]
    if (row["rowType"] != "work" or not row["literalIdentity"] or not 0 < len(name) <= 240
            or not acceptable(name) or not name.isprintable() or UNSAFE.search(norm(name))
            or _conflicting_native_marks(name,row["section"]["mark"])):
        return False
    # A combined item can have one amount covering several elements. Do
    # not reduce it to only one of the named operations or constructions.
    subjects = wanted - {t for t in wanted if estimate_grid.MARK.fullmatch(t)}
    if re.search(r"\b(?:и|или|либо)\b|[;/]", norm(name)) and mapped_provisional.terms(name) != subjects:
        return False
    return True


def _candidate(graph, template, wanted):
    if not wanted or graph.conflicts or graph.blocked:
        return None
    current = {d["id"]: d for d in graph.docs + graph.pending
               if d["kind"] in SOURCE_KINDS and mapped_fields.project_scope(graph, d)
               and d["id"] != template["id"]}
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    records = []
    for doc in current.values():
        if doc["id"] in replaced:
            continue
        # A duplicate series or ambiguous order of revisions cannot qualify.
        # Include confirmed estimates excluded by the graph's latest-series
        # convenience projection; a hidden competing revision is not unique.
        duplicates = [d for d in graph.p["docs"] if d["id"] not in replaced
                      and d["status"] in {"review","confirmed"}
                      and series(graph.p, d) == series(graph.p, doc)]
        unique_revision = len(duplicates) == 1
        proof = doc.get("native_estimate")
        if proof:
            # Native estimate rows are separate advisory records, never
            # approved Evidence. If a source cannot be read completely,
            # do not infer unique quantity by ignoring its missing rows.
            if (proof.get("policy") != estimate_grid.POLICY or proof.get("digest") != doc["digest"]
                    or not proof.get("complete")):
                return None
            for row in proof["records"]:
                if _native_matches(row, wanted):
                    records.append((doc, [], unique_revision, row))
        for group in _groups(doc):
            if not _possible(group, wanted):
                continue
            records.append((doc, group, unique_revision, None))
    if len(records) != 1:
        return None
    doc, group, unique_revision, native = records[0]
    # A local plan need not be materialised from the shared master. Still
    # include shared candidates in uniqueness checks so they can veto it.
    site = graph.blocks.get(graph.site) or next(
        (b for b in graph.blocks.values() if b["type"] == "project"), None)
    if (not unique_revision or doc.get("shared") or not site
            or any(f["key"] == "Объект" and norm(f["value"]) != norm(site["name"])
                   for f in doc["facts"])
            or not current_document(graph.p["id"], doc)):
        return None
    if native is not None:
        # The native grid proof tracks the actual code/name/unit/count cells
        # separately from price formula cells. Non-quantity formula or
        # subheader warnings must not hide an unambiguous literal work item.
        if (not _native_eligible(native, wanted) or doc.get("ocr")
                or any(f["key"] in set(SCOPE_KEYS) | set(PLAN_KEYS) | {"Единица"}
                       and (f["ref"] in {native["ref"],native["section"]["ref"],"Вручную"})
                       and (f["state"] == "rejected" or not is_original_fact(doc,i,f))
                       for i,f in enumerate(doc["facts"]))):
            return None
        return doc, [], native
    if (not _exact_subject(_pair_values(group), wanted)
            or doc.get("warnings") or doc.get("ocr") or doc.get("uncertain")):
        return None
    # Require that every field determining the match is a direct, visible
    # source value. For confirmed tables/PDF this uses the approved original
    # record, for an unreviewed document only strict native TXT/DOCX pairs.
    relevant = [f for f in group if f["key"] in set(SCOPE_KEYS) | set(PLAN_KEYS) | {"Единица"}]
    if doc["status"] == "review":
        if not draft_suggestions.native(doc) or doc["id"] not in {d["id"] for d in provisional.candidates(graph)}:
            return None
        original = {(f["key"], f["ref"], f["value"]) for f in draft_suggestions.original_pairs(doc)}
        if any((f["key"], f["ref"], f["value"]) not in original for f in relevant):
            return None
    elif doc["status"] == "confirmed":
        rows = [r for r in graph.rows(doc["kind"]) if r.doc["id"] == doc["id"] and r.valid()
                and _exact_subject({k:r.one(k) for k in SCOPE_KEYS}, wanted)]
        if len(rows) != 1:
            return None
        approved = {(f["key"], f["ref"], f["value"]) for k in set(SCOPE_KEYS) | set(PLAN_KEYS) | {"Единица"}
                    for f in rows[0].get(k) if f.get("original") and f.get("confidence") == "text"}
        if any((f["key"], f["ref"], f["value"]) not in approved for f in relevant):
            return None
    else:
        return None
    if any(not acceptable(f["value"]) or not f["value"].isprintable() or len(f["value"]) > 240
           for f in relevant):
        return None
    return doc, relevant, None


def _native_context(doc, native, context, notes):
    fields = native["raw"]
    section = native["section"]
    header = native["header"]
    roles = {"number":"Номер позиции","code":"Обоснование","name":"Наименование",
             "unit":"Исходная единица","qty":"Исходное количество"}

    def source(key, value, location, col):
        return dict(**ref(doc, location), key=key, value=value, column=col,
                    sourceDigest=doc["digest"], sourceState=doc["status"],
                    proofPolicy=estimate_grid.POLICY)

    references = [source("Раздел сметы", section["raw"], section["ref"], section["column"])]
    references += [source("Заголовок · "+roles[k], header["labels"][k],
                          header["ref"], col)
                   for k,col in header["columns"].items()]
    references += [source(roles[k], fields[k], native["ref"], col)
                   for k,col in header["columns"].items()]

    def append(key, value, loc, **extra):
        context.append(dict(**ref(doc, loc), key=key, value=value, basisType="plan",
                            references=references, sourceDigest=doc["digest"], **extra))

    safe_section = " ".join(section["raw"].split())
    # The scope marker is a literal source label, not a verified construction.
    if acceptable(safe_section) and safe_section.isprintable():
        append("Раздел сметы", safe_section, section["ref"])
    append("Работы проекта", native["workName"], native["ref"])
    qty = estimate_grid.scaled_amount(fields["qty"], fields["unit"]) if native["literalQuantity"] else None
    if native["allowance"]:
        notes.append("Количественное значение сметной позиции не перенесено: указан запас, резерв или отходы. Сверьте оригинал.")
    elif qty:
        amount, unit, factor = qty
        normalized = show((amount.normalize(),unit))
        append("Объём", normalized, native["ref"],
               calculation={"rawQuantity":fields["qty"],"rawUnit":fields["unit"],
                            "factor":factor,"normalized":normalized})
    elif not native["literalQuantity"]:
        notes.append("Сметная позиция найдена, но количество или единица не являются буквальной видимой ячейкой; объём не перенесён.")
    else:
        notes.append("Исходное количество или единица сметной позиции не позволяет безопасно вычислить проектный объём.")


_native_verified = OrderedDict()
_native_lock = Lock()


def _verify_native(doc, raw):
    """Re-read private original in bounded parser once per exact proof hash."""
    from .extraction import extract
    from .projects import require
    from fastapi import HTTPException

    proof = doc.get("native_estimate")
    require(proof and proof["policy"] == estimate_grid.POLICY
            and proof["digest"] == doc["digest"] and proof["complete"],
            "Не подтверждена структура исходной сметы.",409)
    key = (doc["digest"], sha256(json.dumps(proof,ensure_ascii=False,sort_keys=True).encode()).hexdigest())
    with _native_lock:
        if key in _native_verified:
            _native_verified.move_to_end(key)
            return
    try:
        parsed = extract(doc["name"], raw)
    except (ValueError, HTTPException) as exc:
        raise HTTPException(409,"Не удалось перепроверить исходную смету.") from exc
    require(parsed.get("native_estimate")==proof,"Изменилась карта источника сметы.",409)
    with _native_lock:
        _native_verified[key]=True
        while len(_native_verified)>128:
            _native_verified.popitem(last=False)


def display_value(item):
    if item.get("sourceType") == "execution":
        return "Строка журнала для сверки: " + item["value"]
    if item.get("sourceType") == "cover":
        return "[ТИТУЛ РД · сверить] " + item["value"] + ("; адрес не подтверждён" if item.get("partialAddress") else "")
    if item.get("sourceType") == "contract":
        if item.get("diagramRole"):
            return "[СХЕМА · "+item["diagramRole"]+"; договор: "+item["formalRole"]+" · сверить] "+item["value"]
        return "[ДОГОВОР · НЕ ПРОВЕРЕНО] " + item["value"]
    prefix = "[ПОРУЧЕНИЕ · НЕ ПОДТВЕРЖДЕНО] " if item["basisType"] == "request" else "[ПРОЕКТ · не факт] "
    return prefix + item["value"]


def _fits(hint, item, metrics):
    # Printed values are clean; check their actual footprint, not UI labels.
    return mapped_provisional.fits(hint, item, metrics)


# Primary task descriptions have a narrow grammatical form. A caption
# about the person who performed the work, subsequent permitted works, or
# a combined works/constructions/networks field is not a work-name caption.
# Do not select a work field merely because the parser tagged it "Работы".
PRIMARY_WORK = re.compile(
    r"(?:наименовани[ея]|вид(?:ы)?|перечень|описание|предмет)\s+"
    r"(?:(?:скрыт\w*|освидетельствуем\w*|контролируем\w*|проектн\w*|"
    r"предусмотренн\w*|заданн\w*|планируем\w*)\s+)?работ(?:ы)?"
    r"(?:\s+(?:по проекту|по поручению|для контроля))?"
)
SECONDARY_WORK = re.compile(
    r"\b(?:последующ\w*|дальнейш\w*|смежн\w*|очередн\w*)\b"
    r"|\bразреш(?:ается|ены)\b.{0,65}\bработ\w*"
)
APPENDIX_TITLE = "ПРИЛОЖЕНИЕ К ЧЕРНОВИКУ · ПОДГОТОВКА, НЕ ПОДТВЕРЖДЕНИЕ ВЫПОЛНЕНИЯ"


def _label_text(label):
    return re.sub(r"^\d{1,2}[.)]\s+", "", norm(label)).strip(" :.,()")


def _section_before(hint, other):
    """A preceding caption in the same physical grid range, not another column."""
    target, prior = hint.get("labelCoordinate", {}), other.get("labelCoordinate", {})
    if "table" in target and "table" in prior and target["table"] == prior["table"]:
        if prior["row"] >= target["row"]:
            return None
        if min(target["column"] + target["span"], prior["column"] + prior["span"]) <= max(
                target["column"], prior["column"]):
            return None
        return prior["row"]
    if target.get("part") == prior.get("part") == "word/document.xml":
        if prior["paragraph"] < target["paragraph"]:
            return prior["paragraph"]
    return None


def _work_name_score(hint, hints):
    label = _label_text(hint["label"])
    if hint.get("sourceRole") == "actual" or SECONDARY_WORK.search(label):
        return 0
    if label not in {"работы", "работа"} and not PRIMARY_WORK.fullmatch(label):
        return 0
    # A preceding secondary-work instruction can qualify an otherwise
    # generic caption. Respect only physical context, never old row values.
    contexts = []
    for other in hints:
        rank = _section_before(hint, other)
        if rank is None:
            continue
        other_label = _label_text(other["label"])
        if SECONDARY_WORK.search(other_label):
            contexts.append((rank, True))
        elif (other.get("canonical") == "Работы"
              and PRIMARY_WORK.fullmatch(other_label)
              and re.search(r"\b(?:скрыт|освидетельствуем|контролируем)\w*", other_label)):
            contexts.append((rank, False))
    if contexts and any(secondary for rank, secondary in contexts
                        if rank == max(i for i, _ in contexts)):
        return 0
    # Explicit work-type caption outranks a bare, generic "Работы". Equal
    # meanings stay ambiguous, even if one cell happens to be wider.
    return 2 if re.search(r"\b(?:скрыт|освидетельствуем|контролируем|проектн|предусмотренн|заданн|планируем)\w*", label) else 1


def _slot(hints, key, fields, earlier):
    options = [h for h in hints if h.get("canonical") == key
               and h.get("confidence") in {"exact", "semantic"}
               and len(h.get("choices", [])) == 1 and h.get("placement") != "label_cell"
               and not h.get("participantRoles") and h.get("outputSlot")]
    if key == "Объём":
        # Never place a design quantity in the unspecified or actual column.
        options = [h for h in options if h["sourceRole"] == "planned"]
    elif key == "Работы":
        scored = [(h, _work_name_score(h, hints)) for h in options]
        best = max((score for _, score in scored), default=0)
        options = [h for h, score in scored if score and score == best]
    else:
        # A printed statement of performance is not a project requirement.
        options = [h for h in options if h["sourceRole"] != "actual"
                   and not re.search(r"\b(?:выполнен\w*|проведен\w*|применен\w*|использован\w*)\b", norm(h["label"]))]
    # Determine semantic uniqueness *before* excluding filled fields. A
    # populated primary field cannot make a less appropriate duplicate safe.
    if len(options) != 1 or fields.get(options[0]["field"]) or options[0]["field"] in earlier:
        return None
    return options[0]


def appendix_lines(plan):
    """Visible in Word, never in an actual field or in Evidence."""
    return plan.get("appendix", [])


def resolve_direct(graph, template, kind, fields, jobs, *, chosen_record=""):
    """Carry an exact user subject into a native typed draft, never into Evidence.

    A direct marker reveals a field name, not the meaning of any nearby
    caption. Only a single explicitly labelled primary work field in the
    main Word body can receive the request; other slots stay blank.
    """
    if (kind not in {"aosr", "act"} or not template or template.get("derivedTable")
            or template.get("derivedOrder") or template.get("formProfile")
            or graph.blocked or graph.conflicts or jobs or chosen_record
            or fields.get("Работы") or template.get("warnings")):
        return {}
    titles = ["АОСР"] if kind == "aosr" else ["Акт монтажа опоры", "Акт"]
    phrases = {phrase for title in titles if (phrase := requested_phrase(graph.query, title))}
    if len(phrases) != 1:
        return {}
    phrase = next(iter(phrases))
    # A joint/alternative list, embedded command, or assertion is not a
    # single unambiguous user work subject for one act.
    if re.search(r"\b(?:и|или|либо|затем|также|плюс|отдельно|составь|подготовь|сделай|укажи|напиши|"
                 r"выполнил\w*|проведен\w*|завершил\w*)\b|[;,/+]", norm(phrase)):
        return {}
    if kind == "act" and not re.search(r"\bопор\w*\b", norm(phrase)):
        # The legacy typed act is specifically a support-installation act.
        return {}
    item = dict(key="Работы", value=phrase, basisType="request", doc="request",
                name="Поручение", ref="Предмет поручения", references=[])
    targets = [slot for slot in template.get("slots", []) if slot.get("key") == "Работы"]
    slots = {}
    if len(targets) == 1:
        target = targets[0]
        # The actual visible source line, not a reviewed alias, proves the
        # slot label. A placeholder in a signature, subsequent-work sentence,
        # header or mixed assertion cannot receive this advisory.
        source_lines = [line["text"] for line in template.get("lines", [])
                        if line.get("ref") == target.get("ref")]
        raw = target.get("raw", "")
        if raw and len(source_lines) == 1 and target.get("part") == "word/document.xml":
            line = norm(source_lines[0]).strip()
            suffix = norm(raw)
            if line.endswith(suffix):
                label = _label_text(line[:-len(suffix)]).strip("–-")
                if label in {"работы", "работа"} or PRIMARY_WORK.fullmatch(label):
                    if not SECONDARY_WORK.search(label):
                        slots["Работы"] = dict(item, value="По поручению: " + phrase,
                                              outputSlot=target, inCell=True)
    # Even when no safe cell exists, all export readers see the same explicit
    # advisory separately. This is not a proof of work or a planned quantity.
    return dict(direct=True, context=[item], slots=slots,
                notes=["Предмет взят из поручения; выполнение работ не подтверждено."],
                appendix=["Предмет поручения: " + phrase,
                          "Фактическое выполнение, объём, даты и подписи не подтверждены поручением."])


def resolve(graph, template, fields, earlier, jobs):
    """Source trace remains useful even for forms without a safe planned cell."""
    if graph.blocked or graph.conflicts or jobs or not template.get("tableDerived"):
        return {}
    title = template["tableDerived"]["title"]
    phrase = requested_phrase(graph.query, title)
    if not phrase:
        return {}
    hints = template["tableDerived"].get("fieldMap", [])
    # This is an explicitly marked user request, never Evidence or a statement
    # that works were carried out. No source may be silently inferred from it.
    context = [{"key": "Работы", "value": phrase, "basisType": "request", "doc": "request",
                "name": "Поручение", "ref": "Предмет поручения", "references": []}]
    result = _candidate(graph, template, mapped_provisional.terms(phrase))
    notes = []
    if result and result[2] is not None:
        _native_context(result[0], result[2], context, notes)
    elif result:
        doc, facts, _ = result
        vals = _pair_values(facts)
        scope = [f for f in facts if f["key"] in SCOPE_KEYS]
        def append(key, value, values):
            references = [_reference(doc, f) for f in scope + [v for v in values if v not in scope]]
            loc = values[0]["ref"]
            context.append(dict(**ref(doc, loc), key=key, value=value, basisType="plan",
                                references=references, sourceDigest=doc["digest"]))
        # One named work row; never mix material from an adjacent table row.
        for key in (*SCOPE_KEYS[1:], *PLAN_KEYS[:-1]):
            if key in vals:
                append(key, vals[key], [f for f in facts if f["key"] == key])
        # The work anchor is retained even if no material or volume was read.
        append("Работы проекта", vals["Работы"], [f for f in facts if f["key"] == "Работы"])
        # If a source explicitly includes procurement allowance, do not strip
        # the note and pass the number off as the design scope. Keep only the
        # exact source as advisory; the allowance remains on the original row.
        # A document-level allowance without a physical row anchor is equally
        # ambiguous. This deliberately declines all its quantities.
        allowance = any(ALLOWANCE.search(line["text"]) for line in doc["lines"])
        if allowance and "Объём" in vals:
            notes.append("Количественное значение не перенесено: указан запас, резерв или отходы. Сверьте расчёт по оригиналу.")
        if "Объём" in vals and "Единица" in vals and not allowance:

            from .evidence import Record
            r = Record(doc, "", {k:[{"value": v}] for k,v in vals.items()})
            qty = volume(r)
            if qty and qty[0].is_finite() and 0 < qty[0] <= 10**12:
                # Canonical units only; avoid ambiguous/unbounded unit strings.
                qty = (qty[0], "т" if qty[1].startswith("тонн") else qty[1])
                if qty[1] in {"м", "м²", "м³", "шт", "кг", "т"}:
                    append("Объём", show(qty), [f for f in facts if f["key"] in {"Объём", "Единица"}])
    else:
        notes.append("Нет однозначной читаемой проектной записи по работе и области поручения; проектные количества и материалы оставлены для проверки.")
    # Real construction acts often arrive without a structured journal or
    # precise design row. Do not make the Word an empty shell: the current
    # project cover can supply a clearly marked, literal preparation header.
    # Formal contractual parties are kept separately if their act roles
    # cannot be established, never silently renamed to match the diagram.
    contract_proof = None
    if not result and mapped_participants.aosr_title(title):
        context.extend(mapped_cover.context(graph, template))
        if graph.company and not mapped_participants.resolve(graph, template, fields, earlier):
            proof = mapped_participants._contract_proof(graph)
            if proof and proof[1] == "pdf-first-raster":
                doc, _, raster, parties = proof
                contract_proof = dict(**ref(doc,raster["headingRef"]), sourceDigest=doc["digest"],
                                      proofKind="pdf-first-raster",proof=raster)
                own=graph.blocks.get(graph.p.get("own"),{})
                own_identity = party_names.exact_identity(own.get("name",""))
                own_role_unique = own.get("kind") == "Генподрядчик" and len([
                    b for b in graph.blocks.values() if b["type"] == "organization" and b["kind"] == own["kind"]
                ])==1
                matched_own=[party for party in parties if own_identity and own_identity in {
                    party_names.exact_identity(alias) for alias in party["companyAliases"]}]
                for party in parties:
                    value = party["displayCompany"]
                    if not mapped_cover.safe(value):
                        continue
                    locations = {row["ref"]:row["text"] for row in doc["lines"]}
                    refs = [dict(**ref(doc, loc), key="Сторона договора", value=locations[loc],
                                 sourceDigest=doc["digest"],sourceState=doc["status"]) for loc in party["refs"]]
                    context.append(dict(**ref(doc,party["refs"][0]),key=party["role"]+" по договору",
                                        value=value,basisType="plan",sourceType="contract",references=refs,
                                        sourceDigest=doc["digest"],formalRole=party["role"],
                                        **({"diagramRole":own["kind"]} if own_role_unique and len(matched_own)==1 and party is matched_own[0] else {})))
                notes.append("Роли по договору и на схеме проекта показаны явно. Не подтверждают назначение участников акта, подпись или полномочия; реквизиты не перенесены.")
    slots = {}
    for item in context:
        if item.get("sourceType") in {"contract","cover"}:
            candidates = [h for h in hints if mapped_cover.allowed_hint(h,item)]
            hint = candidates[0] if len(candidates)==1 else None
            if (hint and not fields.get(hint["field"]) and hint["field"] not in earlier and hint["field"] not in slots
                    and mapped_cover.fits(hint,item["value"],template["tableDerived"].get("fieldFit",{}).get(hint["field"],{}))):
                slots[hint["field"]] = dict(item,valueCoordinate=hint["valueCoordinate"],outputSlot=hint["outputSlot"],inCell=True)
            continue
        hint = _slot(hints, item["key"], fields, earlier)
        if hint and _fits(hint, item, template["tableDerived"].get("fieldFit", {}).get(hint["field"], {})):
            slots[hint["field"]] = dict(item, valueCoordinate=hint["valueCoordinate"],
                                       outputSlot=hint["outputSlot"], inCell=True)
    placed = {(item["key"], item["value"], item["basisType"]) for item in slots.values()}
    appendix = []
    for item in context:
        if (item["key"], item["value"], item["basisType"]) in placed:
            continue
        if item["basisType"] == "request":
            appendix.append("Предмет поручения: " + item["value"])
        else:
            label = item["key"]
            if not item.get("sourceType") and label != "Работы проекта":
                label += " по проекту"
            appendix.append(label + ": " + item["value"]
                            + " · основание: " + (item["name"] if acceptable(item["name"]) else "см. реестр источников")
                            + ", " + item["ref"])
    for item in context:
        calc = item.get("calculation")
        if calc:
            appendix.append("Расчёт проектного количества · не факт: " + calc["rawQuantity"]
                            + " × " + str(calc["factor"]) + " = " + calc["normalized"]
                            + " (исходная единица: " + calc["rawUnit"] + ")")
    if appendix:
        notes.append("Сведения без однозначной безопасной ячейки помещены в отдельное приложение Word, не в фактические поля формы.")
    return {"context": context, "slots": slots, "notes": notes, "appendix": appendix, **({"contractProof":contract_proof} if contract_proof else {})}


def verify(con, p, draft):
    """Re-evaluate the exact scoped plan and recheck original bytes on issue/read."""
    from . import shared_library, table_sample
    from .evidence import Evidence
    from .projects import require

    plan = draft.get("mappedPlan") or {}
    if not plan:
        return
    graph = Evidence(p, draft["query"], draft["activeBlock"], draft["activeCompany"])
    from . import execution_advisory
    proof=plan.get("executionProof")
    if proof:
        require(execution_advisory.verify(con,graph,proof),
                "Исходная запись журнала изменилась. Обновите черновик.",409)
    if plan.get("direct"):
        from .orchestrator import select_form

        selected, _, error, _ = select_form(graph, draft)
        require(not error and selected and selected["id"] == draft["activeTemplate"],
                "Предмет поручения не связан с действующим бланком.", 409)
        fresh = resolve_direct(graph, selected, draft["type"], draft["fields"],
                               graph.jobs(draft["type"]), chosen_record=draft.get("record", ""))
        if proof:
            fresh=execution_advisory.attach(fresh,proof,graph)
        require(plan == fresh, "Предмет поручения или бланк изменились. Обновите черновик.", 409)
        shared_library.source_bytes(con, p, selected)
        return
    selected = next(iter(table_sample.derived_layouts(graph, draft["activeTemplate"])), None)
    require(draft["type"] == "custom" and draft.get("layoutOnly") and selected, "План не связан с бланком.", 409)
    fresh = resolve(graph, selected, draft["fields"], draft.get("mappedProvisionalSuggestions", {}),
                    mapped_fields.jobs_for(graph, draft["title"]))
    if proof:
        fresh=execution_advisory.attach(fresh,proof,graph)
    require(plan == fresh, "Проектное основание изменилось. Обновите черновик.", 409)
    if plan.get("contractProof"):
        letter_addressee.verify(con,p,plan["contractProof"])
    refs = [r for item in plan["context"] for r in item["references"]]
    docs = {d["id"]:d for d in p["docs"]}
    pending, checked, native_checked = {}, set(), set()
    cover_refs = {}
    for value in plan["context"]:
        if value.get("sourceType") == "cover":
            cover_refs.setdefault(value["doc"],[]).extend(value["references"])
    contract_id=plan.get("contractProof",{}).get("doc")
    cover_checked=set()
    for item in refs:
        doc = docs.get(item["doc"])
        require(doc and not doc.get("shared") and doc["revision"] == item["revision"]
                and doc["digest"] == item["sourceDigest"] and doc["status"] == item["sourceState"],
                "Проектный источник изменился.", 409)
        if item.get("proofPolicy") == execution_advisory.POLICY:
            require(proof and item in proof["references"],"Источник журнала не подтверждён",409)
            continue  # Exact native proof was independently re-read above.
        if item.get("proofPolicy") == estimate_grid.POLICY:
            if doc["id"] not in native_checked:
                _verify_native(doc, shared_library.source_bytes(con, p, doc))
                native_checked.add(doc["id"])
        elif doc["id"] == contract_id:
            # First-page raster proof was revalidated above, not a native pair.
            continue
        elif doc["id"] in cover_refs and doc["status"] == "review":
            if doc["id"] not in cover_checked:
                mapped_cover.verify_pending(con,p,doc,cover_refs[doc["id"]])
                cover_checked.add(doc["id"])
        elif doc["status"] == "review":
            pending[(item["doc"], item["ref"], item["key"])] = item
        elif doc["id"] not in checked:
            shared_library.source_bytes(con, p, doc)
            checked.add(doc["id"])
    if pending:
        draft_suggestions.verify_originals(con, p, {"provisionalSuggestions": pending})
