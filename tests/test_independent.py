"""Black-box acceptance: only uploads, reviews and public HTTP responses."""

import json
import os
import secrets
import tempfile
import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "independent.sqlite3")
from server.main import app


def word(*lines):
    page = Document()
    for line in lines:
        page.add_paragraph(line)
    return save(page)


def save(page):
    stream = BytesIO()
    page.save(stream)
    return stream.getvalue()


def client():
    c = TestClient(app, client=("127.0.0.1", 50000))
    c.headers["Authorization"] = "Bearer " + c.post("/api/session").json()["token"]
    return c


class Acceptance(unittest.TestCase):
    def setUp(self):
        for path in (
            "server.providers.remote",
            "server.providers.ask",
            "socket.getaddrinfo",
        ):
            stub = self.enterContext(patch(path, side_effect=AssertionError(path)))
            self.addCleanup(stub.assert_not_called)
        self.c = client()

    def new(self, name):
        model = dict(
            project=dict(name=name),
            blocks=[
                dict(id="site", type="object", name=name),
                dict(id="org", type="organization", kind="Генподрядчик", name="Макет"),
                dict(id="rules", type="knowledge", name="Нормы"),
            ],
            links=[{"from": "site", "to": "org", "relation": "генподряд"}],
        )
        r = self.c.post("/api/projects?own=org", json=model).raise_for_status().json()
        self.semantic = r["semantic"]
        self.url = "/api/p/" + r["project"]["id"]
        return self.url

    def review(self, doc, status="confirmed", **kwargs):
        body = dict(
            status=status,
            version=doc["revision"],
            facts=[
                dict(key=f["key"], ref=f["ref"], value=f["value"], state="confirmed")
                for f in doc["facts"]
            ],
        )
        addr = self.url + "/docs/" + doc["id"]
        self.c.post(addr + "/review", json={**body, **kwargs}).raise_for_status()
        return self.c.get(addr).json()

    def upload(self, name, data, scope="project", *, pending=False, **kwargs):
        r = (
            self.c.post(
                self.url + "/upload",
                params={
                    "scope": scope,
                    "block": {
                        "project": "site",
                        "organization": "org",
                        "knowledge": "rules",
                    }[scope],
                },
                files={"file": (name, data)},
            )
            .raise_for_status()
            .json()
        )
        d = self.c.get(self.url + "/docs/" + r["uploaded"]).json()
        return d if pending else self.review(d, **kwargs)

    def ask(self, q, **extra):
        return (
            self.c.post(
                self.url + "/command", json=dict(query=q, automatic=True, **extra)
            )
            .raise_for_status()
            .json()
        )

    def search(self, q):
        return (
            self.c.get(self.url + "/search", params={"q": q}).raise_for_status().json()
        )

    def draft(self, query):
        r = self.ask(query)
        self.assertEqual(r["result"]["kind"], "draft", r["result"])
        return next(
            d for d in r["project"]["drafts"] if d["id"] == r["result"]["draft"]
        )

    def download(self, d):
        self.assertEqual(
            d["stage"], "verified", (d["warnings"], d.get("failure"), d["conflicts"])
        )
        raw = (
            self.c.get(self.url + "/orders/" + d["id"] + "/word")
            .raise_for_status()
            .content
        )
        self.assertEqual(sha256(raw).hexdigest(), d["artifact"]["sha256"])
        return raw

    def circuit(self):
        self.new("Стенд Лазурь")
        self.work = "Промывка контура К-8"
        self.cert = "ПС-" + secrets.token_hex(5)
        self.journal = self.upload(
            "Журнал.csv",
            "Дата;Работы;Материал;Партия;Участок\n"
            "11.05.2025;Промывка контура К-80;Раствор;А-17;Цех\n"
            "12.05.2025;Промывка контура К-8;Раствор;А-71;Цех\n",
        )
        self.upload(
            "Договор.txt", "Договор: У-21\nСумма: 9000000\nОбъект: Стенд Лазурь"
        )
        self.proof = self.upload(
            "Паспорт.txt",
            f"Сертификат: {self.cert}\nПартия: А-71\nМатериал: Раствор",
            "organization",
        )
        self.upload(
            "Сертификат.txt",
            "Сертификат: СОСЕДНИЙ\nПартия: А-17\nМатериал: Раствор",
            "organization",
        )
        self.rule = self.upload(
            "Регламент.txt",
            f"Работы: {self.work}\nТребуется: выдержка 37 минут",
            "knowledge",
        )

    def test_cross_base_answer_and_search(self):
        self.circuit()
        for query, source in [
            ("Промывка", self.journal),
            (self.cert, self.proof),
            ("выдержка", self.rule),
        ]:
            hits = self.search(query)
            self.assertTrue(
                any(
                    h["doc"] == source["id"]
                    and h["scope"] == source["scope"]
                    and h["ref"]
                    for h in hits
                )
            )
        if self.semantic:
            self.assertEqual(len(self.c.get(self.url + "/index").json()), 5)
        r = self.ask("Какой сертификат и что требуется для промывки контура К-8?")[
            "result"
        ]
        self.assertIn(self.cert, r["answer"])
        self.assertIn("37 минут", r["answer"])
        self.assertEqual(
            {f["scope"] for f in r["sources"]}, {"knowledge", "organization", "project"}
        )
        self.assertNotIn("СОСЕДНИЙ", str(r))
        for q in (
            "Какой сертификат для промывки контура К-81?",
            "Какой протокол у промывки контура К-8?",
        ):
            self.assertFalse(self.ask(q)["result"]["sources"])

    def test_table_form_lineage_and_reissue(self):
        self.circuit()
        self.upload(
            "Карта допуска.docx", word("Карта списания", "{{Работы}}"), "knowledge"
        )
        page = Document()
        page.add_heading("Карта допуска", 1)
        table = page.add_table(0, 2)
        for label in (
            "Работы",
            "Дата работ",
            "Сертификат",
            "Требуется",
            "Протокол",
            "Сумма",
        ):
            table.add_row().cells[0].text = label
        form = self.upload("97.docx", save(page), "organization")
        q = "Заполни, пожалуйста, карту допуска для промывки контура К-8 с пропусками"
        d = self.draft(q)
        self.assertEqual(d["activeTemplate"], form["id"])
        self.assertEqual(
            set(d["fields"]),
            set(d["missing"]) | {"Работы", "Дата работ", "Сертификат", "Требуется"},
        )
        self.assertEqual(set(d["missing"]), {"Сумма", "Протокол"})
        for key, doc in [
            ("Сертификат", self.proof),
            ("Требуется", self.rule),
            ("Дата работ", self.journal),
        ]:
            field = d["fields"][key]
            self.assertEqual(
                (field["doc"], field["revision"]), (doc["id"], doc["revision"])
            )
            self.assertTrue(field["ref"])
        raw = self.download(d)
        self.assertEqual(
            [r.cells[1].text for r in Document(BytesIO(raw)).tables[0].rows],
            [
                self.work,
                "12.05.2025",
                self.cert,
                "выдержка 37 минут",
                "⟦Протокол⟧",
                "⟦Сумма⟧",
            ],
        )
        package = self.c.get(
            self.url + "/orders/" + d["id"] + "/package"
        ).raise_for_status()
        with ZipFile(BytesIO(package.content)) as z:
            proof = json.loads(z.read("manifest.json"))
            self.assertEqual(z.read("draft.docx"), raw)
            self.assertEqual(
                {f["key"]: f["value"] for f in proof["linkEvidence"]}["Партия"], "А-71"
            )
            self.assertEqual(
                set(proof["sources"]),
                {f["id"] for f in (self.journal, self.rule, self.proof, form)},
            )
        self.c = TestClient(app, client=("127.0.0.1", 50000), headers=dict(self.c.headers))
        again = self.ask("Пришли файл")
        self.assertEqual(again["result"]["kind"], "download")
        self.assertEqual(again["project"]["drafts"][0]["artifact"], d["artifact"])
        self.assertEqual(self.download(d), raw)
        self.review(form, status="rejected")
        for endpoint in ("word", "package"):
            self.assertEqual(
                self.c.get(
                    self.url + "/orders/" + d["id"] + "/" + endpoint
                ).status_code,
                409,
            )

    def test_revision_time_and_batch(self):
        self.circuit()
        later = self.upload(
            "Паспорт.txt",
            "Сертификат: НОВЫЙ\nПартия: А-71\nМатериал: Раствор",
            "organization",
            pending=True,
        )
        matches = self.search("Сертификат")
        candidate = next(h for h in matches if h["doc"] == later["id"] and "НОВЫЙ" in h["text"])
        self.assertTrue(candidate["provisional"])
        self.assertIn("не проверено", candidate["warning"])
        self.assertNotIn("НОВЫЙ", self.ask("Какой паспорт качества у промывки контура К-8?")["result"]["answer"])
        later = self.review(later, replaces=self.proof["id"])
        self.assertNotIn(self.cert, str(self.search("Сертификат")))
        self.assertNotIn(self.proof["id"], self.c.get(self.url + "/index").json())
        self.upload(
            "Сертификат2.txt",
            "Сертификат: ИСТЁК\nДействует до: 01.01.2001\nПартия: А-71\nМатериал: Раствор",
            "organization",
        )
        self.assertNotIn("ИСТЁК", str(self.search("Сертификат")))
        q = "Какой паспорт качества у промывки контура К-8?"
        self.assertIn("НОВЫЙ", self.ask(q)["result"]["answer"])
        self.review(later, status="rejected")
        self.assertFalse(self.ask(q)["result"]["sources"])
        self.assertNotIn(self.cert, str(self.search("Сертификат")))

    def rotor(self):
        self.new("Стенд Янтарь")
        self.upload(
            "Журнал.docx",
            word(
                "Журнал",
                "Вид работ: Балансировка ротора",
                "Дата выполнения работ: 13.06.2025",
                "Материал: Лента",
                "Партия: А-71",
            ),
        )
        self.upload(
            "Протокол испытаний.txt",
            "Работы: Балансировка ротора\nПротокол: ЯНТАРЬ-94",
            "organization",
        )
        self.upload(
            "Регламент.txt",
            "Работы: Балансировка ротора\nТребуется: контроль вибрации",
            "knowledge",
        )

    def test_title_and_slot_mutation(self):
        self.rotor()
        nonce = secrets.token_hex(4)
        title = "Лист наладки " + nonce
        q = "Составь лист наладки " + nonce + " по балансировке ротора"

        def form(name, heading, key, **kwargs):
            page = Document()
            page.add_heading(heading, 1)
            p = page.add_paragraph()
            p.add_run("{{Раб")
            p.add_run("оты}}")
            page.sections[0].footer.paragraphs[0].text = "[[" + key + "]]"
            return self.upload(name, save(page), "knowledge", **kwargs)

        one = form("a.docx", title, "Протокол")
        two = form("b.docx", "Лист контроля", "Требуется")
        d = self.draft(q)
        self.assertEqual(d["activeTemplate"], one["id"])

        def footer(d):
            return (
                Document(BytesIO(self.download(d)))
                .sections[0]
                .footer.paragraphs[0]
                .text
            )

        self.assertEqual(footer(d), "ЯНТАРЬ-94")
        form("b.docx", title, "Требуется", replaces=two["id"])
        self.assertEqual(self.draft(q + ".")["stage"], "blocked")
        form("a.docx", "Лист контроля", "Протокол", replaces=one["id"])
        self.assertEqual(
            self.c.get(self.url + "/orders/" + d["id"] + "/word").status_code, 409
        )
        after = self.draft(q)
        self.assertEqual(after["title"], title)
        self.assertEqual(footer(after), "контроль вибрации")
        self.assertEqual(set(after["fields"]), {"Работы", "Требуется"})
        self.assertEqual(after["fields"]["Требуется"]["scope"], "knowledge")

    def test_owners_projects_and_downloads(self):
        self.circuit()
        old = self.url
        self.rotor()
        self.assertNotIn(self.cert, str(self.search("Сертификат")))
        self.assertNotIn(
            self.cert, str(self.ask("Какой сертификат у балансировки ротора?"))
        )
        self.assertEqual(self.ask("Пришли файл")["result"]["kind"], "clarify")
        self.upload(
            "97.docx", word("Лист наладки", "{{Работы}}", "{{Протокол}}"), "knowledge"
        )
        d = self.draft("Оформи лист наладки по балансировке ротора")
        self.download(d)
        order = "/orders/" + d["id"]
        self.assertEqual(self.c.get(old + order + "/word").status_code, 404)
        self.assertEqual(
            self.c.post(
                old + "/command", json=dict(query="Пришли файл", task=d["id"])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.c.get(self.url + "/docs/" + self.proof["id"] + "/file").status_code,
            404,
        )
        package = self.c.get(self.url + order + "/package").raise_for_status()
        with ZipFile(BytesIO(package.content)) as z:
            self.assertNotIn(self.cert, z.read("manifest.json").decode())
        outsider = client()
        for method, path, data in [
            ("GET", "/search?q=Ротор", None),
            ("GET", "/index", None),
            ("POST", "/activate", None),
            ("GET", "/docs/" + d["activeTemplate"] + "/file", None),
            ("POST", "/command", dict(query="Пришли файл")),
            ("GET", order + "/word", None),
            ("GET", order + "/package", None),
            ("GET", "/integrations", None),
        ]:
            for c, code in [(outsider, 404), (TestClient(app, client=("127.0.0.1", 50000)), 401)]:
                r = c.request(method, self.url + path, json=data)
                self.assertEqual(r.status_code, code, path)
                self.assertNotIn("ЯНТАРЬ-94", r.text)

    def test_unrelated_work_cannot_supply_price_or_volume(self):
        self.new("Стенд Янтарь")
        self.upload(
            "Смета.csv", "Работы;Объём;Единица;Сумма\nБалансировка ротора;8;шт;72500\n"
        )
        self.upload(
            "Рабочая документация.txt", "Работы: Покраска ротора\nОбъём: 8\nЕдиница: шт"
        )
        price = self.ask("Сколько стоит балансировка ротора?")["result"]
        self.assertIn("72 500", price["answer"])
        self.assertNotIn("совпадает", price["answer"])
        self.assertNotIn(
            "72 500", self.ask("Сколько стоит покраска ротора?")["result"]["answer"]
        )

    def test_relink_and_conflicting_evidence(self):
        self.circuit()
        form = self.upload(
            "КП.docx",
            word("Карта допуска", "{{Работы}}", "{{Сертификат}}"),
            "knowledge",
        )
        q = "Сформируй карту допуска по промывке контура К-8"
        d = self.draft(q)
        self.assertEqual(d["activeTemplate"], form["id"])
        self.assertEqual(d["fields"]["Сертификат"]["value"], self.cert)
        self.download(d)
        # The question and form stay the same. Only the reviewed batch changes.
        facts = [
            dict(
                key=f["key"],
                ref=f["ref"],
                state="confirmed",
                value="А-17" if f["value"] == "А-71" else f["value"],
            )
            for f in self.journal["facts"]
        ]
        self.review(self.journal, facts=facts)
        changed = self.draft(q)
        self.assertEqual(changed["fields"]["Сертификат"]["value"], "СОСЕДНИЙ")
        self.assertNotIn(self.cert, changed["body"])
        self.assertNotEqual(changed["artifact"]["sha256"], d["artifact"]["sha256"])
        self.upload(
            "Сертификат3.txt",
            "Сертификат: ПРОТИВОРЕЧИЕ\nПартия: А-17\nМатериал: Раствор",
            "organization",
        )
        conflict = self.draft(q)
        self.assertEqual(conflict["stage"], "blocked")
        self.assertIsNone(conflict["fields"]["Сертификат"])
        self.assertEqual(
            self.c.get(self.url + "/orders/" + d["id"] + "/word").status_code, 409
        )
        self.assertFalse(
            self.ask("Какой сертификат для промывки контура К-8?")["result"]["sources"]
        )

    def test_unrecognized_letter_does_not_route_to_checklist(self):
        self.new("Испытательный участок")
        for query in (
            "Составь письмо о недостатках поставки и потребуй замену кабеля",
            "Подготовь письмо о недостатках выполненной отделки",
        ):
            result = self.ask(query)
            self.assertEqual(result["result"]["kind"], "clarify")
            self.assertEqual(result["result"]["intent"], "purpose")
            self.assertIn("бланка", result["result"]["answer"])
            self.assertFalse(result["project"]["drafts"])
        self.assertEqual(
            self.ask("Каких документов недостает для сдачи?")["result"]["intent"],
            "checklist",
        )

    def test_local_file_delivery_is_not_external_send(self):
        self.circuit()
        self.upload(
            "Бланк.docx",
            word("Карта допуска", "{{Работы}}", "{{Сертификат}}"),
            "knowledge",
        )
        d = self.draft("Сформируй карту допуска по промывке контура К-8")
        baseline = self.download(d)
        r = self.ask("Отправь мне файл")
        self.assertEqual(r["result"]["kind"], "download")
        self.assertEqual(r["result"]["draft"], d["id"])
        self.assertEqual(self.download(d), baseline)
        for query in (
            "Отправь файл заказчику", "Отправь мне файл на почту",
            "Отправь мне файл и подпиши"
        ):
            r = self.ask(query)
            self.assertEqual(r["result"]["intent"], "restricted")
            self.assertNotEqual(r["result"]["kind"], "download")

    def test_requested_quantity_reads_reviewed_work_line(self):
        self.new("Стенд Кремень")
        estimate = self.upload(
            "Смета.csv",
            "Работы;Объём;Единица;Сумма\n"
            "Монтаж кабеля ППГнг;317;м;91000 руб.\n"
            "Окраска труб;86;м;12000 руб.\n",
        )
        for query in (
            "Сколько нужно кабеля ППГнг по смете?",
            "Сколько кабеля ППГнг?",
            "Какой объём монтажа кабеля ППГнг?",
        ):
            result = self.ask(query)["result"]
            self.assertIn("317 м", result["answer"])
            self.assertNotIn("86 м", result["answer"])
            self.assertEqual({f["doc"] for f in result["sources"]}, {estimate["id"]})
            self.assertTrue(
                any(f.get("key") == "Объём" and f["value"] == "317" and f["ref"]
                    for f in result["sources"])
            )
            self.assertTrue(any(f.get("key") == "Единица" for f in result["sources"]))
        self.upload(
            "Рабочая документация.txt",
            "Работы: Монтаж кабеля ППГнг\nОбъём: 330\nЕдиница: м",
        )
        result = self.ask("Сколько кабеля ППГнг?")["result"]
        self.assertIn("разные объёмы", result["answer"])
        self.assertEqual({f["scope"] for f in result["sources"]}, {"project"})
        self.assertIn("317 м", self.ask("Сколько кабеля ППГнг по смете?")["result"]["answer"])
        self.assertNotIn("317 м", self.ask("Сколько кабеля другого типа?")["result"]["answer"])

    def test_unknown_and_incomplete_form(self):
        self.rotor()
        self.upload(
            "АОСР.docx",
            word("Лист наладки", "{{Работы}}", "{{Сертификат}}", "{{Подписант}}"),
            "knowledge",
        )
        self.upload(
            "Сертификат.txt",
            "Сертификат: ЛОЖНЫЙ\nПартия: А-71\nМатериал: Бумага",
            "organization",
        )
        self.upload(
            "Приказ.txt",
            "Приказ: Д-91\nПолномочия: письма\nФИО: Сотрудник",
            "organization",
        )
        q = "Подготовь лист наладки для балансировки ротора"
        d = self.draft(q)
        self.assertEqual(d["stage"], "review")
        self.assertFalse(d["artifact"])
        unknown = self.ask("Заполни наряд К-701 с пропусками")
        self.assertEqual(unknown["result"]["kind"], "clarify")
        self.assertFalse(unknown["project"]["drafts"][0]["partial"])
        self.assertEqual(set(d["missing"]), {"Сертификат", "Подписант"})
        self.assertEqual(self.draft(q + " Р-123 с пропусками")["stage"], "blocked")
        self.assertEqual(self.ask(q + " и подпиши")["result"]["intent"], "restricted")

    def test_blank_order_routes_to_own_form(self):
        self.new("Площадка")
        def template(footer):
            d = Document()
            d.add_heading("Приказ о назначении", 1)
            d.add_paragraph("{{Объект}}")
            d.add_paragraph("{{Подписант}}")
            d.sections[0].footer.paragraphs[0].text = footer
            return save(d)
        own = self.upload("Форма 16.docx", template("СОБСТВЕННАЯ ФОРМА"), "organization")
        self.assertEqual(own["kind"], "custom_form")
        self.upload("Общий приказ.docx", template("ЧУЖОЙ МАКЕТ"), "knowledge")
        self.upload("Шаблон отчёта.docx", word("Отчёт", "{{Объект}}"), "organization")
        draft = self.draft("Подготовь приказ о назначении для инспекции с пропусками")
        self.assertEqual(draft["activeTemplate"], own["id"])
        self.assertIn("Подписант", draft["missing"])
        doc = Document(BytesIO(self.download(draft)))
        self.assertEqual(doc.sections[0].footer.paragraphs[0].text, "СОБСТВЕННАЯ ФОРМА")
        self.assertIn("⟦Подписант⟧", "\n".join(p.text for p in doc.paragraphs))
        self.assertTrue(all(value is None for value in draft["fields"].values()))
        # Two own forms with equal titles are not guessed.
        self.upload("Форма 17.docx", template("ВТОРАЯ СОБСТВЕННАЯ"), "organization")
        self.assertEqual(self.draft("Подготовь приказ о назначении для аудита с пропусками")["stage"], "blocked")

    def test_subject_is_not_deliverable(self):
        self.new("Площадка")
        self.upload("Наряд.docx", word("Наряд", "{{Подписант}}"), "organization")
        response = self.ask("Напиши отчёт о наряде")
        self.assertNotEqual(response["result"]["intent"], "custom")
        self.assertFalse(response["project"]["drafts"])


    def test_native_pending_layout_is_not_evidence(self):
        self.new("Площадка")
        form = self.upload("Локальный.docx", word("Лист инспекции", "{{Объект}}", "{{Работы}}", "{{Подписант}}"),
                           "organization", pending=True)
        self.upload("Договор.txt", "Объект: Площадка\nДоговор: Д-17", "project")
        d = self.draft("Создай лист инспекции")
        self.assertEqual(d["activeTemplate"], form["id"])
        self.assertTrue(d["layoutOnly"])
        self.assertTrue(all(v is None for v in d["fields"].values()))
        self.assertIn("⟦Работы⟧", "\n".join(p.text for p in Document(BytesIO(self.download(d))).paragraphs))
        package = self.c.get(self.url + "/orders/" + d["id"] + "/package").raise_for_status()
        with ZipFile(BytesIO(package.content)) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertTrue(manifest["sources"][form["id"]]["layoutOnly"])
            self.assertEqual(manifest["sources"][form["id"]]["reasons"], ["Бланк"])
        stored = self.c.get(self.url + "/docs/" + form["id"]).json()
        self.assertEqual(stored["status"], "review")
        self.assertNotEqual(stored["status"], "confirmed")
        self.review(stored, status="rejected")
        self.assertEqual(self.c.get(self.url + "/orders/" + d["id"] + "/word").status_code, 409)
