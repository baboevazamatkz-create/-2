import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from test_shared_library import project, session, snapshot, promote


def form():
    d = Document()
    d.sections[0].header.paragraphs[0].text = "ООО «Уникальная шапка ФИКТИВНАЯ ФИРМА»"
    d.add_paragraph("Исполнитель:")
    d.add_paragraph("")
    d.add_paragraph("Подпись: {{Подписант}}")
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


class LayoutOnly(unittest.TestCase):
    def test_automatic_native_layout_unsigned_word_and_revocation(self):
        c = session()
        org = c.post("/api/organizations", json={"name":"Тестовая фирма"}).raise_for_status().json()["id"]
        path = project(c, "Испытательный объект", org)
        raw = form()
        uploaded = c.post(path+"/upload", params={"block":"company","scope":"organization"},
                          files={"file":("Документ-7.docx",raw)}).raise_for_status().json()
        key=uploaded["uploaded"]
        doc=c.get(path+"/docs/"+key).raise_for_status().json()
        query="Сделать письмо в адрес заказчика"
        def command(**extra):
            return c.post(path+"/command", json={"query":query, "automatic":True,
                          "version":snapshot(c,path)["project"]["version"], **extra})
        # An otherwise identical project-base form must not supersede the own
        # organization's stationery.
        decoy=Document(io.BytesIO(raw))
        decoy.sections[0].header.paragraphs[0].text="НЕИСПОЛЬЗОВАТЬ ПРОЕКТ"
        buf=io.BytesIO()
        decoy.save(buf)
        c.post(path+"/upload",params={"block":"site","scope":"project"},
               files={"file":("Фирменный бланк.docx",buf.getvalue())}).raise_for_status()
        for title in ("Приказ о назначении", "Договор подряда", "Письмо о завершении работ"):
            legal=Document(io.BytesIO(raw))
            legal.paragraphs[0].text=title
            legal.add_paragraph("Настоящим уведомляем, что работы завершены в полном объёме.")
            legal_buf=io.BytesIO()
            legal.save(legal_buf)
            c.post(path+"/upload",params={"block":"company","scope":"organization"},
                   files={"file":(title+".docx",legal_buf.getvalue())}).raise_for_status()
        result=command().raise_for_status().json()
        self.assertEqual(result["result"]["kind"],"draft",result["result"])
        draft=next(d for d in result["project"]["drafts"] if d["id"]==result["result"]["draft"])
        self.assertEqual(draft["activeTemplate"],key)
        actual=c.get(path+"/docs/"+key).json()
        self.assertEqual(actual["status"],"review")
        self.assertNotEqual(actual["revision"],doc["revision"])
        self.assertEqual(actual["facts"],doc["facts"])
        self.assertEqual(c.get(path+"/docs/"+key+"/file").content,raw)
        self.assertEqual(promote(c,path,actual,"organization","company").status_code,409)
        self.assertNotIn(key,c.get(path+"/index").json())
        text="Просим согласовать расположение входной группы."
        saved=c.post(path+"/orders", params={"key":draft["id"],"version":result["project"]["version"]},
                     json={"type":"correspondence","query":query,"template":key,"templateRevision":actual["revision"],
                           "partial":True,"correspondenceText":text}).raise_for_status().json()
        d=saved["project"]["drafts"][0]
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        url=path+"/orders/"+draft["id"]
        out=Document(io.BytesIO(c.get(url+"/word").raise_for_status().content))
        self.assertIn(text,"\n".join(p.text for p in out.paragraphs))
        self.assertIn("Уникальная шапка",out.sections[0].header.paragraphs[0].text)
        with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            src=manifest["sources"][key]
            self.assertTrue(src["layoutOnly"])
            self.assertEqual(src["reasons"],["Бланк"])
            self.assertEqual(z.read(src["file"]),raw)
        c.post(path+"/docs/"+key+"/review",json={"status":"rejected","version":actual["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(url+"/word").status_code,409)

    def test_two_native_letterheads_do_not_silently_choose(self):
        c=session()
        path=project(c,"Объект для нескольких бланков")
        for marker in ("ПЕРВЫЙ", "ВТОРОЙ"):
            d=Document(io.BytesIO(form()))
            d.sections[0].header.paragraphs[0].text=marker
            buf=io.BytesIO()
            d.save(buf)
            c.post(path+"/upload",params={"block":"company","scope":"organization"},
                   files={"file":(f"Фирменный бланк {marker}.docx",buf.getvalue())}).raise_for_status()
        result=c.post(path+"/command",json={"query":"Сделать письмо в адрес заказчика",
               "automatic":True}).raise_for_status().json()["result"]
        self.assertEqual(result["kind"],"clarify",result)
        self.assertIn("Учебный бланк не использован",result["answer"])
