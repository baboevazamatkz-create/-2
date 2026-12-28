"""Novel synthetic physical form/Word holdouts; not copies of owner documents."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from docx.shared import Inches

from server import forms, mapped_plan
from test_shared_library import project, session, upload
from test_table_sample import shape


OLD="СТАРЫЙ МАРКЕР НЕ ПЕРЕНОСИТЬ"


def completed_captions(title, labels, *, width=13):
    doc=Document()
    sec=doc.sections[0]
    sec.page_width=Inches(width)
    sec.left_margin=sec.right_margin=Inches(.5)
    doc.add_paragraph(title)
    table=doc.add_table(rows=len(labels)*2, cols=8)
    for i,label in enumerate(labels):
        table.cell(i*2,0).merge(table.cell(i*2,7)).text=OLD
        table.cell(i*2+1,0).merge(table.cell(i*2+1,7)).text="("+label+")"
    buf=io.BytesIO();doc.save(buf);return buf.getvalue()


class PrimaryWorkRequest(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Условный объект")
        self.title="Акт освидетельствования скрытых работ"

    def setup_form(self,labels,width=13):
        self.raw=completed_captions(self.title,labels,width=width)
        self.form=upload(self.c,self.p,"Форма физическая.docx",self.raw,
                         "knowledge","rules","other",confirm=False)

    def draft(self,query):
        out=self.c.post(self.p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
        self.assertEqual(out["result"]["kind"],"draft",out["result"])
        draft=next(x for x in out["project"]["drafts"] if x["id"]==out["result"]["draft"])
        self.assertEqual(draft["activeTemplate"],self.form["id"],draft["warnings"])
        self.assertEqual(draft["stage"],"verified",draft.get("failure"))
        return draft

    def word(self,draft):
        url=self.p+"/orders/"+draft["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(self.raw),shape(word))
        with ZipFile(io.BytesIO(word)) as z:
            root=forms.xml(z.read("word/document.xml"))
            paragraphs=list(root.iter(forms.W+"p"))
            text="\n".join(forms.content(p) for p in paragraphs)
            self.assertNotIn(OLD,text)
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["mappedPlan"],draft["mappedPlan"])
            self.assertEqual(z.read("draft.docx"),word)
            self.assertFalse(manifest["sources"][self.form["id"]]["originalIncluded"])
        self.assertEqual(self.c.get(self.p+"/docs/"+self.form["id"]+"/file").content,self.raw)
        return paragraphs,text

    def test_correct_primary_caption_excludes_person_actual_and_composite(self):
        self.setup_form([
            "наименование лица, выполнившего работы",
            "наименование скрытых работ",
            "наименование работ, конструкций, участков сетей",
            "фактически предъявленные работы",
        ])
        # No journal or drawing: exactly the user instruction, no fact.
        d=self.draft("Подготовь АОСР на крепление вентиляционных каналов В-17")
        selected=d["mappedPlan"]["slots"]
        self.assertEqual(len(selected),1,(d["formFieldMap"],d["mappedPlan"]))
        field,item=next(iter(selected.items()))
        hint=next(h for h in d["formFieldMap"] if h["field"]==field)
        self.assertEqual(hint["label"],"наименование скрытых работ")
        self.assertEqual(hint["placement"],"caption_above")
        self.assertEqual(item["value"],"крепление вентиляционных каналов В-17")
        self.assertIsNone(d["fields"][field])
        self.assertEqual(d["mappedPlan"]["appendix"],[])
        ps,text=self.word(d)
        self.assertEqual(forms.content(ps[hint["outputSlot"]["paragraph"]-1]),mapped_plan.display_value(item))
        self.assertEqual(text.count(item["value"]),1)
        self.assertIn("НЕ ПОДТВЕРЖДЕНО",text)

    def test_section_context_versus_generic_caption(self):
        self.title="Лист контроля изоляции"
        self.setup_form([
            "виды работ",
            "разрешается производство последующих работ",
            "наименование работ",
        ])
        d=self.draft("Создай лист контроля изоляции на теплоизоляцию воздуховодов С-47")
        selected=d["mappedPlan"]["slots"]
        self.assertEqual(len(selected),1,(d["formFieldMap"],d["mappedPlan"]))
        field,item=next(iter(selected.items()))
        hint=next(h for h in d["formFieldMap"] if h["field"]==field)
        self.assertEqual(hint["label"],"виды работ")
        self.assertEqual(d["mappedPlan"]["appendix"],[])
        ps,text=self.word(d)
        self.assertEqual(forms.content(ps[hint["outputSlot"]["paragraph"]-1]),mapped_plan.display_value(item))
        self.assertEqual(text.count(item["value"]),1)

    def test_ambiguous_or_actual_slots_stay_blank_and_appendix_visible(self):
        self.title="Карточка контроля монтажа"
        self.setup_form([
            "фактически предъявленные работы",
            "наименование работ",
            "наименование работ",
        ],width=8.5)
        plan=upload(self.c,self.p,"Проектная документация Q.txt",
             "Работы: Монтаж решёток\nКонструкция: Р-82\nМатериал: Сталь У-2\nОбъём: 17\nЕдиница: шт".encode(),
             "project","site","design")
        d=self.draft("Создай карточку контроля монтажа на монтаж решёток Р-82")
        self.assertEqual(d["mappedPlan"]["slots"],{})
        expected=d["mappedPlan"]["appendix"]
        self.assertTrue(any("Предмет поручения / НЕ ПОДТВЕРЖДЕНО: монтаж решёток Р-82"==v for v in expected))
        self.assertTrue(any("17 шт" in v and "ПРОЕКТ" in v for v in expected))
        self.assertTrue(all(v is None for v in d["fields"].values()))
        ps,text=self.word(d)
        self.assertIn(mapped_plan.APPENDIX_TITLE,text)
        for line in expected:
            self.assertIn(line,text)
        for hint in d["formFieldMap"]:
            self.assertNotIn("монтаж решёток Р-82",forms.content(ps[hint["outputSlot"]["paragraph"]-1]))
            self.assertNotIn("17 шт",forms.content(ps[hint["outputSlot"]["paragraph"]-1]))
        self.assertEqual(text.count("монтаж решёток Р-82"),1)
        self.assertEqual({v["doc"] for v in d["mappedPlan"]["context"] if v["basisType"]=="plan"},{plan["id"]})


if __name__=="__main__":
    unittest.main()
