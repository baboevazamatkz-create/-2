"""Explicitly approved evidence semantics for an immutable custom DOCX edition.

No model guesses, no new document type, no signing or submission. Existing legacy
forms without a profile are handled by the legacy custom path.
"""

import io
import json
import zipfile
from hashlib import sha256
from typing import Literal

from pydantic import Field

from . import forms, matching
from .documents import confirmed
from .evidence import current_document, norm
from .extraction import ALIASES
from .projects import Model, find, now, require, uid

ROLE = Literal["planned", "actual", "normative", "contract_party", "contract_total", "organization", "manual"]
PURPOSE = Literal["planned", "actual", "normative", "mixed", "general"]
ENTITY_KEYS = {"Работы", "Материал", "Конструкция", "Участок", "Опора", "Фундамент", "Партия"}
PARTIES = {"Договор", "Объект", "Генподрядчик", "Заказчик", "Застройщик", "Технический заказчик",
           "Проектировщик", "Подрядчик", "Субподрядчик", "Поставщик"}
WORK_KEYS = ENTITY_KEYS | {"Объём", "Единица", "Оси", "Отметка"}
ROLE_SOURCES = {
    "planned": ("project", {"estimate", "design", "schedule"}),
    "actual": ("project", {"journal", "protocol", "scheme"}),
    "normative": ("knowledge", {"standard"}),
    "contract_party": ("project", {"contract"}),
    "contract_total": ("project", {"contract"}),
    "organization": ("organization", {"card"}),
}
ANCHOR_ROLES = {"planned", "actual", "normative"}


class Anchor(Model):
    role: Literal["planned", "actual", "normative"]
    scope: Literal["project", "knowledge"]
    kind: str = Field(min_length=1, max_length=40)
    key: str = Field(min_length=1, max_length=100)


class SlotRule(Model):
    slot: str = Field(min_length=1, max_length=160)
    role: ROLE
    scope: Literal["project", "organization", "knowledge"] | None = None
    kind: str | None = Field(default=None, max_length=40)


class Approval(Model):
    version: str = Field(min_length=1, max_length=64)
    projectVersion: int = Field(ge=0)
    purpose: PURPOSE
    anchor: Anchor
    slots: list[SlotRule] = Field(min_length=1, max_length=250)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def source_ok(role, scope, kind):
    return role in ROLE_SOURCES and scope == ROLE_SOURCES[role][0] and kind in ROLE_SOURCES[role][1]


def field_ok(key, role, kind):
    if role == "manual":
        return True
    if role == "planned":
        return key in WORK_KEYS | {"Чертёж", "Редакция", "Лист"} or (
            kind == "estimate" and key in {"Сумма", "Цена за единицу"}
        )
    if role == "actual":
        return key in WORK_KEYS | {"Дата работ", "Партия", "Протокол", "Исполнительная схема"}
    if role == "normative":
        return key == "Требуется"
    if role == "contract_party":
        return key in PARTIES
    if role == "contract_total":
        return key == "Сумма"
    if role == "organization":
        return key in PARTIES - {"Договор", "Объект"} | {"Контакты", "Реквизиты"}
    return False


def coordinates(slots):
    return [{k: s[k] for k in ("id", "part", "paragraph", "start", "raw", "label", "ref", "key")}
            for s in slots]


def slot_digest(slots):
    return sha256(canonical(coordinates(slots)).encode()).hexdigest()


def valid_label(label):
    return isinstance(label, str) and 0 < len(label) <= 100 and label.isprintable() and not any(
        c in label for c in "{}[]⟦⟧"
    )


def approve(p, key, data, raw):
    doc = find(p["docs"], key)
    require(p["version"] == data.projectVersion and doc["revision"] == data.version,
            "Проект или форма изменились. Откройте новую редакцию.", 409)
    require(doc["kind"] == "custom_form" and doc["name"].lower().endswith(".docx")
            and any(d["id"] == key for d in confirmed(p)) and current_document(p["id"], doc),
            "Нужен действующий подтверждённый нестандартный бланк DOCX.", 409)
    require(sha256(raw).hexdigest() == doc["digest"], "Оригинал формы изменён.", 409)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            forms.verify_passive(z)
        _, actual_slots = forms.inspect_word(raw, ALIASES)
    except (ValueError, zipfile.BadZipFile):
        require(False, "Оригинал формы не прошёл проверку.", 409)
    stored = doc.get("slots", [])
    # Compare physical coordinates, not the reviewed semantic key.
    stored_physical = [{k: v for k, v in s.items() if k != "key"} for s in coordinates(stored)]
    actual_physical = [{k: v for k, v in s.items() if k != "key"} for s in coordinates(actual_slots)]
    require(stored and stored_physical == actual_physical,
            "Карта мест заполнения не совпадает с оригиналом.", 409)
    anchor = data.anchor
    require(source_ok(anchor.role, anchor.scope, anchor.kind)
            and anchor.key in ENTITY_KEYS, "Недопустимое основание выбора сущности.")
    if data.purpose in ANCHOR_ROLES:
        require(data.purpose == anchor.role, "Назначение формы не совпадает с основанием.")
    rules = {rule.slot: rule for rule in data.slots}
    require(len(rules) == len(data.slots) and set(rules) == {s["id"] for s in stored},
            "Подтвердите назначение всех мест заполнения формы.")
    fields, effective = {}, []
    for slot in stored:
        r = rules[slot["id"]]
        key = slot["key"] or slot["label"]
        require(valid_label(key) and key not in {"Текст письма", "Текст предложения"},
                "Неподдерживаемая метка поля.")
        require(bool(slot["key"]) or r.role == "manual", "Неизвестную метку оставьте для ручного заполнения.")
        if r.role == "manual":
            require(r.scope is None and r.kind is None, "Ручное поле не имеет автоматического источника.")
        else:
            require(source_ok(r.role, r.scope, r.kind) and field_ok(key, r.role, r.kind),
                    "Вид источника или смысл поля не соответствует назначению.")
        if data.purpose in ANCHOR_ROLES and r.role in ANCHOR_ROLES:
            require(r.role == data.purpose or r.role == "normative",
                    "Проектное и фактическое значения относятся к разным назначениям формы.")
        signature = {"role": r.role, "scope": r.scope, "kind": r.kind}
        require(key not in fields or fields[key] == signature,
                "Одинаковые смысловые поля не могут иметь разные источники. Разделите форму.")
        fields[key] = signature
        effective.append({**slot, "key": key})
    if "Объём" in fields and fields["Объём"]["role"] != "manual":
        require(fields.get("Единица") == fields["Объём"],
                "Для объёма подтвердите единицу измерения из того же вида источника.")
    require(len(doc.get("history", [])) < 100, "Достигнут лимит исправлений.")
    old = {k: doc[k] for k in ("revision", "status", "checked", "reviewer", "facts", "slots", "formProfile") if k in doc}
    doc.setdefault("history", []).append(old)
    revision = uid()
    doc["revision"] = revision
    doc["formProfile"] = dict(
        revision=revision, digest=doc["digest"], slotDigest=slot_digest(stored),
        purpose=data.purpose, anchor=anchor.model_dump(), fields=fields,
        slotKeys={s["id"]: s["key"] for s in effective}, approved=now(),
    )
    return doc["formProfile"]


def profile_for(doc):
    """Resolve server-approved metadata only; a stale profile must not fall back."""
    profile = doc.get("formProfile")
    if not profile:
        return None
    native_revision = doc.get("sourceRevision") if doc.get("shared") else doc["revision"]
    try:
        if (profile["revision"] != native_revision or profile["digest"] != doc["digest"]
                or profile["slotDigest"] != slot_digest(doc["slots"])):
            return None
        if set(profile["slotKeys"]) != {s["id"] for s in doc["slots"]}:
            return None
        if set(profile["fields"]) != set(profile["slotKeys"].values()):
            return None
        anchor = profile["anchor"]
        if (anchor["role"] not in ANCHOR_ROLES or anchor["key"] not in ENTITY_KEYS
                or not source_ok(anchor["role"], anchor["scope"], anchor["kind"])
                or profile["purpose"] not in ANCHOR_ROLES | {"general", "mixed"}):
            return None
        for key, rule in profile["fields"].items():
            if not valid_label(key):
                return None
            role, scope, kind = rule["role"], rule["scope"], rule["kind"]
            if role == "manual":
                if scope is not None or kind is not None:
                    return None
            elif not source_ok(role, scope, kind) or not field_ok(key, role, kind):
                return None
        return profile
    except (KeyError, TypeError):
        return None


def effective_slots(doc):
    profile = profile_for(doc)
    if profile is None:
        return None
    return [{**s, "key": profile["slotKeys"][s["id"]]} for s in doc["slots"]]


def resolve(graph, doc, order, title):
    profile = profile_for(doc)
    if not profile:
        return [], None, {}, [], "Профиль формы устарел. Подтвердите назначение этой редакции."
    anchor = profile["anchor"]
    wanted = matching.work_terms(graph.query) - matching.terms(title)
    if graph.site:
        wanted -= matching.terms(graph.blocks[graph.site]["name"])
    jobs = [r for r in graph.rows(anchor["kind"])
            if r.doc["scope"] == anchor["scope"] and r.valid() and r.one(anchor["key"])
            and wanted and wanted <= matching.terms(r.one(anchor["key"]))]
    selected = order["record"] or (jobs[0].id if len(jobs) == 1 else "")
    job = next((r for r in jobs if r.id == selected), None)
    if not job:
        return jobs, None, {}, [], "Уточните подходящую подтверждённую запись согласно назначению формы."
    entity = norm(job.one(anchor["key"]))
    opts = {}
    evidence = [dict(f, record=job.id) for f in job.get(anchor["key"])]
    for key, rule in profile["fields"].items():
        role, scope, kind = rule["role"], rule["scope"], rule["kind"]
        rows = []
        if role == "manual":
            opts[key] = []
            continue
        if role == "contract_party":
            values = graph.contractual(key)
            opts[key] = [f for f in values if f["scope"] == scope and f["kind"] == kind]
            continue
        if role == "contract_total":
            # A work amount is never a contract total. An unreviewed or applicable
            # amendment with a sum makes this deliberately conservative.
            if len(graph.contract_ids) == 1 and not graph.pending and not graph.amendments:
                rows = [r for r in graph.contracts if not r.group and not r.one("Работы")]
        elif role == "organization":
            own = graph.p.get("own") or graph.company
            rows = [r for r in graph.rows(kind) if own and own in r.doc["blocks"]]
        else:
            rows = [r for r in graph.rows(kind) if norm(r.one(anchor["key"])) == entity]
        values = []
        for row in rows:
            if row.doc["scope"] != scope or row.doc["kind"] != kind or not row.valid():
                continue
            if key == "Объём" and not row.one("Единица"):
                # No inferred unit and no silent choice of a different row.
                if row.get(key):
                    graph.conflicts.append("Нет однозначной единицы объёма в подтверждённой записи.")
                continue
            for f in row.get(key):
                # Facts may be inherited from a common header. Their original
                # fact ID alone cannot prove which physical record was used.
                values.append(dict(f, record=row.id))
                evidence.extend(dict(x, record=row.id) for x in row.get(anchor["key"]))
                if key == "Объём":
                    evidence.extend(dict(x, record=row.id) for x in row.get("Единица"))
        opts[key] = values
    refs = list({canonical(f): f for f in evidence}.values())
    return jobs, job, opts, refs, ""


def enforce_volume_pair(profile, fields, values, order, graph, job):
    """A profiled automatic quantity and its unit are one evidence relation.

    A UI-selected fact ID does not authorize suppressing conflicts. Both
    candidates must be from the same authorized document, revision and row.
    No unit conversion, independent winner selection or guessed record.
    """
    if not profile or not {"Объём", "Единица"} <= profile["fields"].keys():
        return
    volume, unit = "Объём", "Единица"

    def blank(conflict=False):
        fields[volume] = fields[unit] = None
        if conflict:
            graph.conflicts.append(
                "Объём и единица измерения должны быть подтверждены одной записью "
                "одного документа и редакции. Уточните основания."
            )

    if any(profile["fields"][key]["role"] == "manual" for key in (volume, unit)):
        blank()
        return
    if not fields.get(volume) or not fields.get(unit):
        # Completely absent data remains a visible partial-draft gap; conflicting
        # or half-present data cannot be completed from an unrelated record.
        blank(bool(values.get(volume) or values.get(unit)))
        return

    def paired_candidates(key):
        selected = order["selections"].get(key)
        result = {}
        for f in values.get(key, []):
            if selected and f.get("id") != selected:
                continue
            doc, revision, record = (f.get(k) for k in ("doc", "revision", "record"))
            if not (doc and revision and record and record.startswith(doc + ":")):
                continue
            result.setdefault((doc, revision, record), []).append(f)
        return result

    left, right = paired_candidates(volume), paired_candidates(unit)
    shared = left.keys() & right.keys()
    if not shared:
        blank(True)
        return
    # A specifically selected anchor can resolve identical corroborating rows;
    # it cannot hide conflicting values or override an explicit mixed selection.
    anchored = [key for key in shared if job and key[2] == job.id]
    if len(anchored) == 1:
        chosen = anchored[0]
    elif len(shared) == 1:
        chosen = next(iter(shared))
    else:
        blank(True)
        return
    fields[volume] = left[chosen][0]
    fields[unit] = right[chosen][0]
