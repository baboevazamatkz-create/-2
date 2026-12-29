"""Independent current executive and commercial-form scope tests."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from test_shared_library import project, session, upload


def word(*lines):
    doc=Document()
    for l in lines:
        doc.add_paragraph(l)
    raw=io.BytesIO()
    doc.save(raw)
    return raw.getvalue()


def draft(c,p,query):
    r=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
    assert r["result"]["kind"]=="draft",r["result"]
    return next(d for d in r["project"]["drafts"] if d["id"]==r["result"]["draft"])


class ExecutiveAndOffer(unittest.TestCase):
    def new(self):
        c=session()
        p=project(c,"Проект разные формы")
        upload(c,p,"Фирменная форма.docx",word(
            "Исходящая корреспонденция","{{Текст письма}}","{{Подписант}}"
        ),"organization","company","letter_form")
        return c,p

    def ask(self,c,p,query="Составь письмо о контроле графика"):
        return draft(c,p,query)

    def test_generic_native_card_identity_and_printed_initials(self):
        for raw,name in [
            ("Карточка предприятия\nПолное наименование: Общество с ограниченной ответственностью «Фиктивный Маяк»\nСокращенное наименование: ООО «Фиктивный Маяк»\nДолжность: Генеральный директор\nФИО: И. А. Сергеев".encode(),"Карточка предприятия.txt"),
            (word("Карточка предприятия","Наименование организации: ООО «Фиктивный Маяк»","Генеральный директор: Романов Евгений Борисович"),"Карточка предприятия.docx"),
        ]:
            with self.subTest(name=name):
                c,p=self.new()
                upload(c,p,"Договор.txt","Договор: З-43\nГенподрядчик: ООО «Фиктивный Маяк»\nПодписант: Старый Павел Сергеевич".encode(),"project","site","contract")
                card=upload(c,p,name,raw,"organization","company","card")
                d=self.ask(c,p)
                self.assertEqual(d["fields"]["Подписант"]["doc"],card["id"],d["warnings"])
                sign=d["fields"]["Подписант"]["value"]
                self.assertIn("Генеральный директор · ",sign)
                b=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
                text=" ".join(p.text for p in Document(io.BytesIO(b)).paragraphs)
                self.assertIn(sign,text)
                self.assertNotIn("Старый Павел",text)
                with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
                    manifest=json.loads(z.read("manifest.json"))
                    self.assertFalse(manifest["sources"][card["id"]]["originalIncluded"])
                    self.assertTrue(any(x["doc"]==card["id"] and "именование" in x["key"] for x in manifest["linkEvidence"]))

    def test_appointment_only_current_appointee_not_old_order_signer(self):
        c,p=self.new()
        upload(c,p,"Приказ о контроле.txt",(
          "Приказ о назначении ответственного за строительный контроль\nПриказ: П-20\n"
          "Генподрядчик: ООО «Фиктивный Маяк»\nСтатус: действует\n"
          "Должность: Генеральный директор\nПодписант: Старый Иван Петрович"
        ).encode(),"organization","company","authority")
        d=self.ask(c,p)
        self.assertIsNone(d["fields"]["Подписант"])
        self.assertIn("актуальную карточку"," ".join(d["warnings"]))
        own=upload(c,p,"Назначение руководителя.txt",(
          "Приказ о назначении генерального директора\nПриказ: П-21\n"
          "Генподрядчик: ООО «Фиктивный Маяк»\nСтатус: действует\n"
          "Должность: Генеральный директор\nФИО: Орлова Светлана Андреевна\n"
          "Подписант: Старый Иван Петрович"
        ).encode(),"organization","company","authority")
        d=self.ask(c,p,"Составь письмо о ремонте фасада")
        self.assertEqual(d["fields"]["Подписант"]["doc"],own["id"],d["warnings"])
        self.assertIn("Орлова Светлана",d["fields"]["Подписант"]["value"])

    def test_wrong_identity_scope_and_old_card_cannot_fill(self):
        c,p=self.new()
        for filename,text in [
            ("Карточка предприятия чужая.txt","Карточка предприятия\nНаименование организации: ООО «Чужой Контур»\nГенеральный директор: Соколов Иван Юрьевич"),
            ("Карточка организации старая.txt","Карточка организации\nГенподрядчик: ООО «Фиктивный Маяк»\nБывший генеральный директор: Романов Иван Юрьевич\nГенеральный директор: Романов Иван Юрьевич"),
            ("Карточка организации без имени.txt","Карточка организации\nГенподрядчик: ООО «Фиктивный Маяк»\nГенеральный директор: Директор Не Указан"),
        ]:
            upload(c,p,filename,text.encode(),"organization","company","card")
        d=self.ask(c,p)
        self.assertIsNone(d["fields"]["Подписант"])
        self.assertIn("актуальную карточку"," ".join(d["warnings"]))

    def test_new_conflicting_unreviewed_card_does_not_reuse_old_name(self):
        c,p=self.new()
        upload(c,p,"Карточка организации текущая.txt",(
            "Карточка организации\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Генеральный директор: Тестовый Иван Петрович"
        ).encode(),"organization","company","card")
        self.assertIsNotNone(self.ask(c,p)["fields"]["Подписант"])
        upload(c,p,"Карточка организации новая.txt",(
            "Карточка организации\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Генеральный директор: Другой Сергей Николаевич"
        ).encode(),"organization","company","card",confirm=False)
        d=self.ask(c,p,"Составь письмо о новом допуске")
        self.assertIsNone(d["fields"]["Подписант"])
        self.assertIn("другое ФИО"," ".join(d["warnings"]))

    def test_no_offer_fallback_and_other_scope_rejected(self):
        c=session()
        p=project(c,"Проект без собственного КП")
        d=draft(c,p,"Подготовь коммерческое предложение на отделку лестницы")
        self.assertEqual(d["stage"],"blocked")
        self.assertFalse(d["artifact"])
        self.assertIn("своей организации"," ".join(d["warnings"])+d["body"])
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        # Organization scope alone, attached to the non-organization site:
        # do not silently interpret it as the own company's stationery.
        wrong=upload(c,p,"Чужой КП.docx",word("Коммерческое предложение","{{Текст предложения}}"),"organization","site","offer_form")
        self.assertEqual(wrong["scope"],"organization")
        d=draft(c,p,"Подготовь коммерческое предложение на утепление")
        self.assertEqual(d["stage"],"blocked")
        self.assertNotEqual(d["activeTemplate"],wrong["id"])
        own=upload(c,p,"Бланк КП.docx",word("ООО Фиктивный Маяк","Коммерческое предложение","{{Текст предложения}}"),"organization","company","offer_form")
        d=draft(c,p,"Подготовь коммерческое предложение на монтаж фасада")
        self.assertNotEqual(own["id"],wrong["id"])
        self.assertEqual(d["activeTemplate"],own["id"],d["warnings"])
