import io
import json
import unittest
from zipfile import ZipFile
from docx import Document
from docx.shared import Inches
from PIL import Image
from test_shared_library import project, session, upload
from server import draft_privacy


def picture(color):
    buf=io.BytesIO()
    Image.new("RGB",(90,25),color).save(buf,format="PNG")
    return buf.getvalue()


LOGO=picture("blue")
SIGNATURE=picture("red")


def template(kind, ambiguous=False):
    doc=Document()
    header=doc.sections[0].header.paragraphs[0]
    header.add_run().add_picture(io.BytesIO(LOGO),width=Inches(1))
    header.add_run("ООО Фиктивный Маяк")
    doc.add_paragraph("Исходящая корреспонденция" if kind=="letter_form" else "Лист инспекции")
    if kind=="letter_form":
        doc.add_paragraph("{{Текст письма}}")
    else:
        doc.add_paragraph("{{Объект}}")
        doc.add_paragraph("{{Договор}}")
    if ambiguous:
        doc.add_paragraph().add_run().add_picture(io.BytesIO(SIGNATURE),width=Inches(1))
    doc.add_paragraph("Подпись: {{Подписант}}")
    if not ambiguous:
        doc.add_paragraph().add_run().add_picture(io.BytesIO(SIGNATURE),width=Inches(1))
    doc.core_properties.author="ПРЕЖНИЙ АВТОР"
    doc.core_properties.comments="СТАРЫЕ КОНФИДЕНЦИАЛЬНЫЕ СВЕДЕНИЯ"
    out=io.BytesIO();doc.save(out);return out.getvalue()


class OutputPrivacy(unittest.TestCase):
    def check_cleaned(self,c,path,draft,source,raw):
        self.assertEqual(draft["stage"],"verified",(draft.get("failure"),draft["warnings"]))
        url=path+"/orders/"+draft["id"]
        output=c.get(url+"/word").raise_for_status().content
        self.assertEqual(c.get(path+"/docs/"+source["id"]+"/file").content,raw)
        with ZipFile(io.BytesIO(output)) as z:
            media=[z.read(n) for n in z.namelist() if n.startswith("word/media/")]
            self.assertEqual(media,[LOGO])
            self.assertFalse(any("ПРЕЖНИЙ АВТОР" in z.read(n).decode("utf-8","ignore") or
                                 "СТАРЫЕ КОНФИДЕНЦИАЛЬНЫЕ" in z.read(n).decode("utf-8","ignore")
                                 for n in z.namelist() if n.endswith(".xml")))
            self.assertTrue(draft_privacy.is_redacted(z))
        pack=c.get(url+"/package").raise_for_status().content
        with ZipFile(io.BytesIO(pack)) as z:
            entry=json.loads(z.read("manifest.json"))["sources"][source["id"]]
            self.assertFalse(entry["originalIncluded"])
            self.assertTrue(entry["redactedTemplateOriginal"])
            self.assertFalse(any(n.startswith("sources/") for n in z.namelist()))
            self.assertEqual(z.read("draft.docx"),output)

    def test_letter_pending_and_confirmed_old_signature_metadata_removed(self):
        for confirmed in (False,True):
            with self.subTest(confirmed=confirmed):
                c=session();path=project(c,"Стенд письма")
                raw=template("letter_form")
                source=upload(c,path,"Фирменный бланк.docx",raw,"organization","company","letter_form",confirm=confirmed)
                q="Составь письмо о новом входе"
                r=c.post(path+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
                d=r["project"]["drafts"][0]
                actual=c.get(path+"/docs/"+source["id"]).json()
                r=c.post(path+"/orders",params={"key":d["id"],"version":r["project"]["version"]},
                    json={"type":"correspondence","query":q,"template":source["id"],"templateRevision":actual["revision"],
                          "partial":True,"correspondenceText":"Просим согласовать новый вход."}).raise_for_status().json()
                self.check_cleaned(c,path,r["project"]["drafts"][0],source,raw)

    def test_generic_custom_pending_and_confirmed_redacted(self):
        for confirmed in (False,True):
            with self.subTest(confirmed=confirmed):
                c=session();path=project(c,"Стенд формы")
                raw=template("custom_form")
                source=upload(c,path,"Лист инспекции.docx",raw,"organization","company","custom_form",confirm=confirmed)
                r=c.post(path+"/command",json={"query":"Создай лист инспекции с пропусками","automatic":True}).raise_for_status().json()
                self.assertEqual(r["result"]["kind"],"draft",r["result"])
                self.check_cleaned(c,path,r["project"]["drafts"][0],source,raw)

    def test_ambiguous_non_logo_not_copied(self):
        c=session();path=project(c,"Стенд формы")
        raw=template("custom_form",ambiguous=True)
        source=upload(c,path,"Лист инспекции.docx",raw,"organization","company","custom_form",confirm=True)
        r=c.post(path+"/command",json={"query":"Создай лист инспекции с пропусками","automatic":True}).raise_for_status().json()
        draft=r["project"]["drafts"][0]
        self.assertEqual(draft["stage"],"failed",draft)
        self.assertIn("неоднозначное изображение",draft["failure"])
        self.assertEqual(c.get(path+"/orders/"+draft["id"]+"/word").status_code,409)
        self.assertEqual(c.get(path+"/docs/"+source["id"]+"/file").content,raw)

    def test_direct_confirmed_letter_old_prose_cannot_survive(self):
        c=session();path=project(c,"Проверка старого текста")
        doc=Document()
        doc.sections[0].header.paragraphs[0].text="ООО Фиктивный Маяк"
        doc.add_paragraph("Исходящая корреспонденция")
        doc.add_paragraph("СТАРЫЙ ТЕКСТ: мы уже передали объект прошлому заказчику.")
        doc.add_paragraph("{{Текст письма}}")
        doc.add_paragraph("Подпись: {{Подписант}}")
        b=io.BytesIO();doc.save(b);raw=b.getvalue()
        src=upload(c,path,"Фирменный бланк.docx",raw,"organization","company","letter_form",confirm=True)
        q="Составь письмо о новом входе"
        r=c.post(path+"/command",json={"query":q,"automatic":True}).raise_for_status().json()
        d=r["project"]["drafts"][0]
        r=c.post(path+"/orders",params={"key":d["id"],"version":r["project"]["version"]},
                 json={"type":"correspondence","query":q,"template":src["id"],"templateRevision":src["revision"],
                       "partial":True,"correspondenceText":"Новый текст."}).raise_for_status().json()
        draft=r["project"]["drafts"][0]
        self.assertEqual(draft["stage"],"failed",draft)
        self.assertIn("текст вне поля письма",draft["failure"])
        self.assertEqual(c.get(path+"/orders/"+draft["id"]+"/word").status_code,409)
        self.assertEqual(c.get(path+"/docs/"+src["id"]+"/file").content,raw)
