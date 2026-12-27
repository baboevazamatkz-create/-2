"""Bounded read-only plan contract, no model/API calls or state writes.

The caller constructs the FieldSpec and fresh Evidence view AFTER authorization.
A shared projection's document ID is its grant ID. This module grants no access.
"""

import json
import re
import secrets
import time
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .documents import FORMS, KINDS, SCOPES
from .evidence import Evidence, acceptable, norm

MAX_FIELDS = 8
MAX_CANDIDATES = 16
MAX_CITATIONS = 24
MAX_PLAN_BYTES = 16_384
MAX_TICKET_SECONDS = 180
METHOD = "Проверенный план · правила (без языковой модели)"

Handle = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)]
Offset = Annotated[int, Field(strict=True, ge=0, le=600)]
Scope = Literal["project", "organization", "knowledge"]


class ContractError(ValueError):
    """Safe refusal; never include model output or hidden IDs."""


class StaleContext(ContractError):
    """Report 409 and explicitly re-plan; do not silently retry."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class Anchor(StrictModel):
    start: Offset
    end: Offset


class Target(StrictModel):
    field: Handle
    anchors: list[Anchor] = Field(min_length=1, max_length=4)
    evidence: list[Handle] = Field(default_factory=list, max_length=MAX_CANDIDATES)


class PlanV1(StrictModel):
    version: Literal[1]
    operation: Literal["lookup", "compare", "clarify"]
    targets: list[Target] = Field(max_length=MAX_FIELDS)


@dataclass(frozen=True)
class Selector:
    """Trusted exact semantic relation based on a confirmed record field."""
    key: str
    value: str


@dataclass(frozen=True)
class FieldSpec:
    """Server/user-reviewed metadata, NEVER deserialized from model JSON.

    Source kind distinguishes planned quantity from an as-built measurement.
    Selectors specify the same entity, not arbitrary model-provided strings.
    """
    label: str
    key: str
    anchors: tuple[tuple[int, int], ...]
    scopes: tuple[Scope, ...]
    kinds: tuple[str, ...]
    selectors: tuple[Selector, ...] = ()
    value_type: Literal["text", "quantity"] = "text"
    unit_key: str = "Единица"


@dataclass(frozen=True)
class Candidate:
    handle: str
    value: str
    unit: str | None
    citations_json: str

    @property
    def citations(self):
        return json.loads(self.citations_json)

    def identity(self):
        return [self.value, self.unit, self.citations_json]


@dataclass(frozen=True)
class Group:
    handle: str
    spec: FieldSpec
    candidates: tuple[Candidate, ...]


@dataclass(frozen=True)
class Catalogue:
    """Ephemeral server object. Never accept or serialize it as client input."""
    principal: str
    project: str
    query: str
    access_epoch: str
    fingerprint: str
    expires: float
    groups: tuple[Group, ...]
    issues: tuple[str, ...]

    def public(self):
        # Planner sees only authorized opaque handles, not originals/values/IDs.
        return {
            "version": 1,
            "operations": ["lookup", "compare", "clarify"],
            "fields": [
                {
                    "field": g.handle,
                    "label": g.spec.label,
                    "valueType": g.spec.value_type,
                    "anchors": [{"start": a, "end": b} for a, b in g.spec.anchors],
                    "evidence": [
                        {"handle": c.handle, "scope": c.citations[0]["scope"],
                         "kind": c.citations[0]["kind"]}
                        for c in g.candidates
                    ],
                }
                for g in self.groups
            ],
        }


def fail(condition, message):
    if not condition:
        raise ContractError(message)


def validate_anchors(query, anchors):
    fail(1 <= len(anchors) <= 4, "Недопустимое число ссылок на поручение.")
    for start, end in anchors:
        fail(
            type(start) is int and type(end) is int and 0 <= start < end <= len(query)
            and end - start <= 200 and bool(query[start:end].strip()),
            "Недопустимые границы текста поручения.",
        )
    fail(len(set(anchors)) == len(anchors), "Повторяющиеся ссылки на поручение.")


def validate_spec(query, spec):
    fail(
        isinstance(spec, FieldSpec)
        and type(spec.label) is str and 0 < len(spec.label.strip()) <= 100
        and type(spec.key) is str and 0 < len(spec.key.strip()) <= 100
        and 1 <= len(spec.scopes) <= 3 and set(spec.scopes) <= set(SCOPES)
        and 1 <= len(spec.kinds) <= 8 and set(spec.kinds) <= set(KINDS) - FORMS - {"archive"}
        and len(spec.selectors) <= 8 and spec.value_type in ("text", "quantity"),
        "Недопустимая спецификация поля.",
    )
    if spec.value_type == "quantity":
        fail(bool(spec.selectors) and type(spec.unit_key) is str
             and 0 < len(spec.unit_key.strip()) <= 100 and spec.unit_key != spec.key,
             "Для объёма нужны определённая сущность и отдельная единица.")
    for selector in spec.selectors:
        fail(isinstance(selector, Selector) and bool(selector.key.strip())
             and len(selector.key) <= 100 and bool(selector.value.strip())
             and len(selector.value) <= 200, "Недопустимая связь с сущностью.")
    validate_anchors(query, spec.anchors)


def as_number(value):
    raw = value.replace("\xa0", " ")
    if not re.fullmatch(
        r"(?:0|[1-9][0-9]{0,11}|[1-9][0-9]{0,2}(?: [0-9]{3}){1,3})(?:[.,][0-9]{1,8})?",
        raw,
    ):
        return None
    return Decimal(raw.replace(" ", "").replace(",", "."))


def citation(project, row, fact):
    d = row.doc
    fail(
        fact.get("doc") == d["id"] and fact.get("revision") == d["revision"]
        and fact.get("scope") == d["scope"] and fact.get("kind") == d["kind"]
        and fact.get("effective") == "confirmed" and bool(fact.get("id"))
        and bool(fact.get("ref")) and type(fact.get("original")) is bool
        and isinstance(d.get("digest"), str) and bool(re.fullmatch("[0-9a-f]{64}", d["digest"])),
        "Источник не содержит проверяемого происхождения.",
    )
    result = dict(
        project=project, doc=d["id"], revision=d["revision"], digest=d["digest"],
        name=d["name"], scope=d["scope"], kind=d["kind"], fact=fact["id"],
        record=row.id, ref=fact["ref"], key=fact["key"], value=fact["value"],
        original=fact["original"], confidence=fact.get("confidence"),
    )
    if d.get("shared"):
        # Do not emit the private original's project/document identifiers.
        fail(d.get("libraryRevision") == d["revision"],
             "Редакция общего источника не совпадает с разрешением.")
        result.update(shared=True, grant=d["id"], libraryRevision=d["libraryRevision"])
    return result


def stable(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot(graph: Evidence, query, specs):
    fail(isinstance(graph, Evidence) and query == graph.query
         and isinstance(query, str) and 1 <= len(query.strip()) <= 600,
         "Поручение не совпадает с проверенным контекстом.")
    fail(not graph.blocked and not graph.conflicts,
         "Область или основания неоднозначны. Уточните контекст.")
    fail(1 <= len(specs) <= MAX_FIELDS, "Недопустимое число полей.")
    fail(len(set(specs)) == len(specs), "Повторяющиеся спецификации полей.")
    pid = graph.p["id"]
    docs = {d["id"]: d for d in graph.docs}
    manifest = sorted(
        (d["id"], d["revision"], d["digest"], d["scope"], d["kind"],
         tuple(sorted(d["blocks"])), bool(d.get("shared")), d.get("libraryRevision", ""))
        for d in docs.values()
    )
    groups = []
    for spec in specs:
        validate_spec(query, spec)
        candidates = []
        for row in graph.rows(*spec.kinds):
            d = row.doc
            if (
                d["id"] not in docs or docs[d["id"]]["revision"] != d["revision"]
                or d["scope"] not in spec.scopes or d.get("status") != "confirmed"
                or not row.valid()
                or any(norm(row.one(s.key)) != norm(s.value) for s in spec.selectors)
            ):
                continue
            opts = row.get(spec.key)
            units = row.get(spec.unit_key) if spec.value_type == "quantity" else []
            # A row missing its unit cannot silently fall out of a comparison.
            for f in opts:
                fail(isinstance(f.get("value"), str) and 0 < len(f["value"]) <= 4000
                     and acceptable(f["value"]), "Непригодное подтверждённое значение.")
                for unit in units or [None]:
                    refs = [citation(pid, row, f)]
                    if unit is not None:
                        refs.append(citation(pid, row, unit))
                    for selector in spec.selectors:
                        refs.extend(citation(pid, row, x) for x in row.get(selector.key))
                    refs = list({stable(x): x for x in refs}.values())
                    fail(len(refs) <= MAX_CITATIONS,
                         "Слишком много оснований одной позиции. Уточните сущность.")
                    candidates.append(Candidate("", f["value"], unit["value"] if unit else None,
                                                stable(refs)))
                    fail(len(candidates) <= MAX_CANDIDATES,
                         "Слишком много подтверждённых вариантов. Уточните поле или сущность.")
        groups.append(tuple(sorted(candidates, key=lambda c: stable(c.identity()))))
    issues = tuple(graph.issues)
    digest = sha256(stable([
        pid, graph.p["version"], graph.site, graph.company, manifest, issues,
        [[c.identity() for c in group] for group in groups],
    ]).encode()).hexdigest()
    return tuple(groups), issues, digest


def prepare(graph: Evidence, *, principal: str, query: str,
            specs: tuple[FieldSpec, ...], access_epoch: str = ""):
    """Fresh authorized Evidence from caller. No DB/model/network writes here."""
    fail(type(principal) is str and bool(principal), "Не проверена сессия.")
    fail(type(access_epoch) is str and len(access_epoch) <= 256, "Не проверена версия прав.")
    values, issues, fingerprint = snapshot(graph, query, specs)
    return Catalogue(
        principal, graph.p["id"], query, access_epoch, fingerprint,
        time.monotonic() + MAX_TICKET_SECONDS,
        tuple(Group(secrets.token_hex(16), spec, tuple(
            Candidate(secrets.token_hex(16), c.value, c.unit, c.citations_json)
            for c in candidates
        )) for spec, candidates in zip(specs, values)),
        issues,
    )


def parse_plan(raw):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            fail(key not in result, "Повторяющееся поле плана.")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ContractError("Недопустимое числовое значение плана.")

    fail(type(raw) is str, "Недопустимый формат плана.")
    try:
        fail(len(raw.encode("utf-8")) <= MAX_PLAN_BYTES, "Недопустимый размер плана.")
        value = json.loads(raw, object_pairs_hook=unique_keys, parse_constant=invalid_constant)
        fail(isinstance(value, dict) and type(value.get("version")) is int,
             "Неизвестная версия плана.")
        return PlanV1.model_validate(value)
    except (ValueError, ValidationError, RecursionError) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ContractError("План не соответствует разрешённому контракту.") from None


def validate_plan(plan, catalogue):
    groups = {g.handle: g for g in catalogue.groups}
    expected = {"lookup": range(1, MAX_FIELDS + 1), "compare": (2,), "clarify": (0,)}
    fail(len(plan.targets) in expected[plan.operation], "Недопустимое число целей операции.")
    fail(len({t.field for t in plan.targets}) == len(plan.targets), "Повторяющиеся цели.")
    if plan.operation != "clarify":
        fail(
            tuple(t.field for t in plan.targets) == tuple(g.handle for g in catalogue.groups),
            "Цели плана неполны или изменён утверждённый порядок.",
        )
    result = []
    for target in plan.targets:
        group = groups.get(target.field)
        fail(group is not None, "Недоступное поле плана.")
        anchors = tuple((a.start, a.end) for a in target.anchors)
        validate_anchors(catalogue.query, anchors)
        fail(anchors == group.spec.anchors, "Ссылка на текст не соответствует утверждённому полю.")
        handles = {c.handle for c in group.candidates}
        fail(len(set(target.evidence)) == len(target.evidence)
             and (not target.evidence or set(target.evidence) == handles),
             "Неполный или недоступный набор доказательств.")
        result.append(group)
    if plan.operation == "compare":
        left, right = (g.spec for g in result)
        fail(
            left.value_type == right.value_type == "quantity"
            and left.key == right.key and left.unit_key == right.unit_key
            and tuple(sorted((s.key, norm(s.value)) for s in left.selectors))
            == tuple(sorted((s.key, norm(s.value)) for s in right.selectors))
            and not set(left.kinds) & set(right.kinds),
            "Сравнение допустимо только для совместимых значений одной сущности из разных видов оснований.",
        )
    return result


def resolve(group):
    sources = {stable(ref): ref for c in group.candidates for ref in c.citations}
    out = dict(label=group.spec.label, status="missing", value=None, unit=None,
               sources=list(sources.values()))
    if not group.candidates:
        return out
    if group.spec.value_type == "quantity":
        values = {(as_number(c.value), norm(c.unit) if c.unit else None) for c in group.candidates}
        if len(values) != 1:
            out["status"] = "conflicting"
            return out
        number, unit = next(iter(values))
        if number is None or unit is None or not unit.strip():
            out["status"] = "unusable"
            return out
        out.update(status="filled", value=format(number, "f"), unit=unit)
    else:
        values = {norm(c.value) for c in group.candidates}
        if len(values) != 1:
            out["status"] = "conflicting"
            return out
        out.update(status="filled", value=group.candidates[0].value)
    return out


def execute(catalogue, raw, *, fresh_graph: Evidence, principal: str, access_epoch: str = ""):
    """Revalidate live authorized state and execute read-only in caller transaction.

    Never pass an old graph or client-supplied Catalogue. No actual LLM or HTTP
    route is wired in this S1 contract.
    """
    if (principal != catalogue.principal or access_epoch != catalogue.access_epoch
        or fresh_graph.p["id"] != catalogue.project or time.monotonic() > catalogue.expires):
        raise StaleContext("План устарел или недоступен. Повторно проверьте контекст.")
    try:
        _, _, fingerprint = snapshot(
            fresh_graph, catalogue.query, tuple(g.spec for g in catalogue.groups)
        )
    except ContractError:
        raise StaleContext("Основания плана изменились. Перепроверьте контекст.") from None
    if fingerprint != catalogue.fingerprint:
        raise StaleContext("Основания плана изменились. Перепроверьте контекст.")
    plan = parse_plan(raw)
    fields = [resolve(g) for g in validate_plan(plan, catalogue)]
    result = dict(method=METHOD, operation=plan.operation, fields=fields,
                  issues=list(catalogue.issues), comparison=None)
    if plan.operation == "clarify":
        result["status"] = "clarify"
        return result
    if plan.operation == "compare":
        left, right = fields
        if left["status"] == right["status"] == "filled" and left["unit"] == right["unit"]:
            diff = Decimal(right["value"]) - Decimal(left["value"])
            result["comparison"] = dict(
                left=left["label"], right=right["label"], direction="right_minus_left",
                difference=format(diff, "f"), unit=left["unit"],
            )
        else:
            result["status"] = "incomplete"
            return result
    result["status"] = "resolved" if all(f["status"] == "filled" for f in fields) else "incomplete"
    return result
