"""Separate native actual monetary forms; no estimate/payment substitution."""
import io
import json
import unittest
import zipfile

from openpyxl import Workbook

from server.completion_cost import scan, select, gate, _run
from server.monetary_formula import Evaluator


def save(book):
    out=io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


def ks2(month="01.05.2025 по 31.05.2025", marker=True):
    b=Workbook(); s=b.active; s.title="Акт"
    if marker: s["A1"]="Унифицированная форма № КС-2"
    s["A2"]="Акт о приемке выполненных работ" if marker else "Локальная смета"
    s["B3"]="Отчетный период с "+month
    s["A3"]="Номер документа"; s["A4"]="7"
    s["C3"]="Дата составления"; s["C4"]=month.split()[-1]
    s["B6"]="Наименование работ"; s["C6"]="Единица измерения"
    s["D6"]="Количество"; s["E6"]="Цена за единицу, руб."
    s["F6"]="Стоимость выполненных работ, руб."
    s["G6"]="Плановая стоимость, руб."
    s["B7"]="Крепление кабельного лотка"; s["C7"]="м"; s["D7"]=20
    s["F7"]=1000; s["G7"]=8888
    s.merge_cells("A9:E9"); s["A9"]="Итого по разделу"; s["F9"]=99999
    s.merge_cells("A10:E10"); s["A10"]="Всего по акту с НДС"
    s["F10"]=1200; s["G10"]=999
    return save(b)


def ks3(formula="=E11+E12", hidden=False, blank=False, thousands=False):
    b=Workbook(); s=b.active; s.title="Справка"
    s["A1"]="Унифицированная форма № КС-3"
    s["A2"]="Справка о стоимости выполненных работ и затрат"
    s.merge_cells("B3:E3"); s["B3"]="Отчетный период"
    s.merge_cells("B4:C4"); s["B4"]="с"; s.merge_cells("D4:E4"); s["D4"]="по"
    s.merge_cells("B5:C5"); s["B5"]="01.06.2025"; s.merge_cells("D5:E5"); s["D5"]="30.06.2025"
    s.merge_cells("C7:G7"); s["C7"]="Стоимость выполненных работ и затрат, "+("тыс. руб." if thousands else "руб.")
    s["C8"]="С начала проведения работ"; s["D8"]="С начала года"
    s.merge_cells("E8:G8"); s["E8"]="В том числе за отчетный период"
    s["A9"]="Всего работ и затрат, включаемых в стоимость работ"; s["C9"]=10000; s["D9"]=8000
    s.merge_cells("E9:G9"); s["E9"]="=E13"
    s["A10"]="Первый участок"; s.merge_cells("E10:G10"); s["E10"]="=1000"
    s["A11"]="Второй участок"; s.merge_cells("E11:G11"); s["E11"]=500 if not blank else None
    s["A12"]="Третий участок"; s.merge_cells("E12:G12"); s["E12"]=250
    s["A13"]="Итого"; s.merge_cells("E13:G13"); s["E13"]="=SUM(E10:G12)"
    s["A14"]="Сумма НДС"; s.merge_cells("E14:G14"); s["E14"]="=ROUND(E13*20%,2)"
    s.merge_cells("A15:D15"); s["A15"]="Всего с учетом НДС"; s.merge_cells("E15:G15")
    s["E15"]=formula.replace("E11+E12","E13+E14")
    if hidden: s.row_dimensions[11].hidden=True
    return save(b)


def stale_cache(raw):
    out=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source,zipfile.ZipFile(out,"w") as target:
        for info in source.infolist():
            data=source.read(info.filename)
            if info.filename=="xl/worksheets/sheet1.xml":
                old=b'<c r="E15"><f>E13+E14</f><v></v></c>'
                assert old in data
                data=data.replace(old,b'<c r="E15"><f>E13+E14</f><v>123</v></c>')
            target.writestr(info,data)
    return out.getvalue()


class CompletionCostTests(unittest.TestCase):
    q3="Какая сумма с НДС по КС-3 за отчетный период?"

    def test_vat_is_explicit_row_not_total(self):
        records=scan(ks3(),include_vat=True)["records"]
        kind,answer,_=select("Какая сумма НДС по КС-3 за отчетный период?",records)
        self.assertEqual(kind,"answer",answer)
        self.assertIn("сумма ндс",answer.lower())
        self.assertTrue(any(r["tax"]=="vat" and r["amount"] is not None for r in records))

    def test_ks2_literal_actual_not_rate_plan_subtotal_or_payment(self):
        parsed=scan(ks2())
        self.assertTrue(parsed["recognized"])
        self.assertFalse(parsed["incomplete"])
        self.assertEqual(len(parsed["records"]),1)
        q="Какая сумма с НДС по КС-2 №7 за май 2025?"
        k,a,rows=select(q,parsed["records"])
        self.assertEqual(k,"answer")
        self.assertIn("1200 руб.",a)
        self.assertNotIn("999",a)
        self.assertIn("Акт · строка 10",rows[0]["refs"])
        self.assertEqual(select("Сколько оплачено по КС-2?",parsed["records"])[0],"clarify")
        self.assertFalse(scan(ks2(marker=False))["recognized"])
        self.assertEqual(select("Какая сумма с НДС по КС-2 №7 от 31.05.2025?",parsed["records"])[0],"answer")
        self.assertEqual(select("Какая сумма с НДС по КС-2 №7 от 30.04.2025?",parsed["records"])[0],"clarify")
        self.assertTrue(gate("Какая стоимость выполненных работ?"))
        self.assertFalse(gate("Сколько выполнено работ по КС-2?"))

    def test_ks3_formula_exact_proof_and_distinct_semantic_columns(self):
        p=scan(ks3())
        k,a,rows=select(self.q3,p["records"])
        self.assertEqual(k,"answer",p)
        self.assertIn("2100 руб.",a)
        self.assertTrue(rows[0]["formula"])
        self.assertEqual(set(rows[0]["proof"]),{10,11,12,13,14,15})
        self.assertEqual(select("Стоимость по КС-3 с начала года?",p["records"])[0],"answer")
        self.assertIn("8000 руб.",select("Стоимость по КС-3 с начала года?",p["records"])[1])
        self.assertEqual(select("Сколько по КС-3?",p["records"])[0],"clarify")
        self.assertIn("2100000 руб.",select(self.q3,scan(ks3(thousands=True))["records"])[1])

    def test_stale_cache_external_hidden_circular_unknown_blank_reject(self):
        variants=[ks3("=E15"),ks3("=SUM(E10:E12,C9)"),ks3("=C9+E13"),
                  ks3("=SUM('[outside.xlsx]Other'!A1:A2)"),ks3("=INDIRECT(\"E13\")"),ks3("=KnownTotal"),ks3("=SUM(E10:G500)"),
                  ks3(hidden=True),ks3(blank=True),stale_cache(ks3())]
        for variant in variants:
            with self.subTest(size=len(variant)):
                k,a,_=select(self.q3,scan(variant)["records"])
                self.assertEqual(k,"clarify",a)
                self.assertNotIn("2100 руб.",a)

    def test_conflicting_period_and_multiple_documents_do_not_sum(self):
        p=scan(ks2("01.07.2025 по 31.10.2025"))["records"]
        k,a,_=select("Сумма с НДС по КС-2 за октябрь 2025?",p)
        self.assertEqual(k,"clarify")
        self.assertIn("01.07.2025–31.10.2025",a)
        self.assertNotIn("1200 руб.",a)
        self.assertEqual(select("Сумма с НДС по КС-2 №7?",p+p)[0],"clarify")
        self.assertEqual(select("Сумма с НДС по КС-2 за июль-октябрь 2025?",p)[0],"answer")
        self.assertEqual(select("Сумма с НДС по КС-2 за июль 2025 и октябрь 2025?",p)[0],"clarify")
        self.assertEqual(select("Сумма с НДС по КС-2 за 2025 год?",p)[0],"clarify")
        self.assertEqual(select("Сумма НДС по КС-2?",p)[0],"clarify")

    def test_worker_parity_and_rounding(self):
        data=ks3()
        self.assertEqual(_run(data),json.loads(json.dumps(scan(data))))
        e=Evaluator({(1,1):"=ROUND(1.005,2)"},{(1,1)},lambda a:a==(1,1),lambda a:False)
        self.assertEqual(str(e.evaluate((1,1))[0]),"1.01")

    def test_http_pending_original_and_cross_project_scope(self):
        from test_shared_library import session,project,upload
        c=session(); p=project(c,"Проверка стоимости")
        upload(c,p,"report-native.xlsx",ks3(),"project","site","record",confirm=False)
        other=project(c,"Другая площадка")
        upload(c,other,"report-foreign.xlsx",ks3(thousands=True),"project","site","record",confirm=False)
        r=c.post(p+"/command",json={"query":self.q3}).raise_for_status().json()["result"]
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("2100 руб.",r["answer"])
        self.assertEqual({s["name"] for s in r["sources"]},{"report-native.xlsx"})
        self.assertTrue(all(s["provisional"] for s in r["sources"]))
        formulas=[p for s in r["sources"] for p in s.get("cellProof",[]) if p["formula"]]
        self.assertIn("E15",{f["cell"] for f in formulas})
        self.assertIn("E13",{f["cell"] for f in formulas})
        from server.storage import database
        pid=p.rsplit("/",1)[-1]
        with database() as con:
            con.execute("UPDATE files SET data=? WHERE project=?", (b"tampered",pid))
        r=c.post(p+"/command",json={"query":self.q3}).raise_for_status().json()["result"]
        self.assertEqual(r["kind"],"clarify",r)
        self.assertNotIn("2100 руб.",r["answer"])