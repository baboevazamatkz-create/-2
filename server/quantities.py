"""Join approved work lines by operation and construction member, never by price similarity."""

import re
from decimal import Decimal

from .evidence import norm, unique

NUMBER = r"\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?"
CURRENCY = r"(?:₸|тенге|тг\b|₽|\bруб(?:лей|ля|ль)?\b\.?|KZT\b|RUB\b|USD\b|\$)"
UNITS = r"(?:м[³²23]?|куб\.?\s*м|кв\.?\s*м|шт|кг|тонн\w*|т)(?!\w)"
WORDS = {
    "один": "1",
    "два": "2",
    "три": "3",
    "четыре": "4",
    "пять": "5",
    "шесть": "6",
    "семь": "7",
    "восемь": "8",
    "девять": "9",
    "десять": "10",
}


def member(text):
    text = norm(text).replace("–", "-").replace("‑", "-")
    m = re.search(
        r"\bфундамент\w*\s*(?:номер|№|марки|тип[а]?)?\s*([а-яa-z]{0,3}\s*[-.]?\s*\d+[\w./-]*|"
        + "|".join(WORDS)
        + r")\b",
        text,
    )
    if not m:
        m = re.search(r"\b(ф[а-я]?-?\d+[\w./-]*)\b", text)
    if not m:
        return ""
    code = WORDS.get(m[1], m[1])
    code = re.sub(r"[\s-]", "", code).rstrip(".")
    return "ф" + code if code.isdigit() else code


def row_name(row):
    base = row.one("Работы")
    return " ".join(
        filter(
            None,
            [
                base,
                row.one("Конструкция"),
                "фундамент " + row.one("Фундамент") if row.one("Фундамент") else "",
            ],
        )
    )


def activity(text):
    text = norm(text)
    if "котлован" in text and re.search("засып|вывоз|креплен|водоотл", text):
        return next(w for w in ("засып", "вывоз", "креплен", "водоотл") if w in text)
    for word in (
        "котлован",
        "армирован",
        "бетонир",
        "гидроизол",
        "опалуб",
        "сваи",
        "монтаж",
        "транше",
        "фундамент",
    ):
        if word in text:
            return word
    return ""


def prose(text):
    """Suggest monetary and quantitative fields from a single explicit work clause."""
    if (
        "|" in text
        or not activity(text)
        or re.search("не предусмотр|не включ|за единиц|аванс|штраф", text, re.I)
    ):
        return {}
    price = list(
        re.finditer(r"(?i)(?<![\d.,-])(" + NUMBER + r")\s*(" + CURRENCY + r")", text)
    )
    qty = list(
        re.finditer(r"(?i)(?<![\d.,-])(" + NUMBER + r")\s*(" + UNITS + r")", text)
    )
    if len(price) > 1 or len(qty) > 1 or not (price or qty):
        return {}
    if re.match(r"(?i)^(?:работы|вид работ|объем|объём|фундамент)\s*:", text):
        return {}
    result = {"Работы": text}
    if price:
        result["Сумма"] = price[0][0]
    if qty:
        result.update({"Объём": qty[0][1], "Единица": qty[0][2]})
    return result


def volume(row):
    raw = norm(row.one("Объём") + " " + row.one("Единица"))
    m = re.fullmatch("(" + NUMBER + ")\\s*(" + UNITS + ")", raw)
    if not m:
        return None
    unit = {"м3": "м³", "куб. м": "м³", "куб м": "м³", "м2": "м²", "кв. м": "м²"}.get(
        m[2], m[2]
    )
    return Decimal(m[1].replace(" ", "").replace(",", ".")), unit


def show(vol):
    return f"{vol[0]:f}".replace(".", ",") + " " + vol[1]



def requested_volume(graph):
    """Read an unambiguous approved quantity on the requested work line.

    Unlike passage ranking, this preserves the relationship between a work
    description, quantity and unit. Never aggregate distinct work lines or infer
    an amount from another source or a different material.
    """
    from .matching import terms

    query = norm(graph.query)
    if not re.search(r"\bсколько\b|\b(?:объем\w*|количеств\w*)\b", query):
        return None
    if re.search(
        r"\b(?:денег|времени|дней|часов|лет|стоит|стоимост\w*|сумм\w*|цен\w*)\b",
        query,
    ):
        return None
    if graph.blocked:
        return " ".join(graph.conflicts + graph.issues), []
    keywords = terms(query) - terms(
        "сколько какой какая какое какие объем количество нужно надо потребуется "
        "предусмотрено заложено запланировано имеется требуется всего для работы "
        "смета смете смету ведомость ведомости проект проекту проекте рабочая "
        "документация документации чертеж чертежу чертеже подскажи скажи покажи "
        "метр метров штука штук килограмм килограммов кг м шт"
    )
    if graph.site:
        keywords -= terms(graph.blocks[graph.site]["name"])
    if not keywords:
        return None
    # Explicit source in the question narrows the answer; otherwise differing
    # design and estimate quantities must be surfaced as a conflict, not picked.
    source = (
        ("estimate",)
        if re.search(r"\b(?:смет\w*|ведомост\w*)\b", query)
        else ("design",)
        if re.search(r"\b(?:чертеж\w*|рабочая документация|рабочей документации)\b", query)
        else ("estimate", "design")
    )
    rows = [
        row
        for row in graph.rows(*source)
        if row.doc["scope"] == "project"
        and row.valid()
        and keywords <= terms(row_name(row) + " " + row.one("Материал"))
    ]
    if not rows:
        return None
    sources = [
        fact
        for row in rows
        for key in ("Работы", "Материал", "Конструкция", "Фундамент", "Объём", "Единица")
        for fact in row.get(key)
    ]
    values = {volume(row) for row in rows}
    subjects = {norm(row_name(row) + " " + row.one("Материал")) for row in rows}
    if (
        len(values) != 1
        or len(subjects) != 1
        or len({row.doc["kind"] for row in rows}) != len(rows)
    ):
        return (
            "Есть несколько подходящих позиций или разные объёмы. Уточните позицию либо источник.",
            sources,
        )
    value = next(iter(values))
    if value is None:
        return (
            "В подходящей позиции нет однозначно подтверждённого объёма и единицы измерения.",
            sources,
        )
    label = row_name(rows[0]) or rows[0].one("Материал")
    origin = {"estimate": "по смете", "design": "по рабочей документации"}
    origins = " и ".join(dict.fromkeys(origin[row.doc["kind"]] for row in rows))
    return f"Для «{label}» {origins} предусмотрено {show(value)}.", sources


def cost(graph, hits):
    q = graph.query
    target = member(q)
    from .contract_clause import (
        amendment_readout, contract_numbers, contract_selection,
        price_related_amendment, relevant_amendments, total_query, total_readout, partial_total_readout,
    )

    whole_contract, requested_number = total_query(q)
    total_kinds = ("contract", "subcontract", "amendment")
    selected_ids, selected_numbers = set(), set()
    if whole_contract:
        documents = contract_selection(graph)
        if requested_number and not documents:
            return "Договор с указанным номером не найден в выбранном проекте.", []
        if len(documents) > 1:
            return "В проекте несколько договоров. Уточните, по какому из них нужна общая цена.", []
        selected_ids = {d["id"] for d in documents}
        selected_numbers = set().union(*(contract_numbers(d) for d in documents))
        literal = total_readout(graph) or partial_total_readout(graph)
        if literal:
            return literal
    # A contract number such as Ф-17 is not a construction member.
    if whole_contract:
        target = ""
    op = "" if whole_contract else activity(q)
    sources = []

    def include(row):
        for k in (
            "Сумма",
            "Работы",
            "Объём",
            "Единица",
            "Фундамент",
            "Чертёж",
            "Договор",
        ):
            sources.extend(row.get(k))

    explicit_unique = bool(whole_contract and requested_number and len(selected_ids) == 1)
    if graph.blocked or (len(graph.contract_ids) > 1 and not explicit_unique):
        return " ".join(graph.conflicts + graph.issues), []
    if whole_contract and graph.conflicts and not (
        explicit_unique and graph.conflicts == ["Несколько договоров. Уточните номер в поручении."]
    ):
        return " ".join(graph.conflicts + graph.issues), []

    from .matching import terms

    keywords = terms(q) - terms(
        "какая какой сколько сумма выделено заложено стоит стоимость предусмотрено "
        "отведено отведена выделена выделено предусмотрена объем работы проект нашем оплата бюджет для цена смета по смете на под номер марки тип"
    )
    if graph.site:
        keywords -= terms(graph.blocks[graph.site]["name"])

    def subject(text, identity):
        # Strip explicit amounts/quantities from prose before comparing subjects,
        # without erasing meaningful nouns (e.g. ventilation versus lightning).
        text = re.split(r"(?i)\b(?:выделен\w*|предусмотрен\w*|отведен\w*)\b|[—–]\s*\d", text, maxsplit=1)[0]
        result = terms(text) - terms("на под для номер марки тип")
        if identity:
            result = {w for w in result if re.sub(r"[\s-]", "", w) != identity
                      and w not in terms("фундамент номер " + " ".join(WORDS))
                      and not w.isdigit()}
        return result

    if target:
        keywords = subject(" ".join(keywords), target)
    def matches(row):
        name = row_name(row)
        if whole_contract:
            return not name
        if target and target != member(name):
            return False
        if op:
            # Generic operations such as construction or installation are not
            # subject identifiers. A requested object/material must match too.
            if not keywords - terms(op) and not target and op == "монтаж":
                return False
            return activity(name) == op and keywords <= subject(name, target)
        if re.search("договор|контракт", q, re.I) and not re.search(
            r"\bна\s+(?:устройств|монтаж|разработ)", q, re.I
        ):
            return not name
        return bool(keywords) and keywords <= terms(name)

    # The selected source's exact project and contract identity, not the
    # amount or upload order, determines which rows may answer the total.
    effective_ids = selected_numbers if whole_contract else {
        norm(n).replace("–", "-").replace("—", "-").rstrip(".") for n in graph.contract_ids
    }
    related = relevant_amendments(graph, effective_ids)
    related_ids = {d["id"] for d in related}
    eligible = [
        r
        for r in graph.rows(*(total_kinds if whole_contract else ("contract", "estimate", "design", "amendment")))
        if r.doc["scope"] == "project" and matches(r)
        and (not whole_contract or (not row_name(r)
             and (r.doc["id"] in selected_ids or r.doc["id"] in related_ids)))
    ]
    order = {f["doc"]: i for i, f in enumerate(hits)}
    eligible.sort(key=lambda r: order.get(r.doc["id"], 999))
    changes = [
        r
        for r in eligible
        if r.doc["kind"] == "amendment" and r.get("Сумма")
        and (r in graph.amendments if not whole_contract
             else bool(effective_ids and len(contract_numbers(r.doc)) == 1
                       and contract_numbers(r.doc) <= effective_ids))
    ]
    if any(not r.valid(explicit=True) for r in changes):
        return "Проверьте применимость дополнительного соглашения.", []
    # Never silently fall back to a stale original price simply because
    # natural-language amendments did not produce a typed 'Сумма' row.
    # An unknown reference, incomplete reading, or unbound monetary amendment
    # is a real ambiguity even if document review changed its status.
    accepted_changes = {r.doc["id"] for r in changes}
    for d in related:
        if d["status"] != "confirmed":
            return amendment_readout(d)
        if (len(contract_numbers(d)) != 1 or not effective_ids
                or (price_related_amendment(d) and d["id"] not in accepted_changes)):
            return amendment_readout(d)
    choices = []
    for kind in (("amendment", "contract", "subcontract") if whole_contract else ("amendment", "contract", "estimate")):
        choices = [
            r
            for r in eligible
            if r.doc["kind"] == kind
            and r.valid()
            and r.get("Сумма")
            and (kind != "amendment" or r in changes)
            and (
                whole_contract
                or not r.one("Договор")
                or not graph.contract_ids
                or r.one("Договор") in graph.contract_ids
            )
        ]
        if choices:
            break
    if not choices:
        return (
            "Подтверждённой суммы по этому запросу в документах проекта не найдено.",
            [],
        )
    for r in choices:
        include(r)
    price = unique([f for r in choices for f in r.get("Сумма")])
    if (
        not price
        or len(
            {(member(row_name(r)), norm(r.one("Работы")), volume(r)) for r in choices}
        )
        > 1
    ):
        return "Есть несколько разных позиций или сумм, проверьте основания.", sources
    row = choices[0]
    if not re.fullmatch(
        r"(?i)" + NUMBER + r"(?:\s*" + CURRENCY + r")?", price["value"]
    ):
        return "Точную сумму нужно сверить по источнику.", sources
    prefix = {
        "estimate": "По смете",
        "contract": "По договору",
        "subcontract": "По договору субподряда",
        "amendment": "По дополнительному соглашению",
    }[kind]
    label = row.one("Работы")
    if label and re.search(CURRENCY, label, re.I):
        label = ""
    if row.one("Фундамент"):
        label += " · фундамент " + row.one("Фундамент")
    amount = re.sub(
        r"^\d{4,}", lambda m: f"{int(m[0]):,}".replace(",", " "), price["value"]
    )
    answer = (
        prefix
        + (" № " + row.one("Договор") if row.one("Договор") else "")
        + (" на «" + label + "»" if label else "")
        + " предусмотрено "
        + amount
    )
    if not op and not row_name(row):
        return answer.rstrip(".") + ".", sources
    designs = [
        r
        for r in eligible
        if r.doc["kind"] == "design"
        and r.valid()
        and member(row_name(r)) == member(row_name(row))
        and activity(row_name(r)) == activity(row_name(row))
        and subject(row_name(r), member(row_name(r))) == subject(row_name(row), member(row_name(row)))
    ]
    for r in designs:
        include(r)
    vol = volume(row)
    vs = {volume(r) for r in designs}
    if vol and len(vs) == 1 and None not in vs:
        v = next(iter(vs))
        if v == vol:
            return answer + ", объём совпадает с рабочей документацией — " + show(
                v
            ) + ".", sources
        return answer + ", объёмы расходятся — " + show(vol) + " против " + show(
            v
        ) + " в рабочей документации.", sources
    return (
        answer + ", однозначно сверить объём по рабочей документации не удалось.",
        sources,
    )
