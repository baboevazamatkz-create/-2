"""End-to-end API checks using only synthetic data in an isolated database."""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image, ImageDraw, ImageFont

from server.demo import excel, word
from server.extraction import extract
from server.knowledge import mask, semantic_enabled

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "test.sqlite")
from server.main import app


class TestWorkspace(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, client=("127.0.0.1", 50000))
        res = self.c.post("/api/session").json()
        self.c.headers["Authorization"] = "Bearer " + res["token"]
        self.set_project(res)

    def set_project(self, res):
        self.p = res["project"]
        self.path = "/api/p/" + self.p["id"]

    def new(self, name="Другой проект"):
        self.set_project(
            self.c.post("/api/projects", json={"project": {"name": name}}).json()
        )

    def post(self, path, **args):
        response = self.c.post(self.path + path, **args)
        self.assertEqual(response.status_code, 200, response.text[:180])
        return response.json()

    def upload(self, name, data, block=""):
        res = self.post(
            "/upload", files={"file": (name, data)}, params={"block": block}
        )
        self.p = res["project"]
        return self.c.get(self.path + "/docs/" + res["uploaded"]).json()

    def confirm(self, doc, **edits):
        facts = [
            dict(
                key=f["key"],
                value=edits.get(f["key"], f["value"]) or "",
                ref=f["ref"],
                state="rejected" if edits.get(f["key"], "") is None else "confirmed",
            )
            for f in doc["facts"]
        ]
        data = {"facts": facts, "version": doc["revision"], "status": "confirmed"}
        self.p = self.post("/docs/" + doc["id"] + "/review", json=data)["project"]
        return data

    def order(self, kind="letter", query="", **options):
        self.p = self.post("/orders", json={"type": kind, "query": query, **options})[
            "project"
        ]
        return self.p["drafts"][0]

    def test_entry_post_becomes_safe_navigation(self):
        for path, target in [
            ("/", "/"),
            ("/index.html", "/"),
            ("/inspection/", "/inspection/"),
        ]:
            r = self.c.post(
                path + "?ignore=1", data={"data": "ignore"}, follow_redirects=False
            )
            self.assertEqual(r.status_code, 303)
            self.assertEqual(r.headers["location"], target)
        if Path("dist/index.html").exists():
            page = self.c.post("/", follow_redirects=True)
            self.assertEqual(page.request.method, "GET")
            self.assertEqual(page.status_code, 200)
            self.assertIn('id="root"', page.text)
            self.assertEqual(self.c.head("/").status_code, 200)

    def test_cross_session_protected(self):
        outsider = TestClient(app, client=("127.0.0.1", 50000))
        self.assertEqual(outsider.get("/api/workspace").status_code, 401)
        other = outsider.post("/api/session").json()
        outsider.headers["Authorization"] = "Bearer " + other["token"]
        doc = self.p["docs"][0]["id"]
        draft = self.order()["id"]
        for url in [
            "/docs/" + doc,
            "/docs/" + doc + "/file",
            "/specification",
            "/search?q=test",
            "/orders/" + draft + "/word",
        ]:
            self.assertEqual(outsider.get(self.path + url).status_code, 404)
        self.assertEqual(outsider.post(self.path + "/activate").status_code, 404)
        self.assertEqual(
            outsider.post(
                self.path + "/orders", json=dict(type="letter", query="")
            ).status_code,
            404,
        )

    def test_import_invalid_no_partial_write(self):
        data = {"project": {"name": "Тест"}, "links": [{"from": "bad", "to": "root"}]}
        self.assertEqual(self.c.post("/api/projects", json=data).status_code, 400)
        state = self.c.get("/api/workspace").json()
        self.assertEqual(state["project"]["id"], self.p["id"])
        self.assertEqual(len(state["projects"]), 1)

    def test_order_recomputed_no_stale_unconfirmed_data(self):
        draft = self.order()
        self.assertIn("Основание", draft["missing"])
        self.assertNotIn("согласования новой", draft["body"])
        doc = next(d for d in self.p["docs"] if "Уведомление" in d["name"])
        path = self.path + "/docs/" + doc["id"]
        data = self.confirm(
            self.c.get(path).json(), Основание="тестовая причина", Период=None
        )
        self.assertEqual(self.c.post(path + "/review", json=data).status_code, 409)
        updated = self.p["drafts"][0]
        self.assertIn("тестовая причина", updated["body"])
        self.assertIn("Период", updated["missing"])
        self.assertEqual(updated["fields"]["Основание"]["doc"], doc["id"])
        out = self.c.get(self.path + "/orders/" + draft["id"] + "/word")
        docx = Document(io.BytesIO(out.content))
        self.assertIn("ЧЕРНОВИК", docx.sections[0].header.paragraphs[0].text)
        self.assertIn("тестовая причина", " ".join(t.text for t in docx.paragraphs))
        self.assertNotIn(
            "согласования новой", self.c.get(self.path + "/search?q=согласование").text
        )

    def test_support_match_and_project_isolation(self):
        self.assertIn("12.05.2026", self.order("act", "Опора № 7")["body"])
        self.assertNotIn("12.05.2026", self.order("act", "Опора № 8")["body"])
        first = self.path
        self.new()
        journal = excel(
            "Журнал",
            [
                ["Опора", "Дата работ", "Работы"],
                [7, "19.05.2026", "Монтаж опоры"],
                [9, "22.05.2026", "Сварка"],
            ],
        )
        doc = self.upload("Журнал.xlsx", journal)
        self.confirm(doc)
        draft = self.order("act", "для опоры №7")
        self.assertEqual(draft["fields"]["Дата работ"]["value"], "19.05.2026")
        self.assertNotIn("22.05", draft["body"])
        self.assertNotIn("12.05", draft["body"])
        self.assertIsNone(self.order("act")["fields"]["Дата работ"])
        self.assertNotIn("19.05", self.c.get(first + "/search?q=Дата").text)
        self.confirm(
            self.c.get(self.path + "/docs/" + doc["id"]).json(), **{"Дата работ": None}
        )
        self.assertIsNone(self.order("act", "Опора №7")["fields"]["Дата работ"])

    def test_conflicting_values_versions_deduplication(self):
        self.new()
        v1 = word("Заказчик: Организация А")
        a = self.upload("Реквизиты.docx", v1)
        self.confirm(a)
        self.assertEqual(self.upload("Копия.docx", v1)["id"], a["id"])
        self.assertEqual(len(self.p["docs"]), 1)
        b = self.upload("Реквизиты.docx", word("Заказчик: Организация Б"))
        self.assertEqual(b["version"], 2)
        self.assertIn("Организация А", self.order(template="builtin")["body"])
        self.confirm(b)
        self.assertNotIn("Организация А", self.order(template="builtin")["body"])
        self.confirm(
            self.upload("Второй договор.txt", "Заказчик: Организация В".encode())
        )
        draft = self.order(template="builtin")
        self.assertIsNone(draft["fields"]["Заказчик"])
        self.assertEqual(len(draft["values"]["Заказчик"]), 2)
        key = draft["values"]["Заказчик"][0]["id"]
        self.assertIn("Организация В", self.order(template="builtin", selections={"Заказчик": key})["body"])

    def test_specification_numeric_export_and_sources(self):
        self.assertEqual(len(self.p["spec"]), 4)
        response = self.c.get(self.path + "/specification")
        book = load_workbook(io.BytesIO(response.content))
        self.assertEqual(book.active["C3"].value, 145)
        self.assertEqual(book["Источники"].max_row, 6)
        self.new()
        data = "Наименование;Ед. изм.;Количество\n=1+1;шт;3\n=1+1;м;0,1\n=1+1;м;0,2\n"
        d = self.upload("Тест.csv", data.encode())
        self.assertEqual(self.p["spec"], [])
        self.confirm(d)
        self.assertEqual(len(self.p["spec"]), 2)
        self.assertEqual(self.p["spec"][1]["qty"], "0.3")
        result = load_workbook(
            io.BytesIO(self.c.get(self.path + "/specification").content)
        )
        self.assertEqual(result.active["A2"].data_type, "s")

    def test_structured_template(self):
        self.new()
        template = Document()
        title = template.add_paragraph()
        title.add_run("Бланк").bold = True
        table = template.add_table(rows=1, cols=1)
        line = table.cell(0, 0).paragraphs[0]
        line.add_run("{{Заказ")
        line.add_run("чик}}")
        data = io.BytesIO()
        template.save(data)
        self.confirm(self.upload("Шаблон.docx", data.getvalue()))
        self.confirm(self.upload("Справка.txt", "Заказчик: Компания".encode()))
        d = self.order()
        exported = Document(
            io.BytesIO(self.c.get(self.path + "/orders/" + d["id"] + "/word").content)
        )
        self.assertEqual(exported.tables[0].cell(0, 0).text, "Компания")
        self.assertTrue(exported.paragraphs[0].runs[0].bold)

    def test_bad_file_handling(self):
        for name, content in [
            ("bad.docx", b"corrupt"),
            ("data.exe", b"x"),
            ("empty.pdf", b""),
        ]:
            r = self.c.post(self.path + "/upload", files={"file": (name, content)})
            self.assertEqual(r.status_code, 400)

    def test_search_masks_and_confirmed_fields(self):
        self.assertEqual(mask("test@example.com"), "[данные]")
        self.assertNotIn("12345678", mask("+7 1234567890"))
        result = self.c.get(
            self.path + "/search", params={"q": "Кто подписывает письма?"}
        ).json()
        self.assertIn("Подписант", result[0]["text"])
        self.assertTrue(result[0]["ref"])

    @unittest.skipUnless(
        semantic_enabled(), "Загрузите локальную модель для смыслового поиска"
    )
    def test_local_model(self):
        from server.knowledge import neural_scores

        related, unrelated = neural_scores(
            "test",
            "Кто поставляет материалы?",
            ["Поставщик стройматериалов", "Расписание концертов"],
        )
        self.assertGreater(related, unrelated)

    @unittest.skipUnless(
        Path(".data/tessdata/rus.traineddata").exists(), "Нужна русская модель OCR"
    )
    def test_russian_scan(self):
        image = Image.new("RGB", (1300, 245), "white")
        font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 54)
        ImageDraw.Draw(image).text(
            (65, 80), "Заказчик: Тестовая компания", fill="black", font=font
        )
        for fmt in ["PNG", "PDF"]:
            buf = io.BytesIO()
            image.save(buf, fmt)
            d = extract("scan." + fmt, buf.getvalue())
            self.assertTrue(d["ocr"])
            self.assertEqual(d["facts"][0]["value"], "Тестовая компания")

    def test_project_defaults_import(self):
        data = {
            "project": {"name": "Склад"},
            "blocks": [
                {"id": "a", "name": "ПТО", "type": "pto"},
                {"id": "b", "type": "knowledge", "name": "Формы"},
            ],
        }
        r = self.c.post("/api/projects", json=data)
        self.assertEqual(r.status_code, 200)
        p = r.json()["project"]
        self.assertEqual(len({(b["x"], b["y"]) for b in p["blocks"]}), 3)
        self.assertEqual(len(p["links"]), 2)

    def test_scan_preview_and_permissions(self):
        buf = io.BytesIO()
        Image.new("RGB", (320, 240), "white").save(buf, "PNG")
        doc = self.upload("photo.png", buf.getvalue())
        url = self.path + "/docs/" + doc["id"] + "/scan/1"
        response = self.c.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(response.content)).size, (320, 240))
        outsider = TestClient(app, client=("127.0.0.1", 50000))
        outsider.headers["Authorization"] = (
            "Bearer " + outsider.post("/api/session").json()["token"]
        )
        self.assertEqual(outsider.get(url).status_code, 404)
