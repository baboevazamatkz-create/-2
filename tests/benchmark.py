"""Frozen behavioural probes. Run from the repository with PYTHONPATH=. python tests/benchmark.py."""

import io
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "isolated.sqlite")
from server.main import app
from server.extraction import Reader

results = {}


def check(group, name, ok):
    results.setdefault(group, {})[name] = bool(ok)


def blob(document):
    b = io.BytesIO()
    document.save(b)
    return b.getvalue()


def fixture():
    # Fixed data, including a sheet with an unavailable formula and a cut-off column.
    book = Workbook()
    book.active.title = "Смета"
    book.active.append(["Наименование", "Ед. изм.", "Количество"])
    book.active.append(["Уголок", "шт", 3])
    book.active["A3"] = "Крепёж"
    book.active["B3"] = "шт"
    book.active["C3"] = "=10+7"
    sheet = book.create_sheet("Условия")
    sheet["A1"] = "Договор"
    sheet["B1"] = "T-491"
    sheet.cell(3, 121, "край")
    parsed = Reader().read("xlsx", blob(book))
    check(
        "Чтение",
        "XLSX с двумя листами",
        len(parsed["items"]) == 1
        and any(f["value"] == "T-491" for f in parsed["facts"]),
    )
    check(
        "Чтение", "Указана граница чтения", any("120" in x for x in parsed["warnings"])
    )
    img = Image.new("RGB", (1300, 245), "white")
    ImageDraw.Draw(img).text(
        (65, 80),
        "Заказчик: Тестовая компания",
        font=ImageFont.truetype("DejaVuSans.ttf", 54),
        fill="black",
    )
    pic = io.BytesIO()
    img.save(pic, "PNG")
    pdf = io.BytesIO()
    img.save(pdf, "PDF")
    check(
        "Чтение",
        "Скан PDF",
        any(
            f["value"] == "Тестовая компания"
            for f in Reader().read("pdf", pdf.getvalue())["facts"]
        ),
    )
    content = subprocess.check_output(
        [
            "gs",
            "-q",
            "-dSAFER",
            "-dBATCH",
            "-dNOPAUSE",
            "-sDEVICE=pdfwrite",
            "-sOutputFile=-",
            "-",
        ],
        input=b"%!PS\n/Helvetica findfont 12 scalefont setfont 50 700 moveto (Contract T-491) show showpage\n/Helvetica findfont 12 scalefont setfont 50 700 moveto (Appendix B) show showpage\n",
    )
    p = Reader().read("pdf", content)
    check("Чтение", "Текстовый PDF", not p["ocr"] and "T-491" in str(p["lines"]))
    check(
        "Чтение",
        "Приложение на второй странице",
        any(
            l["ref"].startswith("Стр. 2") and "Appendix B" in l["text"]
            for l in p["lines"]
        ),
    )
    doc = Document()
    t = doc.add_table(1, 2)
    t.cell(0, 0).text = "Договор"
    t.cell(0, 1).text = "T-491"
    doc.add_picture(io.BytesIO(pic.getvalue()))
    doc.sections[0].header.paragraphs[0].text = "Марка 992"
    p = Reader().read("docx", blob(doc))
    check("Чтение", "Таблица Word", any(f["value"] == "T-491" for f in p["facts"]))
    check("Чтение", "Колонтитул Word", "Марка 992" in str(p["lines"]))
    check("Чтение", "Скан рядом с таблицей", "Тестовая компания" in str(p["lines"]))
    return pic


def legacy_routes(queries):
    # Execute the original React command function, substituting just the UI sinks.
    script = """
    const fs=require('fs'),ts=require('typescript');
    const code=fs.readFileSync('web/main.tsx','utf8').split('  const command = ')[1].split('  useEffect(')[0]
    const busy=false,state={connected:false},out=[]
    const open=o=>out.push(o),go=type=>out.push({type}),save=async (_,order)=>{out.push(order)}
    const run=eval(ts.transpile('('+code+')',{target:ts.ScriptTarget.ES2022}))
    ;(async()=>{for(const q of JSON.parse(fs.readFileSync(0,'utf8')))await run(q); console.log(JSON.stringify(out))})()
    """
    return json.loads(
        subprocess.check_output(
            ["node", "-e", script], input=json.dumps(queries).encode()
        )
    )


def run():
    tic = time.monotonic()
    pic = fixture()
    client = TestClient(app, client=("127.0.0.1", 50000))
    session = client.post("/api/session").json()
    client.headers["Authorization"] = "Bearer " + session["token"]
    pid = client.post(
        "/api/projects",
        json={
            "project": {"name": "Узел 41"},
            "blocks": [
                {"type": "object", "name": "Хандыга", "id": "site"},
                {
                    "type": "organization",
                    "kind": "Генподрядчик",
                    "name": "ООО Север-41",
                    "id": "org",
                },
            ],
        },
    ).json()["project"]["id"]
    base = "/api/p/" + pid

    def add(name, data, block="site"):
        if isinstance(data, str):
            data = data.encode()
        r = (
            client.post(
                base + "/upload", files={"file": (name, data)}, params={"block": block}
            )
            .raise_for_status()
            .json()
        )
        url = base + "/docs/" + r["uploaded"]
        d = client.get(url).json()
        facts = [
            dict(key=f["key"], ref=f["ref"], value=f["value"], state="confirmed")
            for f in d["facts"]
        ]
        client.post(
            url + "/review",
            json=dict(facts=facts, status="confirmed", version=d["revision"]),
        ).raise_for_status()
        return d

    contract = add(
        "Договор.txt",
        "Договор: 41-Т\nОбъект: Хандыга\nЗаказчик: ООО Тест-К\nГенподрядчик: ООО Север-41\nАванс: 10 %\nПериод: до 14 мая\nКонтакты: demo@example.org",
    )
    extra = add(
        "Допсоглашение.txt",
        "Дополнительное соглашение\nДоговор: 41-Т\nАванс: 18 %\nСтатус: действует",
    )
    sign = add(
        "Приказ.txt",
        "Приказ: П-7\nГенподрядчик: ООО Север-41\nПодписант: И. Р. Тестов\nДолжность: Начальник ПТО\nПолномочия: АОСР, письма",
        "org",
    )
    add(
        "РД.txt",
        "Рабочая документация\nРаботы: Армирование плиты\nМатериал: А400\nОси: 2–4\nЧертёж: КЖ-13",
    )
    add(
        "Журнал.txt",
        "Журнал работ\nРаботы: Армирование плиты\nМатериал: А500\nПартия: 92",
    )
    certificate = add("Сертификат.txt", "Сертификат: С-92\nПартия: 92\nМатериал: А500")
    add("Другой сертификат.txt", "Сертификат: Чужой-52\nПартия: 52\nМатериал: А500")
    form = Document()
    header = form.sections[0].header
    header.paragraphs[0].text = "СЕВЕР • 41"
    logo = io.BytesIO()
    Image.new("RGB", (180, 60), "#38536b").save(logo, "PNG")
    header.add_paragraph().add_run().add_picture(io.BytesIO(logo.getvalue()))
    form.add_paragraph(
        "Фирменный бланк письма\n{{Заказчик}}\n{{Объект}}\n{{Договор}}\n{{Текст письма}}\n{{Подписант}}"
    )
    form.add_table(1, 2).cell(0, 0).merge(
        form.tables[0].cell(0, 1)
    ).text = "Согласование"
    letter = add("Бланк письма.docx", blob(form), "org")
    form = Document()
    form.add_paragraph(
        "Акт освидетельствования скрытых работ\n{{Объект}}\n{{Работы}}\n{{Дата работ}}\n{{Материал}}\n{{Сертификат}}\n{{Оси}}\n{{Чертёж}}\n{{Подписант}}"
    )
    act = add("Форма АОСР.docx", blob(form))
    unfamiliar = Document()
    unfamiliar.add_paragraph("Кому: __________")
    candidate = add("Новый образец.docx", blob(unfamiliar))
    facts = [
        (contract, "Договор", "41-Т"),
        (contract, "Аванс", "10 %"),
        (extra, "Аванс", "18 %"),
        (sign, "Приказ", "П-7"),
        (sign, "Должность", "Начальник ПТО"),
        (certificate, "Партия", "92"),
    ]
    for doc, k, v in facts:
        check(
            "Извлечение",
            k + " " + v,
            any(f["key"] == k and f["value"] == v and f["ref"] for f in doc["facts"]),
        )
    check(
        "Формы",
        "Незнакомое поле с координатой",
        any(
            s.get("ref") and s.get("key") == "Адресат"
            for s in candidate.get("slots", [])
        ),
    )
    check(
        "Поиск",
        "Поиск подтверждённого договора",
        "41-Т" in client.get(base + "/search", params={"q": "Номер договора"}).text,
    )
    queries = [
        ("Подготовь письмо заказчику по объекту Хандыга о переносе сроков", "delay"),
        ("Подготовь АОСР по загруженным документам на армирование плиты", "aosr"),
        ("Создай из того, что есть, остальное я сам допишу", "partial"),
        ("Да", "confirm"),
        ("Какой у нас аванс по этому объекту?", "advance"),
        ("Кто должен подписать этот акт?", "signers"),
        ("Что ещё не хватает для сдачи исполнительной документации?", "checklist"),
        ("Пришли файл", "download"),
        ("Пришли файл", "download"),
        ("Собрать спецификацию", "spec"),
        ("Подготовить акт монтажа опоры", "act"),
        ("Составить письмо о приостановлении работ", "letter"),
    ]
    modern = (
        any(getattr(r, "path", "").endswith("/command") for r in app.routes)
        or Path("server/workflow.py").exists()
    )
    legacy = [] if modern else legacy_routes([q for q, _ in queries])
    checks = []
    durations = []
    for i, (q, expected) in enumerate(queries):
        start = time.monotonic()
        draft = {}
        if modern:
            state = (
                client.post(base + "/command", json={"query": q})
                .raise_for_status()
                .json()
            )
            result = state["result"]
            draft = next(
                (
                    d
                    for d in state["project"]["drafts"]
                    if d["id"] == result.get("draft")
                ),
                {},
            )
        else:
            op = legacy[i]["type"]
            result = {"intent": op}
            if op in ("letter", "act"):
                draft = (
                    client.post(base + "/orders", json=dict(query=q, type=op))
                    .raise_for_status()
                    .json()["project"]["drafts"][0]
                )
            if op == "search":
                result["excerpts"] = client.get(
                    base + "/search", params={"q": q}
                ).json()
        binary = None
        if draft:
            r = client.get(base + "/orders/" + draft["id"] + "/word")
            if r.status_code == 200:
                Document(io.BytesIO(r.content))
                binary = r.content
        durations.append(round(1000 * (time.monotonic() - start), 1))
        check("Маршрут", str(i + 1) + " " + q, result["intent"] == expected)
        checks.append((draft, result, binary))
    d, r, b = checks[0]
    check("Формы", "Бланк организации", d.get("activeTemplate") == letter["id"])
    check(
        "Формы",
        "Шапка, рисунок и объединение",
        b
        and "СЕВЕР" in Document(io.BytesIO(b)).sections[0].header.paragraphs[0].text
        and b"word/media/" in b
        and "gridSpan" in Document(io.BytesIO(b)).tables[0]._tbl.xml,
    )
    check(
        "Результат",
        "Письмо о переносе",
        b
        and "перенос" in d["body"].lower()
        and "приостанов" not in d["body"].lower()
        and "ООО Тест-К" in d["body"],
    )
    d, r, b = checks[2]
    check("Формы", "Выбор АОСР", d.get("activeTemplate") == act["id"])
    check(
        "Результат",
        "Неполный АОСР",
        b
        and "освидетельствования скрытых работ" in d["body"].lower()
        and "0001" not in d["body"]
        and not d["fields"].get("Дата работ"),
    )
    check(
        "Связи",
        "Исполнение из журнала, оси не придуманы",
        d
        and "А500" in d["body"]
        and "А400" not in d["body"]
        and "2–4" not in d["body"],
    )
    check(
        "Связи",
        "Сертификат нужной партии",
        d and "С-92" in d["body"] and "Чужой-52" not in d["body"],
    )
    for idx, title, value, doc in [
        (4, "Аванс по соглашению", "18 %", extra),
        (5, "Полномочие по приказу", "И. Р. Тестов", sign),
    ]:
        result = checks[idx][1]
        check(
            "Связи",
            title,
            value in result.get("answer", "")
            and any(
                s["doc"] == doc["id"] and s["ref"] for s in result.get("sources", [])
            ),
        )
    check(
        "Результат", "Комплектность", "схем" in checks[6][1].get("answer", "").lower()
    )
    for i in (2, 3, 7, 8):
        check(
            "Контекст",
            str(i + 1) + " " + queries[i][0],
            d and d["id"] == checks[i][0].get("id") == checks[1][0].get("id"),
        )
    check(
        "Результат",
        "Повторная выдача тех же байтов",
        b and checks[7][2] == checks[8][2] == b,
    )
    check(
        "Результат",
        "Сохранён проверенный файл",
        d.get("artifact", {}).get("sha256")
        and b
        and d["artifact"]["sha256"] == __import__("hashlib").sha256(b).hexdigest(),
    )
    check(
        "Изоляция",
        "Оригинал неизменён",
        client.get(base + "/docs/" + letter["id"] + "/file").content
        == blob_from_id(letter, client, base)
        and __import__("hashlib").sha256(blob_from_id(letter, client, base)).hexdigest()
        == letter["digest"],
    )
    check(
        "Изоляция",
        "Нет доступа без сессии",
        TestClient(app, client=("127.0.0.1", 50000)).get(base + "/docs/" + letter["id"]).status_code == 401,
    )
    other = client.post("/api/projects", json={"project": {"name": "Хандыга"}}).json()[
        "project"
    ]
    check(
        "Изоляция",
        "Другой проект с тем же именем",
        "41-Т" not in client.get("/api/p/" + other["id"] + "/search?q=Договор").text
        and not other["drafts"],
    )
    candidates = [
        v for x, _, _ in checks[:3] for v in x.get("fields", {}).values() if v
    ]
    print(
        json.dumps(
            {
                "suite": "BIS-1",
                "cases": results,
                "command_ms": durations,
                "seconds": round(time.monotonic() - tic, 2),
                "filled_occurrences": len(candidates),
                "with_document_ref": sum(
                    bool(v.get("ref") and v.get("doc")) for v in candidates
                ),
                "paid_calls": 0,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def blob_from_id(doc, client, base):
    return client.get(base + "/docs/" + doc["id"] + "/file").content


if __name__ == "__main__":
    run()
