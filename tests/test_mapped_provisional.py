"""Unverified exact source values enter specific derived cells, not Evidence."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from docx.shared import RGBColor

from server import forms
from test_derived_grounding import specimen
from test_shared_library import project, session, snapshot, upload
from test_table_sample import shape
from test_visible_word_draft_suggestions import raw


class MappedPending(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Станция Полюс")
        self.original=specimen("Акт освидетельствования скрытых работ")
        self.form=upload(self.c,self.p,"Форма-61.docx",self.original,
                         "knowledge","rules","other",confirm=False)
        self.query="Подготовь АОСР на монтаж защитного освещения"

    def journal(self,name,text):
        return upload(self.c,self.p,name,text.encode(),"project","site","journal",confirm=False)

    def create(self,query=None):
        value=self.c.post(self.p+"/command",json={"query":query or self.query,"automatic":True}).raise_for_status().json()
        self.assertEqual(value["result"]["kind"],"draft",value)
        return next(d for d in value["project"]["drafts"] if d["id"]==value["result"]["draft"])

    def test_visible_native_and_txt_in_exact_cells_not_confirmed_revoke(self):
        contract=Document()
        contract.add_paragraph("Договор: ПЗ-8")
        contract.add_paragraph("Объект: Станция Полюс")
        contract.add_paragraph("Генподрядчик: Фиктивный Маяк")
        ddoc=upload(self.c,self.p,"Договор.docx",raw(contract),"project","site","contract",confirm=False)
        journal=self.journal("Журнал освещения.txt",
            "Работы: Монтаж защитного освещения\nМатериал: Светильник Л-44\nПартия: П-19\nДата работ: 04.12.2026\nПодписант: НЕПРОВЕРЕННОЕ ИМЯ\nОбъём: 67")
        before=self.c.get(self.p+"/docs/"+journal["id"]).raise_for_status().json()
        draft=self.create()
        self.assertTrue(draft["layoutOnly"])
        self.assertTrue(all(v is None for v in draft["fields"].values()))
        self.assertEqual(draft["activeTemplate"],self.form["id"])
        expected={"Объект": ("Станция Полюс",ddoc["id"]),
                  "Генподрядчик": ("Фиктивный Маяк",ddoc["id"]),
                  "Работы": ("Монтаж защитного освещения",journal["id"]),
                  "Материал": ("Светильник Л-44",journal["id"]),
                  "Партия": ("П-19",journal["id"])}
        self.assertEqual({k:(v["value"],v["doc"]) for k,v in draft["mappedProvisionalSuggestions"].items()},expected,
                         (draft["warnings"],draft["formFieldMap"],ddoc.get("provisional_visibility"),before["kind"]))
        self.assertTrue(expected.keys() <= set(draft["missing"]))
        url=self.p+"/orders/"+draft["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(self.original))
        with ZipFile(io.BytesIO(word)) as z:
            ps=list(forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            text="\n".join(forms.content(p) for p in ps)
            for hint in draft["formFieldMap"]:
                if hint["field"] not in expected:
                    continue
                proposed=draft["mappedProvisionalSuggestions"][hint["field"]]
                self.assertEqual(proposed["outputSlot"],hint["outputSlot"])
                self.assertEqual(proposed["valueCoordinate"],hint["valueCoordinate"])
                self.assertTrue(proposed["provisional"])
                self.assertTrue(proposed["inCell"],proposed)
                self.assertIn("[НЕ ПРОВЕРЕНО] "+expected[hint["field"]][0],
                              forms.content(ps[hint["outputSlot"]["paragraph"]-1]))
            for forbidden in ("04.12.2026","НЕПРОВЕРЕННОЕ ИМЯ","СТАРЫЕ ДАННЫЕ"):
                self.assertNotIn(forbidden,text)
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["mappedProvisionalSuggestions"],draft["mappedProvisionalSuggestions"])
            self.assertNotIn(ddoc["id"],m["sources"])
            self.assertNotIn(journal["id"],m["sources"])
            self.assertIn("НЕ ПРОВЕРЕНО",z.read("index.html").decode())
        after=self.c.get(self.p+"/docs/"+journal["id"]).raise_for_status().json()
        self.assertEqual(after["status"],"review")
        self.assertEqual(after["revision"],before["revision"])
        self.assertEqual(after["facts"],before["facts"])
        self.create("Подготовь АОСР на монтаж другой системы")
        self.c.post(self.p+"/docs/"+journal["id"]+"/review",json={
            "status":"rejected","version":journal["revision"],"facts":[]
        }).raise_for_status()
        current=next(d for d in snapshot(self.c,self.p)["project"]["drafts"] if d["id"]==draft["id"])
        self.assertNotIn("Работы",current["mappedProvisionalSuggestions"])
        self.assertEqual(self.c.get(url+"/word").status_code,409)
        self.assertEqual(self.c.get(url+"/package").status_code,409)

    def test_conflicting_pending_rows_and_general_request_do_not_guess(self):
        a=self.journal("Журнал А.txt","Работы: Монтаж защитного освещения\nМатериал: Светильник А-12")
        bare=self.create("Подготовь АОСР")
        self.assertFalse(bare["mappedProvisionalSuggestions"])
        self.journal("Журнал Б.txt","Работы: Монтаж защитного освещения\nМатериал: Светильник Б-33")
        d=self.create()
        self.assertFalse(d["mappedProvisionalSuggestions"])
        self.assertIsNone(d["fields"]["Материал"])
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word").status_code,200)

    def test_hidden_native_word_not_promoted_or_copied(self):
        hidden=Document()
        hidden.add_paragraph("Договор: ПЗ-8")
        hidden.add_paragraph().add_run("Объект: Станция Полюс").font.color.rgb=RGBColor(255,255,255)
        hidden.add_paragraph("Генподрядчик: Фиктивный Маяк")
        d=upload(self.c,self.p,"Договор скрытый.docx",raw(hidden),
                 "project","site","contract",confirm=False)
        self.assertNotIn("Абзац 2",d.get("provisional_visibility",{}).get("lines",{}))
        draft=self.create()
        self.assertNotIn("Объект",draft["mappedProvisionalSuggestions"])
        self.assertIsNone(draft["fields"]["Объект"])
        word=self.c.get(self.p+"/orders/"+draft["id"]+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(word)) as z:
            xml=z.read("word/document.xml").decode()
            self.assertNotIn("Станция Полюс",xml)

    def test_narrow_fixed_cell_candidate_stays_separate(self):
        from docx.shared import Pt, Inches
        from docx.enum.table import WD_ROW_HEIGHT_RULE
        d=Document()
        d.add_paragraph("Карточка контроля светильников")
        t=d.add_table(rows=4,cols=3)
        t.cell(0,0).text="Работы"
        t.cell(0,1).text="СТАРОЕ"
        t.cell(1,0).text="Материал"
        t.cell(1,1).text="СТАРОЕ"
        t.cell(1,1).width=Inches(0.3)
        t.rows[1].height=Pt(8)
        t.rows[1].height_rule=WD_ROW_HEIGHT_RULE.EXACTLY
        original=raw(d)
        form=upload(self.c,self.p,"Форма-узкая.docx",original,"organization","company","other",confirm=False)
        self.journal("Журнал светильников.txt","Работы: Монтаж защитного освещения\nМатериал: Светильник с удлинённым обозначением модели")
        draft=self.create("Создай карточку контроля светильников на монтаж защитного освещения")
        self.assertEqual(draft["activeTemplate"],form["id"])
        hint=draft["mappedProvisionalSuggestions"]["Материал"]
        self.assertFalse(hint["inCell"])
        self.assertIsNone(draft["fields"]["Материал"])
        url=self.p+"/orders/"+draft["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(original))
        with ZipFile(io.BytesIO(word)) as z:
            ps=list(forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            para=forms.content(ps[hint["outputSlot"]["paragraph"]-1])
            self.assertNotIn("Светильник с удлинённым",para)
            self.assertIn("[уточнить]",para)
            self.assertNotIn("⟦",para)
            self.assertIn("Материал",draft["missing"])
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            self.assertEqual(json.loads(z.read("manifest.json"))["mappedProvisionalSuggestions"]["Материал"],hint)
