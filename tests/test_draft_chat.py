import io
import unittest
from docx import Document
from test_shared_library import project,session,upload
from server.draft_chat import parse

def form():
    d=Document()
    d.sections[0].header.paragraphs[0].text="Фиктивный Маяк"
    d.add_paragraph("Исходящая корреспонденция")
    d.add_paragraph("Адресат: {{Адресат}}")
    d.add_paragraph("{{Текст письма}}")
    d.add_paragraph("Подписант: {{Подписант}}")
    stream=io.BytesIO();d.save(stream);return stream.getvalue()

def text(raw):
    w=Document(io.BytesIO(raw))
    return "\n".join(p.text for p in w.paragraphs)

class DraftChat(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Независимый объект Кедр")
        upload(self.c,self.p,"Бланк организации Кедр.docx",form(),"organization","company","letter_form")
    def ask(self,q,context=None):
        return self.c.post(self.p+"/command",json={"query":q,"automatic":True,"chatOutput":True,"draftContext":context}).raise_for_status().json()
    def test_word_then_fill_and_replace_same_draft(self):
        a=self.ask("Составь письмо о согласовании графика")
        r=a["result"]
        self.assertTrue(r["draftContext"],r)
        self.assertTrue(r["artifactSha"],r)
        d=a["project"]["drafts"][0]
        self.assertEqual(d["id"],r["draft"])
        self.assertTrue(any(e["canonical"]=="Подписант" for e in d["blankFields"]),d)
        first=self.c.get(self.p+"/orders/"+d["id"]+"/word?sha="+r["artifactSha"]).raise_for_status().content
        self.assertNotIn("Иванов Пётр",text(first))
        b=self.ask("Подписант: Иванов Пётр Сергеевич; адресат: ООО Берёза",r["draftContext"])
        rd=b["result"];updated=b["project"]["drafts"][0]
        self.assertEqual(rd["draft"],d["id"],rd)
        self.assertEqual(len(b["project"]["drafts"]),1)
        self.assertNotEqual(rd["artifactSha"],r["artifactSha"],rd)
        self.assertEqual(updated["fields"]["Подписант"]["doc"],"request")
        self.assertEqual(updated["fields"]["Адресат"]["value"],"ООО Берёза")
        self.assertFalse(any(e["canonical"] in {"Адресат","Подписант"} for e in updated["blankFields"]))
        second=self.c.get(self.p+"/orders/"+d["id"]+"/word?sha="+rd["artifactSha"]).raise_for_status().content
        self.assertIn("Иванов Пётр Сергеевич",text(second));self.assertIn("ООО Берёза",text(second))
        self.assertEqual(self.c.get(self.p+"/orders/"+d["id"]+"/word?sha="+r["artifactSha"]).status_code,409)
        c=self.ask("Замени подписанта на Сидоров Артём Павлович",rd["draftContext"])
        rc=c["result"]
        self.assertEqual(rc["draft"],d["id"])
        third=self.c.get(self.p+"/orders/"+d["id"]+"/word?sha="+rc["artifactSha"]).raise_for_status().content
        self.assertIn("Сидоров Артём Павлович",text(third))
        self.assertNotIn("Иванов Пётр Сергеевич",text(third))
        self.assertEqual(len(c["project"]["docs"]),1)

    def test_aosr_missing_fields_fill_without_new_task_or_fact(self):
        d=Document()
        d.add_paragraph("Акт освидетельствования скрытых работ")
        for k in ("Объект","Работы","Дата работ","Материал","Объём"):
            d.add_paragraph(k+": {{"+k+"}}")
        b=io.BytesIO();d.save(b)
        upload(self.c,self.p,"АОСР оригинальный бланк.docx",b.getvalue(),"knowledge","rules","aosr_form")
        a=self.ask("Подготовь АОСР на монтаж трассы")
        r=a["result"]
        self.assertTrue(r["artifactSha"],r)
        self.assertTrue(r["draftContext"],r)
        before=a["project"]["drafts"][0]
        missing={x["canonical"] for x in before["blankFields"]}
        self.assertIn("Дата работ",missing)
        self.assertIn("Материал",missing)
        b=self.ask("Дата работ: 12.01.2027; материал: Труба ПНД; объём: 24 м3",r["draftContext"])
        after=b["project"]["drafts"][0]
        self.assertEqual(after["id"],before["id"])
        self.assertTrue(b["result"]["artifactSha"],b["result"])
        self.assertEqual(after["fields"]["Дата работ"]["doc"],"request")
        self.assertEqual(after["fields"]["Материал"]["value"],"Труба ПНД")
        self.assertFalse(any(x["canonical"] in {"Дата работ","Материал","Объём"} for x in after["blankFields"]))
        raw=self.c.get(self.p+"/orders/"+after["id"]+"/word").raise_for_status().content
        for v in ("12.01.2027","Труба ПНД","24 м3"):
            self.assertIn(v,text(raw))
        self.assertEqual(len(b["project"]["docs"]),2)

    def test_unrelated_question_does_not_change_old_draft(self):
        a=self.ask("Составь письмо о согласовании графика")
        r=a["result"]
        b=self.ask("Какая цена по договору?",r["draftContext"])
        self.assertFalse(b["result"].get("draft"))
        self.assertEqual(b["project"]["drafts"][0]["artifact"]["sha256"],r["artifactSha"])

    def test_parse_multi_fields_and_no_guess(self):
        entries=[dict(key="a",label="Дата работ",canonical="Дата работ",number=1,filled=False,manual=False),
                 dict(key="b",label="Адресат",canonical="Адресат",number=2,filled=False,manual=False)]
        self.assertEqual(parse("дата работ 17.01.2027, адресат ООО Маяк, г. Москва",entries)["values"],
                         {"a":"17.01.2027","b":"ООО Маяк, г. Москва"})
        self.assertIsNone(parse("какая дата работ?",entries))
        self.assertEqual(parse("17.01.2027",entries)["values"],{"a":"17.01.2027"})
        self.assertIsNone(parse("подпиши акт",entries))

