"""Short tax followups are bound to the exact previous price receipt."""

import unittest

from test_conversation import client


class ContextualTax(unittest.TestCase):
    def setUp(self):
        self.c = client()
        self.new("Объект Флора")

    def new(self, title):
        state = (
            self.c.post(
                "/api/projects?own=org",
                json={
                    "project": {"name": title},
                    "blocks": [
                        {"id": "site", "type": "object", "name": title},
                        {
                            "id": "org",
                            "type": "organization",
                            "kind": "Генподрядчик",
                            "name": "Пилот",
                        },
                    ],
                    "links": [{"from": "site", "to": "org", "relation": "генподряд"}],
                },
            )
            .raise_for_status()
            .json()
        )
        self.url = "/api/p/" + state["project"]["id"]

    def upload(self, filename, text, confirm=False, **review):
        response = (
            self.c.post(
                self.url + "/upload",
                params={"scope": "project", "block": "site"},
                files={"file": (filename, text.encode())},
            )
            .raise_for_status()
            .json()
        )
        d = (
            self.c.get(self.url + "/docs/" + response["uploaded"])
            .raise_for_status()
            .json()
        )
        if confirm:
            self.c.post(
                self.url + "/docs/" + d["id"] + "/review",
                json={
                    "status": "confirmed",
                    "version": d["revision"],
                    "facts": [
                        {
                            "key": f["key"],
                            "ref": f["ref"],
                            "value": f["value"],
                            "state": "confirmed",
                        }
                        for f in d["facts"]
                    ],
                    **review,
                },
            ).raise_for_status()
            d = self.c.get(self.url + "/docs/" + d["id"]).raise_for_status().json()
        return d

    def ask(self, query, context=None):
        return (
            self.c.post(
                self.url + "/command",
                json={"query": query, "context": context, "automatic": True},
            )
            .raise_for_status()
            .json()["result"]
        )

    def test_pending_exclusive_no_guessed_rate_with_decoy_and_repeat(self):
        doc = self.upload(
            "Договор субподряда.txt",
            "Договор субподряда № В-19\n3.1. Цена договора составляет 12 345 600 рублей без учёта НДС. НДС начисляется дополнительно.",
        )
        self.upload("Справка.txt", "НДС включен, ставка НДС 77 %.")
        first = self.ask("Какая общая цена по договору?")
        self.assertIn("12 345 600", first["answer"])
        self.assertTrue(first["context"])
        tax = self.ask("А НДС входит?", first["context"])
        self.assertIn("без учёта НДС", tax["answer"])
        self.assertTrue(tax["sources"])
        self.assertTrue(all(s["doc"] == doc["id"] for s in tax["sources"]))
        self.assertNotIn("77", tax["answer"])
        self.assertTrue(tax["context"])
        total = self.ask("А с НДС сколько?")
        self.assertIn("ставк", total["answer"].lower())
        self.assertIn("не", total["answer"].lower())
        self.assertNotIn("14 814 720", total["answer"])
        self.assertFalse("20 %" in total["answer"] or "22 %" in total["answer"])
        detail = self.ask("Подробнее", total["context"])
        self.assertEqual(detail["answer"], total["answer"])

    def test_inclusive_and_contextual_arithmetic_from_explicit_rate(self):
        doc = self.upload(
            "Договор № З-4.txt",
            "Договор № З-4\n2.1. Цена договора составляет 2 400 000 рублей, включая НДС по ставке 20 %.",
            True,
        )
        first = self.ask("Цена договора № З-4")
        self.assertTrue(first["context"], first)
        shorthand = self.ask("А НДС?", first["context"])
        self.assertIn("НДС", shorthand["answer"])
        self.assertTrue(shorthand["sources"])
        self.assertTrue(all(src["doc"] == doc["id"] for src in shorthand["sources"]))
        result = self.ask("Сколько с НДС?", first["context"])
        self.assertIn("2 400 000", result["answer"])
        self.assertTrue(all(s["doc"] == doc["id"] for s in result["sources"]))
        self.new("Стройка Оникс")
        doc = self.upload(
            "Договор № Н-6.txt",
            "Договор № Н-6\n4.3. Цена договора составляет 1 250 000 рублей без учёта НДС. НДС начисляется дополнительно по ставке 18 %.",
            True,
        )
        first = self.ask("Цена договора № Н-6")
        self.assertTrue(first["context"], first)
        result = self.ask("А с НДС сколько?", first["context"])
        self.assertIn("1 475 000", result["answer"])
        self.assertIn("18", result["answer"])
        self.assertTrue(result["sources"])
        self.assertTrue(all(s["doc"] == doc["id"] for s in result["sources"]))

    def test_stale_forged_cross_project_and_explicit_new_question(self):
        self.upload(
            "Договор № С-19.txt",
            "Договор № С-19\n3.1. Цена договора составляет 907 000 рублей, включая НДС 18 %.",
        )
        first = self.ask("Цена договора № С-19")
        self.assertTrue(first["context"])
        for context in ["bad", "a" * 32]:
            r = self.ask("НДС входит?", context)
            self.assertEqual(r["kind"], "clarify")
            self.assertFalse(r["sources"])
        old = first["context"]
        other = client()
        self.assertEqual(
            other.post(
                self.url + "/command", json={"query": "НДС входит?", "context": old}
            ).status_code,
            404,
        )
        self.new("Проект Ирис")
        crossed = self.ask("А с НДС сколько?", old)
        self.assertEqual(crossed["kind"], "clarify")
        self.assertFalse(crossed["sources"])
        self.upload(
            "Договор № Д-21.txt",
            "Договор № Д-21\nЦена договора составляет 520 000 рублей без учёта НДС.",
        )
        distinct = self.ask("Цена договора № Д-21", old)
        self.assertIn("520 000", distinct["answer"])
        self.assertNotIn("907 000", distinct["answer"])
        self.assertTrue(distinct["context"])
        self.upload("Справка.txt", "Условия: оплата.")
        stale = self.ask("А НДС входит?", distinct["context"])
        self.assertEqual(stale["kind"], "clarify")
        self.assertFalse(stale["sources"])
        refreshed = self.ask("Цена договора № Д-21")
        self.assertTrue(refreshed["context"])
        self.ask("Что содержит журнал выдачи СИЗ?")
        immediate = self.ask("А НДС входит?")
        self.assertEqual(immediate["kind"], "clarify")
        self.assertFalse(immediate["sources"])

    def test_replaced_contract_invalidates_tax_context(self):
        old = self.upload(
            "Договор № П-15.txt",
            "Договор № П-15\nЦена договора составляет 300 000 рублей, включая НДС.",
            True,
        )
        first = self.ask("Цена договора № П-15")
        self.assertTrue(first["context"])
        self.upload(
            "Договор № П-15.txt",
            "Договор № П-15\nЦена договора составляет 350 000 рублей без учёта НДС.",
            True,
            replaces=old["id"],
        )
        refused = self.ask("А с НДС сколько?", first["context"])
        self.assertEqual(refused["kind"], "clarify")
        self.assertFalse(refused["sources"])
        self.assertNotIn("300 000", refused["answer"])
        current = self.ask("Цена договора № П-15")
        self.assertIn("350 000", current["answer"])

    def test_literal_condition_and_arithmetic_vetoes(self):
        from server import context_tax

        def read(suffix, mode="with_tax", amount="100 000"):
            return context_tax.clarify(
                mode,
                (
                    "В договоре указана цена: " + amount + " рублей.",
                    [
                        {
                            "text": "Цена договора составляет "
                            + amount
                            + " рублей "
                            + suffix
                        }
                    ],
                ),
            )

        self.assertIn("ставка", read("без НДС.").lower())
        self.assertNotIn("120 000", read("без НДС. В примечании ставка НДС 20 %."))
        self.assertIn(
            "120 000",
            read(
                "00 копеек без учёта НДС. НДС начисляется дополнительно по ставке 20 %."
            ),
        )
        self.assertIn(
            "115 000", read("без учёта НДС. Сумма НДС составляет 15 000 рублей.")
        )
        self.assertIn(
            "15 000", read("без учёта НДС. НДС составляет 15 000 рублей.", "tax_amount")
        )
        self.assertIn(
            "не согласуются",
            read(
                "без учёта НДС. НДС начисляется дополнительно по ставке 20 %. Сумма НДС составляет 15 000 рублей."
            ),
        )
        self.assertNotIn(
            "120 000",
            read(
                "без учёта НДС. НДС начисляется дополнительно по ставке 20 % или 10 %."
            ),
        )
        self.assertNotIn("120 000", read("включая НДС 20 %, без учёта НДС."))
        self.assertNotIn(
            "120 000",
            read(
                "без учёта НДС. НДС начисляется дополнительно по ставке 20 % при условии оплаты."
            ),
        )
        self.assertIn("100 000", read("включая НДС 20 %."))
        self.assertIn(
            "100 000",
            read("без учёта НДС. НДС начисляется дополнительно по ставке 0 %."),
        )
        self.assertIn("120 000", read("без учёта НДС. НДС 20 % — 20 000 рублей."))
        self.assertIn("100 000", read("включая НДС (20 %) — 16 666,67 рублей."))
        self.assertIn(
            "83 333,33", read("включая НДС (20 %) — 16 666,67 рублей.", "without_tax")
        )
        self.assertIn("100 000", read("без учёта НДС.", "without_tax"))
        self.assertIn(
            "не согласуются", read("включая НДС, сумма НДС составляет 200 000 рублей.")
        )
        self.assertEqual(context_tax.requested("А без НДС сколько?"), "without_tax")
        self.assertNotIn(
            "120 000",
            read(
                "без учёта НДС. НДС начисляется дополнительно по ставке 20 %. Сумма уточняется. При изменении применяется ставка НДС 10 %."
            ),
        )
        self.assertFalse(context_tax.requested("Какая цена договора № В-19?"))
        self.assertFalse(context_tax.requested("Составь письмо по цене с НДС"))


if __name__ == "__main__":
    unittest.main()
