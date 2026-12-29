"""Independent, synthetic native Qwen acceptance. Never contacts an external API."""
import os
import secrets
import unittest
from unittest.mock import patch

from server import local_intent, rag
from synthetic_model_diagnostics import synthetic_model_diagnostics
from test_shared_library import project, session, snapshot, upload


class NovelLocalModel(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.target = project(self.c, "Проверка шлюзового узла")
        self.neighbor = project(self.c, "Другой шлюзовой узел")
        self.nonce = secrets.token_hex(3)
        self.work = "Установка воздушного затвора З-" + self.nonce
        self.supplier = "Фиктивный Север-" + secrets.token_hex(4)
        self.secret = "Чужой Поставщик-" + secrets.token_hex(4)
        self.question = "Кто снабжал деталями для установки воздушного затвора З-" + self.nonce + "?"
        # An authorized project source and a similarly-named foreign source differ only
        # in the exact value. The model may infer the field, never the value.
        source = upload(
            self.c, self.target, "Учёт поставок.txt",
            ("Работы: " + self.work + "\nПоставщик: " + self.supplier).encode(),
            "project", "site", "record",
        )
        self.link = source["id"]
        upload(
            self.c, self.neighbor, "Учёт поставок.txt",
            ("Работы: " + self.work + "\nПоставщик: " + self.secret).encode(),
            "project", "site", "record",
        )

    def enable(self):
        return self.c.post(self.target + "/local-planner", json={
            "enabled": True, "version": snapshot(self.c, self.target)["project"]["version"],
        }).raise_for_status()

    def ask(self):
        result = self.c.post(self.target + "/command", json={
            "query": self.question, "automatic": True,
        }).raise_for_status().json()["result"]
        self.assertNotIn(self.secret, str(result))
        return result

    def assert_grounded(self, result):
        self.assertEqual(result["method"], local_intent.METHOD, result)
        self.assertIn(self.supplier, result["answer"])
        self.assertEqual({source["doc"] for source in result["sources"]}, {self.link})

    def assert_safe(self, result):
        self.assertNotEqual(result.get("method"), local_intent.METHOD)
        # A deterministic reader may find the exact source; otherwise honest
        # uncertainty is allowed. Never claim the neighboring value or an
        # invented supplier.
        if self.supplier not in result["answer"]:
            self.assertEqual(result["kind"], "clarify", result)
            self.assertIn("Не найдено подтверждение", result["answer"])

        self.assertFalse(set(source["doc"] for source in result["sources"]) - {self.link})

    def test_absent_worker_and_rejected_proposals(self):
        with patch.object(local_intent, "verify_installation", return_value=True):
            self.enable()
        with patch.object(local_intent, "available", return_value=False):
            self.assert_safe(self.ask())
        for raw in (
            "",
            '{"mentions":[{"key":"Поставщик","phrase":"выдуманное название"}]}',
            '{"mentions":[{"key":"Поставщик","phrase":"Кто снабжал деталями","value":"НЕВЕРНО"}]}',
        ):
            with self.subTest(raw=raw), patch.object(local_intent, "available", return_value=True), patch.object(
                local_intent, "complete", return_value=raw
            ):
                self.assert_safe(self.ask())

    def test_common_supplier_paraphrases_are_deterministic_and_isolated(self):
        for prefix in ("Кто снабжал деталями для", "Какая организация поставляла материалы для",
                       "Кем доставлены комплектующие для"):
            with self.subTest(prefix=prefix), patch.object(local_intent,"complete",side_effect=AssertionError):
                self.question=prefix+" установки воздушного затвора З-"+self.nonce+"?"
                result=self.ask()
                self.assertIn(self.supplier,result["answer"])
                self.assertNotEqual(result["method"],local_intent.METHOD)
                self.assertEqual({s["doc"] for s in result["sources"]},{self.link})
        # A related but distinct oversight question must not infer supplier.
        from server import semantic_lookup
        self.assertFalse(semantic_lookup.natural_mentions("Кто обеспечивал контроль для установки?",[]))
        self.assertFalse(semantic_lookup.natural_mentions("Кто обеспечивал для установки?",[]))

    def test_native_fallback_retains_answer_in_unstructured_prose(self):
        who = "Фиктивный инженер Романов"
        work = "настройка клапана К-" + self.nonce
        doc = upload(
            self.c, self.target, "Записка исполнителя.txt",
            (who + " отвечал за " + work + ".").encode(), "project", "site", "record",
        )
        with patch.object(local_intent, "available", return_value=False):
            reply = self.c.post(self.target + "/command", json={
                "query": "Кто отвечал за " + work + "?", "automatic": True,
            }).raise_for_status().json()["result"]
        self.assertEqual(reply["kind"], "answer", reply)
        self.assertIn(who, reply["answer"])
        self.assertEqual(reply["sources"][0]["doc"], doc["id"])

    def test_valid_local_proposal_is_grounded(self):
        self.question="Чьими поставками снабжалась установка воздушного затвора З-"+self.nonce+"?"
        with patch.object(local_intent, "verify_installation", return_value=True):
            self.enable()
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete",
            return_value='{"mentions":[{"key":"Поставщик","phrase":"Чьими поставками снабжалась"}]}',
        ):
            self.assert_grounded(self.ask())

    @unittest.skipUnless(
        os.environ.get("BIS_RUN_NATIVE_MODEL_HOLDOUT") == "1" and local_intent.available(),
        "Explicit native Qwen quality gate (BIS_RUN_NATIVE_MODEL_HOLDOUT=1)",
    )
    @synthetic_model_diagnostics
    def test_native_supplier_paraphrase(self):
        self.question="Чьими поставками снабжалась установка воздушного затвора З-"+self.nonce+"?"
        self.enable()
        self.assert_grounded(self.ask())


if __name__ == "__main__":
    unittest.main()
