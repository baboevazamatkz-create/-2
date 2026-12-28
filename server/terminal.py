"""Independent synthetic project files, also used by the browser acceptance run."""

from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from openpyxl import Workbook

from .documents import FORMS, add_document
from .extraction import Reader
from .projects import Import, from_document, new_project


def write(folder):
    folder.mkdir(exist_ok=True, parents=True)

    def word(name, *text):
        d = Document()
        for line in text:
            d.add_paragraph(line)
        d.save(folder / (name + ".docx"))

    word(
        "Коммерческое предложение",
        "ООО СтройПроверка",
        "Коммерческое предложение",
        "Кому: {{Заказчик}}",
        "Реквизиты заказчика: {{Реквизиты}}",
        "Проект: {{Объект}}",
        "Дополнительная работа: {{Работы}}",
        "Стоимость: {{Сумма}}",
    )
    word(
        "АОСР",
        "Акт освидетельствования скрытых работ",
        "Объект: {{Объект}}",
        "Заказчик: {{Заказчик}}",
        "Генподрядчик: {{Генподрядчик}}",
        "Субподрядчик: {{Субподрядчик}}",
        "Работы: {{Работы}}",
        "Дата работ: {{Дата работ}}",
        "Чертёж: {{Чертёж}}",
        "Материал: {{Материал}}",
    )
    word(
        "Регламент",
        "Регламент ПТО",
        "Осмотр скрытых работ проводят за 48 часов до бетонирования.",
    )
    word(
        "Договор генподряда",
        "Договор: П-78",
        "Генподрядчик: ООО СтройПроверка",
        "Заказчик: ООО Учебный порт",
        "Реквизиты заказчика: БИН 000000000007",
        "Объект: Терминал",
        "Сумма договора: 90 000 000 тг",
    )
    word(
        "Договор субподряда",
        "Договор: С-19",
        "Генподрядчик: ООО СтройПроверка",
        "Субподрядчик: ООО БетонПример",
        "Объект: Терминал",
    )
    word(
        "Журнал работ",
        "Журнал работ",
        "Работы: Устройство фундамента Ф-2",
        "Материал: Бетон B25",
        "Дата работ: 11.03.2025",
    )
    word(
        "Рабочая документация КЖ",
        "Рабочая документация",
        "Работы: Устройство фундамента Ф-2",
        "Чертёж: КЖ-22",
    )
    for design in [False, True]:
        book = Workbook()
        sheet = book.active
        sheet.append(
            ["Наименование работ", "Ед. изм.", "Объём"]
            + ([] if design else ["Сумма, тг"])
        )
        for n, v, price in [(1, 62, 900000), (2, 120, 1850000), (20, 517, 5300000)]:
            sheet.append(
                [
                    "Разработка котлована под фундамент Ф-" + str(n),
                    "м³",
                    v if not design or n != 20 else 504,
                ]
                + ([] if design else [price])
            )
        book.save(folder / ("Рабочая документация.xlsx" if design else "Смета.xlsx"))


def scope_for(name):
    if name.startswith("Коммер"):
        return "organization"
    if name.startswith(("АОСР", "Регламент")):
        return "knowledge"
    return "project"


def terminal():
    """Parse our own synthetic sources. Never auto-approve user uploads."""
    data = Import.model_validate(
        dict(
            project=dict(name="Терминал"),
            blocks=[
                dict(id="site", type="object", name="Терминал", pinned=True),
                dict(
                    id="company",
                    type="organization",
                    kind="Генподрядчик",
                    name="ООО СтройПроверка",
                    pinned=True,
                ),
                dict(
                    id="customer",
                    type="organization",
                    kind="Заказчик",
                    name="ООО Учебный порт",
                ),
                dict(
                    id="sub",
                    type="organization",
                    kind="Субподрядчик",
                    name="ООО БетонПример",
                ),
                dict(id="rules", type="knowledge", name="База знаний", pinned=True),
            ],
            links=[
                {"from": "site", "to": b, "relation": r}
                for b, r in (
                    ("company", "Генподрядчик"),
                    ("customer", "Заказчик"),
                    ("sub", "Субподрядчик"),
                )
            ],
        )
    )
    p = new_project(data)
    p.update(own="company", sample="terminal")
    blobs = []
    with TemporaryDirectory() as tmp:
        write(Path(tmp))
        for path in sorted(Path(tmp).iterdir()):
            raw = path.read_bytes()
            parsed = Reader().read(path.suffix[1:], raw)
            scope = scope_for(path.name)
            parsed["scope"] = scope
            block = {
                "project": "site",
                "knowledge": "rules",
                "organization": "company",
            }[scope]
            d, _ = add_document(p, path.name, raw, parsed, [block])
            d["demoSource"] = True
            d.update(status="confirmed", reviewer="Учебные данные", checked=d["added"])
            for f in d["facts"]:
                f["state"] = "confirmed"
            if d["kind"] not in FORMS:
                from_document(p, d)
            blobs.append((d["id"], raw))
    return p, blobs
