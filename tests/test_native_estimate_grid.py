"""Native Excel holdouts with real merged/multirow headers and scaled quantities."""
import io
import json
import unittest
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from server import forms
from test_derived_grounding import specimen
from test_shared_library import project, session, upload
from test_table_sample import shape


def estimate(rows, *, hidden=()):
    w=Workbook()
    s=w.active
    s.title="Независимая ведомость"
    s.append(["Расчёт работ и ресурсов"])
    s.append(["№ пп","Обоснование","Наименование","Ед. изм.","Кол.",
              "Стоимость единицы, руб.",None,None,None,"Общая стоимость, руб.",None,None,None])
    s.merge_cells(start_row=2,start_column=6,end_row=2,end_column=9)
    s.merge_cells(start_row=2,start_column=10,end_row=2,end_column=13)
    s.append([None]*5+["Всего","В том числе","Рабочие","Машины","Всего","В том числе","Рабочие","Машины"])
    s.append([None]*5+["Затраты труда","Машины",None,None,"Затраты труда","Машины",None,None])
    s.append(list(range(1,14)))
    for row in rows:
        s.append(row)
    for n in hidden:
        s.row_dimensions[n].hidden=True
    b=io.BytesIO();w.save(b)
    return b.getvalue()


def work(n,mark_name,qty,unit="100 м",code="ФЕРм12-14-101-01",cost="=600*3"):
    return [n,code+"\nосновная расценка",mark_name,unit,qty,cost,17,4,8,4000,9,15,23]


class NativeEstimate(unittest.TestCase):
    def setUp(self):
        self.c=session()
        self.p=project(self.c,"Условная мастерская")
        self.raw=specimen("Акт освидетельствования скрытых работ")
        self.form=upload(self.c,self.p,"Форма акта-7.docx",self.raw,"knowledge","rules","other",confirm=False)

    def source(self, rows, *, hidden=(), name="Сметная ведомость.xlsx",confirm=False):
        raw=estimate(rows,hidden=hidden)
        d=upload(self.c,self.p,name,raw,"project","site","estimate",confirm=confirm)
        self.assertEqual(d["kind"],"estimate")
        self.assertEqual(self.c.get(self.p+"/docs/"+d["id"]+"/file").content,raw)
        return d

    def draft(self,query):
        res=self.c.post(self.p+"/command",json={"query":query,"automatic":True}).raise_for_status().json()
        self.assertEqual(res["result"]["kind"],"draft",res["result"])
        d=next(x for x in res["project"]["drafts"] if x["id"]==res["result"]["draft"])
        self.assertEqual(d["activeTemplate"],self.form["id"],d["warnings"])
        self.assertEqual(d["stage"],"verified",d.get("failure"))
        return d

    def output(self,d):
        url=self.p+"/orders/"+d["id"]
        word=self.c.get(url+"/word").raise_for_status().content
        self.assertEqual(shape(word),shape(self.raw))
        with ZipFile(io.BytesIO(word)) as z:
            root=forms.xml(z.read("word/document.xml"))
            text="\n".join(forms.content(p) for p in root.iter(forms.W+"p"))
            self.assertNotIn("СТАРЫЕ ДАННЫЕ",text)
            self.assertIsNone(d["fields"]["Объём — факт"])
            self.assertIsNone(d["fields"]["Партия"])
            self.assertIsNone(d["fields"]["Сертификат"])
            self.assertNotIn("Объём — факт",d["mappedPlan"].get("slots",{}))
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as z:
            manifest=json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["mappedPlan"], d["mappedPlan"])
            self.assertEqual(z.read("draft.docx"),word)
            self.assertFalse(manifest["sources"][self.form["id"]]["originalIncluded"])
        return url,text

    def test_native_pending_multilevel_scaled_units_resource_decoys(self):
        # More than 250 cells' worth of independent material/operation data:
        # no result may depend on only the first 250 typed facts.
        rows=[]
        for n in range(60):
            rows.extend([[f"В-{n+100}"],work(n+1,"Монтаж кабельных каналов",0.1+n)])
        rows += [
            ["Раздел 8. Кабельная система (К-51)"],
            work(101,"Монтаж кабельных каналов\nИНДЕКС К ПОЗИЦИИ(справочно)\nСправочная стоимость 991",0.318),
            work(102,"Монтаж кабельных каналов",31.91,unit="м",code="ФССЦ-01-07-0112"),
            work(103,"Надбавка на монтаж кабельных каналов",0.04),
            ["К-52"],
            work(104,"Монтаж кабельных каналов",0.999),
        ]
        src=self.source(rows)
        self.assertEqual(src["status"],"review")
        proof=src["native_estimate"]
        self.assertTrue(proof["complete"])
        self.assertEqual({r["rowType"] for r in proof["records"]},{"work","resource","adjustment"})
        row=next(r for r in proof["records"] if r["raw"]["number"]=="101")
        self.assertTrue(row["literal"],row)
        self.assertIn("ИНДЕКС",row["raw"]["name"])
        self.assertEqual(row["workName"],"Монтаж кабельных каналов")
        self.assertEqual(row["section"]["mark"],"к-51")
        self.assertEqual(row["header"]["columns"]["qty"],5)
        d=self.draft("Подготовь АОСР на монтаж кабельных каналов К-51")
        ctx={f["key"]:f for f in d["mappedPlan"]["context"]}
        actual=ctx["Объём"]
        self.assertEqual(actual["value"],"31,8 м")
        self.assertEqual(actual["calculation"],{"rawQuantity":"0.318","rawUnit":"100 м","factor":100,"normalized":"31,8 м"})
        self.assertEqual(actual["doc"],src["id"])
        self.assertIn(row["ref"],{r["ref"] for r in actual["references"]})
        self.assertEqual({r["proofPolicy"] for r in actual["references"]},{"native-estimate-grid-v1"})
        self.assertEqual(d["mappedPlan"]["slots"]["Объём — проект"]["value"],"31,8 м")
        url,text=self.output(d)
        self.assertIn("0.318 × 100 = 31,8 м",text)
        for decoy in ("31,91","31.91","99,9","99.9","991"):
            self.assertNotIn(decoy,text)
        self.draft("Подготовь АОСР на монтаж кабельных каналов К-52")
        self.c.post(self.p+"/docs/"+src["id"]+"/review",json={
            "status":"rejected","version":src["revision"],"facts":[]
        }).raise_for_status()
        self.assertEqual(self.c.get(url+"/word").status_code,409)
        self.assertEqual(self.c.get(url+"/package").status_code,409)

    def test_scaled_1000_and_scope_hidden_formula_allowance_ambiguous(self):
        rows=[
            ["Раздел 3. Рельеф (З-72)"], work(1,"Разработка траншей",0.1452,"1000 м3"),
            ["З-73"], work(2,"Разработка траншей",0.9,"1000 м3"),
            ["З-74"],work(3,"Разработка траншей","=0.442","1000 м3"),
            ["З-75"],work(4,"Разработка траншей, запас +5%",0.53,"1000 м3"),
            ["З-76"],work(5,"Разработка траншей",0.6,"1000 м3"),work(6,"Разработка траншей",0.7,"1000 м3"),
            ["З-77"],work(7,"Разработка траншей",0.8,"1000 м3"),
        ]
        # Last section heading hidden: consumer must not use preceding mark.
        src=self.source(rows,hidden=(5+len(rows)-1,))
        records=src["native_estimate"]["records"]
        self.assertFalse(any(r["raw"]["number"]=="7" for r in records))
        d=self.draft("Подготовь АОСР на разработку траншей З-72")
        self.assertEqual(next(v["value"] for v in d["mappedPlan"]["context"] if v["key"]=="Объём"),"145,2 м³")
        self.output(d)
        for mark in ("З-74","З-75","З-76","З-77","З-99"):
            d=self.draft("Подготовь АОСР на разработку траншей "+mark)
            self.assertNotIn("Объём",{v["key"] for v in d["mappedPlan"]["context"]},d["mappedPlan"])
            self.output(d)

    def test_combined_marks_in_one_work_row_never_allocate_total_to_one(self):
        src=self.source([
            ["Раздел 1. Кабельная сеть (К-51)"],
            work(1,"Монтаж кабельных каналов К-51, К-52",0.318),
            ["К-53"],work(2,"Монтаж кабельных каналов К-53, У-52",0.421),
            ["К-54"],work(3,"Монтаж кабельных каналов К-54",0.217),
            ["К-55"],work(4,"Бетонирование плиты К-55 бетоном класса В25",0.123,"100 м3"),
            ["К-56"],work(5,"Монтаж кабельных каналов К-56 материал К-57",0.126),
            ["К-58"],work(6,"Монтаж кабельных каналов К-58 площадью 100 м2",0.129),
        ])
        for mark in ("К-51","К-53"):
            d=self.draft("Подготовь АОСР на монтаж кабельных каналов "+mark)
            self.assertEqual([v["basisType"] for v in d["mappedPlan"]["context"]],["request"])
            _,text=self.output(d)
            self.assertNotIn("31,8 м",text)
            self.assertNotIn("42,1 м",text)
        for query,expected in [
            ("Подготовь АОСР на монтаж кабельных каналов К-54","21,7 м"),
            ("Подготовь АОСР на бетонирование плиты К-55","12,3 м³"),
            ("Подготовь АОСР на монтаж кабельных каналов К-56","12,6 м"),
            ("Подготовь АОСР на монтаж кабельных каналов К-58","12,9 м"),
        ]:
            d=self.draft(query)
            volume=next(v for v in d["mappedPlan"]["context"] if v["key"]=="Объём")
            self.assertEqual(volume["value"],expected)
            self.assertEqual(volume["doc"],src["id"])
            self.output(d)

    def test_hidden_monetary_tail_detected_by_visibility_only(self):
        raw=estimate([
            ["Раздел 5. Узел (У-49)"],
            work(1,"Монтаж фасонных деталей",0.186,"100 м3"),
            work(2,"Монтаж фасонных деталей",18.82,"м3",code="ФССЦ-01-07-0112"),
            ["У-50"],work(3,"Монтаж фасонных деталей",0.999,"100 м3"),
        ])
        w=load_workbook(io.BytesIO(raw));sheet=w.active
        sheet.column_dimensions.group("F","M",hidden=True)
        # Deliberately do not leave recognizable hidden cost headers.
        # If hidden values were used, this would look like conflicting
        # quantities/work/party rather than a cost estimate.
        sheet["F2"]="Кол."
        sheet["J2"]="Работы"
        sheet["F7"]="НЕ_ЧИТАТЬ_СКРЫТОЕ_999999"
        sheet["J7"]="НЕ_ЧИТАТЬ_СКРЫТОЕ_999999"
        sheet["M7"]="=999999*999"
        b=io.BytesIO();w.save(b)
        doc=upload(self.c,self.p,"Смета скрытые колонки.xlsx",b.getvalue(),"project","site","estimate",confirm=False)
        self.assertTrue(doc["native_estimate"]["complete"])
        self.assertEqual(len(doc["native_estimate"]["records"]),3)
        head=doc["native_estimate"]["records"][0]["header"]
        self.assertEqual(head["layout"],"visible-five-hidden-tail")
        self.assertEqual(head["hiddenTrailingColumns"],list(range(6,14)))
        self.assertEqual(set(head["labels"]),{"number","code","name","unit","qty"})
        self.assertNotIn("НЕ_ЧИТАТЬ_СКРЫТОЕ",json.dumps(doc,ensure_ascii=False))
        d=self.draft("Подготовь АОСР на монтаж фасонных деталей У-49")
        self.assertEqual(next(v["value"] for v in d["mappedPlan"]["context"] if v["key"]=="Объём"),"18,6 м³")
        self.assertNotIn("НЕ_ЧИТАТЬ_СКРЫТОЕ",json.dumps(d["mappedPlan"],ensure_ascii=False))
        _,text=self.output(d)
        self.assertNotIn("НЕ_ЧИТАТЬ_СКРЫТОЕ",text)
        self.assertNotIn("18,82",text)

    def test_no_hidden_tail_or_ambiguous_visible_grid_not_estimate_proof(self):
        for hidden,ambiguous,name in ((False,False,"Обычная таблица.xlsx"),(True,True,"Неоднозначная смета.xlsx")):
            w=Workbook();sheet=w.active
            sheet.append(["№ пп","Обоснование","Наименование","Кол." if ambiguous else "Ед. изм.","Кол."])
            sheet.append(["Э-77"])
            sheet.append([1,"ФЕР01-09-001","Нанесение покрытия","100 м2",0.34])
            if hidden:
                sheet["F1"]="Скрытый текст"
                sheet["G3"]="СКРЫТЫЕ ДАННЫЕ"
                sheet.column_dimensions.group("F","G",hidden=True)
            buf=io.BytesIO();w.save(buf)
            doc=upload(self.c,self.p,name,buf.getvalue(),"project","site","estimate",confirm=False)
            self.assertNotIn("native_estimate",doc)
            self.assertNotIn("СКРЫТЫЕ ДАННЫЕ",json.dumps(doc,ensure_ascii=False))

    def test_text_headers_keep_currency_styles_and_numeric_locale_is_not_currency(self):
        raw=estimate([["Секция С-28"],work(1,"Укладка панелей",0.127),
                      ["Секция С-29"],work(2,"Укладка панелей",0.248)])
        w=load_workbook(io.BytesIO(raw)); sheet=w.active
        sheet["A2"]="№ п.п."
        sheet["D2"]="Ед. измер."
        for cell in sheet[2]:
            cell.number_format='[$₽-419]0.00'
        sheet["E7"].number_format='[$-419]0.000'
        sheet["E9"].number_format='[$₽-419]0.00'
        buf=io.BytesIO();w.save(buf)
        doc=upload(self.c,self.p,"Смета форматы.xlsx",buf.getvalue(),"project","site","estimate",confirm=False)
        records=doc["native_estimate"]["records"]
        self.assertTrue(doc["native_estimate"]["complete"])
        self.assertTrue(records[0]["literalQuantity"])
        self.assertFalse(records[1]["literalQuantity"])
        d=self.draft("Подготовь АОСР на укладку панелей С-28")
        self.assertEqual(next(v["value"] for v in d["mappedPlan"]["context"] if v["key"]=="Объём"),"12,7 м")
        self.output(d)
        d=self.draft("Подготовь АОСР на укладку панелей С-29")
        self.assertNotIn("Объём",{v["key"] for v in d["mappedPlan"]["context"]})
        self.output(d)

    def test_ambiguous_repeated_header_vetoes_old_grid(self):
        src=self.source([
            ["Секция С-19"], work(1,"Укладка панелей",0.125),
            ["№ пп","Обоснование","Наименование","Ед. изм.","Кол.","Кол.",
             "Стоимость единицы, руб."], # ambiguous later layout
            ["С-19"],work(2,"Укладка панелей",0.91),
        ])
        self.assertFalse(src["native_estimate"]["complete"])
        d=self.draft("Подготовь АОСР на укладку панелей С-19")
        self.assertEqual([v["basisType"] for v in d["mappedPlan"]["context"]],["request"])
        self.output(d)

    def test_currency_in_essential_quantity_and_manual_override(self):
        raw=estimate([["Секция С-22"],work(1,"Укладка панелей",0.125)])
        w=load_workbook(io.BytesIO(raw))
        w.active["E7"].number_format='0.00 "₽"'
        buf=io.BytesIO();w.save(buf)
        doc=upload(self.c,self.p,"Смета валюта.xlsx",buf.getvalue(),"project","site","estimate",confirm=False)
        row=doc["native_estimate"]["records"][0]
        self.assertFalse(row["literal"])
        d=self.draft("Подготовь АОСР на укладку панелей С-22")
        self.assertEqual({v["key"] for v in d["mappedPlan"]["context"]},{"Работы","Раздел сметы","Работы проекта"})
        self.output(d)
        doc=self.source([["Секция С-23"],work(1,"Укладка панелей",0.125)],name="Смета исправление.xlsx")
        review=self.c.post(self.p+"/docs/"+doc["id"]+"/review",json={
            "kind":"estimate","scope":"project","status":"confirmed","version":doc["revision"],
            "facts":[{"key":f["key"],"ref":f["ref"],"value":f["value"],"state":"confirmed"} for f in doc["facts"]]
                  + [{"key":"Объём","ref":doc["native_estimate"]["records"][0]["ref"],"value":"94","state":"confirmed"}]
        }).raise_for_status()
        self.assertIsNotNone(review.json())
        d=self.draft("Подготовь АОСР на укладку панелей С-23")
        self.assertEqual([v["basisType"] for v in d["mappedPlan"]["context"]],["request"])
        self.output(d)

    def test_single_grouped_xlsx_non_estimate_regression(self):
        w=Workbook();s=w.active
        s.append(["Работы","Конструкция","Материал","Объём","Единица","Чертёж"])
        s.append(["Нанесение грунтовки","Г-91","Грунт С-4",43.1,"м2","КМ-11"])
        buf=io.BytesIO();w.save(buf)
        doc=upload(self.c,self.p,"Рабочая документация.xlsx",buf.getvalue(),"project","site","design")
        self.assertNotIn("native_estimate",doc)
        d=self.draft("Подготовь АОСР на нанесение грунтовки Г-91")
        self.assertEqual(next(v["value"] for v in d["mappedPlan"]["context"] if v["key"]=="Объём"),"43,1 м²")
        self.output(d)


if __name__=="__main__":
    unittest.main()
