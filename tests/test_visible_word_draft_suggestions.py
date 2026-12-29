"""Visible native Word advisory holdouts over real upload and artifact API."""
import io
import unittest
from docx import Document
from docx.shared import RGBColor, Pt
from docx.enum.table import WD_ROW_HEIGHT_RULE
from test_shared_library import project, session, upload, snapshot
from server.storage import database


def raw(document):
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


class VisibleWordSuggestions(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = project(self.c, "Объект Полигон")

    def load(self, name, document, scope="project", block="site", kind="contract"):
        return upload(self.c, self.p, name, raw(document), scope, block, kind, confirm=False)

    def draft(self, template="builtin"):
        return self.c.post(self.p+"/orders",json={
            "type":"offer", "query":"КП на замену теплоизоляции", "template":template,
            "partial":True
        }).raise_for_status().json()["project"]["drafts"][0]

    def test_visible_paragraph_and_table_bound_to_original(self):
        contract = Document()
        contract.add_paragraph("Договор: Д-ВИДИМЫЙ-42")
        contract.add_paragraph("Объект: Объект Полигон")
        contract.add_paragraph("Сумма: 231000")
        d = self.load("Договор.docx",contract)
        card=Document()
        table=card.add_table(rows=2,cols=2)
        table.cell(0,0).text="Генподрядчик"
        table.cell(0,1).text="Фиктивный Маяк"
        table.cell(1,0).text="Подписант"
        table.cell(1,1).text="НЕ ПОДСТАВЛЯТЬ"
        org=self.load("Карточка организации.docx",card,"organization","company","card")
        form=Document()
        form.add_paragraph("Коммерческое предложение")
        for key in ("Генподрядчик", "Договор", "Объект", "Работы", "Сумма", "Подписант"):
            form.add_paragraph("{{"+key+"}}")
        template=upload(self.c,self.p,"Коммерческое предложение.docx",raw(form),"organization","company","offer_form")
        draft=self.draft(template["id"])
        hints=draft["provisionalSuggestions"]
        self.assertEqual(hints["Договор"]["ref"],"Абзац 1",draft)
        self.assertEqual(hints["Договор"]["revision"],d["revision"])
        self.assertEqual(hints["Генподрядчик"]["ref"],"Таблица 1 · строка 1")
        self.assertEqual(hints["Генподрядчик"]["doc"],org["id"])
        self.assertIsNone(draft["fields"]["Договор"])
        self.assertIsNone(draft["fields"]["Генподрядчик"])
        url=self.p+"/orders/"+draft["id"]+"/word"
        word=Document(io.BytesIO(self.c.get(url).raise_for_status().content))
        text="\n".join(p.text for p in word.paragraphs)
        self.assertIn("Д-ВИДИМЫЙ-42",text)
        self.assertIn("НЕ ПРОВЕРЕНО",text)
        self.assertNotIn("⟦Договор⟧",text)
        self.assertNotIn("231000",text)
        self.assertNotIn("НЕ ПОДСТАВЛЯТЬ",text)
        self.assertEqual(self.c.get(self.p+"/docs/"+d["id"]).json()["status"],"review")
        # Same metadata, changed original -> the issued artifact cannot be read.
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=? AND doc=?",
                        (b"synthetic tampering",self.p.rsplit("/",1)[-1],d["id"]))
        self.assertEqual(self.c.get(url).status_code,409)

    def test_white_hidden_comment_and_fixed_height_excluded(self):
        d=Document()
        p=d.add_paragraph()
        p.add_run("Договор: СКРЫТО_БЕЛЫМ").font.color.rgb=RGBColor(255,255,255)
        rejected=self.load("Договор белый.docx",d)
        self.assertFalse(rejected.get("provisional_visibility"), rejected)
        d=Document()
        run=d.add_paragraph().add_run("Договор: С КОММЕНТАРИЕМ")
        d.add_comment(run,text="Старое согласование",author="Учебный редактор")
        rejected=self.load("Договор с комментарием.docx",d)
        self.assertFalse(rejected.get("provisional_visibility"), rejected)
        d=Document()
        table=d.add_table(rows=1,cols=2)
        table.cell(0,0).text="Договор";table.cell(0,1).text="СТРОКА НЕ ВИДНА"
        table.rows[0].height=Pt(1)
        table.rows[0].height_rule=WD_ROW_HEIGHT_RULE.EXACTLY
        rejected=self.load("Договор с обрезанной строкой.docx",d)
        self.assertFalse(rejected.get("provisional_visibility"), rejected)
        d=Document()
        d.add_paragraph("Договор: СТАРЫЙ ОБРАЗЕЦ")
        self.load("Образец договора.docx",d)
        draft=self.draft()
        self.assertNotIn("Договор",draft["provisionalSuggestions"])
        self.assertIsNone(draft["fields"]["Договор"])

    def test_rejected_revision_invalidates_old_advisory_output(self):
        doc=Document()
        doc.add_paragraph("Договор: НОВАЯ-РЕДАКЦИЯ")
        source=self.load("Договор.docx",doc)
        draft=self.draft()
        self.assertEqual(draft["provisionalSuggestions"]["Договор"]["value"],"НОВАЯ-РЕДАКЦИЯ")
        old_url=self.p+"/orders/"+draft["id"]+"/word"
        self.c.get(old_url).raise_for_status()
        self.draft()
        self.c.post(self.p+"/docs/"+source["id"]+"/review",json={
            "status":"rejected","version":source["revision"],"facts":[]
        }).raise_for_status()
        current=next(d for d in snapshot(self.c,self.p)["project"]["drafts"] if d["id"]==draft["id"])
        self.assertNotIn("Договор",current["provisionalSuggestions"])
        self.assertEqual(self.c.get(old_url).status_code,409)
