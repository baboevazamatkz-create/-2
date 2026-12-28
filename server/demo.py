from copy import deepcopy
from functools import lru_cache, wraps
from io import BytesIO
from threading import RLock

from docx import Document
from openpyxl import Workbook

from .documents import add_document
from .extraction import Reader
from .orchestrator import ACT, LETTER
from .projects import Import, new_project


# Only in-process synthetic demo/field-lab fixtures use this lock. The
# actual user document worker and strict source parser are unchanged.
_FIXTURE_CACHE_LOCK = RLock()


def word(text):
    with _FIXTURE_CACHE_LOCK:
        doc = Document()
        for l in text.splitlines():
            doc.add_paragraph(l)
        out = BytesIO()
        doc.save(out)
        return out.getvalue()


def excel(title, rows):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    for col in "ABCDE":
        sheet.column_dimensions[col].width = 26
    out = BytesIO()
    book.save(out)
    return out.getvalue()


# The lru_cache itself is thread-safe, but simultaneous first misses may
# execute the factory more than once. Serialize the cold synthetic fixture
# build and parse together; parsed_examples calls examples under the same
# reentrant lock. Session projects still receive separate deep copies.
def _fixture_once(factory):
    cached = lru_cache(maxsize=1)(factory)

    @wraps(factory)
    def load():
        with _FIXTURE_CACHE_LOCK:
            return cached()

    def clear():
        with _FIXTURE_CACHE_LOCK:
            cached.cache_clear()

    load.cache_clear = clear
    load.cache_info = cached.cache_info
    return load


@_fixture_once
def examples():
    return [
        (
            "Договор генподряда № 24.docx",
            ["client", "company", "project"],
            word("""ДОГОВОР ГЕНЕРАЛЬНОГО ПОДРЯДА
Договор: 24-ГП
Заказчик: ТОО «Астана Девелопмент»
Генподрядчик: ТОО «Монолит Строй»
Адресат: Директору А. А. Примерову
Контакты: office@example.org
Реквизиты: БИН 000000000000
Уведомления направляются на адрес заказчика, указанный выше."""),
        ),
        (
            "Карточка организации.docx",
            ["company"],
            word("""Генподрядчик: ТОО «Монолит Строй»
Подписант: Директор И. И. Тестов
Приказ: У-41
Полномочия: письма
Условные данные для проверки работы приложения."""),
        ),
        ("Шаблон письма.docx", ["knowledge"], word(LETTER)),
        ("Форма акта монтажа.docx", ["knowledge", "pto"], word(ACT)),
        (
            "Паспорт объекта.docx",
            ["project", "building", "client"],
            word("""Объект: ЖК «Орбита», корпус А
Застройщик: ТОО «Астана Девелопмент»
Подрядчик: ТОО «Монолит Строй»
Проектировщик: ТОО «Город Проект»
Чертёж: КМ-12, лист 4"""),
        ),
        (
            "Журнал работ.xlsx",
            ["building", "pto"],
            excel(
                "Монтаж",
                [
                    ["Опора", "Дата работ", "Работы"],
                    ["7", "12.05.2026", "Монтаж стальной опоры"],
                ],
            ),
        ),
        (
            "Ведомость объёмов.xlsx",
            ["pto", "building", "supplier"],
            excel(
                "Материалы",
                [
                    ["Наименование", "Ед. изм.", "Количество"],
                    ["Опора стальная ОГК-7", "шт.", 4],
                    ["Кабель ВВГнг 3×2,5", "м", 120],
                    ["Анкер М16", "шт.", 16],
                    ["Бетон В25", "м³", 2.5],
                    ["Кабель ВВГнг 3×2,5", "м", 25],
                ],
            ),
        ),
        (
            "Договор поставки.docx",
            ["project", "supplier"],
            word("""Поставщик: ТОО «СтальКомплект»
Условия поставки согласуются по заявке."""),
        ),
        (
            "Регламент документооборота.docx",
            ["knowledge"],
            word(
                "Правило проекта. До передачи заказчику проверить реквизиты и контактное лицо."
            ),
        ),
        (
            "Уведомление по объекту.docx",
            ["client", "building"],
            word("""Работы: монтаж стальной опоры
Основание: ожидание согласования новой схемы
Период: с 14 мая до получения согласования"""),
        ),
        (
            "Заявка на материалы.xlsx",
            ["pto", "supplier"],
            excel(
                "Заявка",
                [["Поставщик", "ТОО «СтальКомплект»"], ["Срок поставки", "15 мая"]],
            ),
        ),
    ]


@_fixture_once
def parsed_examples():
    # Only the bundled fixtures are shared. Each browser gets new project and
    # document IDs, plus its own copy of fields, edits and review decisions.
    return [
        (name, blocks, blob, Reader().read(name.split(".")[-1], blob))
        for name, blocks, blob in examples()
    ]


def demo():
    specs = [
        ("client", "organization", "Заказчик", "ТОО «Астана Девелопмент»"),
        ("company", "organization", "Генподрядчик", "ТОО «Монолит Строй»"),
        ("supplier", "organization", "Поставщик", "ТОО «СтальКомплект»"),
        ("knowledge", "knowledge", "", "База знаний"),
        ("building", "object", "", "Корпус А"),
        ("pto", "pto", "", "Отдел ПТО"),
    ]
    p = new_project(
        Import.model_validate(
            dict(
                project=dict(id="project", name="ЖК «Орбита»", city="Астана"),
                blocks=[
                    dict(
                        id=id,
                        type=typ,
                        kind=kind,
                        name=name,
                        pinned=i >= 3,
                        x=-360 if i < 3 else 390,
                        y=54 + (i % 3 - 1) * 174,
                    )
                    for i, (id, typ, kind, name) in enumerate(specs)
                ],
            )
        )
    )
    binaries = []
    for i, (name, blocks, blob, parsed) in enumerate(parsed_examples()):
        doc, _ = add_document(p, name, blob, deepcopy(parsed), blocks)
        doc["demoSource"] = True
        if i < 9:
            doc.update(status="confirmed", reviewer="Демо", checked=doc["added"])
            for f in doc["facts"]:
                f["state"] = "confirmed"
        binaries.append((doc["id"], blob))
    p["sample"] = "orbit"
    return p, binaries


def field_lab():
    """Small fictional acceptance dataset, no precomputed answers or drafts."""
    structure = Import.model_validate(
        dict(
            project=dict(name="Хандыга · учебный объект", city="Испытания ПТО"),
            blocks=[
                dict(id="site", type="object", name="Хандыга", pinned=True),
                dict(
                    id="customer",
                    type="organization",
                    kind="Заказчик",
                    name="ООО Учебный заказчик",
                ),
                dict(
                    id="company",
                    type="organization",
                    kind="Генподрядчик",
                    name="ООО Примерстрой",
                    pinned=True,
                ),
                dict(id="pto", type="pto", name="ПТО"),
                dict(
                    id="library",
                    type="knowledge",
                    name="Формы и регламенты",
                    pinned=True,
                ),
            ],
            links=[
                {"from": "site", "to": "customer", "relation": "договор"},
                {"from": "company", "to": "pto", "relation": "отдел"},
            ],
        )
    )
    p = new_project(structure)
    demos = [
        (
            "Договор генподряда",
            ["site", "company", "customer"],
            """Договор: У-95
Объект: Хандыга
Заказчик: ООО Учебный заказчик
Генподрядчик: ООО Примерстрой
Адресат: Дирекции заказчика
Контакты: office@example.org
Период: до 30 сентября 2026 года
Аванс: 10 %""",
        ),
        (
            "Допсоглашение 2",
            ["site"],
            """Дополнительное соглашение № 2
Договор: У-95
Аванс: 15 %
Статус: действует""",
        ),
        (
            "Приказ о полномочиях",
            ["company"],
            """Приказ: У-23
Генподрядчик: ООО Примерстрой
Должность: Главный инженер
ФИО: А. И. Примеров
Полномочия: АОСР, письма""",
        ),
        (
            "Фирменный бланк письма",
            ["company"],
            """{{Генподрядчик}}
Кому: {{Заказчик}}
{{Адресат}} · {{Контакты}}

{{Текст письма}}

{{Должность}}   __________   {{Подписант}}""",
        ),
        (
            "Бланк АОСР",
            ["library"],
            """Акт освидетельствования скрытых работ
Объект: {{Объект}}
Исполнитель: {{Генподрядчик}}
Заказчик: {{Заказчик}}
Освидетельствуемые работы: {{Работы}}
Оси: {{Оси}}    Отметка: {{Отметка}}
Дата работ: {{Дата работ}}
По рабочей документации: {{Чертёж}} · {{Лист}}
Материал: {{Материал}} · партия {{Партия}}
Подтверждение качества: {{Сертификат}}
Приложение: {{Исполнительная схема}}
Представитель исполнителя: {{Подписант}} · приказ {{Приказ}}
Решение комиссии: ______________""",
        ),
        (
            "Журнал работ",
            ["site", "pto"],
            """Журнал работ
Работы: Армирование плиты
Участок: Секция 1
Материал: А500С
Партия: М-18""",
        ),
        (
            "КЖ • Рабочая документация",
            ["site"],
            """Рабочая документация
Работы: Армирование плиты
Чертёж: КЖ-04
Лист: 12
Оси: А–В
Материал: А500С""",
        ),
        (
            "Паспорт качества",
            ["site"],
            """Сертификат: У-С-89
Материал: А500С
Партия: М-18""",
        ),
        (
            "Регламент ПТО",
            ["library"],
            "Требуется: Проверить исполнительную схему и документы качества до сдачи комплекта.",
        ),
    ]
    binaries = []
    for title, blocks, source in demos:
        # A field lab is deliberately rebuilt per session. Keep its synthetic
        # Word build and parse mutually exclusive with other fixture loads.
        with _FIXTURE_CACHE_LOCK:
            data = word(source)
            parsed = Reader().read("docx", data)
        doc, _ = add_document(p, title + ".docx", data, parsed, blocks)
        doc.update(status="confirmed", reviewer="Учебные данные", checked=doc["added"], demoSource=True)
        for f in doc["facts"]:
            f["state"] = "confirmed"
        binaries.append((doc["id"], data))
    p["sample"] = "handyga"
    return p, binaries
