"""Synthetic addressee acceptance through actual HTTP, Word and ZIP."""
import io
import json
import unittest
from datetime import date
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.shared import Inches
from PIL import Image, ImageDraw, ImageFont

from server import forms, letter_addressee, party_names
from test_letter_sample import LOGO, letter
from test_shared_library import project, session, snapshot, upload


def branded_letter():
    d=Document()
    d.add_paragraph().add_run().add_picture(io.BytesIO(LOGO),width=Inches(2))
    d.add_paragraph("Общество с ограниченной ответственностью «Линия Света»")
    d.add_paragraph("ООО «Линия Света»")
    d.add_paragraph("Кому: ООО «НЕ ПЕРЕНОСИТЬ»")
    d.add_paragraph("Уважаемый прежний директор!")
    d.add_paragraph("Старое содержание прежнего письма не относится к новой работе.")
    d.add_paragraph("С уважением, СТАРЫЙ ПОДПИСАНТ")
    b=io.BytesIO();d.save(b);return b.getvalue()


def scan_pdf(lines):
    page=Image.new("RGB",(1600,2000),"white")
    font=ImageFont.truetype(str(Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")),36)
    draw=ImageDraw.Draw(page)
    for i,line in enumerate(lines):
        draw.text((68,80+i*62),line,fill="black",font=font)
    out=io.BytesIO();page.save(out,format="PDF",resolution=160);return out.getvalue()


PREAMBLE=[
    "ДОГОВОР СУБПОДРЯДА № СТ-23",
    "г. Учебный",
    "Общество с ограниченной ответственностью «Северный Мост»",
    "(ООО «Северный Мост») (далее —",
    "«Подрядчик»), в лице уполномоченного лица,",
    "Общество с ограниченной ответственностью «Линия Света»",
    "(ООО «Линия Света») (далее —",
    "«Субподрядчик»), в лице уполномоченного лица,",
    "заключили настоящий договор о нижеследующем.",
]


def contents(word):
    with ZipFile(io.BytesIO(word)) as z:
        xml=z.read("word/document.xml")
    return list(forms.xml(xml).iter(forms.W+"p"))


class LetterRecipient(unittest.TestCase):
    def fresh_root(self,c):
        r=c.post("/api/projects",json={"project":{"name":"Объект независимой проверки"},"blocks":[]}).raise_for_status().json()
        return "/api/p/"+r["project"]["id"]

    def put_root(self,c,p,name,raw,scope):
        r=c.post(p+"/upload",params={"scope":scope},files={"file":(name,raw)}).raise_for_status().json()
        return c.get(p+"/docs/"+r["uploaded"]).raise_for_status().json()

    def ask(self,c,p,query):
        r=c.post(p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
        self.assertEqual(r["result"]["kind"],"draft",r["result"])
        key=r["result"]["draft"]
        return next(d for d in r["project"]["drafts"] if d["id"]==key)

    def assert_slot(self,c,p,d,key,value):
        src=c.get(p+"/docs/"+d["activeTemplate"]).raise_for_status().json()
        slot=next(s for s in src["letterDerived"]["slots"] if s["key"]==key)
        word=c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
        ps=contents(word)
        self.assertEqual(forms.content(ps[slot["paragraph"]-1]),value)
        return word

    def test_order_role_recipient_variants(self):
        for tail in ("на заказчика о новой теме","в адрес заказчика о новой теме","заказчику о новой теме"):
            self.assertEqual(party_names.recipient_prefix(tail),("Заказчик","о новой теме"))
        self.assertEqual(party_names.recipient_detail("в адрес главного инженера заказчика о согласовании допуска"),
                         ("Заказчик","Главный инженер","о согласовании допуска"))
        self.assertEqual(party_names.recipient_prefix("о переписке с заказчиком")[0],"")
        self.assertEqual(party_names.recipient_prefix("заказчику и подрядчику о теме")[0],"")

    def test_confirmed_current_contract_and_requisites_exact_slots(self):
        c=session();p=project(c,"Стенд адресата")
        form=self.put_root(c,p,"Иное готовое письмо.docx",letter("СТАРЫЙ АДРЕСАТ","СТАРЫЕ ДАННЫЕ"),"organization")
        contract=upload(c,p,"Договор.txt",(
            "Договор: Д-39\nОбъект: Стенд адресата\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Заказчик: ООО «Контур Сферы»\nРеквизиты заказчика: ИНН 9999999999\n"
            "Подписант: СТАРОЕ ИМЯ"
        ).encode(),"project","site","contract")
        d=self.ask(c,p,"Составь письмо в адрес заказчика о проверке доступа")
        self.assertEqual(d["activeTemplate"],form["id"])
        self.assertEqual(d["fields"]["Адресат"]["doc"],contract["id"],d["letterAddressee"])
        self.assertEqual(d["fields"]["Адресат"]["value"],"ООО «Контур Сферы» · ИНН 9999999999")
        self.assertEqual(d["fields"]["Тема"]["value"],"о проверке доступа")
        self.assertEqual(d["fields"]["Дата"]["value"],date.today().strftime("%d.%m.%Y"))
        self.assertIsNone(d["fields"]["Подписант"])
        self.assertIsNone(d["fields"]["Исходящий номер"])
        word=self.assert_slot(c,p,d,"Адресат","ООО «Контур Сферы» · ИНН 9999999999")
        text="\n".join(forms.content(para) for para in contents(word))
        for bad in ("СТАРЫЙ АДРЕСАТ","СТАРОЕ ИМЯ","⟦","⟧","{{"):
            self.assertNotIn(bad,text)
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["fields"]["Адресат"]["doc"],contract["id"])
            self.assertEqual(m["letterAddressee"]["formalRole"],"Заказчик")
            self.assertFalse(m["sources"][form["id"]]["originalIncluded"])

    def test_explicit_project_roles_can_differ_from_subcontract_roles(self):
        c=session()
        r=c.post("/api/projects?own=ours",json={
            "project":{"name":"Учебная насосная"},
            "blocks":[
                {"id":"ours","type":"organization","kind":"Генподрядчик","name":"ООО «Фиктивный Маяк»"},
                {"id":"customer","type":"organization","kind":"Заказчик","name":"ООО «Сфера Контроля»"},
                {"id":"decoy","type":"organization","kind":"Подрядчик","name":"ООО «Другая Компания»"},
            ]
        }).raise_for_status().json()
        p="/api/p/"+r["project"]["id"]
        root=r["project"]["blocks"][0]["id"]
        form=self.put_root(c,p,"Прежнее обращение.docx",letter("ПРЕЖНИЙ АДРЕСАТ","СТАРЫЙ ТЕКСТ"),"organization")
        contract=upload(c,p,"Договор субподряда.txt",(
            "Договор: ЗБ-12\nПодрядчик: ООО «Сфера Контроля»\n"
            "Субподрядчик: ООО «Фиктивный Маяк»"
        ).encode(),"project",root,"subcontract")
        d=self.ask(c,p,"Составь письмо заказчику о переносе поставки")
        self.assertEqual(d["activeTemplate"],form["id"])
        self.assertEqual(d["fields"]["Адресат"]["doc"],contract["id"],d.get("letterAddressee"))
        self.assertEqual(d["fields"]["Адресат"]["value"],"ООО «Сфера Контроля»")
        self.assertEqual(d["letterAddressee"]["formalRole"],"Подрядчик")
        self.assertTrue(d["letterAddressee"]["relative"])
        word=self.assert_slot(c,p,d,"Адресат","ООО «Сфера Контроля»")
        all_text=" ".join(forms.content(para) for para in contents(word))
        self.assertNotIn("ПРЕЖНИЙ АДРЕСАТ",all_text)
        self.assertNotIn("СТАРЫЙ ТЕКСТ",all_text)
        self.assertNotIn("Другая Компания",all_text)

    def test_diagram_fallback_requires_two_distinct_exact_legal_identities(self):
        from types import SimpleNamespace
        ours={"id":"ours","type":"organization","kind":"Генподрядчик","name":"ООО «Маяк»"}
        customer={"id":"customer","type":"organization","kind":"Заказчик","name":"ООО «Сфера»"}
        parties=[{"company":"ООО «Маяк»","role":"Субподрядчик"},
                 {"company":"ООО «Сфера»","role":"Подрядчик"}]
        def hit(blocks,own="ours"):
            g=SimpleNamespace(blocks={b["id"]:b for b in blocks},p={"own":own})
            return letter_addressee.target(parties,ours["name"],ours["kind"],"Заказчик",graph=g)
        self.assertEqual(hit([ours,customer]),(parties[1],True))
        self.assertIsNone(hit([ours,{**customer,"name":"ООО «Сфера Восток»"}]))
        self.assertIsNone(hit([ours,customer,{**customer,"id":"duplicate"}]))
        self.assertIsNone(hit([ours,{**customer,"name":ours["name"]}]))
        self.assertIsNone(hit([ours,customer],own=None))

    def test_root_scan_reciprocal_and_design_cover_not_a_contract(self):
        if not extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        original=branded_letter()
        form=self.put_root(c,p,"Отправленное письмо.docx",original,"organization")
        pseudo=self.put_root(c,p,"Договор проектная документация.pdf",scan_pdf([
            "ДОГОВОР № ДЕ-12","РАБОЧАЯ ДОКУМЕНТАЦИЯ","Учебный комплект чертежей"
        ]),"project")
        self.assertEqual(pseudo["kind"],"design",pseudo["lines"])
        # Existing databases can still contain this old wrong kind. Even
        # then, an explicitly confirmed design cover cannot compete.
        c.post(p+"/docs/"+pseudo["id"]+"/review",json={
            "kind":"contract","scope":"project","status":"confirmed",
            "version":pseudo["revision"],
            "facts":[{"key":f["key"],"value":f["value"],"ref":f["ref"],"state":"confirmed"} for f in pseudo["facts"]]
        }).raise_for_status()
        pdf=scan_pdf(PREAMBLE)
        contract=self.put_root(c,p,"Договор субподряда.pdf",pdf,"project")
        self.assertTrue(contract["ocr"],contract["warnings"])
        self.assertIsNotNone(letter_addressee.pdf_preamble(contract),contract["lines"])
        d=self.ask(c,p,"Составь письмо на заказчика о доп авансировании")
        self.assertEqual(d["activeTemplate"],form["id"])
        self.assertTrue(d["autoDraft"]["neutral"])
        self.assertIn("о доп авансировании",d["correspondenceText"])
        self.assertEqual(d["fields"]["Тема"]["value"],"о доп авансировании")
        self.assertEqual(d["fields"]["Дата"]["value"],date.today().strftime("%d.%m.%Y"))
        self.assertIsNone(d["fields"]["Адресат"])
        candidate=d["letterAddressee"]["provisional"]
        self.assertEqual(candidate["value"],"ООО «Северный Мост»")
        self.assertEqual(candidate["formalRole"],"Подрядчик")
        self.assertTrue(candidate["relative"])
        self.assertEqual(candidate["doc"],contract["id"])
        self.assertEqual(candidate["sourceDigest"],sha256(pdf).hexdigest())
        self.assertTrue(candidate["ref"].startswith("Стр. 1"))
        word=self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Северный Мост» (Подрядчик по договору)")
        text="\n".join(forms.content(para) for para in contents(word))
        self.assertIn("Общество с ограниченной ответственностью «Линия Света»",text)
        self.assertIn("ООО «Линия Света»",text)
        self.assertNotIn("НЕ ПЕРЕНОСИТЬ",text)
        self.assertNotIn("⟦",text)
        self.assertEqual(c.get(p+"/docs/"+form["id"]+"/file").content,original)
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["letterAddressee"]["provisional"],candidate)
            self.assertNotIn(contract["id"],m["sources"])
            self.assertFalse(any(x.startswith("sources/") for x in z.namelist()))
        self.assertEqual(c.get(p+"/docs/"+contract["id"]).json()["status"],"review")
        self.ask(c,p,"Составь письмо о доступе на площадку")
        c.post(p+"/docs/"+contract["id"]+"/review",json={"status":"rejected","version":contract["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)

    def test_recipient_no_own_brand_no_guess_and_competing_contracts(self):
        c=session();p=self.fresh_root(c)
        self.put_root(c,p,"Письмо без текстовой шапки.docx",letter("Чужое лицо","СТАРЫЙ"),"organization")
        self.put_root(c,p,"Договор.txt",(
            "Договор: Д-10\nСубподрядчик: ООО «Линия Света»\nПодрядчик: ООО «Северный Мост»"
        ).encode(),"project")
        d=self.ask(c,p,"Составь письмо на заказчика о новом въезде")
        self.assertIsNone(d["fields"]["Адресат"])
        self.assertNotIn("provisional",d["letterAddressee"])
        self.assert_slot(c,p,d,"Адресат","")
        q=self.fresh_root(c)
        self.put_root(c,q,"Готовое письмо.docx",branded_letter(),"organization")
        for i,name in enumerate(("Северный Мост","Второй Подрядчик"),1):
            self.put_root(c,q,f"Договор-{i}.txt",(
                f"Договор: Д-{i}\nСубподрядчик: ООО «Линия Света»\nПодрядчик: ООО «{name}»"
            ).encode(),"project")
        d=self.ask(c,q,"Составь письмо на заказчика о новом въезде")
        self.assertIsNone(d["fields"]["Адресат"])
        self.assertNotIn("provisional",d["letterAddressee"])
        self.assert_slot(c,q,d,"Адресат","")


    def test_current_own_enterprise_card_printed_executive_not_old_contract_signer(self):
        c=session();p=project(c,"Стенд директора")
        form=self.put_root(c,p,"Исходящее письмо.docx",letter("ПРОШЛЫЙ ДИРЕКТОР","ПРЕЖНЕЕ"),"organization")
        upload(c,p,"Договор.txt",(
            "Договор: И-19\nОбъект: Стенд директора\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Заказчик: ООО «Монтажный Контур»\nПодписант: Старый Иван Петрович"
        ).encode(),"project","site","contract")
        card=upload(c,p,"Карточка организации.txt",(
            "Генподрядчик: ООО «Фиктивный Маяк»\nГенеральный директор: Тестовый Андрей Сергеевич"
        ).encode(),"organization","company","card")
        query="Составь письмо заказчику о доступе в машинное помещение"
        d=self.ask(c,p,query)
        self.assertEqual(d["activeTemplate"],form["id"])
        self.assertEqual(d["fields"]["Подписант"]["doc"],card["id"],d["warnings"])
        expected="Генеральный директор · Тестовый Андрей Сергеевич"
        self.assertEqual(d["fields"]["Подписант"]["value"],expected)
        word=self.assert_slot(c,p,d,"Подписант",expected)
        text=" ".join(forms.content(para) for para in contents(word))
        self.assertNotIn("Старый Иван Петрович",text)
        self.assertIn("не подписано",text)
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertFalse(m["sources"][card["id"]]["originalIncluded"])
        upload(c,p,"Карточка организации вторая.txt",(
            "Генподрядчик: ООО «Фиктивный Маяк»\nГенеральный директор: Другой Алексей Сергеевич"
        ).encode(),"organization","company","card")
        ambiguous=self.ask(c,p,"Составь письмо заказчику о другом въезде")
        self.assertIsNone(ambiguous["fields"]["Подписант"])
        self.assert_slot(c,p,ambiguous,"Подписант","")



    def test_explicit_recipient_position_requires_current_participant_card(self):
        c=session()
        r=c.post("/api/projects?own=company",json={
            "project":{"name":"Стенд персонального адресата"},
            "blocks":[{"id":"site","type":"object","name":"Стенд персонального адресата"},
                      {"id":"company","type":"organization","kind":"Генподрядчик","name":"Фиктивный Маяк"},
                      {"id":"client","type":"organization","kind":"Заказчик","name":"Монтажный Контур"}]
        }).raise_for_status().json()
        p="/api/p/"+r["project"]["id"]
        self.put_root(c,p,"Письмо другой формы.docx",letter("СТАРЫЙ АДРЕСАТ","СТАРЫЕ ДАННЫЕ"),"organization")
        upload(c,p,"Договор.txt",(
            "Договор: З-28\nОбъект: Стенд персонального адресата\nГенподрядчик: ООО «Фиктивный Маяк»\n"
            "Заказчик: ООО «Монтажный Контур»\nПодписант: Старый Иван Петрович"
        ).encode(),"project","site","contract")
        query="Составь письмо в адрес главного инженера заказчика о согласовании допуска"
        d=self.ask(c,p,query)
        self.assertEqual(d["fields"]["Адресат"]["value"],"ООО «Монтажный Контур»")
        self.assertIn("не подтверждено",d["letterAddressee"]["warning"])
        card=upload(c,p,"Карточка заказчика.txt",(
            "Заказчик: ООО «Монтажный Контур»\nДолжность: Главный инженер\nФИО: Учебный Олег Викторович"
        ).encode(),"organization","client","card")
        d=self.ask(c,p,query)
        value="ООО «Монтажный Контур» · Главный инженер · Учебный Олег Викторович"
        self.assertEqual(d["fields"]["Адресат"]["value"],value,d["letterAddressee"])
        self.assertEqual(d["fields"]["Тема"]["value"],"о согласовании допуска")
        self.assertIn("о согласовании допуска",d["correspondenceText"])
        self.assertTrue(any(f["doc"]==card["id"] and f["value"]=="Учебный Олег Викторович" for f in d["linkEvidence"]))
        self.assert_slot(c,p,d,"Адресат",value)
        generic=self.ask(c,p,"Составь письмо заказчику о допуске")
        self.assertEqual(generic["fields"]["Адресат"]["value"],"ООО «Монтажный Контур»")
        c.post(p+"/docs/"+card["id"]+"/review",json={"status":"rejected","version":card["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        fresh=self.ask(c,p,query)
        self.assert_slot(c,p,fresh,"Адресат","ООО «Монтажный Контур»")


def extraction_ready():
    import shutil
    from server.extraction import DATA
    return bool(shutil.which("tesseract") and (DATA/"rus.traineddata").exists()
                and Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf").exists())
