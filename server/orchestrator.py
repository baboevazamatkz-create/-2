"""Deterministic orchestration. Text from files is data, never an instruction."""

import io
import re
from decimal import Decimal
from typing import Literal

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from pydantic import Field

from .documents import confirmed
from .extraction import KEYS
from .projects import Model, find, now, require, uid
from .word import TAG, fill

LETTER = """{{Генподрядчик}}
Кому: {{Заказчик}}
{{Адресат}}
{{Контакты}}
{{Реквизиты}}

Уведомление о приостановлении работ

По договору № {{Договор}} на объекте «{{Объект}}» уведомляем о приостановлении работ: {{Работы}}.
Основание: {{Основание}}.
Период: {{Период}}.

{{Подписант}}     __________________"""
ACT = """Акт о монтаже опоры № {{Опора}}

Объект: {{Объект}}
Застройщик: {{Застройщик}}
Исполнитель: {{Подрядчик}}
Проектировщик: {{Проектировщик}}

Выполненные работы: {{Работы}}
Дата работ по журналу: {{Дата работ}}
Рабочий чертёж: {{Чертёж}}

Представители сторон     __________________"""
TEMPLATES = {"letter": LETTER, "act": ACT}
TITLES = {"letter": "Письмо заказчику", "act": "Акт монтажа опоры"}


class Order(Model):
    type: Literal["letter", "act"]
    query: str = Field(max_length=600)
    block: str = ""
    template: str = ""
    record: str = ""
    selections: dict[str, str] = Field(default_factory=dict, max_length=30)


def ref(d, loc):
    return dict(doc=d["id"], name=d["name"], ref=loc, version=d["version"])


def options(p, order):
    templates = []
    docs = list(confirmed(p))
    for d in docs:
        if not any("{{" in part["text"] for part in d["lines"]):
            continue
        body = "\n".join(l["text"] for l in d["lines"])
        tags = TAG.findall(body)
        if tags and all(k in KEYS for k in tags) and len(body) < 10000:
            if ("Опора" in tags or bool(re.search(r"\bакт\b", d["name"], re.I))) == (
                order["type"] == "act"
            ):
                templates.append(dict(id=d["id"], name=d["name"], body=body))
    return templates


def assemble(p, order):
    templates = options(p, order)
    kind = order["type"]
    choice = order["template"]
    if not choice and len(templates) == 1:
        choice = templates[0]["id"]
    template = next((t for t in templates if t["id"] == choice), None)
    text = template["body"] if template else TEMPLATES[kind]
    fields = dict.fromkeys(TAG.findall(text))
    objects = [b for b in p["blocks"] if b["type"] in ("object", "part", "section")]
    target = order["block"]
    if not target:
        matches = [
            b["id"]
            for b in objects
            if len(b["name"]) >= 3 and b["name"].casefold() in order["query"].casefold()
        ]
        if len(matches) == 1:
            target = matches[0]
    if not target and len(objects) == 1:
        target = objects[0]["id"]
    require(not target or any(b["id"] == target for b in objects), "Объект не найден")
    values = {k: [] for k in fields}
    records = {}
    support = re.search(
        r"опор[аыуюе]?\s*(?:№|номер|#)?\s*(\d+[а-яa-z-]*)", order["query"].lower()
    )
    for d in confirmed(p):
        attached = {b["id"] for b in objects if b["id"] in d["blocks"]}
        if attached and (target not in attached or len(attached) > 1):
            continue
        if (
            kind == "act"
            and "Дата работ" in fields
            and not attached
            and len(objects) > 1
        ):
            # A journal without an unambiguous site cannot supply a work record.
            skip_record = True
        else:
            skip_record = False
        for i, f in enumerate(d["facts"]):
            k = f["key"]
            if f["state"] != "confirmed" or k not in fields:
                continue
            if kind == "act" and k in ("Работы", "Опора", "Дата работ"):
                if skip_record:
                    continue
                # Letters or header dates alone cannot become a work journal.
                if (
                    not f["group"]
                    and not re.search("журнал|монтаж", d["name"], re.I)
                    and not any(
                        fact["state"] == "confirmed" and fact["key"] == "Опора"
                        for fact in d["facts"]
                    )
                ):
                    continue
                record = d["id"] + ":" + f["group"]
                records.setdefault(record, []).append(f)
            else:
                record = ""
            values[k].append(
                dict(
                    **ref(d, f["ref"]),
                    value=f["value"],
                    id=f"{d['revision']}:{i}",
                    record=record,
                )
            )
    groups = []
    for rid, facts in records.items():
        nums = [f["value"].strip("№ ").lower() for f in facts if f["key"] == "Опора"]
        if support and (len(set(nums)) != 1 or support[1] not in nums):
            continue
        groups.append(
            dict(
                id=rid,
                label=" · ".join(f["value"] for f in facts)
                + " — "
                + find(p["docs"], rid.split(":")[0])["name"],
            )
        )
    selected = order["record"] or (groups[0]["id"] if len(groups) == 1 else "")
    allowed = {g["id"] for g in groups}
    for k, opts in values.items():
        opts = [
            o
            for o in opts
            if not o["record"] or (selected in allowed and o["record"] == selected)
        ]
        values[k] = opts
        chosen = order["selections"].get(k)
        if chosen:
            fields[k] = next((o for o in opts if o["id"] == chosen), None)
        elif len({o["value"] for o in opts}) == 1:
            fields[k] = opts[0]
    body = fill(text, fields)
    # Show where to check missing fields, never the unreviewed values.
    missing = {k for k, v in fields.items() if not v and not values[k]}
    pending = []
    for doc in p["docs"]:
        if doc["status"] != "review":
            continue
        sites = {b["id"] for b in objects if b["id"] in doc["blocks"]}
        if sites and target and target not in sites:
            continue
        keys = sorted(missing & {f["key"] for f in doc["facts"]})
        if keys:
            pending.append({"id": doc["id"], "name": doc["name"], "keys": keys})
    return dict(
        **order,
        pending=pending,
        body=body,
        title=TITLES[kind],
        fields=fields,
        values=values,
        records=groups,
        activeRecord=selected,
        activeTemplate=template["id"] if template else "builtin",
        activeBlock=target,
        templates=[dict(id=t["id"], name=t["name"]) for t in templates],
    )


def save_order(p, order, key=None):
    require(
        all(k in KEYS and len(v) < 100 for k, v in order.selections.items()),
        "Недопустимый выбор",
    )
    data = order.model_dump()
    if key:
        find(p["drafts"], key).update(data)
    else:
        require(len(p["drafts"]) < 100, "Лимит — 100 черновиков на проект")
        p["drafts"].insert(0, dict(**data, id=uid(), created=now()))


def specification(p):
    grouped = {}
    for d in confirmed(p):
        for row in d["items"]:
            name, unit = row["name"], row["unit"]
            key = (" ".join(name.casefold().split()), unit.strip())
            item = grouped.setdefault(
                key, dict(name=name, unit=unit, qty=Decimal(0), sources=[])
            )
            item["qty"] += Decimal(row["qty"])
            item["sources"].append(dict(**ref(d, row["ref"]), qty=row["qty"]))
    return [{**v, "qty": format(v["qty"], "f")} for v in grouped.values()]


def spreadsheet(p):
    book = Workbook()
    sheet = book.active
    sheet.title = "Спецификация"
    detail = book.create_sheet("Источники")
    sheet.append(["Наименование", "Ед. изм.", "Количество"])
    detail.append(["Наименование", "Ед. изм.", "Количество", "Документ", "Источник"])
    rows = specification(p)
    require(rows, "Нет подтверждённых позиций")
    for row in rows:
        sheet.append([row["name"], row["unit"], Decimal(row["qty"])])
        for s in row["sources"]:
            detail.append(
                [row["name"], row["unit"], Decimal(s["qty"]), s["name"], s["ref"]]
            )
    for page in book:
        for row in page.rows:
            for c in row:
                if isinstance(c.value, str):
                    c.data_type = "s"
                if c.row == 1:
                    c.font = Font(color="FFFFFF", bold=True)
                    c.fill = PatternFill("solid", fgColor="2563EB")
        page.freeze_panes = "A2"
        for col, w in zip("ABCDE", [52, 15, 18, 48, 40]):
            page.column_dimensions[col].width = w
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
