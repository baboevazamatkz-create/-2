"""Unseen subjects and base scopes cannot manufacture project facts."""
import unittest
from types import SimpleNamespace
from server.evidence import Record
from server.quantities import cost
from test_shared_library import session, project, upload

def row(key, kind, values):
    return Record(dict(id=key,kind=kind,scope="project",facts=[]),"",
                  {k:[dict(value=v,doc=key)] for k,v in values.items()})

class Grounding(unittest.TestCase):
    def test_operation_is_not_subject(self):
        price=row("estimate","estimate",{"Работы":"Монтаж молниезащиты","Сумма":"23700 руб","Объём":"4","Единица":"шт"})
        other=row("design","design",{"Работы":"Монтаж противопожарной сигнализации","Объём":"4","Единица":"шт"})
        graph=SimpleNamespace(query="Сколько стоит монтаж вентиляции?",blocked=False,conflicts=[],issues=[],contract_ids=set(),pending=[],site="",blocks={},amendments=[],rows=lambda *k:[r for r in (price,other) if r.doc["kind"] in k])
        answer,sources=cost(graph,[])
        self.assertFalse(sources);self.assertNotIn("23 700",answer)
        graph.query="Сколько стоит монтаж молниезащиты?"
        answer,sources=cost(graph,[])
        self.assertIn("23 700",answer);self.assertNotIn("совпадает",answer)
        self.assertEqual({s["doc"] for s in sources},{"estimate"})

    def test_wrong_base_is_not_current_work_or_authority(self):
        c=session(); p=project(c,"Станция Бирюза")
        for name,text,kind in [
          ("Журнал.txt","Работы: Монтаж кабельных лотков\nДата работ: 01.01.2026\nМатериал: Лоток перфорированный","journal"),
          ("Исполнительная схема.txt","Работы: Монтаж кабельных лотков\nИсполнительная схема: ФИКТИВНАЯ_СХЕМА","scheme"),
          ("Приказ.txt","Приказ: З-77\nГенподрядчик: Фиктивный Маяк\nФИО: Вымышленный Подписант\nПолномочия: подписание АОСР","authority")]:
            upload(c,p,name,text.encode(),"knowledge","rules",kind)
        query="Подготовь АОСР на монтаж кабельных лотков"
        d=c.post(p+"/orders",json={"type":"aosr","query":query,"partial":True,"template":"builtin"}).raise_for_status().json()["project"]["drafts"][0]
        for k in ("Работы","Дата работ","Материал","Исполнительная схема","Подписант"):
            self.assertIsNone(d["fields"].get(k),d)
        upload(c,p,"Журнал объекта.txt","Работы: Монтаж кабельных лотков\nДата работ: 10.02.2026".encode(),"project","site","journal")
        d=c.post(p+"/orders",json={"type":"aosr","query":query,"partial":True,"template":"builtin"}).raise_for_status().json()["project"]["drafts"][0]
        self.assertEqual(d["fields"]["Дата работ"]["value"],"10.02.2026")
        self.assertIsNone(d["fields"].get("Исполнительная схема"))
        self.assertIsNone(d["fields"].get("Подписант"))

    def test_inventory_question_does_not_become_construction_checklist(self):
        from server.workflow import classify
        self.assertNotEqual(classify("Какого оборудования не хватает на складе?"),"checklist")
        self.assertNotEqual(classify("Составь список недостающих материалов"),"checklist")
        self.assertEqual(classify("Каких документов не хватает для сдачи?"),"checklist")
