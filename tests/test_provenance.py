"""Manual confirmations preserve the source location without masquerading as a quotation."""
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

tmp = tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"] = str(Path(tmp.name) / "provenance.sqlite3")

from server import bridge, evidence, knowledge
from server.documents import MANUAL_REFERENCE, fact_reference
from server.main import app
from server.storage import database, project, identity


class Provenance(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, client=("127.0.0.1", 50000))
        response = self.c.post("/api/session").raise_for_status().json()
        self.c.headers["Authorization"] = "Bearer " + response["token"]
        p = self.c.post("/api/projects", json={"project": {"name": "Приёмка происхождения"}}).raise_for_status().json()["project"]
        self.pid = p["id"]
        self.path = "/api/p/" + self.pid
        self.original = self.c.post(
            self.path + "/upload",
            files={"file": ("Источник.txt", "Материал: Песок\nСертификат: Т-101".encode())},
        ).raise_for_status().json()["uploaded"]
        self.doc_url = self.path + "/docs/" + self.original

    def read(self):
        return self.c.get(self.doc_url).raise_for_status().json()

    def review(self, *, key=None, value=None, additional=()):
        doc = self.read()
        facts = [
            dict(
                key=key if f["key"] == "Материал" and key else f["key"],
                value=value if f["key"] == "Материал" and value else f["value"],
                ref=f["ref"], state="confirmed",
            )
            for f in doc["facts"]
        ]
        self.c.post(
            self.doc_url + "/review",
            json=dict(status="confirmed", version=doc["revision"], facts=facts + list(additional)),
        ).raise_for_status()
        return self.read()

    def test_manual_value_not_quoted_in_search_or_agent(self):
        old = self.read()
        doc = self.review(value="Щебень")
        fact = doc["facts"][0]
        self.assertEqual(fact["raw"], "Песок")
        self.assertEqual(fact["ref"], old["facts"][0]["ref"])
        self.assertEqual(doc["lines"], old["lines"])
        result = self.c.post(
            self.path + "/command", json={"query": "Какой материал указан?", "automatic": True},
        ).raise_for_status().json()["result"]
        self.assertIn("Ручное уточнение", result["answer"])
        self.assertIn("Щебень", result["answer"])
        self.assertNotIn("указано «", result["answer"])
        self.assertTrue(result["sources"][0]["ref"].endswith(MANUAL_REFERENCE))
        matches = self.c.get(self.path + "/search", params={"q": "Материал"}).raise_for_status().json()
        self.assertTrue(matches[0]["ref"].endswith(MANUAL_REFERENCE))
        with database() as con:
            p = project(con, identity(self.c.headers["Authorization"]), self.pid)
        fragments = bridge.masked_fragments(p, "Материал")
        self.assertIn("не цитата из оригинала", fragments[0]["text"])
        source = next(f for record in evidence.records(doc) for f in record.get("Материал"))
        self.assertFalse(source["original"])
        self.assertTrue(source["ref"].endswith(MANUAL_REFERENCE))
        defrag = list(knowledge.fragments(doc))
        self.assertTrue(defrag[0][1].endswith(MANUAL_REFERENCE))
        # Re-review does not convert a manual assertion into an original.
        again = self.review()
        self.assertTrue(fact_reference(again, 0, again["facts"][0]).endswith(MANUAL_REFERENCE))
        # Returning to originally parsed text and key restores original provenance.
        restored = self.review(value="Песок")
        self.assertEqual(fact_reference(restored, 0, restored["facts"][0]), fact["ref"])

    def test_manual_key_and_added_fact_are_marked(self):
        doc = self.read()
        edited = self.review(
            key="Работы",
            additional=[dict(key="Партия", value="В-001", state="confirmed", ref=doc["facts"][1]["ref"])],
        )
        facts = edited["facts"]
        self.assertEqual(fact_reference(edited, 0, facts[0]), facts[0]["ref"] + MANUAL_REFERENCE)
        self.assertEqual(fact_reference(edited, 1, facts[1]), facts[1]["ref"])
        self.assertEqual(fact_reference(edited, 2, facts[2]), facts[2]["ref"] + MANUAL_REFERENCE)
        # Legacy revision has no source_key; original facts in history preserve classification.
        for f in facts:
            f.pop("source_key", None)
        self.assertEqual(fact_reference(edited, 0, facts[0]), facts[0]["ref"] + MANUAL_REFERENCE)
