"""Independent synthetic multi-form HTTP holdouts for native layout choice."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from docx.shared import Inches

from server import forms, table_sample
from test_shared_library import project, session, upload
from test_table_sample import shape

HIDDEN="Акт освидетельствования скрытых работ"
REMOVAL="Акт освидетельствования демонтажных работ"


def native_form(title, marker, *, cols=12, after=10, position=24, horizontal=False, alternate=False):
    doc=Document()
    doc.sections[0].page_width=Inches(12)
    doc.sections[0].left_margin=doc.sections[0].right_margin=Inches(.5)
    doc.add_paragraph("Приложение")
    table=doc.add_table(rows=position+after,cols=cols)
    for n in range(position):
        table.cell(n,0).text=marker
    family,qualifier=title.split(" ",1)
    if horizontal:
        table.cell(position,0).merge(table.cell(position,2)).text=family
        table.cell(position,3).merge(table.cell(position,cols-1)).text=qualifier
    else:
        # Deliberately offset the adjacent merged spans. They overlap but
        # do not share a starting physical column.
        table.cell(position,2).merge(table.cell(position,cols-2)).text=family
        table.cell(position+1,0).merge(table.cell(position+1,cols-1)).text=qualifier
    for i,label in enumerate(["наименование скрытых работ" if title==HIDDEN else "наименование работ",
                              "Материал" if not alternate else "Сертификат",
                              "Проектный объём работ","Фактический объём работ"]):
        row=position+2+i*2
        table.cell(row,0).merge(table.cell(row,cols-1)).text=marker
        table.cell(row+1,0).merge(table.cell(row+1,cols-1)).text="("+label+")"
    # An incidental body reference must not turn this into another subtype.
    doc.add_paragraph("Акт проверки оборудования")
    doc.add_paragraph(marker)
    buf=io.BytesIO();doc.save(buf);return buf.getvalue()


class AutomaticFormSelection(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Учебная площадка")

    def source(self,name,title,marker,scope="organization",block="company",**opts):
        raw=native_form(title,marker,**opts)
        doc=upload(self.c,self.p,name,raw,scope,block,"other",confirm=False)
        return doc,raw

    def command(self,query):
        return self.c.post(self.p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()

    def draft(self,result):
        self.assertEqual(result["result"]["kind"],"draft",result["result"])
        d=next(x for x in result["project"]["drafts"] if x["id"]==result["result"]["draft"])
        self.assertEqual(d["stage"],"verified",(d["warnings"],d.get("failure")))
        return d

    def output(self,d,doc,raw,markers):
        self.assertEqual(d["activeTemplate"],doc["id"])
        self.assertTrue(d["layoutOnly"])
        self.assertTrue(all(v is None for v in d["fields"].values()))
        url=self.p+"/orders/"+d["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(raw))
        with ZipFile(io.BytesIO(word)) as z:
            tree=forms.xml(z.read("word/document.xml"))
            text="\n".join(forms.content(p) for p in tree.iter(forms.W+"p"))
            self.assertNotIn("Акт проверки оборудования",text)
            for marker in markers:
                self.assertNotIn(marker,text)
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertFalse(manifest["sources"][doc["id"]]["originalIncluded"])
            self.assertEqual(z.read("draft.docx"),word)
        self.assertEqual(self.c.get(self.p+"/docs/"+doc["id"]+"/file").content,raw)
        return text

    def test_own_same_subtype_outranks_different_knowledge_geometry_and_project(self):
        knowledge,kr=self.source("Нормативный образец.docx",HIDDEN,"СТАРЫЙ КЛЁН",scope="knowledge",block="rules",cols=11,after=11)
        own,raw=self.source("Наш образец.docx",HIDDEN,"СТАРЫЙ ДУБ",cols=12,after=10)
        project_doc,pr=self.source("Файл проекта.docx",HIDDEN,"СТАРЫЙ ПИХТА",scope="project",block="site",cols=13,after=12)
        r=self.command("Подготовь АОСР на крепление подвесных шин Д-17")
        d=self.draft(r)
        text=self.output(d,own,raw,["СТАРЫЙ КЛЁН","СТАРЫЙ ДУБ","СТАРЫЙ ПИХТА"])
        self.assertEqual(d["title"],HIDDEN)
        self.assertIn("крепление подвесных шин Д-17",text)
        self.assertNotEqual(shape(kr),shape(raw))
        self.assertNotEqual(shape(pr),shape(raw))

    def test_same_scope_equivalent_clean_geometry_select_current_deterministically(self):
        early,er=self.source("Первое исполнение.docx",HIDDEN,"ПРЕЖНИЙ МАЯК")
        late,lr=self.source("Другое исполнение.docx",HIDDEN,"ПРЕЖНИЙ ОРЛАН")
        r=self.command("Составь акт скрытых работ")
        d=self.draft(r)
        expected=max([early,late],key=lambda doc:(doc.get("added",""),doc.get("version",0),doc["id"]))
        self.assertEqual(d["activeTemplate"],expected["id"])
        self.output(d,expected,lr if expected["id"]==late["id"] else er,["ПРЕЖНИЙ МАЯК","ПРЕЖНИЙ ОРЛАН"])
        # No arbitrary latest selection if the clean semantic slots differ.
        meta=self.c.get(self.p+"/docs/"+expected["id"]).raise_for_status().json()["tableDerived"]
        self.assertEqual(meta["selection"]["equivalentCount"],2)

    def test_incompatible_same_organization_requires_explicit_sample(self):
        one,raw=self.source("Вариант 1.docx",HIDDEN,"СТАРАЯ ВЕРСИЯ А")
        two,_=self.source("Вариант 2.docx",HIDDEN,"СТАРАЯ ВЕРСИЯ Б",alternate=True,cols=10,after=11)
        r=self.command("Подготовь АОСР")
        self.assertEqual(r["result"]["kind"],"clarify",r["result"])
        self.assertEqual({s["doc"] for s in r["result"]["sources"]},{one["id"],two["id"]})
        self.assertTrue(all(s.get("provisional") and s.get("sourceStatus")=="review" for s in r["result"]["sources"]),r["result"])
        self.assertFalse(r["project"]["drafts"])
        d=self.draft(self.command("Подготовь АОСР по образцу Вариант 1.docx"))
        self.output(d,one,raw,["СТАРАЯ ВЕРСИЯ А","СТАРАЯ ВЕРСИЯ Б"])

    def test_distinct_work_names_select_independently_valid_layout_without_old_values(self):
        one,raw=self.source("АОСР - Сборка металлических ферм.docx",HIDDEN,"ПРЕЖНИЙ ТЕКСТ ФЕРМЫ")
        two,_=self.source("АОСР - Устройство бетонной подушки.docx",HIDDEN,"ПРЕЖНИЙ ТЕКСТ БЕТОНА",alternate=True,cols=10,after=11)
        result=self.command("Подготовь АОСР на сборку металлических ферм К7")
        d=self.draft(result)
        self.assertEqual(d["activeTemplate"],one["id"])
        self.assertIn("сборку металлических ферм К7",self.output(d,one,raw,["ПРЕЖНИЙ ТЕКСТ ФЕРМЫ","ПРЕЖНИЙ ТЕКСТ БЕТОНА"]))
        meta=self.c.get(self.p+"/docs/"+one["id"]).raise_for_status().json()["tableDerived"]
        self.assertEqual(meta["selection"]["policy"],"explicit-work-name-v1")

    def test_unrelated_explicit_subtype_selects_split_heading_not_aosr(self):
        self.source("Скрытые.docx",HIDDEN,"НЕ БРАТЬ СКРЫТЫЙ")
        own,raw=self.source("Разборка.docx",REMOVAL,"СТАРАЯ РАЗБОРКА",horizontal=True,cols=9)
        d=self.draft(self.command("Подготовь акт освидетельствования демонтажных работ на разборку старых панелей Ч-19"))
        self.assertEqual(d["title"],REMOVAL)
        self.assertEqual(d["type"],"custom")
        text=self.output(d,own,raw,["НЕ БРАТЬ СКРЫТЫЙ","СТАРАЯ РАЗБОРКА"])
        self.assertIn("разборку старых панелей Ч-19",text)
        self.assertIn("освидетельствования демонтажных работ",text)
        self.assertNotIn("освидетельствования скрытых работ",text)

    def test_missing_exact_subtype_is_clarification_not_lookup_or_generic_act(self):
        self.source("Общий акт.docx","Акт освидетельствования работ","НЕПОДХОДЯЩИЙ ОБЩИЙ")
        self.source("Норматив.docx",HIDDEN,"НЕПОДХОДЯЩИЙ СКРЫТЫЙ",scope="knowledge",block="rules")
        self.assertIsNone(table_sample.derive(native_form("Акт освидетельствования работ","СТАРОЕ"),"Подготовь акт освидетельствования демонтажных работ"))
        r=self.command("Подготовь акт освидетельствования демонтажных работ")
        self.assertEqual(r["result"]["kind"],"clarify",r["result"])
        self.assertFalse(r["project"]["drafts"])
        self.assertIn("Учебный образец не использован",r["result"]["answer"])

    def blank(self,name,title,fields,scope="organization",block="company",kind="aosr_form"):
        doc=Document()
        # Distinct originals with equivalent visible geometry; byte-identical
        # uploads correctly deduplicate instead of changing source scope.
        doc.core_properties.title=name
        doc.add_paragraph(title)
        for field in fields:
            doc.add_paragraph("{{"+field+"}}")
        b=io.BytesIO();doc.save(b)
        raw=b.getvalue()
        src=upload(self.c,self.p,name,raw,scope,block,kind)
        self.assertTrue(src["slots"])
        self.assertFalse(src["facts"])
        return src

    def test_direct_own_blank_aosr_preferred_explicit_knowledge_preserved(self):
        knowledge=self.blank("Нормативная форма.docx",HIDDEN,["Объект","Работы"],
                             scope="knowledge",block="rules")
        own=self.blank("Организационная форма.docx",HIDDEN,["Объект","Работы"])
        d=self.draft(self.command("Подготовь АОСР"))
        self.assertEqual(d["activeTemplate"],own["id"])
        self.assertFalse(d["layoutOnly"])
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word").status_code,200)
        explicit=self.draft(self.command("Подготовь АОСР по образцу Нормативная форма.docx"))
        self.assertEqual(explicit["activeTemplate"],knowledge["id"])

    def test_conflicting_direct_own_blanks_do_not_choose_knowledge_or_latest(self):
        self.blank("Нормативный бланк.docx",HIDDEN,["Объект","Работы"],
                   scope="knowledge",block="rules")
        self.blank("Бланк организации А.docx",HIDDEN,["Объект","Работы"])
        self.blank("Бланк организации Б.docx",HIDDEN,["Объект","Работы","Дата работ"])
        r=self.command("Подготовь АОСР")
        self.assertEqual(r["result"]["kind"],"draft")
        d=r["project"]["drafts"][0]
        self.assertTrue(d["blocked"])
        self.assertFalse(d["activeTemplate"])
        self.assertFalse(d["artifact"])
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word").status_code,409)

    def test_direct_generic_act_cannot_preempt_exact_completed_subtype(self):
        generic=self.blank("Общая форма.docx","Акт освидетельствования работ",
                           ["Объект","Работы"],kind="custom_form")
        own,raw=self.source("Разборка точная.docx",REMOVAL,"СТАРОЕ ДЕМОНТАЖНОЕ",cols=10)
        d=self.draft(self.command("Подготовь акт освидетельствования демонтажных работ на разборку покрытия С-12"))
        self.assertNotEqual(d["activeTemplate"],generic["id"])
        self.assertEqual(d["title"],REMOVAL)
        self.output(d,own,raw,["СТАРОЕ ДЕМОНТАЖНОЕ"])

    def test_bare_act_never_disambiguates_purposes_by_scope(self):
        own,_=self.source("Вид один.docx",REMOVAL,"СТАРЫЙ ОДИН")
        other,_=self.source("Вид два.docx",HIDDEN,"СТАРЫЙ ДВА",scope="knowledge",block="rules")
        r=self.command("Составь акт")
        self.assertEqual(r["result"]["kind"],"clarify",r["result"])
        self.assertEqual({s["doc"] for s in r["result"]["sources"]},{own["id"],other["id"]})
        self.assertFalse(r["project"]["drafts"])


if __name__=="__main__":
    unittest.main()
