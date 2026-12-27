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
