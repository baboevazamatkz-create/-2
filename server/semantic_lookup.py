"""Limited natural-question field recognition -> verified S1 read-only plan.
No language model, network or external provider. Documents are data only.
"""

import json
import re
from dataclasses import dataclass
from typing import Protocol

from . import local_intent, matching, planner
from .documents import FORMS
from .evidence import norm
from .extraction import ALIASES

METHOD = "Локальный проверяемый план · ограниченные правила, без языковой модели"
# Evidence roles rather than sample names or work-specific examples.
POLICIES = {
    "Требуется": (("knowledge",), ("standard",)),
    "Поставщик": (("project",), ("contract", "subcontract", "estimate", "record")),
    "Сертификат": (("project", "organization"), ("certificate",)),
    "Протокол": (("project", "organization"), ("protocol",)),
    "Партия": (("project",), ("journal",)),
    "Дата работ": (("project",), ("journal", "scheme", "protocol")),
    "Чертёж": (("project",), ("design",)),
    "Лист": (("project",), ("design",)),
    "Редакция": (("project",), ("design",)),
    "Исполнительная схема": (("project",), ("scheme",)),
}
SOURCE_DEPENDENT = {
    "Объём",
    "Материал",
    "Участок",
    "Оси",
    "Отметка",
    "Конструкция",
    "Опора",
    "Фундамент",
    "Единица",
}
# Legally/chronologically specialized fields remain in the legacy engine.
LEGACY_FIELDS = {
    "Сумма",
    "Цена за единицу",
    "Аванс",
    "Период",
    "Договор",
    "Дата",
    "Действует с",
    "Действует до",
    "Полномочия",
    "Приказ",
    "Подписант",
    "ФИО",
    "Должность",
    "Реквизиты",
    "Контакты",
    "Адресат",
    "Генподрядчик",
    "Заказчик",
    "Застройщик",
    "Проектировщик",
    "Технический заказчик",
    "Подрядчик",
    "Субподрядчик",
    "Текст предложения",
    "Текст письма",
    "Новый срок",
    "Дополнительные работы",
    "Основание",
    "Статус",
    "Объект",
    "Работы",
}
ENTITY_KEYS = (
    "Работы",
    "Материал",
    "Конструкция",
    "Участок",
    "Партия",
    "Поставщик",
    "Договор",
    "Опора",
    "Фундамент",
)
EXTRA_ALIASES = {
    "требование": "Требуется",
    "требования": "Требуется",
    "что требуется": "Требуется",
    "что проверить": "Требуется",
    "паспорт": "Сертификат",
}
SOURCE_PATTERNS = (
    (
        "design",
        ("project",),
        r"\b(?:проектн\w*|по черт[её]жу|из черт[её]жа|по рабочей документации|в рабочей документации)\b",
    ),
    (
        "journal",
        ("project",),
        r"\b(?:фактическ\w*|выполненн\w*|по журналу|в журнале|из журнала)\b",
    ),
    ("estimate", ("project",), r"\b(?:сметн\w*|по смете|в смете|из сметы)\b"),
    (
        "standard",
        ("knowledge",),
        r"\b(?:по регламенту|из регламента|в регламенте|по нормативу|из норматива|из базы знаний)\b",
    ),
    (
        "certificate",
        ("project", "organization"),
        r"\b(?:по сертификату|из сертификата|в сертификате)\b",
    ),
    (
        "protocol",
        ("project", "organization"),
        r"\b(?:по протоколу|из протокола|в протоколе)\b",
    ),
    ("contract", ("project",), r"\b(?:по договору|из договора|в договоре)\b"),
)
COMPARE = re.compile(
    r"\b(?:сравни\w*|сопостав\w*|разниц\w*|отлича\w*|расхожд\w*|расходя\w*)\b", re.I
)
CONTROL = matching.terms(
    "какой какая какое какие каков какова кто что чем когда где сколько как на сколько "
    "укажи покажи найди подскажи назови скажи уточни проверь сравни сопоставь разница "
    "отличается отличаются расхождение расходятся по в из на для у о и или между "
    "указан указана указано указаны предусмотрен предусмотрена предусмотрено подтвержден "
    "подтверждено необходим нужна нужно требуется имеется есть сведения документ "
    "проект объекта объекте работа работам виду работ всего фактический проектный "
    "пожалуйста нужно требуется проверьте величина значение должен должна должны "
)
ALIASES_ALL = {**ALIASES, **EXTRA_ALIASES}

# A validated model may identify only the modal predicate of a requirement
# question. Expand that exact predicate to its contiguous initial inquiry
# cue; leave any party, work, material or source identifier in entity matching.
_REQUIREMENT_CUE = re.compile(
    r"^[ ]*(?:а[ ]+)?каким(?:[ ]+именно)?[ ]+"
    r"(?:(?:обязательным|нормативным|техническим|установленным|действующим)[ ]+)?"
    r"(?:условиям|требованиям|нормам|критериям|правилам)[ ]+"
    r"(?P<predicate>долж(?:ен|на|но|ны)[ ]+соответствовать)\b",
    re.IGNORECASE,
)



@dataclass(frozen=True)
class Hint:
    kind: str
    scopes: tuple[str, ...]
    anchor: tuple[int, int]


@dataclass(frozen=True)
class Mention:
    key: str
    anchor: tuple[int, int]


def complete_model_cue(query, mention, hints):
    """Keep exact model anchoring; absorb only a proven initial inquiry cue."""
    if mention.key != "Требуется":
        return mention
    match = _REQUIREMENT_CUE.match(query)
    if (match and match.span("predicate") == mention.anchor
            and not any(overlaps(match.span(), hint.anchor) for hint in hints)):
        return Mention(mention.key, match.span())
    return mention


class LocalPlanner(Protocol):
    """Optional future adapter interface; no actual model is wired."""

    def plan(self, query: str, public: dict, operation: str) -> str: ...


class RulePlanner:
    def plan(self, query: str, public: dict, operation: str) -> str:
        return json.dumps(
            {
                "version": 1,
                "operation": operation,
                "targets": [
                    {"field": f["field"], "anchors": f["anchors"], "evidence": []}
                    for f in public["fields"]
                ]
                if operation != "clarify"
                else [],
            }
        )


def folded(token):
    return next(iter(matching.terms(token)), norm(token))


def source_hints(query):
    return [
        Hint(kind, scopes, found.span())
        for kind, scopes, pattern in SOURCE_PATTERNS
        for found in re.finditer(pattern, query, flags=re.I)
    ]


def overlaps(a, b):
    return a[0] < b[1] and b[0] < a[1]


# Natural role questions with a bounded introductory phrase. Cover the
# generic object of the supplying verb, but never consume the work/material
# after the explicit relation delimiter. Exact existing entity and source
# policies still decide the answer; this is a routing hint, not a fact.
SUPPLIER_PREFIX = re.compile(
    r"^\s*(?:кто|какая\s+(?:организация|компания|фирма))\s+"
    r"(?:поставлял[аи]?|поставил[аи]?|доставлял[аи]?|доставил[аи]?|снабжал[аи]?|снабдил[аи]?|обеспечивал[аи]?)"
    r"(?:\s+(?:материал\w*|детал\w*|комплектующ\w*|оборудован\w*|издели\w*|ресурс\w*))?"
    r"(?=\s+(?:для|на|по)\s+)",re.I)
SUPPLIER_PASSIVE = re.compile(
    r"^\s*кем\s+(?:поставлены|поставлялись|доставлены|доставлялись)\s+"
    r"(?:материал\w*|детал\w*|комплектующ\w*|оборудован\w*|издели\w*|ресурс\w*)"
    r"(?=\s+(?:для|на|по)\s+)",re.I)


def natural_mentions(query, hints):
    for pattern in (SUPPLIER_PREFIX,SUPPLIER_PASSIVE):
        m=pattern.match(query)
        if m and not any(overlaps(m.span(),h.anchor) for h in hints):
            # "Обеспечивал" alone can mean supervision or personnel, not supply.
            if re.search(r"\bобеспечива",m[0],re.I) and not re.search(
                    r"\b(?:материал\w*|детал\w*|комплектующ\w*|оборудован\w*|издели\w*|ресурс\w*)",m[0],re.I):
                continue
            return [Mention("Поставщик",m.span())]
    return []


def mentions(query, hints):
    words = list(matching.WORD.finditer(query))
    folded_words = [folded(w[0]) for w in words]
    aliases = [
        (tuple(folded(w[0]) for w in matching.WORD.finditer(label)), key)
        for label, key in ALIASES_ALL.items()
        if key not in LEGACY_FIELDS
    ]
    aliases.sort(key=lambda item: -len(item[0]))
    result = []
    at = 0
    while at < len(words):
        matches = []
        for pattern, key in aliases:
            end = at + len(pattern)
            if pattern and tuple(folded_words[at:end]) == pattern:
                anchor = (words[at].start(), words[end - 1].end())
                if not any(overlaps(anchor, h.anchor) for h in hints):
                    matches.append((len(pattern), key, anchor))
        if not matches:
            at += 1
            continue
        n = matches[0][0]
        best = {(key, anchor) for size, key, anchor in matches if size == n}
        if len(best) != 1:
            return []
        key, anchor = next(iter(best))
        result.append(Mention(key, anchor))
        at += n
    natural=natural_mentions(query,hints)
    if natural:
        result=[m for m in result if not any(overlaps(m.anchor,n.anchor) for n in natural)]
        result=natural+result
    return result


def desired_entity(graph, mentioned_fields, hints):
    covered = [m.anchor for m in mentioned_fields] + [h.anchor for h in hints]
    words = [
        w[0]
        for w in matching.WORD.finditer(graph.query)
        if not any(overlaps(w.span(), a) for a in covered)
    ]
    wanted = matching.terms(" ".join(words)) - CONTROL
    for key in (graph.site, graph.company):
        if key and key in graph.blocks:
            wanted -= matching.terms(graph.blocks[key]["name"])
    if not wanted:
        return []
    candidates = {}
    for rows in graph.by_kind.values():
        for row in rows:
            if not row.valid() or row.doc["kind"] in FORMS | {"archive"}:
                continue
            for key in ENTITY_KEYS:
                value = row.one(key)
                if value and wanted <= matching.terms(value):
                    candidates[(key, norm(value))] = planner.Selector(key, value)
    return list(candidates.values())


def clarification(message):
    return {"answer": message, "sources": [], "method": METHOD, "kind": "clarify"}


def policy(field, hint):
    if field in SOURCE_DEPENDENT:
        if hint and hint.kind in ("design", "journal", "estimate"):
            return hint.scopes, (hint.kind,)
        return None
    if field in POLICIES:
        scopes, kinds = POLICIES[field]
        if hint is None:
            return scopes, kinds
        allowed = tuple(s for s in scopes if s in hint.scopes)
        return (allowed, (hint.kind,)) if allowed and hint.kind in kinds else None
    if hint and field not in LEGACY_FIELDS:
        return hint.scopes, (hint.kind,)
    return None


def render(result, graph):
    docs = {d["id"]: d for d in graph.docs}
    lines, citations = [], {}
    for field in result["fields"]:
        label = field["label"]
        if field["status"] == "filled":
            value = field["value"] + (" " + field["unit"] if field["unit"] else "")
            lines.append(label + " — " + value + ".")
        elif field["status"] == "conflicting":
            lines.append(
                label + " — разные подтверждённые значения. Сверьте основания."
            )
        else:
            lines.append(label + " — нет однозначного подтверждения.")
        for source in field["sources"]:
            citation = {**source, "version": docs[source["doc"]]["version"]}
            citations[(citation["doc"], citation["ref"], citation["fact"])] = citation
    comparison = result["comparison"]
    if comparison is not None:
        lines.append(
            comparison["right"]
            + " минус "
            + comparison["left"]
            + " — "
            + comparison["difference"]
            + " "
            + comparison["unit"]
            + "."
        )
    elif result["operation"] == "compare":
        lines.append(
            "Разницу вычислить нельзя: недостаточно совместимых подтверждённых значений."
        )
    lines.extend(result["issues"])
    return {
        "answer": "\n".join(lines),
        "sources": list(citations.values()),
        "method": METHOD,
    }


def wants_model(query):
    # Recognized contract questions are deterministic, including missing or
    # ambiguous facts. A language model cannot improve source verification.
    from . import contract_clause, contract_terms
    if (contract_clause.total_requested(query) or contract_clause.information_requested(query)
            or contract_terms.request(query) or contract_terms.followup_request(query)):
        return False
    from .supplier_quote import gate as quote_gate
    from .completion_cost import gate as completion_gate
    from .execution_grid import gate as execution_gate
    if quote_gate(query) or completion_gate(query) or execution_gate(query):
        return False
    from .drawing_cover import requested as cover_requested
    if cover_requested(query):return False
    from .passport_visual import requested as passport_requested
    if passport_requested(query):return False
    from . import technical_pages
    if technical_pages.actual_work_question(query):
        return False
    hints = source_hints(query)
    return (
        not matching.creation(query)
        and not COMPARE.search(query)
        and not mentions(query, hints)
    )


def try_answer(graph, *, principal, model_proposal=()):
    """Called only for search intent inside the authorized /command transaction."""
    if not principal:
        return None
    query = graph.query
    hints = source_hints(query)
    by_kind = {}
    for h in hints:
        by_kind.setdefault(h.kind, h)
    fields = mentions(query, hints)
    model_fields = False
    if not fields and model_proposal and wants_model(query):
        allowed = set(POLICIES) | SOURCE_DEPENDENT
        proposed = [
            Mention(key, (start, end))
            for key, start, end in model_proposal
            if key in allowed
            and not any(overlaps((start, end), h.anchor) for h in hints)
        ]
        if len(proposed) == len(model_proposal):
            # Multiple proposed fields retain their individual original spans.
            fields = [complete_model_cue(query, proposed[0], hints)] if len(proposed) == 1 else proposed
            model_fields = True
    comparing = bool(COMPARE.search(query))
    if (
        not fields
        and len(by_kind) == 1
        and any(k in by_kind for k in ("design", "journal", "estimate"))
    ):
        amount = re.search(r"\bсколько\b", query, re.I)
        if amount:
            fields = [Mention("Объём", amount.span())]
    if not fields:
        return (
            clarification(
                "Уточните, какие подтверждённые количественные поля и виды документов сравнить."
            )
            if comparing
            else None
        )
    if (
        not comparing
        and not hints
        and all(m.key in matching.JOB_FIELDS for m in fields)
    ):
        # Preserve established batch/material links, not a guessed direct join.
        if matching.linked_answer(graph) is not None:
            return None
    if not comparing and not hints and all(m.key not in POLICIES for m in fields):
        return None
    if graph.blocked or graph.conflicts:
        return clarification(" ".join(graph.issues + graph.conflicts))
    entities = desired_entity(graph, fields, hints)
    if len(entities) != 1:
        return clarification(
            "Уточните вид работ, материал, партию или номер договора: единственную подтверждённую сущность определить не удалось."
        )
    entity = entities[0]
    specs = []
    if comparing:
        if len(fields) != 1 or fields[0].key != "Объём":
            return clarification(
                "Для сравнения уточните два вида основания одного количественного поля."
            )
        if set(by_kind) not in (
            {"design", "journal"},
            {"estimate", "journal"},
            {"estimate", "design"},
        ):
            return clarification(
                "Укажите, какие два объёма сравнить: по смете, по рабочей документации или по журналу."
            )
        labels = {
            "design": "Проектный объём",
            "estimate": "Сметный объём",
            "journal": "Фактический объём",
        }
        for kind in ("estimate", "design", "journal"):
            if kind in by_kind:
                h = by_kind[kind]
                specs.append(
                    planner.FieldSpec(
                        labels[kind],
                        "Объём",
                        (h.anchor,),
                        h.scopes,
                        (kind,),
                        (entity,),
                        "quantity",
                    )
                )
        operation = "compare"
    else:
        if len(by_kind) > 1:
            return clarification(
                "Уточните, какое поле из какого вида документа требуется."
            )
        hint = next(iter(by_kind.values()), None)
        seen = set()
        for field in fields:
            if field.key in seen:
                return clarification("Уточните, какое значение этого поля требуется.")
            seen.add(field.key)
            allowed = policy(field.key, hint)
            if not allowed:
                if len(fields) == 1 and not hint:
                    return None
                return clarification(
                    "Уточните применимый вид источника для поля «" + field.key + "»."
                )
            scopes, kinds = allowed
            specs.append(
                planner.FieldSpec(
                    field.key,
                    field.key,
                    (field.anchor,),
                    scopes,
                    kinds,
                    (entity,),
                    "quantity" if field.key == "Объём" else "text",
                )
            )
        operation = "lookup"
    try:
        catalogue = planner.prepare(
            graph, principal=principal, query=query, specs=tuple(specs)
        )
        raw = RulePlanner().plan(query, catalogue.public(), operation)
        # No wait/network in deterministic planning; /command already holds
        # BEGIN IMMEDIATE over the authorized view. Future model integration
        # must release the lock, then re-resolve all ACL/grants before execute.
        fresh = type(graph)(graph.p, query, graph.site, graph.company)
        result = planner.execute(catalogue, raw, fresh_graph=fresh, principal=principal)
        rendered = render(result, fresh)
        if model_fields:
            rendered["answer"] = (
                ("Внешняя модель распознала: " if getattr(model_proposal, "external", False)
                 else "Локальная модель распознала: ")
                + ", ".join(field.key for field in fields)
                + ".\n"
                + rendered["answer"]
            )
            rendered["method"] = ("Внешняя модель · проверенный план и подтверждённые источники"
                                  if getattr(model_proposal, "external", False) else local_intent.METHOD)
        return rendered
    except planner.ContractError:
        return clarification(
            "Не удалось однозначно проверить план по действующим основаниям. Уточните вид документа или сущность."
        )
