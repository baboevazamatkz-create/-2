"""A bare acknowledgement may not authorize an unrelated partial draft."""
import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

tmp=tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"]=str(Path(tmp.name)/"consent-context.sqlite3")
from server.main import app


class ConsentContext(unittest.TestCase):
    def setUp(self):
        self.c=TestClient(app,client=("127.0.0.1",50000))
        self.c.headers["Authorization"]="Bearer "+self.c.post("/api/session").json()["token"]
        self.project=self.c.post("/api/lab").raise_for_status().json()["project"]
        self.url="/api/p/"+self.project["id"]

    def ask(self,query,**kw):
        r=self.c.post(self.url+"/command",json=dict(query=query,automatic=True,**kw)).raise_for_status().json()
        self.assertNotIn("lastCommand",r["project"])
        return r

    def pending(self):
        r=self.ask("Сначала покажи АОСР по загруженным документам на армирование плиты")
        d=r["project"]["drafts"][0]
        self.assertFalse(d["partial"])
        self.assertFalse(d["artifact"])
        return d["id"]

    def test_unrelated_answer_then_yes_is_not_partial_approval(self):
        key=self.pending()
        self.assertEqual(self.ask("Какой у нас аванс по этому объекту?")["result"]["kind"],"answer")
        refused=self.ask("Да")
        self.assertEqual(refused["result"]["kind"],"clarify")
        self.assertFalse(refused["project"]["drafts"][0]["partial"])
        self.assertFalse(refused["project"]["drafts"][0]["artifact"])
        refused=self.ask("Сделай из того, что есть")
        self.assertEqual(refused["result"]["kind"],"clarify")
        self.assertFalse(refused["project"]["drafts"][0]["partial"])
        explicit=self.ask("Сделай из того, что есть",task=key)
        self.assertEqual(explicit["result"]["draft"],key)
        self.assertTrue(explicit["project"]["drafts"][0]["partial"])
        self.assertTrue(explicit["project"]["drafts"][0]["artifact"].get("sha256"))

    def test_immediate_yes_remains_supported(self):
        key=self.pending()
        accepted=self.ask("Да")
        self.assertEqual(accepted["result"]["draft"],key)
        self.assertTrue(accepted["project"]["drafts"][0]["partial"])
        self.assertTrue(accepted["project"]["drafts"][0]["artifact"].get("sha256"))

    def test_intervening_clarification_instead_of_answer_is_also_fenced(self):
        self.pending()
        self.assertEqual(self.ask("Подпиши документ")["result"]["kind"],"clarify")
        rejected=self.ask("Да")
        self.assertEqual(rejected["result"]["kind"],"clarify")
        self.assertFalse(rejected["project"]["drafts"][0]["partial"])
