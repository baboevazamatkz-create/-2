import io
import json
import unittest
from zipfile import ZipFile
from hashlib import sha256

from docx import Document
from docx.enum.table import WD_ROW_HEIGHT_RULE
from docx.shared import Inches, Pt
from PIL import Image

from test_shared_library import session, project

def sample(marker, different=False, image_heading=False):
    d=Document()
    d.sections[0].left_margin=Inches(1.4 if different else 0.9)
    if not image_heading:
        d.add_paragraph("ПРИКАЗ")
    else:
        d.add_paragraph().add_run().add_picture(io.BytesIO(picture()),width=Inches(1))
    d.sections[0].header.paragraphs[0].text="СТАРЫЙ ЗАГОЛОВОК "+marker
    d.add_paragraph("10.03.2020          № 654")
    d.add_paragraph("О прежнем объекте "+marker)
    d.add_paragraph("Прежнее основание "+marker)
    d.add_paragraph("ПРИКАЗЫВАЮ:")
    d.add_paragraph("Прежнее распоряжение "+marker)
    d.add_paragraph("Генеральный директор Старый Подписант")
    d.add_paragraph().add_run().add_picture(io.BytesIO(picture()),width=Inches(1))
    d.sections[0].footer.paragraphs[0].text="СТАРАЯ ПЕЧАТЬ "+marker
    b=io.BytesIO();d.save(b);return b.getvalue()

def picture():
    b=io.BytesIO();Image.new("RGB",(20,20),"red").save(b,format="PNG");return b.getvalue()

class Orders(unittest.TestCase):
    def upload(self,c,p,name,raw,scope="organization",block="company"):
        r=c.post(p+"/upload",params={"scope":scope,"block":block},files={"file":(name,raw)}).raise_for_status().json()
        return c.get(p+"/docs/"+r["uploaded"]).raise_for_status().json()

    def ask(self,c,p,q):
        return c.post(p+"/command",json={"query":q,"automatic":True}).raise_for_status().json()

    def test_unseen_orders_exact_request_and_zero_old_data(self):
        c=session();p=project(c,"Независимая проверка приказов")
        raw=sample("АРХИВНЫЙ-МАРКЕР")
        self.upload(c,p,"Приказ чужого объекта.docx",sample("ЧУЖОЙ"),"project","site")
        own=self.upload(c,p,"Приказ 1.docx",raw)
        self.upload(c,p,"Приказ 2.docx",sample("СТАРЫЙ-МАРКЕР"))
        generated=[]
        for topic,body in [
            ("о смене мест хранения", "Переместить резерв на закрытую площадку; вести журнал остатков"),
            ("об организации инструктажа", "Провести вводное обучение для новой смены; составить список участников"),
            ("о порядке выдачи ключей", "Назначить ответственным Иванова И.И.; установить срок до 5 января"),
        ]:
            r=self.ask(c,p,"Составь приказ "+topic+": "+body)
            self.assertEqual(r["result"]["kind"],"draft",r["result"])
            draft=r["project"]["drafts"][0]
            self.assertEqual(draft["title"],"Приказ")
            self.assertTrue(draft["layoutOnly"])
            self.assertEqual(draft["stage"],"verified",draft.get("warnings"))
            self.assertIsNone(draft["fields"]["Подписант"])
            self.assertIsNone(draft["fields"]["Номер приказа"])
            self.assertEqual(draft["fields"]["Тема приказа"]["value"],topic)
            self.assertEqual(draft["fields"]["Текст приказа"]["value"],body)
            self.assertEqual(draft["fields"]["Текст приказа"]["doc"],"request")
            word=c.get(p+"/orders/"+draft["id"]+"/word")
            self.assertEqual(word.status_code,200,word.text[:200] if word.status_code!=200 else "")
            generated.append((draft["id"],word.content))
            package=c.get(p+"/orders/"+draft["id"]+"/package")
            self.assertEqual(package.status_code,200)
            doc=Document(io.BytesIO(word.content))
            text="\n".join(x.text for x in doc.paragraphs)
            self.assertIn(topic,text);self.assertIn(body,text);self.assertNotIn("654",text)
            self.assertEqual(len(doc.inline_shapes),0)
            with ZipFile(io.BytesIO(word.content)) as z:
                xml="".join(z.read(k).decode() for k in z.namelist() if k.endswith(".xml"))
                for old in ("АРХИВНЫЙ-МАРКЕР","СТАРЫЙ-МАРКЕР","10.03.2020","Старый Подписант","ЧУЖОЙ"):
                    self.assertNotIn(old,xml)
            with ZipFile(io.BytesIO(package.content)) as z:
                self.assertEqual(z.read("draft.docx"),word.content)
        for old_id,old_data in generated:
            self.assertEqual(c.get(p+"/orders/"+old_id+"/word").raise_for_status().content,old_data)
        initial=c.get(p+"/docs/"+own["id"]+"/file").raise_for_status().content
        self.assertEqual(sha256(initial).digest(),sha256(raw).digest())

    def test_multiline_order_preserves_each_literal_directive(self):
        c=session();p=project(c,"Независимый приказ")
        own=self.upload(c,p,"Приказ старой смены.docx",sample("НЕ-КОПИРОВАТЬ"))
        topic="о передаче инструментов"
        body="1. Принять комплект ключей.\n2. Сверить остаток кабеля.\n3. Не передавать оборудование без описи."
        r=self.ask(c,p,"Составь приказ "+topic+":\n"+body)
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],own["id"])
        self.assertEqual(d["fields"]["Тема приказа"]["value"],topic)
        self.assertEqual(d["fields"]["Текст приказа"]["value"],body)
        output=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        text="\n".join(p.text for p in Document(io.BytesIO(output)).paragraphs)
        self.assertIn(body,text)
        self.assertNotIn("НЕ-КОПИРОВАТЬ",text)
        package=c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content
        with ZipFile(io.BytesIO(package)) as z:
            self.assertEqual(z.read("draft.docx"),output)

    def test_explicit_multiline_windows_text_and_reject_controls(self):
        from server.order_sample import request_parts
        self.assertEqual(request_parts("Составь приказ с текстом:\r\nПроверить лестницы.\r\nНе использовать поврежденные."),
                         ("","Проверить лестницы.\nНе использовать поврежденные."))
        self.assertEqual(request_parts("Составь приказ о графике:\x00исполнить"),("",""))
        self.assertEqual(request_parts("Составь приказ о графике: {{Номер}}"),("",""))

    def test_table_wrapped_order_heading_and_directive_are_not_ignored(self):
        c=session();p=project(c,"Независимый приказ")
        d=Document()
        t=d.add_table(rows=5,cols=2)
        t.cell(0,0).merge(t.cell(0,1)).text="ПРИКАЗ"
        t.cell(1,0).text="10.03.2020";t.cell(1,1).text="№ 654"
        t.cell(2,0).merge(t.cell(2,1)).text="О прежней смене"
        t.cell(3,0).merge(t.cell(3,1)).text="ПРИКАЗЫВАЮ:"
        t.cell(4,0).merge(t.cell(4,1)).text="Прежнее поручение МАРКЕР-СТАРЫЙ"
        t.rows[4].height=Pt(12);t.rows[4].height_rule=WD_ROW_HEIGHT_RULE.EXACTLY
        d.add_paragraph("Генеральный директор Старый Подписант")
        b=io.BytesIO();d.save(b);raw=b.getvalue()
        own=self.upload(c,p,"Приказ в таблице.docx",raw)
        body="Выдать комплект новой смене.\nПроверить каски перед выдачей."
        r=self.ask(c,p,"Составь приказ о выдаче касок: "+body)
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        draft=r["project"]["drafts"][-1]
        self.assertEqual(draft["activeTemplate"],own["id"])
        self.assertEqual(draft["fields"]["Текст приказа"]["value"],body)
        result=c.get(p+"/orders/"+draft["id"]+"/word")
        self.assertEqual(result.status_code,200)
        out=Document(io.BytesIO(result.content))
        self.assertEqual(len(out.tables),1)
        self.assertEqual((len(out.tables[0].rows),len(out.tables[0].columns)),(5,2))
        for index in (0,2,3,4):
            self.assertEqual(out.tables[0].cell(index,0)._tc,out.tables[0].cell(index,1)._tc)
        self.assertNotEqual(out.tables[0].cell(1,0)._tc,out.tables[0].cell(1,1)._tc)
        self.assertEqual(out.tables[0].cell(4,0).text,body)
        self.assertEqual(out.tables[0].rows[4].height_rule,WD_ROW_HEIGHT_RULE.AT_LEAST)
        text="\n".join([p.text for p in out.paragraphs]+[cell.text for row in out.tables[0].rows for cell in row.cells])
        self.assertIn("Выдать комплект новой смене.",text)
        self.assertNotIn("МАРКЕР-СТАРЫЙ",text)
        self.assertNotIn("654",text)
        with ZipFile(io.BytesIO(result.content)) as z:
            xml="".join(z.read(k).decode() for k in z.namelist() if k.endswith(".xml"))
            for old in ("10.03.2020","МАРКЕР-СТАРЫЙ","О прежней смене","Старый Подписант"):
                self.assertNotIn(old,xml)
        self.assertEqual(c.get(p+"/docs/"+own["id"]+"/file").content,raw)
        self.upload(c,p,"Приказ другой формы.docx",sample("ДРУГОЙ-СТАРЫЙ"))
        ambiguous=self.ask(c,p,"Составь приказ о выдаче фонарей: Выдать фонари.")
        self.assertEqual(ambiguous["result"]["kind"],"clarify",ambiguous["result"])

    def test_explicit_nominal_action_draft_does_not_invent_people(self):
        from server.order_sample import nominal_directive
        self.assertEqual(nominal_directive("о проведении инвентаризации склада"),"Провести инвентаризацию склада.")
        self.assertEqual(nominal_directive("о назначении комиссии по проверке оборудования"),"Назначить комиссию по проверке оборудования.")
        self.assertEqual(nominal_directive("о назначении ответственных"),"")
        self.assertEqual(nominal_directive("о результатах проверок"),"")

    def test_topic_only_missing_body_and_no_cross_scope(self):
        c=session();p=project(c,"Стенд")
        self.upload(c,p,"Приказ чужого объекта.docx",sample("ЧУЖОЙ"),"project","site")
        self.assertEqual(self.ask(c,p,"Подготовь приказ о назначении ответственных")["result"]["kind"],"clarify")
        own=self.upload(c,p,"Приказ с изображением заголовка.docx",sample("СТАРЫЙ",image_heading=True))
        r=self.ask(c,p,"Подготовь приказ о назначении ответственных")
        self.assertEqual(r["result"]["kind"],"draft")
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],own["id"])
        self.assertIsNone(d["fields"]["Текст приказа"])
        self.assertIn("Текст приказа",d["missing"])
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,200)

    def test_incompatible_layout_and_ambiguous_named_do_not_fallback(self):
        c=session();p=project(c,"Стенд")
        self.upload(c,p,"Приказ первый.docx",sample("СТАРОЕ"))
        chosen=self.upload(c,p,"Приказ второй.docx",sample("ДРУГОЕ",different=True))
        r=self.ask(c,p,"Составь приказ о сменном графике")
        self.assertEqual(r["result"]["kind"],"clarify")
        self.assertFalse(r["project"]["drafts"])
        r=self.ask(c,p,"Составь приказ о сменном графике: Установить график по образцу Приказ второй.docx")
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        d=r["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],chosen["id"])
        self.assertNotIn(".docx",d["fields"]["Текст приказа"]["value"])
        self.assertEqual(self.ask(c,p,"Составь приказ и подпиши")["result"]["intent"],"restricted")

if __name__=="__main__":
    unittest.main()
