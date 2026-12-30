"""The three bases retain native records when visual cards disappear."""
import unittest
from test_shared_library import session, upload, snapshot
from server import source_scope


class BaseIndependence(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.blocks=[dict(id="site",type="object",name="Учебный объект"),
                     dict(id="own",type="organization",kind="Генподрядчик",name="ООО Наше"),
                     dict(id="foreign",type="organization",kind="Подрядчик",name="ООО Другое"),
                     dict(id="dept",type="pto",name="ПТО"),dict(id="knowledge",type="knowledge",name="Нормы")]
        state=self.c.post("/api/projects?own=own",json=dict(project=dict(name="Учебный проект"),blocks=self.blocks)).raise_for_status().json()
        self.url="/api/p/"+state["project"]["id"]
    def read(self,d):
        return self.c.get(self.url+"/docs/"+d["id"]).raise_for_status().json()
    def query(self,q):
        return self.c.post(self.url+"/command",json=dict(query=q,automatic=True)).raise_for_status().json()["result"]
    def remove(self,card):
        self.c.delete(self.url+"/blocks/"+card).raise_for_status()
    def test_contract_and_original_survive_card_removal(self):
        raw="Договор: У-777\nАванс: 17 %".encode()
        d=upload(self.c,self.url,"Договор.txt",raw,"project","foreign","contract")
        self.assertIn("17",self.query("Какой аванс по договору?")["answer"])
        foreign=upload(self.c,self.url,"Чужая карточка.txt","Организация: ООО Другое\nИНН: 7712345678".encode(),"organization","foreign","card")
        k=upload(self.c,self.url,"Правило.txt","Требование: условное правило".encode(),"knowledge","knowledge","standard")
        self.remove("foreign"); self.remove("dept"); self.remove("knowledge")
        for original in (d,foreign,k):
            current=self.read(original)
            for key in ("id","scope","revision","status","facts","digest"):
                self.assertEqual(current[key],original[key],key)
            self.assertTrue(set(current["blocks"]) <= {"root","site","own"})
        self.assertEqual(self.c.get(self.url+"/docs/"+d["id"]+"/file").content,raw)
        self.assertIn("17",self.query("Какой аванс по договору?")["answer"])
        self.assertGreaterEqual(self.c.delete(self.url+"/blocks/own").status_code,400)
        self.c.post(self.url+"/blocks",json=dict(id="foreign2",type="organization",kind="Подрядчик",name="ООО Другое",x=1100,y=200)).raise_for_status()
        self.assertIn("foreign2",self.read(d)["blocks"])
        self.assertIn("17",self.query("Какой аванс по договору?")["answer"])
        self.assertEqual(self.c.get(self.url+"/docs/"+d["id"]+"/file").content,raw)
    def test_removed_site_not_reclassified_as_project_wide(self):
        p={"blocks":[dict(id="root",name="x",type="project"),dict(id="a",name="A",type="object"),dict(id="b",name="B",type="object")],"docs":[],"drafts":[]}
        doc=dict(id="x",scope="project",kind="contract",blocks=["a"])
        p["docs"].append(doc); source_scope.ensure_all(p)
        p["blocks"]=p["blocks"][:1]+p["blocks"][2:]; source_scope.ensure_all(p)
        self.assertFalse(source_scope.eligible(p,doc)); self.assertEqual(doc["blocks"],["root"])
        p["blocks"].append(dict(id="c",name="A",type="object")); source_scope.ensure_all(p)
        self.assertTrue(source_scope.eligible(p,doc)); self.assertEqual(doc["blocks"],["c"])

