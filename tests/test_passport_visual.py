import unittest
from server.passport_visual import fields,agreement,agreement_many,requested

class PassportVisualTests(unittest.TestCase):
    def test_only_repeated_label_fields(self):
        a=fields(["Паспорт №|731","Дата выдачи паспорта | 09.11.2028","Маркировка изделия | К 19.4-2","Количество, шт ] 21","Дата изготовления 08.11.2028"])
        b=fields(["Паспорт №731","Дата выдачи паспорта | 09.11.2028","Маркировка изделия | К19.4-2","Количество, шт | 21"])
        r=agreement(a,b)
        self.assertEqual({k:v["value"] for k,v in r.items()},{"number":"731","date":"09.11.2028","mark":"к19.4-2","quantity":"21"})
        b["quantity"]["value"]="27"
        self.assertNotIn("quantity",agreement(a,b))
        self.assertNotIn("quantity",agreement_many([a,b,a]))
        self.assertIn("number",agreement_many([{},a,b]))
        self.assertFalse(fields(["Паспорт №731 или Паспорт №732","Дата отгрузки 12.09.2028"]).get("date"))
        self.assertNotIn("number",fields(["Паспорт №731 или Паспорт №732"]))
        self.assertTrue(requested("Какой номер и дата паспорта на изделие К 19.4-2?"))
        self.assertFalse(requested("Составь паспорт на изделие"))

