"""Synthetic API holdouts: no user files or external paid model calls."""
import io
import unittest
from unittest.mock import patch
from docx import Document
from server.extraction import Reader
from server import providers
from test_shared_library import project, session, upload


def word(*paragraphs):
    d = Document()
    for row in paragraphs:
        d.add_paragraph(row)
    data = io.BytesIO()
    d.save(data)
    return data.getvalue()


class VariedContracts(unittest.TestCase):
    def setUp(self):
        # In-process native parser; real worker boundaries have separate tests.
        parser = patch("server.main.extract", side_effect=lambda name, data: Reader().read(name.split(".")[-1], data))
        parser.start()
        self.addCleanup(parser.stop)
        for target in ("ask", "remote"):
            blocker = patch.object(providers, target, side_effect=AssertionError("Unexpected external AI call"))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.c = session()
        self.p = project(self.c, "Тест портовой инфраструктуры")

    def load(self, name, raw, kind="contract", confirm=True):
        return upload(self.c, self.p, name, raw.encode() if isinstance(raw,str) else raw,
                      "project", "site", kind, confirm=confirm)

    def ask(self,q="Какая общая цена по договору?"):
        return self.c.post(self.p+"/command",json={"query":q}).raise_for_status().json()["result"]

    def test_native_unknown_filename_uses_prominent_contract_title_and_exact_id(self):
        d = self.load("export-219.docx",word(
            "Договор строительного подряда № ГП-218/9",
            "Цена договора без НДС составляет 6 418 350 рублей."
        ),confirm=False)
        self.assertEqual(d["kind"],"contract")
        other=self.load("export-220.docx",word(
            "Договор поставки № П-244",
            "Цена договора составляет 2 137 590 рублей."
        ),confirm=False)
        self.assertEqual(other["kind"],"contract")
        r=self.ask("Какова цена договора № ГП-218/9?")
        self.assertIn("6 418 350 рублей",r["answer"])
        self.assertIn("без НДС",r["answer"])
        self.assertTrue(r["sources"])
        self.assertEqual({s["doc"] for s in r["sources"]},{d["id"]})
        r=self.ask("Какая цена по договору № Н-800?")
        self.assertNotIn("6 418 350",r["answer"])
        self.assertNotIn("2 137 590",r["answer"])
        self.assertIn("номер",r["answer"].casefold())

    def test_confirmed_unstructured_amendment_blocks_stale_original_and_cites_clause(self):
        base=self.load("Договор.txt","Договор: КВ-500\nСумма: 1754200 руб.")
        amend=self.load("scan-unclear.docx",word(
            "Дополнительное соглашение № 3 к договору подряда № КВ-500",
            "Пункт 6.2 о цене отменен, стоимость согласована в размере 1 986 300 рублей.",
            "Статус: действует"
        ),"amendment")
        r=self.ask()
        self.assertIn("Действующую сумму пока нельзя определить",r["answer"])
        self.assertEqual(r["kind"],"clarify")
        self.assertIn("1 986 300",r["answer"])
        self.assertNotIn("1 754 200",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{amend["id"]})
        # An explicit ID must not bypass the same unresolved amendment.
        self.assertIn("пока нельзя определить",self.ask("Какая цена договора № КВ-500?")["answer"])

    def test_unknown_amendment_reference_is_not_silently_applied_or_ignored(self):
        base=self.load("Договор.txt","Договор: ДП-901\nСумма: 4237100 руб.")
        amend=self.load("Дополнительное соглашение.txt","Дополнительное соглашение\nСумма: 4800000 руб.\nСтатус: действует","amendment")
        r=self.ask()
        self.assertIn("пока нельзя определить",r["answer"])
        self.assertNotIn("4 237 100",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{amend["id"]})

    def test_known_unrelated_pending_and_reviewed_amendments_do_not_poison_selected_contract(self):
        base=self.load("Договор.txt","Договор: ТР-442\nСумма: 2534800 руб.")
        self.load("Дополнительное соглашение 1.txt","Дополнительное соглашение\nДоговор: И-22\nСумма: 7654300 руб.\nСтатус: действует","amendment")
        self.load("Дополнительное соглашение 2.txt","Дополнительное соглашение\nДоговор: И-23\nСумма: 8329700 руб.","amendment",False)
        r=self.ask("Какова цена договора № ТР-442?")
        self.assertIn("2 534 800",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{base["id"]})

    def test_exact_typed_amendment_replaces_original_even_with_other_known_contract(self):
        self.load("Договор А.txt","Договор: МР-71\nСумма: 1212400 руб.")
        other=self.load("Договор Б.txt","Договор: МР-72\nСумма: 3654900 руб.")
        amend=self.load("Дополнительное соглашение.txt","Дополнительное соглашение\nДоговор: МР-71\nСтатус: действует\nСумма: 1423800 руб.","amendment")
        r=self.ask("Какая цена по договору № МР-71?")
        self.assertIn("1 423 800",r["answer"])
        self.assertIn("дополнительному соглашению",r["answer"])
        self.assertNotIn("1 212 400",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{amend["id"]})
        r=self.ask("Какая цена по договору № МР-72?")
        self.assertIn("3 654 900",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{other["id"]})

    def test_simple_pending_contract_card_answers_without_promoting_raw_amount(self):
        d=self.load("Договор.txt","Договор: ВК-101\nСумма: 4639800 руб.",confirm=False)
        r=self.ask("Какова цена договора ВК-101?")
        self.assertIn("4639800",r["answer"].replace(" ",""))
        self.assertTrue(all(s["sourceStatus"]=="review" and s["provisional"] for s in r["sources"]))
        self.assertEqual(self.c.get(self.p+"/docs/"+d["id"]).raise_for_status().json()["status"],"review")

    def test_contract_number_that_looks_like_foundation_is_not_a_work_filter(self):
        d=self.load("Договор.txt","Договор: Ф-71\nСумма: 3345100 руб.")
        result=self.ask("Какая цена договора № Ф-71?")
        self.assertIn("3 345 100",result["answer"])
        self.assertEqual({source["doc"] for source in result["sources"]},{d["id"]})

    def test_incidental_contract_reference_does_not_turn_native_journal_into_contract(self):
        d=self.load("export-303.docx",word(
            "Журнал выполнения работ",
            "Договор строительного подряда № РС-305",
            "Работы: Установка вентиляционного канала",
            "Объем: 28",
            "Единица: м"
        ),"journal",False)
        self.assertEqual(d["kind"],"journal")
        r=self.ask("Какова цена договора № РС-305?")
        self.assertNotIn("предусмотрено 28",r["answer"])
        self.assertEqual(r["sources"],[])
