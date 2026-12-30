"""Independent native form routing and safe draft holdouts, no actual client data."""
import io
import unittest

from docx import Document
from PIL import Image
from test_shared_library import project, session, upload
from server.workflow import classify


def word(*lines, image=False):
    d = Document()
    for line in lines:
        d.add_paragraph(line)
    if image:
        img = io.BytesIO()
        Image.new("RGB", (100, 40), "red").save(img, "PNG")
        img.seek(0)
        d.add_picture(img)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class RoutingGuard(unittest.TestCase):
    def setUp(self):
        self.c = session()

    def request(self, p, q):
        return self.c.post(p + "/command", json={"query":q, "automatic":True}).raise_for_status().json()

    def native(self, p, name, data):
        result = self.c.post(p + "/upload", params={"scope":"organization"},
                             files={"file":(name,data)}).raise_for_status().json()
        return self.c.get(p + "/docs/" + result["uploaded"]).raise_for_status().json()

    def test_actual_deliverable_before_subject(self):
        for q,intent in (
            ("Составь реестр писем для аудита", "search"),
            ("Подготовь акт проверки уведомлений", "search"),
            ("Составь приказ о приостановлении работ", "search"),
            ("Напиши письмо заказчику о приостановлении работ", "letter"),
            ("Создай коммерческое предложение по монтажу опор", "offer"),
            ("Подготовь акт монтажа опоры", "act"),
            ("Составь АОСР по образцу Мой.docx", "aosr"),
        ):
            self.assertEqual(classify(q),intent,q)

    def test_root_and_default_own_org_upload_native_custom(self):
        for own in (False, True):
            with self.subTest(own=own):
                p = project(self.c,"Контроль маршрута") if own else (
                    "/api/p/" + self.c.post("/api/projects",json={"project":{"name":"Корневая база"}})
                    .raise_for_status().json()["project"]["id"]
                )
                form = self.native(p,"Форма 7.docx",word("Реестр писем","{{Объект}}","{{Подписант}}"))
                self.assertEqual(form["kind"],"custom_form")
                self.assertEqual(form["status"],"review")
                response = self.request(p,"Подготовь реестр писем для проверки")
                self.assertEqual(response["result"]["intent"],"custom",response["result"])
                d = response["project"]["drafts"][0]
                self.assertTrue(d["layoutOnly"])
                self.assertEqual(d["activeTemplate"],form["id"])
                raw = self.c.get(p+"/orders/"+d["id"]+"/word").raise_for_status().content
                self.assertIn("Реестр писем", "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs))

    def test_completed_offer_original_cannot_be_appended(self):
        p = project(self.c,"Промышленный объект")
        old = upload(self.c,p,"Коммерческое предложение старое.docx", word(
            "Коммерческое предложение","Прежний адресат ПЕТРОВ-СТАРЫЙ",
            "Ранее согласованный объём 555555", "Личный автограф СТАРЫЙ", image=True
        ),"organization","company","offer_form")
        result = self.request(p,"Подготовь КП на установку вентиляции")
        d = result["project"]["drafts"][0]
        self.assertEqual(d["activeTemplate"],old["id"])
        self.assertEqual(d["stage"],"blocked")
        self.assertFalse(d["artifact"])
        self.assertNotIn("ПЕТРОВ-СТАРЫЙ",d["body"])
        self.assertEqual(self.c.get(p+"/orders/"+d["id"]+"/word").status_code,409)

    def test_explicit_filename_does_not_fall_back(self):
        p=project(self.c,"Испытательная площадка")
        own = upload(self.c,p,"Своя форма.docx",word("Акт освидетельствования скрытых работ","{{Объект}}","{{Работы}}"),
                     "organization","company","aosr_form")
        upload(self.c,p,"Общая форма.docx",word("Акт освидетельствования скрытых работ","{{Объект}}","{{Работы}}","{{Участок}}"),
               "knowledge","rules","aosr_form")
        result = self.request(p,"Составь АОСР по образцу Своя форма.docx")
        self.assertEqual(result["project"]["drafts"][0]["activeTemplate"],own["id"])
        missing = self.request(p,"Составь АОСР по образцу Несуществующая форма.docx")["project"]["drafts"][0]
        self.assertEqual(missing["stage"],"blocked")
        self.assertNotEqual(missing["activeTemplate"],"builtin")
        self.assertFalse(missing["artifact"])

    def test_named_source_does_not_return_active_draft(self):
        p=project(self.c,"Промышленный объект")
        self.native(p,"Лист.docx",word("Лист инспекции","{{Объект}}","{{Подписант}}"))
        original = self.request(p,"Создай лист инспекции")["project"]["drafts"][0]
        upload(self.c,p,"Договор Д-73.txt","Договор: D-73".encode(),"project","site","contract")
        result=self.request(p,"Пришли договор Д-73")
        self.assertEqual(result["result"]["intent"],"search")
        self.assertNotEqual(result["result"]["kind"],"download")
        self.assertNotEqual(result["result"]["draft"],original["id"])
        again=self.request(p,"Пришли файл")
        self.assertEqual(again["result"]["draft"],original["id"])

    def test_real_project_without_forms_never_automatically_downloads_builtin_act(self):
        p=project(self.c,"Независимая площадка")
        upload(self.c,p,"Рабочая запись.txt","Работы: Монтаж трубопровода".encode(),"project","site","journal")
        for q in ("Подготовь АОСР на монтаж трубопровода","Подготовь акт монтажа опоры"):
            result=self.request(p,q)
            draft=result["project"]["drafts"][0]
            self.assertEqual(draft["stage"],"blocked",draft)
            self.assertNotEqual(draft["activeTemplate"],"builtin")
            self.assertFalse(draft["artifact"])
            self.assertIn("Учебный образец не использован",result["result"]["answer"])

    def test_direct_legacy_builtin_order_cannot_bypass_own_stationery(self):
        p="/api/p/"+self.c.post("/api/projects",json={"project":{"name":"Локальная база"}}).raise_for_status().json()["project"]["id"]
        self.native(p,"Бланк письма.docx",word("Исходящая корреспонденция","{{Текст письма}}"))
        for kind in ("letter","delay"):
            response=self.c.post(p+"/orders",json={"type":kind,"query":"Подготовь письмо","template":"builtin","partial":True}).raise_for_status().json()
            d=response["project"]["drafts"][0]
            self.assertEqual(d["stage"],"blocked")
            self.assertFalse(d["artifact"])
            self.assertEqual(self.c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
