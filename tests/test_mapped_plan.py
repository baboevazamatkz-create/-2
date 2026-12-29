"""HTTP holdouts for design facts versus actual work; all inputs synthetic."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from openpyxl import Workbook

from server import forms
from server.mapped_plan import display_value
from test_derived_grounding import specimen
from test_shared_library import project, session, upload
from test_table_sample import shape


def table_file(rows):
    w=Workbook()
    sheet=w.active
    sheet.append(["Работы","Конструкция","Материал","Объём","Единица","Чертёж"])
    for row in rows:
        sheet.append(row)
    b=io.BytesIO(); w.save(b)
    return b.getvalue()


class MappedProjectPlan(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Вымышленная площадка")
        self.title="Акт освидетельствования скрытых работ"
        self.raw=specimen(self.title)
        self.form=upload(self.c,self.p,"Независимая-форма.docx",self.raw,
                         "knowledge","rules","other",confirm=False)

    def evidence(self,name,text,kind="design",confirm=True,block="site"):
        return upload(self.c,self.p,name,text.encode() if isinstance(text,str) else text,
                      "project",block,kind,confirm=confirm)

    def create(self,query):
        result=self.c.post(self.p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
        self.assertEqual(result["result"]["kind"],"draft",result["result"])
        d=next(x for x in result["project"]["drafts"] if x["id"]==result["result"]["draft"])
        self.assertEqual(d["activeTemplate"],self.form["id"],d["warnings"])
        self.assertTrue(d["layoutOnly"])
        return d

    def output(self,d):
        url=self.p+"/orders/"+d["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(self.raw))
        with ZipFile(io.BytesIO(word)) as z:
            ps=list(forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
            visible="\n".join(forms.content(p) for p in ps)
            for key,item in d["mappedPlan"].get("slots",{}).items():
                hint=next(h for h in d["formFieldMap"] if h["field"]==key)
                self.assertIn(display_value(item),forms.content(ps[hint["outputSlot"]["paragraph"]-1]))
                self.assertIsNone(d["fields"][key])
            for key in ("Объём — факт","Дата работ","Сертификат","Подписант","Партия"):
                self.assertIsNone(d["fields"][key])
                self.assertNotIn(key,d["mappedPlan"].get("slots",{}))
            self.assertNotIn("СТАРЫЕ ДАННЫЕ",visible)
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["mappedPlan"], d["mappedPlan"])
            self.assertIn("Проектная подготовка",z.read("index.html").decode())
            self.assertFalse(manifest["sources"][self.form["id"]]["originalIncluded"])
        return url, visible

    def test_independent_grouped_rows_word_and_package(self):
        correct=self.evidence("Ведомость покрытий.xlsx",table_file([
            ["Грунтование стальных деталей","Г-71","Грунт П-7",28.3,"м2","КМ-15"],
            ["Грунтование стальных деталей","Г-72","Грунт П-7",99.1,"м2","КМ-16"],
            ["Окраска стальных деталей","Г-71","Эмаль-не-брать",56.1,"м2","КМ-17"],
        ]))
        d=self.create("Подготовь АОСР на грунтование стальных деталей Г-71")
        m={f["key"]:f for f in d["mappedPlan"]["context"]}
        self.assertEqual(m["Работы"]["value"],"грунтование стальных деталей Г-71")
        self.assertEqual(m["Объём"]["value"],"28,3 м²")
        self.assertEqual(m["Объём"]["doc"],correct["id"])
        self.assertEqual({r["ref"] for r in m["Объём"]["references"]},{"Sheet · строка 2"})
        self.assertEqual(m["Материал"]["value"],"Грунт П-7")
        self.assertEqual(d["mappedPlan"]["slots"]["Объём — проект"]["value"],"28,3 м²")
        url,text=self.output(d)
        self.assertNotIn("99,1",text); self.assertNotIn("КМ-16",text)
        self.assertNotIn("Эмаль-не-брать",text)
        self.create("Подготовь АОСР на окраску стальных деталей Г-71")
        self.c.post(self.p+"/docs/"+correct["id"]+"/review",json={
            "status":"rejected","version":correct["revision"],"facts":[]
        }).raise_for_status()
        self.assertEqual(self.c.get(url+"/word").status_code,409)
        self.assertEqual(self.c.get(url+"/package").status_code,409)

    def test_pending_native_plan_and_decoys(self):
        text=("Работы: Изоляция трубопровода\nКонструкция: Т-9\nМатериал: Каучук К-5\n"
              "Объём: 13,42\nЕдиница: м\nЧертёж: ОВ-99")
        d0=self.evidence("Рабочая документация Т-9.txt",text,confirm=False)
        self.assertEqual(d0["kind"],"design",d0)
        self.evidence("Рабочая документация Т-8.txt",text.replace("Т-9","Т-8").replace("13,42","88,9"))
        d=self.create("Подготовь АОСР на изоляцию трубопровода Т-9")
        ctx={f["key"]:f for f in d["mappedPlan"]["context"]}
        self.assertEqual(ctx["Объём"]["value"],"13,42 м")
        self.assertEqual({r["sourceState"] for r in ctx["Объём"]["references"]},{"review"})
        self.output(d)

    def test_competing_scope_allowance_and_negative(self):
        text=("Работы: Устройство дренажной прослойки\nКонструкция: Д-101\nМатериал: Гравий М-4\n"
              "Объём: 23,5\nЕдиница: м3\nЧертёж: КЖ-16")
        self.evidence("Чертёж с запасом.txt",text+"\nЗапас +5%")
        d=self.create("Подготовь АОСР на устройство дренажной прослойки Д-101")
        self.assertEqual({f["key"]:f["value"] for f in d["mappedPlan"]["context"]}["Материал"],"Гравий М-4")
        self.assertNotIn("Объём",{f["key"] for f in d["mappedPlan"]["context"]})
        self.output(d)
        self.evidence("Конкурирующий чертёж.txt",text.replace("23,5","34,1"))
        d=self.create("Подготовь АОСР на устройство дренажной прослойки Д-101")
        self.assertEqual([f["basisType"] for f in d["mappedPlan"]["context"]],["request"])
        d=self.create("Подготовь АОСР")
        self.assertFalse(d["mappedPlan"])
        d=self.create("Подготовь АОСР на устройство дренажной прослойки Д-999")
        self.assertEqual([f["basisType"] for f in d["mappedPlan"]["context"]],["request"])

    def test_root_only_custom_form_and_contract(self):
        # No site card; project root is the unique explicit scope.
        payload=self.c.post("/api/projects?own=company",json={
            "project":{"name":"Условный комплекс"},
            "blocks":[{"id":"rules","type":"knowledge","name":"Нормы"},
                      {"id":"company","type":"organization","kind":"Генподрядчик","name":"Фиктивный Маяк"}],
        }).raise_for_status().json()["project"]
        self.p="/api/p/"+payload["id"]
        block=payload["blocks"][0]["id"]
        self.title="Лист подготовки огнезащиты"
        self.raw=specimen(self.title)
        self.form=upload(self.c,self.p,"Форма подготовки.docx",self.raw,"organization","company","other",confirm=False)
        contract=self.evidence("Договор.txt","Договор: У-77\nОбъект: Условный комплекс","contract",block=block)
        card=upload(self.c,self.p,"Карточка организации.txt","Генподрядчик: Фиктивный Маяк".encode(),"organization","company","card")
        self.evidence("Рабочая ведомость.txt",
                   "Работы: Нанесение огнезащиты\nКонструкция: Б-56\nМатериал: Состав О-8\nОбъём: 15\nЕдиница: м2",
                   block=block)
        d=self.create("Создай лист подготовки огнезащиты на нанесение огнезащиты Б-56")
        self.assertEqual(d["fields"]["Объект"]["doc"],contract["id"])
        self.assertEqual(d["fields"]["Генподрядчик"]["doc"],card["id"])
        self.assertEqual({f["key"]:f["value"] for f in d["mappedPlan"]["context"]}["Объём"],"15 м²")
        self.output(d)


if __name__=="__main__":
    unittest.main()
