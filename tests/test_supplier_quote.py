import unittest
from server.supplier_quote import analyze,select,gate
from server.workflow import interpret


def first(total="1 260", number="A17", shipping="260"):
    lines=[("p1",f"Коммерческое предложение № {number}"),("p2","Поставка насоса 50 л"),
           ("p3",f"Итого, в том числе НДС 20%: {total} руб."),
           ("p4",f"Доставка: {shipping}")]
    table=[("t1",["№","Наименование","Сумма, руб."]),("t2",["1","Насос","1000"]),
           ("t3",["2","Доставка",shipping]),("t4",["","",total])]
    boxes=[[(0,0,10,5),(10,0,50,5),(50,0,80,5)],
           [(0,5,10,10),(10,5,50,10),(50,5,80,10)],
           [(0,10,10,15),(10,10,50,15),(50,10,80,15)],
           [None,None,(50,15,80,20)]]
    result=analyze(lines,[table],[boxes]); result["name"]="КП A17.pdf"
    return result


def second(gross="1 440",net="1 200",vat="240"):
    lines=[("p1","Технико-коммерческое предложение"),("p2","Поставка насоса 50 л"),
           ("p3","Доставка: самовывоз")]
    table=[("t1",["№","Наименование","Цена за единицу без НДС","Сумма НДС, руб.","Стоимость товара без НДС, руб.","Стоимость товара с НДС, руб."]),
           ("t2",["1","Насос","1000",vat,net,gross]),
           ("t3",["Итого:","","",vat,net,gross])]
    result=analyze(lines,[table]); result["name"]="ТКП насос 50л.pdf"
    return result


class SupplierQuoteTests(unittest.TestCase):
    def test_partial_raster_total_does_not_claim_tax_or_delivery(self):
        from server.supplier_quote import raster_total_rows, raster_comparison
        doc=dict(ocr=True,pdf_coverage=dict(total=2,completed=2,incomplete=[2]),
                 lines=[dict(ref="Стр. 1 · 1",text="Коммерческое предложение"),
                        dict(ref="Стр. 1 · 2",text="Итого: 18 500")],uncertain=[])
        self.assertIsNotNone(raster_total_rows(doc))
        doc["uncertain"]=["Стр. 1 · 2"]
        self.assertIsNone(raster_total_rows(doc))
        a=dict(name="КП А.pdf",native="Поставка насоса",total="Итого: 18 500",rows=[],sources=[])
        b=dict(name="КП Б.pdf",native="Поставка насоса",total="Итого: 19 500",rows=[],sources=[])
        result=raster_comparison("Сравни два коммерческих предложения на насос",[a,b])
        self.assertEqual(result["kind"],"clarify")
        self.assertIn("18 500",result["answer"])
        self.assertIn("не подтверждённое сравнение",result["answer"])
        self.assertIsNone(raster_comparison("Сравни два коммерческих предложения на вентилятор",[a,b]))

    def test_explicit_total_and_delivery_reconciliation(self):
        a=first()
        self.assertEqual(a["amounts"]["inc"]["value"],"1260")
        self.assertTrue(a["deliveryIncluded"])
        k,t,_=select("Включена ли доставка в КП № A17?",[a])
        self.assertEqual(k,"answer"); self.assertIn("включена",t)
        self.assertFalse(first(shipping="259")["deliveryIncluded"])

    def test_table_gross_net_and_no_unit_price(self):
        r=second()
        self.assertEqual(r["amounts"]["inc"]["value"],"1440")
        self.assertEqual(r["amounts"]["ex"]["value"],"1200")
        self.assertFalse(second(gross="1 441")["amounts"])

    def test_compare_scope_payment_and_own_form(self):
        a,b=first(),second()
        k,t,_=select("Сравни два коммерческих предложения на насос 50 л по цене и комплектации",[a,b])
        self.assertEqual(k,"answer"); self.assertIn("некорректно",t)
        self.assertIn("1260",t); self.assertIn("1440",t)
        k,t,_=select("Сравни два предложения на насос 50 л по цене и условиям доставки",[a,b])
        self.assertEqual(k,"answer",t)
        self.assertEqual(select("Какая цена по КП № неизвестный?",[a])[0],"clarify")
        self.assertEqual(select("Какая цена по ТКП иной модели?",[b])[0],"clarify")
        self.assertEqual(select("Сколько оплачено по КП № A17?",[a])[0],"clarify")
        self.assertEqual(select("Сравни два коммерческих предложения на насос 50 л без НДС",[a,b])[0],"clarify")
        self.assertEqual(interpret("Составь наше коммерческое предложение на поставку насоса")[0],"offer")
        self.assertFalse(gate("Составь наше коммерческое предложение на поставку насоса"))
        self.assertEqual(interpret("Какая цена по КП № A17?")[0],"search")

    def test_conflicting_or_unlabelled_total_does_not_assert(self):
        r=analyze([("p1","Коммерческое предложение № 4"),("p2","Итого с НДС: 100 руб."),
                   ("p3","Итого с НДС: 200 руб.")],[])
        self.assertTrue(r["conflict"])
        self.assertFalse(r["amounts"])
        self.assertIsNone(analyze([("p1","Смета"),("p2","Итого с НДС: 100 руб.")],[]))
        r=analyze([("p1","Коммерческое предложение № 4"),("p2","Итого с НДС: 100")],[])
        self.assertFalse(r["amounts"])