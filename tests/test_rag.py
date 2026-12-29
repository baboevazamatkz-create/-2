import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from docx import Document
from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "qa.sqlite3")
from rag_examples import load_files, write

from server import knowledge
from server.main import app
from server.storage import database


class LocalTest(unittest.TestCase):
    def test_three_sources(self):
        folder = Path(tmp.name) / "input"
        write(folder)
        c = TestClient(app, client=("127.0.0.1", 50000))
        c.headers["Authorization"] = "Bearer " + c.post("/api/session").json()["token"]
        p = c.post("/api/projects?own=company", json={"project": {"name": "Терминал"}, "blocks": [{"id":"site", "type":"object", "name":"Терминал"}, {"id":"company", "type":"organization", "kind":"Генподрядчик", "name":"ООО СтройПроверка"}]}).json()[
            "project"
        ]
        url = "/api/p/" + p["id"]
        estimate = load_files(c, url, folder)["Смета.xlsx"][1]
        if knowledge.semantic_enabled():
            status = c.get(url + "/index").json()
            self.assertEqual(len(status), 9)
            with database() as con:
                self.assertEqual(
                    sum(status.values()),
                    con.execute(
                        "SELECT count(*) FROM local_vectors WHERE project=?", (p["id"],)
                    ).fetchone()[0],
                )

        def ask(query):
            return (
                c.post(url + "/command", json={"query": query, "automatic": True})
                .raise_for_status()
                .json()
            )

        def docx(q):
            r = ask(q)
            d = r["project"]["drafts"][0]
            self.assertNotEqual(d["activeTemplate"], "builtin")
            self.assertTrue(
                d["artifact"], (d["warnings"], d.get("failure"), r["result"])
            )
            raw = c.get(url + "/orders/" + d["id"] + "/word").raise_for_status().content
            text = "\n".join(l.text for l in Document(BytesIO(raw)).paragraphs)
            if "коммерческое предложение" in q:
                self.assertIn("Сумма", d["missing"])
                self.assertIsNone(d["fields"]["Сумма"])
                self.assertNotIn("⟦Сумма⟧", text)
            return text

        with (
            patch("server.providers.ask", side_effect=AssertionError),
            patch("server.providers.remote", side_effect=AssertionError),
        ):
            for n, v in [(2, "совпадает"), (20, "расходятся"), (99, "не найдено")]:
                response = ask(
                    "Какая сумма отведена на разработку котлована под фундамент Ф-"
                    + str(n)
                    + "?"
                )["result"]
                self.assertIn(v, response["answer"], response)
                if n == 2:
                    self.assertIn("1850000", response["answer"].replace(" ", ""))
                    self.assertEqual(len({f["doc"] for f in response["sources"]}), 2)
            self.assertIn(
                "48", ask("Когда проводят осмотр скрытых работ?")["result"]["answer"]
            )
            self.assertIn(
                "90 000 000", ask("Какая сумма договора?")["result"]["answer"]
            )
            self.assertIn(
                "1 850 000",
                ask(
                    "какая сумма выделено на разработку котлована под фундамент номер два"
                )["result"]["answer"],
            )
            self.assertIn(
                "не нашёл", ask("Какой прогноз погоды по проекту?")["result"]["answer"]
            )
            self.assertIn("БетонПример", ask("Кто субподрядчик?")["result"]["answer"])
            offer = docx(
                "Подготовь коммерческое предложение на устройство временной дороги"
            )
            for val in (
                "ООО Учебный порт",
                "000000000007",
                "временной дороги",
            ):
                self.assertIn(val, offer)
            self.assertNotIn("90 000 000", offer)
            act = docx("Подготовь АОСР на устройство фундамента Ф-2")
            for val in (
                "ООО БетонПример",
                "ООО Учебный порт",
                "КЖ-22",
                "B25",
                "11.03.2025",
            ):
                self.assertIn(val, act)
            d = c.get(estimate).json()
            c.post(
                estimate + "/review",
                json=dict(version=d["revision"], status="rejected", facts=[]),
            ).raise_for_status()
            self.assertNotIn(d["id"], c.get(url + "/index").json())
            self.assertNotIn(
                "1850000",
                ask("Стоимость котлована под фундамент Ф-2")["result"][
                    "answer"
                ].replace(" ", ""),
            )

    def test_free_text_and_plain_letterhead(self):
        folder = Path(tmp.name) / "contracts"
        folder.mkdir(exist_ok=True)

        def word(filename, *paragraphs):
            doc = Document()
            for line in paragraphs:
                doc.add_paragraph(line)
            doc.save(folder / (filename + ".docx"))

        word(
            "Договор генподряда",
            "Договор № П-102",
            "Заказчик: ТОО Север",
            "Генподрядчик: ТОО Кран",
            "Реквизиты заказчика: БИН 000000000042",
            "Сумма договора: 53 000 000 тг",
            "На разработку котлована под фундамент Ф-3 выделено 2 740 000 тг, объём 219 м³.",
            "Разработка котлована под фундамент Ф-1 — 64 м³.",
        )
        word("Рабочая документация", "Разработка котлована под фундамент Ф-3 — 219 м3.")
        word("Коммерческое предложение", "ТОО Кран · отдел продаж", "{{Текст предложения}}")
        c = TestClient(app, client=("127.0.0.1", 50000))
        c.headers["Authorization"] = "Bearer " + c.post("/api/session").json()["token"]
        url = (
            "/api/p/"
            + c.post("/api/projects?own=company", json={"project": {"name": "Корпус"}, "blocks":[{"id":"site","type":"object","name":"Корпус"},{"id":"company","type":"organization","kind":"Генподрядчик","name":"ТОО Кран"}]}).json()[
                "project"
            ]["id"]
        )
        load_files(c, url, folder)

        def ask(q):
            return (
                c.post(url + "/command", json={"query": q, "automatic": True})
                .raise_for_status()
                .json()
            )

        answer = ask("Сколько стоит разработка котлована под фундамент Ф-3?")["result"]
        self.assertIn("2 740 000", answer["answer"], answer)
        self.assertIn("совпадает", answer["answer"])
        self.assertIn("53 000 000", ask("Стоимость договора")["result"]["answer"])
        self.assertIn(
            "не найдено",
            ask("Стоимость котлована под фундамент Ф-1")["result"]["answer"],
        )
        d = ask("Сделай КП на устройство ограждения")["project"]["drafts"][0]
        self.assertTrue(d["artifact"], (d.get("failure"), d.get("warnings")))
        raw = c.get(url + "/orders/" + d["id"] + "/word").raise_for_status().content
        text = " ".join(p.text for p in Document(BytesIO(raw)).paragraphs)
        self.assertIn("Сумма", d["missing"])
        self.assertIsNone(d["fields"]["Сумма"])
        self.assertNotIn("⟦Сумма⟧", text)
        for val in [
            "ТОО Кран · отдел продаж",
            "ТОО Север",
            "ограждения",
            "000000000042",
        ]:
            self.assertIn(val, text)
