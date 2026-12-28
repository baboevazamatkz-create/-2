"""Independent HTTP holdouts: contextual source receipt, not keyword training."""
import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

tmp=tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"]=str(Path(tmp.name)/"conversation.sqlite3")
from server.main import app


def client():
    c=TestClient(app,client=("127.0.0.1",50000))
    c.headers["Authorization"]="Bearer "+c.post("/api/session").json()["token"]
    return c


class Conversation(unittest.TestCase):
    def setUp(self):
        self.c=client()
        self.new("Стенд Сирень")

    def new(self,title):
        state=self.c.post("/api/projects?own=org",json=dict(
            project=dict(name=title),
            blocks=[dict(id="site",type="object",name=title),
                    dict(id="org",type="organization",kind="Генподрядчик",name="Учебный")],
            links=[{"from":"site","to":"org","relation":"генподряд"}])).raise_for_status().json()
        self.url="/api/p/"+state["project"]["id"]

    def upload(self,name,body):
        a=self.c.post(self.url+"/upload",params={"scope":"project","block":"site"},
                      files={"file":(name,body.encode())}).raise_for_status().json()
        d=self.c.get(self.url+"/docs/"+a["uploaded"]).raise_for_status().json()
        return self.review(d)

    def review(self,d):
        self.c.post(self.url+"/docs/"+d["id"]+"/review",json=dict(
            status="confirmed",version=d["revision"],
            facts=[dict(key=f["key"],ref=f["ref"],value=f["value"],state="confirmed") for f in d["facts"]]
        )).raise_for_status()
        return self.c.get(self.url+"/docs/"+d["id"]).raise_for_status().json()

    def ask(self,query,context=None):
        result=self.c.post(self.url+"/command",json=dict(query=query,context=context,automatic=True)).raise_for_status().json()
        self.assertNotIn("chatReceipts",result["project"])
        return result

    def sources(self):
        d=self.upload("Договор Сирень.txt","Договор: СИ-47\nАванс: 18 %\nСрок монтажа оборудования составляет 47 рабочих дней.")
        self.upload("Инструкция.txt","Какой срок по этому договору? Срок хранения документации составляет 99 рабочих дней.")
        first=self.ask("Какой аванс по договору?")["result"]
        self.assertIn("18",first["answer"])
        self.assertTrue(first["context"],first)
        return d,first

    def test_actual_context_excludes_decoy_and_supports_ordinal(self):
        d,first=self.sources()
        second=self.ask("А по этому договору какой срок?",first["context"])["result"]
        self.assertIn("47 рабочих дней",second["answer"])
        self.assertNotIn("99 рабочих",second["answer"])
        self.assertTrue(all(s["doc"]==d["id"] for s in second["sources"]))
        self.assertTrue(second["context"])
        pronoun=self.ask("А по нему какой срок?",first["context"])["result"]
        self.assertIn("47 рабочих дней",pronoun["answer"])
        self.assertNotIn("99 рабочих",pronoun["answer"])
        ordinal=self.ask("Уточни по первому источнику",first["context"])["result"]
        self.assertTrue(ordinal["sources"],ordinal)
        self.assertTrue(all(s["doc"]==d["id"] for s in ordinal["sources"]))
        no_next=self.ask("Уточни по пятому источнику",first["context"])["result"]
        self.assertFalse(no_next["sources"])

    def test_forgery_and_stale_revision_and_cross_project_and_owner(self):
        d,first=self.sources()
        receipt=first["context"]
        for bad in (None,"bogus"):
            r=self.ask("А по этому договору какой срок?",bad)["result"]
            self.assertEqual(r["kind"],"clarify")
            self.assertFalse(r["sources"])
        action=self.ask("Создай письмо по этому договору",receipt)
        self.assertEqual(action["result"]["kind"],"clarify")
        self.assertFalse(action["project"]["drafts"])
        other=client()
        self.assertEqual(other.post(self.url+"/command",json={"query":"А по этому договору какой срок?","context":receipt}).status_code,404)
        self.review(d)
        stale=self.ask("А по этому договору какой срок?",receipt)["result"]
        self.assertIn("изменился",stale["answer"])
        self.assertFalse(stale["sources"])
        self.new("Стенд Базальт")
        crossed=self.ask("А по этому договору какой срок?",receipt)["result"]
        self.assertFalse(crossed["sources"])
        self.assertEqual(crossed["kind"],"clarify")

    def test_receipt_requires_same_organization_scope(self):
        _,first=self.sources()
        r=self.ask("А по этому договору какой срок по объекту Чужой?",first["context"])["result"]
        self.assertFalse(r["sources"])
        self.assertEqual(r["kind"],"clarify")
