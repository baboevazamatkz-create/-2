"""AOSR journal advice is never an asserted work quantity."""
import io
import unittest
from zipfile import ZipFile

from openpyxl import load_workbook
from server import forms
from server.execution_advisory import request, matches
from test_execution_grid import workbook
from test_derived_grounding import specimen
from test_shared_library import project,session,upload


def journal(second=True,title="Унифицированная форма № КС-6а"):
    book=load_workbook(io.BytesIO(workbook(second=second)))
    book.active["A1"]=title
    out=io.BytesIO()
    book.save(out); book.close()
    return out.getvalue()


class ExecutionAdvisoryTests(unittest.TestCase):
    base="Подготовь АОСР на укладку каменного бордюра по журналу КС-6"

    def test_request_and_exact_subject(self):
        self.assertEqual(request(self.base+" за май 2025 года, колонка F")["column"],"F")
        self.assertIsNone(request(self.base+" подпиши"))
        self.assertIsNone(request("Подготовь акт на укладку каменного бордюра по журналу КС-6"))
        self.assertTrue(matches("устройство водопровода диаметром 12 мм","Водопровод диаметром 12 мм"))
        self.assertFalse(matches("монтаж водопровода диаметром 12 мм","Демонтаж водопровода диаметром 12 мм"))
        self.assertFalse(matches("устройство водопровода диаметром 12 мм","Водопровод диаметром 14 мм"))
        self.assertFalse(matches("укладка бордюра","Укладка каменного бордюра"))

    def test_http_word_appendix_and_original_revocation(self):
        from server.storage import database
        c=session(); p=project(c,"Синтетическая площадка журнала")
        upload(c,p,"Форма-АОСР.docx",specimen("Акт освидетельствования скрытых работ"),
               "knowledge","rules","other",confirm=False)
        doc=upload(c,p,"Журнал-первичный.xlsx",journal(),"project","site","record",confirm=False)
        other=project(c,"Отдельный объект")
        upload(c,other,"Журнал-другого.xlsx",journal(False),"project","site","record",confirm=False)
        q="Какой фактический объём укладки каменного бордюра за май 2025, колонка F?"
        result=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()["result"]
        self.assertEqual(result["kind"],"answer",result)
        self.assertIn("25 м",result["answer"])
        for query,selected in [(self.base,False),(self.base+" за май 2025 года, колонка F",True)]:
            payload=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
            d=next(x for x in payload["project"]["drafts"] if x["id"]==payload["result"]["draft"])
            self.assertTrue(d["artifact"],d.get("failure"))
            proof=d["mappedPlan"]["executionProof"]
            self.assertEqual(proof["doc"],doc["id"])
            self.assertEqual(bool(proof["selected"]),selected)
            self.assertIsNone(d["fields"]["Объём — факт"])
            self.assertNotIn("Объём — факт",d["mappedPlan"]["slots"])
            url=p+"/orders/"+d["id"]+"/word"
            with ZipFile(io.BytesIO(c.get(url).raise_for_status().content)) as z:
                root=forms.xml(z.read("word/document.xml"))
                body=root.find(forms.W+"body")
                direct=[forms.content(x) for x in body if x.tag==forms.W+"p"]
                self.assertTrue(any("Журнал-первичный.xlsx" in x for x in direct))
                self.assertEqual(any("соответствует 25 м" in x for x in direct),selected)
                self.assertFalse(any("25 м" in forms.content(x) for x in root.iter(forms.W+"tbl")))
        # The verified artifact cannot be returned after original-byte tampering.
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=? AND doc=?",(b"changed",p.rsplit("/",1)[-1],doc["id"]))
        self.assertEqual(c.get(url).status_code,409)

    def test_wrong_journal_title_and_competing_rows(self):
        c=session(); p=project(c,"Синтетическая конкуренция")
        upload(c,p,"Форма-АОСР.docx",specimen("Акт освидетельствования скрытых работ"),
               "knowledge","rules","other",confirm=False)
        upload(c,p,"Не-КС6.xlsx",journal(title="Журнал учета выполненных работ"),"project","site","record",confirm=False)
        def draft():
            payload=c.post(p+"/command",json={"query":self.base+", колонка F","automatic":True}).raise_for_status().json()
            return next(x for x in payload["project"]["drafts"] if x["id"]==payload["result"]["draft"])
        d=draft()
        self.assertNotIn("executionProof",d["mappedPlan"])
        upload(c,p,"Журнал-1.xlsx",journal(),"project","site","record",confirm=False)
        upload(c,p,"Журнал-2.xlsx",journal(False),"project","site","record",confirm=False)
        d=draft()
        self.assertNotIn("executionProof",d["mappedPlan"])