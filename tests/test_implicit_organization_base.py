"""The explicit own organization base can be used before a graph card exists."""
import io
import unittest
from docx import Document
from test_shared_library import session, project
from test_letter_sample import letter
from server.letter_sample import safe_inspect


class ImplicitOrganizationBase(unittest.TestCase):
    def fresh(self, c, blocks=None):
        r = c.post("/api/projects", json={"project": {"name":"Независимый объект"}, "blocks":blocks or []}).raise_for_status().json()
        return "/api/p/"+r["project"]["id"]

    def put(self,c,p,name,raw,scope=None):
        r=c.post(p+"/upload",params={"scope":scope} if scope else {},files={"file":(name,raw)}).raise_for_status().json()
        return r["uploaded"]

    def ask(self,c,p,query):
        return c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()

    def test_empty_project_explicit_organization_source_not_project_decoy(self):
        c=session();p=self.fresh(c)
        raw=letter("Специалист","НЕ ПЕРЕНОСИТЬ",anchored=True)
        key=self.put(c,p,"Исходящее обращение.docx",raw,"organization")
        self.put(c,p,"Другой объект.docx",letter("Иное лицо","ЧУЖОЙ",True),"project")
        query="Составь письмо о предоставлении допуска на площадку"
        r=self.ask(c,p,query)
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        self.assertFalse(r["project"].get("own"))
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],key)
        source=c.get(p+"/docs/"+key).raise_for_status().json()
        self.assertTrue(source["scopeExplicit"])
        self.assertEqual(source["status"],"review")
        msg="Просим согласовать предоставление допуска для обследования."
        d=c.post(p+"/orders",params={"key":d["id"],"version":r["project"]["version"]},json={
            "type":"correspondence","query":query,"template":key,"templateRevision":source["revision"],
            "partial":True,"correspondenceText":msg,
        }).raise_for_status().json()["project"]["drafts"][0]
        output=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        doc=Document(io.BytesIO(output))
        self.assertTrue(any(msg in x.text for x in doc.paragraphs))
        self.assertFalse(any("НЕ ПЕРЕНОСИТЬ" in x.text for x in doc.paragraphs))
        self.assertEqual(c.get(p+"/docs/"+key+"/file").content,raw)

    def test_specialized_letter_actions_use_same_own_layout(self):
        c=session();p=self.fresh(c)
        raw=letter("Специалист","НЕ ПЕРЕНОСИТЬ",anchored=True)
        key=self.put(c,p,"Исходящий документ.docx",raw,"organization")
        for query in ("Подготовь письмо о приостановлении работ",
                      "Составь уведомление о переносе сроков"):
            r=self.ask(c,p,query)
            self.assertEqual(r["result"]["kind"],"draft",r["result"])
            self.assertEqual(r["result"]["intent"],"correspondence")
            d=next(x for x in r["project"]["drafts"] if x["id"]==r["result"]["draft"])
            self.assertEqual(d["activeTemplate"],key)
            source=c.get(p+"/docs/"+key).raise_for_status().json()
            self.assertTrue(source["letterDerived"]["logoRetained"])
            self.assertFalse(r["project"].get("own"))
            self.assertEqual(c.get(p+"/docs/"+key+"/file").content,raw)

    def test_sender_role_not_assumed_general_contractor(self):
        c=session()
        r=c.post("/api/projects?own=ours",json={"project":{"name":"Новый объект"},"blocks":[
            {"id":"gen","type":"organization","kind":"Генподрядчик","name":"Другой генподрядчик"},
            {"id":"ours","type":"organization","kind":"Субподрядчик","name":"Моя организация"},
        ]}).raise_for_status().json()
        p="/api/p/"+r["project"]["id"]
        raw=letter("Специалист","СТАРОЕ",anchored=True)
        key=self.put(c,p,"Письмо наше.docx",raw,"organization")
        c.post(p+"/upload",params={"scope":"organization","block":"gen"},files={"file":("Письмо чужое.docx",letter("Другой","ЧУЖОЙ",True))}).raise_for_status()
        r=self.ask(c,p,"Составь письмо о доступе к зоне работ")
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        self.assertEqual(r["project"]["drafts"][0]["activeTemplate"],key)

    def test_no_fallback_to_participant_or_auto_scope(self):
        c=session();p=self.fresh(c,[{"id":"other","type":"organization","kind":"Генподрядчик","name":"Сторонний контрагент"}])
        raw=letter("Специалист","ЧУЖОЙ")
        self.put(c,p,"Письмо участника.docx",raw,"organization")
        r=self.ask(c,p,"Составь письмо о доступе к оборудованию")
        self.assertEqual(r["result"]["kind"],"clarify")
        q=self.fresh(c)
        key=self.put(c,q,"Письмо автоматически.docx",raw)
        self.assertFalse(c.get(q+"/docs/"+key).json()["scopeExplicit"])
        r=self.ask(c,q,"Составь письмо о доступе к оборудованию")
        self.assertEqual(r["result"]["kind"],"clarify")

    def test_completed_knowledge_example_never_silently_falls_to_training_act(self):
        c=session();p=self.fresh(c)
        f=Document()
        t=f.add_table(rows=3,cols=3)
        t.cell(0,0).merge(t.cell(0,2)).text="Акт осмотра выполненных работ"
        t.cell(1,0).text="Работы:";t.cell(1,1).text="Монтаж кабеля";t.cell(1,2).text="Завершено"
        t.cell(2,0).text="Подпись";t.cell(2,1).text="Старый подписант"
        out=io.BytesIO();f.save(out)
        self.put(c,p,"Пример акта.docx",out.getvalue(),"knowledge")
        r=c.post(p+"/orders",json={"type":"act","query":"Подготовить акт монтажа опоры","template":"builtin","partial":True}).raise_for_status().json()
        d=r["project"]["drafts"][0]
        self.assertFalse(d.get("artifact"))
        self.assertNotEqual(d["activeTemplate"],"builtin")
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
