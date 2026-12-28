"""The exported material specification must respect explicit row reviews."""
import io
import unittest
from openpyxl import load_workbook
from test_shared_library import session, project, upload

class SpecificationIntegrity(unittest.TestCase):
    def test_review_rejection_correction_duplicates_and_scope(self):
        c = session()
        base = project(c, "Проверка ведомости")
        raw = "Наименование;Ед. изм.;Количество\nКабель тестовый;м;10\nТруба тестовая;м;20\nАнкер тестовый;шт;30\n".encode()
        d = upload(c,base,"Ведомость.csv",raw,"project","site","estimate",confirm=False)
        facts = []
        for f in d["facts"]:
            value,state = f["value"],"confirmed"
            if f["ref"].endswith("строка 2") and f["key"] == "Объём":
                value = "17"
            if f["ref"].endswith("строка 3") and f["key"] == "Работы":
                state = "rejected"
            if f["ref"].endswith("строка 4") and f["key"] == "Единица":
                value = "компл."
            facts.append(dict(key=f["key"],value=value,state=state,ref=f["ref"]))
        response = c.post(base+"/docs/"+d["id"]+"/review",json=dict(
            version=d["revision"],status="confirmed",facts=facts))
        response.raise_for_status()
        rows = response.json()["project"]["spec"]
        self.assertEqual({r["name"]:(r["unit"],r["qty"]) for r in rows},
                         {"Кабель тестовый":("м","17"),"Анкер тестовый":("компл.","30")})
        self.assertTrue(all("ручное уточнение" in r["sources"][0]["ref"] for r in rows))
        duplicate = c.post(base+"/upload",files={"file":("Копия.csv",raw)},params={"scope":"project"}).raise_for_status().json()
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["uploaded"],d["id"])
        self.assertEqual(duplicate["project"]["spec"],rows)
        other = "Наименование;Ед. изм.;Количество\nКабель тестовый;м;100\n".encode()
        upload(c,base,"Прайс организации.csv",other,"organization","site","estimate",confirm=True)
        book = load_workbook(io.BytesIO(c.get(base+"/specification").raise_for_status().content))
        values = list(book.active.values)[1:]
        self.assertEqual(set(values),{("Кабель тестовый","м",17),("Анкер тестовый","компл.",30)})
        self.assertTrue(all("ручное уточнение" in r[4] for r in list(book["Источники"].values)[1:]))

    def test_estimate_and_design_are_not_added_together(self):
        c=session()
        base=project(c,"Смешанные основания")
        one="Наименование;Ед. изм.;Количество\nКабель тестовый;м;10\n".encode()
        two="Наименование;Ед. изм.;Количество\nКабель тестовый;м;12\n".encode()
        upload(c,base,"Смета.csv",one,"project","site","estimate",confirm=True)
        upload(c,base,"Проект.csv",two,"project","site","design",confirm=True)
        wb=load_workbook(io.BytesIO(c.get(base+"/specification").raise_for_status().content))
        self.assertEqual(set(list(wb.active.values)[1:]),{
            ("Кабель тестовый · смета","м",10),
            ("Кабель тестовый · рабочая документация","м",12)
        })
