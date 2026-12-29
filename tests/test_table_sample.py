"""Independent actual HTTP holdouts for clean merged table specimen geometry."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from server import forms
from test_shared_library import project, session, upload


def example(title, old_marker, rows=20, columns=8):
    doc=Document()
    doc.add_paragraph(title+" № 99")
    for count,cols in ((rows,columns),(12,6)):
        table=doc.add_table(rows=count,cols=cols)
        table.cell(0,0).merge(table.cell(0,cols-1)).text="Объект: "+old_marker
        table.cell(1,0).text="Работы"
        table.cell(1,1).merge(table.cell(1,cols-1)).text="ПРЕЖНИЕ РАБОТЫ "+old_marker
        table.cell(2,0).merge(table.cell(4,0)).text="Материал"
        table.cell(2,1).text="СТАРЫЙ МАТЕРИАЛ "+old_marker
        table.cell(5,0).text="Дата работ"
        table.cell(5,1).text="01.01.2020"
        table.cell(6,0).text="Представитель организации: "+old_marker
        table.cell(7,0).text="Подписант: Старое Имя "+old_marker
        table.cell(8,0).text="Нераспознанные прежние сведения "+old_marker
        table.cell(9,0).text="Чертёж"
        table.cell(9,1).text="OLD-123"
        table.cell(10,1).text="(наименование объекта капитального строительства)"
        table.cell(11,0).text="1. К освидетельствованию предъявлены следующие работы"
    doc.add_paragraph("Старые данные "+old_marker)
    out=io.BytesIO();doc.save(out);return out.getvalue()


def shape(raw):
    with ZipFile(io.BytesIO(raw)) as z:
        root=forms.xml(z.read("word/document.xml"))
    W=forms.W
    return [
        (len(tbl.findall(W+"tr")),len(tbl.findall(W+"tblGrid/"+W+"gridCol")),
         [[(tc.findtext(W+"tcPr/"+W+"gridSpan",""), tc.find(W+"tcPr/"+W+"gridSpan").get(W+"val") if tc.find(W+"tcPr/"+W+"gridSpan") is not None else "",
            tc.find(W+"tcPr/"+W+"vMerge").get(W+"val","continue") if tc.find(W+"tcPr/"+W+"vMerge") is not None else "") for tc in tr.findall(W+"tc")] for tr in tbl.findall(W+"tr")])
        for tbl in root.iter(W+"tbl")
    ]


class DerivedTable(unittest.TestCase):
    def check(self,title,query,scope,block,confirm=False):
        c=session();p=project(c,"Новый стенд")
        marker="НЕПЕРЕНОСИТЬ-СТАРОЕ"
        raw=example(title,marker)
        src=upload(c,p,"Документ-9.docx",raw,scope,block,"other",confirm=confirm)
        r=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],src["id"],(r["result"],d["warnings"]))
        self.assertEqual(d["title"],title)
        self.assertTrue(d["layoutOnly"])
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        self.assertTrue(all(v is None for v in d["fields"].values()))
        url=p+"/orders/"+d["id"]
        output=c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(raw),shape(output))
        with ZipFile(io.BytesIO(output)) as z:
            xml=z.read("word/document.xml").decode()
            for forbidden in (marker,"ПРЕЖНИЕ РАБОТЫ","СТАРЫЙ МАТЕРИАЛ","01.01.2020","OLD-123","Старое Имя"):
                self.assertNotIn(forbidden,xml)
            self.assertIn(title,xml)
            self.assertGreaterEqual(xml.count("[уточнить]"),2)
            self.assertNotIn("⟦",xml)
            self.assertIn("Объект",d["missing"])
            self.assertIn("Работы",d["missing"])
            self.assertIn("(наименование объекта капитального строительства)",xml)
            self.assertIn("1. К освидетельствованию предъявлены следующие работы",xml)
        self.assertEqual(c.get(p+"/docs/"+src["id"]+"/file").content,raw)
        with ZipFile(io.BytesIO(c.get(url+"/package").raise_for_status().content)) as z:
            info=json.loads(z.read("manifest.json"))["sources"][src["id"]]
            self.assertTrue(info["layoutOnly"])
            self.assertFalse(info["originalIncluded"])
            self.assertNotIn("file",info)
        actual=c.get(p+"/docs/"+src["id"]).json()
        c.post(p+"/docs/"+src["id"]+"/review",json={"status":"rejected","version":actual["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(url+"/word").status_code,409)

    def test_aosr_template_from_knowledge_completed_sample(self):
        self.check("Акт освидетельствования скрытых работ","Составь АОСР","knowledge","rules")

    def test_unrelated_unknown_filled_form_named(self):
        self.check("Карточка температурного контроля","Создай карточку температурного контроля по образцу Документ-9.docx",
                   "organization","company",confirm=True)

    def test_contradictory_act_does_not_use_aosr_sample(self):
        c=session();p=project(c,"Стенд")
        raw=example("Акт освидетельствования скрытых работ","СТАРЫЕ")
        src=upload(c,p,"Документ-9.docx",raw,"knowledge","rules","other",confirm=False)
        r=c.post(p+"/command",json={"query":"Подготовь акт монтажа опоры","automatic":True}).raise_for_status().json()
        for d in r["project"]["drafts"]:
            self.assertNotEqual(d["activeTemplate"],src["id"])
            self.assertNotEqual(d["activeTemplate"],"builtin")

    def test_confirmed_custom_with_old_values_is_not_selected_in_place(self):
        c=session();p=project(c,"Новый стенд")
        doc=Document(io.BytesIO(example("Карточка температурного контроля","Новый стенд")))
        doc.tables[0].cell(10,0).text="{{Объект}}"
        b=io.BytesIO();doc.save(b);raw=b.getvalue()
        src=upload(c,p,"Карта-9.docx",raw,"organization","company","custom_form",confirm=True)
        self.assertTrue(src["facts"])
        q="Создай карточку температурного контроля по образцу Карта-9.docx"
        r=c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],src["id"])
        self.assertTrue(d["layoutOnly"])
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        self.assertTrue(all(v is None for v in d["fields"].values()))
        output=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertEqual(shape(raw),shape(output))
        with ZipFile(io.BytesIO(output)) as z:
            self.assertNotIn("ПРЕЖНИЕ РАБОТЫ",z.read("word/document.xml").decode())

    def test_title_late_in_large_table_and_short_type_request(self):
        c=session();p=project(c,"Стенд позднего заголовка")
        doc=Document()
        doc.add_paragraph("Приложение")
        table=doc.add_table(rows=35,cols=8)
        # A realistic participant block before the act title; no old name is
        # reusable evidence and prefiltered extracted text need not contain title.
        for i in range(20):
            for j in range(8):
                table.cell(i,j).text=f"СТАРОЕ-{i}-{j}"
        table.cell(20,0).merge(table.cell(20,7)).text="Акт освидетельствования скрытых работ № 17"
        table.cell(21,0).text="Объект: ПРЕЖНИЙ"
        table.cell(22,0).text="Работы: ПРЕЖНИЕ"
        table.cell(23,0).text="Подписант: ПРЕЖНИЙ"
        b=io.BytesIO();doc.save(b);raw=b.getvalue()
        src=upload(c,p,"Документ-123.docx",raw,"knowledge","rules","other",confirm=False)
        r=c.post(p+"/command",json={"query":"Составь акт скрытых работ","automatic":True}).raise_for_status().json()
        d=r["project"]["drafts"][0]
        self.assertTrue(d["layoutOnly"],(r["result"],d["warnings"]))
        self.assertEqual(d["activeTemplate"],src["id"])
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        out=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertEqual(shape(raw),shape(out))
        with ZipFile(io.BytesIO(out)) as z:
            self.assertNotIn("СТАРОЕ-",z.read("word/document.xml").decode())

    def test_split_heading_across_adjacent_rows_ignores_later_references(self):
        c=session();p=project(c,"Стенд разделённого заголовка")
        doc=Document()
        doc.add_paragraph("Приложение")
        table=doc.add_table(rows=40,cols=8)
        for i in range(25):
            table.cell(i,0).text="ПРЕЖНЯЯ СТОРОНА"
        table.cell(25,0).merge(table.cell(25,7)).text="Акт"
        table.cell(26,0).merge(table.cell(26,7)).text="освидетельствования скрытых работ"
        table.cell(27,0).text="Объект: ЧУЖОЙ"
        table.cell(28,0).text="Работы: ЧУЖИЕ"
        # This is a body reference, never the title of the current specimen.
        table.cell(31,0).text="Акт монтажа опоры"
        table.cell(32,0).text="Подписант: ПРЕЖНИЙ"
        table.cell(33,0).text="Протокол испытаний"
        buf=io.BytesIO();doc.save(buf);raw=buf.getvalue()
        src=upload(c,p,"Форма-77.docx",raw,"knowledge","rules","other",confirm=False)
        from server import table_sample
        self.assertIsNone(table_sample.derive(raw,"Подготовь акт монтажа опоры"))
        self.assertIsNone(table_sample.derive(raw,"Подготовь протокол испытаний"))
        r=c.post(p+"/command",json={"query":"Подготовь АОСР на обследование участка","automatic":True}).raise_for_status().json()
        draft=r["project"]["drafts"][0]
        self.assertEqual(draft["activeTemplate"],src["id"])
        self.assertEqual(draft["title"],"Акт освидетельствования скрытых работ")
        self.assertEqual(draft["stage"],"verified",(draft["warnings"],draft.get("failure")))
        output=c.get(p+"/orders/"+draft["id"]+"/word").raise_for_status().content
        self.assertEqual(shape(raw),shape(output))
        parsed=Document(io.BytesIO(output))
        self.assertEqual(parsed.tables[0].cell(25,0).text,"Акт")
        self.assertEqual(parsed.tables[0].cell(26,0).text,"освидетельствования скрытых работ")
        self.assertEqual(parsed.tables[0].cell(31,0).text,"")
        self.assertNotIn("ЧУЖОЙ",str([c.text for row in parsed.tables[0].rows for c in row.cells]))

    def test_unmapped_complex_form_still_clean_editable_layout(self):
        c=session();p=project(c,"Стенд без известных полей")
        doc=Document()
        doc.add_paragraph("Карточка калибровки")
        table=doc.add_table(12,6)
        table.cell(0,0).merge(table.cell(0,5)).text="ПРЕЖНЯЯ КАЛИБРОВКА"
        table.cell(1,0).text="(наименование прибора)"
        table.cell(1,1).text="ПРЕЖНИЙ ПРИБОР"
        table.cell(2,0).text="ПРЕЖНИЙ НОМЕР"
        b=io.BytesIO();doc.save(b);raw=b.getvalue()
        src=upload(c,p,"Форма-42.docx",raw,"knowledge","rules","other",confirm=False)
        r=c.post(p+"/command",json={"query":"Создай карточку калибровки","automatic":True}).raise_for_status().json()
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],src["id"])
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        self.assertTrue(all(value is None for value in d["fields"].values()))
        self.assertTrue(d["formFieldMap"])
        self.assertTrue(all(h["canonical"] is None and h["confidence"]=="manual" for h in d["formFieldMap"]))
        self.assertNotIn("ПРЕЖНИЙ",d["body"])
        out=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertEqual(shape(raw),shape(out))
        with ZipFile(io.BytesIO(out)) as z:
            self.assertNotIn("ПРЕЖНИЙ",z.read("word/document.xml").decode())
