"""Independent synthetic organization-card holdouts through HTTP, Word and ZIP."""
import io
import json
import unittest
from hashlib import sha256
from zipfile import ZipFile

from docx import Document

from server import forms
from server.storage import database
from test_shared_library import project, session, upload
import test_letter_addressee as helpers
from test_letter_image_brand import raster_letter
from test_letter_sample import letter


PERSON = "Учебный Артём Сергеевич"
OTHER = "Проверочный Павел Викторович"
VALUE = "Генеральный директор · " + PERSON
MARKED = VALUE


def word_bytes(doc):
    b=io.BytesIO()
    doc.save(b)
    return b.getvalue()


def native_card(company="ООО «Фиктивный Маяк»", person=PERSON):
    return (f"Наименование организации: {company}\n"
            f"Генеральный директор: {person}").encode()


def text_of(word):
    return "\n".join(forms.content(p) for p in helpers.contents(word))


class PendingExecutive(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask
    assert_slot=helpers.LetterRecipient.assert_slot

    def own_project(self):
        c=session()
        p=project(c,"Стенд собственной карточки")
        self.put_root(c,p,"Прежнее письмо.docx",letter("СТАРОЕ ЛИЦО","СТАРОЕ"),"organization")
        return c,p

    def pending(self,c,p,name,raw,block="company"):
        return upload(c,p,name,raw,"organization",block,"card",confirm=False)

    def check_candidate(self,c,p,d,card,expected=MARKED):
        self.assertEqual(d["fields"]["Подписант"],None)
        s=d["letterExecutive"]["provisional"]
        self.assertEqual(s["value"],VALUE)
        self.assertEqual(s["doc"],card["id"])
        self.assertTrue(s["provisional"])
        self.assertEqual(s["sourceDigest"],card["digest"])
        self.assertEqual(s["revision"],card["revision"])
        self.assertTrue(s["inCell"],s)
        self.assertNotIn(s["doc"],{f["doc"] for f in d["linkEvidence"]})
        word=self.assert_slot(c,p,d,"Подписант",expected)
        text=text_of(word)
        self.assertNotIn("СТАРОЕ ЛИЦО",text)
        self.assertIn("не подписано",text)
        self.assertIn("Нет однозначно подтверждённых полномочий подписанта.",d["warnings"])
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertIsNone(m["fields"]["Подписант"])
            self.assertEqual(m["letterExecutive"]["provisional"],s)
            self.assertNotIn(card["id"],m["sources"])
            self.assertEqual(z.read("draft.docx"),word)
            self.assertIn("НЕ ПРОВЕРЕНО",z.read("index.html").decode("utf8"))
            self.assertIn(PERSON,z.read("index.html").decode("utf8"))
        self.assertEqual(c.get(p+"/docs/"+card["id"]).json()["status"],"review")
        return s

    def test_explicit_native_txt_own_card_no_signature_and_revoke(self):
        c,p=self.own_project()
        raw=native_card()
        card=self.pending(c,p,"Карточка предприятия.txt",raw)
        self.assertEqual(card["kind"],"card")
        d=self.ask(c,p,"Составь письмо о согласовании пропуска")
        s=self.check_candidate(c,p,d,card)
        self.assertEqual(s["ownIdentity"]["method"],"own-block")
        self.assertEqual(len(s["proof"]["rows"]),2)
        self.assertEqual(c.get(p+"/docs/"+card["id"]+"/file").content,raw)
        # Preserve source review state and invalidate the inactive old Word/ZIP
        # when the only card is revoked.
        self.ask(c,p,"Составь письмо о доставке нового оборудования")
        c.post(p+"/docs/"+card["id"]+"/review",json={"status":"rejected","version":card["revision"],"facts":[]}).raise_for_status()
        for ext in ("word","package"):
            self.assertEqual(c.get(p+"/orders/"+d["id"]+"/"+ext).status_code,409)

    def test_native_docx_table_identity_label_and_text_brand(self):
        c=session();p=self.fresh_root(c)
        self.put_root(c,p,"Прежнее письмо.docx",helpers.branded_letter(),"organization")
        doc=Document()
        doc.add_paragraph("Карточка компании")
        table=doc.add_table(rows=2,cols=2)
        for i,(label,value) in enumerate((("Наименование организации","ООО «Линия Света»"),("Генеральный директор",PERSON))):
            table.cell(i,0).text=label;table.cell(i,1).text=value
        raw=word_bytes(doc)
        card=self.put_root(c,p,"Карточка компании.docx",raw,"organization")
        self.assertEqual(card["kind"],"card",card)
        self.assertIn("Таблица 1 · строка 1",card.get("provisional_visibility",{}).get("lines",{}),card)
        self.assertIn("Таблица 1 · строка 2",card["provisional_visibility"]["lines"],card)
        d=self.ask(c,p,"Составь письмо о графике испытаний")
        s=self.check_candidate(c,p,d,card)
        self.assertEqual(s["ownIdentity"]["method"],"text-brand")
        self.assertEqual(s["ref"],"Таблица 1 · строка 2")
        self.assertEqual(c.get(p+"/docs/"+card["id"]+"/file").content,raw)
        # Cache cannot hide changed original bytes.
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=? AND doc=?",(b"synthetic altered bytes",p.rsplit("/",1)[-1],card["id"]))
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)

    def test_wrong_company_old_letters_hidden_and_dated_cards_not_selected(self):
        c,p=self.own_project()
        foreign=self.pending(c,p,"Карточка организации.txt",native_card(company="ООО «Иной Контур»"))
        d=self.ask(c,p,"Составь письмо о выезде")
        self.assertNotIn("provisional",d["letterExecutive"])
        self.assert_slot(c,p,d,"Подписант","")
        c.post(p+"/docs/"+foreign["id"]+"/review",json={"status":"rejected","version":foreign["revision"],"facts":[]}).raise_for_status()
        old=self.pending(c,p,"Карточка предприятия — старая переписка.txt","Письмо о прежнем объекте\n".encode()+native_card())
        d=self.ask(c,p,"Составь письмо о проверке доступа")
        self.assertNotIn("provisional",d["letterExecutive"])
        c.post(p+"/docs/"+old["id"]+"/review",json={"status":"rejected","version":old["revision"],"facts":[]}).raise_for_status()
        doc=Document()
        doc.add_paragraph("Наименование организации: ООО «Фиктивный Маяк»")
        doc.add_paragraph().add_run("Генеральный директор: "+PERSON).font.hidden=True
        hidden=self.pending(c,p,"Карточка организации скрытый текст.docx",word_bytes(doc))
        d=self.ask(c,p,"Составь письмо о другом пропуске")
        self.assertNotIn("provisional",d["letterExecutive"])
        self.assertNotIn(PERSON,text_of(c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content))
        c.post(p+"/docs/"+hidden["id"]+"/review",json={"status":"rejected","version":hidden["revision"],"facts":[]}).raise_for_status()
        self.pending(c,p,"Карточка предприятия 2024.txt",native_card()+ "\nДата: 01.02.2024".encode())
        self.pending(c,p,"Карточка предприятия 2026.txt",native_card(person=OTHER)+"\nДата: 31.01.2026".encode())
        d=self.ask(c,p,"Составь письмо о согласовании испытаний")
        self.assertNotIn("provisional",d["letterExecutive"])
        self.assertIn("несколько",d["letterExecutive"]["warning"])
        word=self.assert_slot(c,p,d,"Подписант","")
        self.assertNotIn(PERSON,text_of(word))
        self.assertNotIn(OTHER,text_of(word))

    def test_reviewed_director_and_pending_competing_name_require_resolution(self):
        c,p=self.own_project()
        approved=upload(c,p,"Карточка организации подтвержденная.txt",(
            "Генподрядчик: ООО «Фиктивный Маяк»\nГенеральный директор: "+OTHER).encode(),"organization","company","card")
        competing=self.pending(c,p,"Карточка предприятия новая.txt",native_card())
        d=self.ask(c,p,"Составь письмо о доступе")
        self.assertNotIn("provisional",d["letterExecutive"])
        self.assertIsNone(d["fields"]["Подписант"])
        self.assertIn("другое ФИО",d["letterExecutive"]["warning"])
        self.assert_slot(c,p,d,"Подписант","")
        c.post(p+"/docs/"+competing["id"]+"/review",json={"status":"rejected","version":competing["revision"],"facts":[]}).raise_for_status()
        d=self.ask(c,p,"Составь письмо о порядке доступа")
        self.assertEqual(d["fields"]["Подписант"]["doc"],approved["id"])
        self.assert_slot(c,p,d,"Подписант","Генеральный директор · "+OTHER)

    def test_inline_signer_is_registry_only(self):
        c=session();p=project(c,"Стенд inline поля")
        form=Document()
        form.add_paragraph("Бланк письма")
        form.add_paragraph("{{Текст письма}}")
        form.add_paragraph("Подпись: {{Подписант}}")
        # Review the form, not the card. The inline placeholder is not safe
        # for an unverified printed full name paired with the role label.
        template=upload(c,p,"Бланк письма.docx",word_bytes(form),"organization","company","letter_form")
        card=self.pending(c,p,"Карточка предприятия.txt",native_card())
        d=self.ask(c,p,"Составь письмо о новом пропуске")
        self.assertEqual(d["activeTemplate"],template["id"],d["warnings"])
        s=d["letterExecutive"]["provisional"]
        self.assertEqual(s["doc"],card["id"])
        self.assertFalse(s["inCell"])
        self.assertIsNone(d["fields"]["Подписант"])
        word=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertNotIn(PERSON,text_of(word))
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["letterExecutive"]["provisional"],s)
            html=z.read("index.html").decode()
            self.assertIn(PERSON,html)
            self.assertIn("только в реестре",html)

    def test_raster_brand_requires_redundant_native_company_pair_only(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Контур Маяка")
        self.put_root(c,p,"Прежнее письмо.docx",raw,"organization")
        single=self.put_root(c,p,"Карточка предприятия.txt",native_card("ООО «Контур Маяка»"),"organization")
        d=self.ask(c,p,"Составь письмо о графике испытаний")
        self.assertNotIn("provisional",d["letterExecutive"],d["warnings"])
        self.assert_slot(c,p,d,"Подписант","")
        c.post(p+"/docs/"+single["id"]+"/review",json={"status":"rejected","version":single["revision"],"facts":[]}).raise_for_status()
        pair=("Полное наименование: Общество с ограниченной ответственностью «Контур Маяка»\n"
              "Сокращенное наименование: ООО «Контур Маяка»\nГенеральный директор: "+PERSON).encode()
        card=self.put_root(c,p,"Карточка предприятия новая.txt",pair,"organization")
        d=self.ask(c,p,"Составь письмо о графике наладки")
        s=self.check_candidate(c,p,d,card)
        self.assertEqual(s["ownIdentity"]["method"],"image-native-pair")
        self.assertEqual(len(s["proof"]["rows"]),3)
        # The name originates exclusively from the native card, not the bitmap.
        self.assertEqual(s["proof"]["person"],PERSON)
        self.assertIn("imageDigest",s["ownIdentity"]["image"]["proof"])
        word=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(word)) as z:
            header=" ".join(forms.content(node) for name in z.namelist()
                            if name.startswith("word/header") and name.endswith(".xml")
                            for node in forms.xml(z.read(name)).iter(forms.W+"p"))
            self.assertEqual(header.count("Принадлежность шапки — OCR; имя руководителя — нативная карточка"),1)
            self.assertNotIn("[НЕ ПРОВЕРЕНО]",header)
