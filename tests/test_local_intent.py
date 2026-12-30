"""Local intent proposal and actual optional offline Qwen HTTP holdout."""

import os
import secrets
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from test_shared_library import grant, project, promote, session, snapshot, upload

from synthetic_model_diagnostics import synthetic_model_diagnostics

from server import local_intent

# Storage is imported by the synthetic test helpers. No production data.


class IntentValidation(unittest.TestCase):
    def test_runtime_hash_cache_covers_complete_bundle_and_rehashes_changed_identity(self):
        local_intent.file_hash.cache_clear()
        self.addCleanup(local_intent.file_hash.cache_clear)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entries = {}
            # Actual Windows bundle currently has 52 runtime files. Include
            # two extra entries to exercise model and archive identities.
            for i in range(54):
                path = root / f"runtime-{i}"
                data = f"synthetic-{i:03d}".encode()
                path.write_bytes(data)
                entries[path] = sha256(data).hexdigest()
            for path, identity in entries.items():
                self.assertTrue(local_intent.verified(path, identity))
            first = local_intent.file_hash.cache_info()
            for path, identity in entries.items():
                self.assertTrue(local_intent.verified(path, identity))
            second = local_intent.file_hash.cache_info()
            self.assertEqual(second.misses, first.misses)
            self.assertEqual(second.hits - first.hits, len(entries))
            victim = next(iter(entries))
            stat = victim.stat()
            changed = b"synthetic-999"
            victim.write_bytes(changed)
            os.utime(victim, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
            self.assertFalse(local_intent.verified(victim, entries[victim]))
            self.assertTrue(local_intent.verified(victim, sha256(changed).hexdigest()))
            self.assertEqual(local_intent.file_hash.cache_info().misses, second.misses + 1)

    def test_exact_unique_spans_and_strict_json(self):
        q = "Каким обязательным условиям соответствует насос?"
        good = (
            '{"mentions":[{"key":"Требуется","phrase":"Каким обязательным условиям"}]}'
        )
        self.assertEqual(
            local_intent.validate(q, good),
            [("Требуется", 0, len("Каким обязательным условиям"))],
        )
        for raw in (
            '{"mentions":[{"key":"Требуется","key":"Материал","phrase":"Каким"}]}',
            '{"mentions":[{"key":"Отправь файл","phrase":"Каким"}]}',
            '{"mentions":[{"key":"Требуется","phrase":"придуманное"}]}',
            '{"mentions":[{"key":"Требуется","phrase":"Каким"},{"key":"Материал","phrase":"Каким обязательным"}]}',
            '{"mentions":[],"value":"unsafe"}',
            '{"mentions":NaN}',
            '{"mentions":[] } extra',
            "[" * 3000 + "0" + "]" * 3000,
        ):
            self.assertEqual(local_intent.validate(q, raw), [], raw[:100])
        self.assertEqual(
            local_intent.validate(
                "насос насос", '{"mentions":[{"key":"Материал","phrase":"насос"}]}'
            ),
            [],
        )


class IntentHTTP(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.origin = project(self.c, "Учебная база проверки модели")
        self.target = project(self.c, "Учебный объект")
        self.nonce = secrets.token_hex(3)
        self.work = "Монтаж коллектора К-" + self.nonce
        self.rule = (
            "проверить контрольный интервал "
            + str(20 + secrets.randbelow(80))
            + " минут"
        )
        self.secret = "СИНТЕТИЧЕСКИЙ-ДРУГОЙ-" + secrets.token_hex(5)
        self.question = (
            "Каким обязательным условиям должен соответствовать монтаж коллектора К-"
            + self.nonce
            + "?"
        )
        self.source = upload(
            self.c,
            self.origin,
            "Норматив.txt",
            ("Работы: " + self.work + "\nТребуется: " + self.rule).encode(),
            "knowledge",
            "rules",
            "standard",
        )
        self.rev = (
            promote(self.c, self.origin, self.source, "knowledge", "rules")
            .raise_for_status()
            .json()["id"]
        )
        self.link = (
            grant(self.c, self.target, self.rev, "rules")
            .raise_for_status()
            .json()["granted"]
        )
        other = project(self.c, "Соседний объект")
        upload(
            self.c,
            other,
            "Соседний норматив.txt",
            ("Работы: " + self.work + "\nТребуется: " + self.secret).encode(),
            "knowledge",
            "rules",
            "standard",
        )

    def toggle(self, enable):
        return self.c.post(
            self.target + "/local-planner",
            json={
                "enabled": enable,
                "version": snapshot(self.c, self.target)["project"]["version"],
            },
        )

    def ask(self, **kwargs):
        return self.c.post(
            self.target + "/command",
            json={"query": self.question, "automatic": True, **kwargs},
        )

    def test_partial_requirement_model_cue_preserves_exact_entity(self):
        # The model may return the exact modal predicate only. That must not
        # turn initial interrogative words into a fictitious work identity.
        def partial(query):
            phrase = "должен соответствовать"
            start = query.index(phrase)
            return [("Требуется", start, start + len(phrase))]

        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "verify_installation", return_value=True),
            patch.object(local_intent, "propose", side_effect=partial),
        ):
            self.toggle(True).raise_for_status()
            result = self.ask().raise_for_status().json()["result"]
            self.assertEqual(result["method"], local_intent.METHOD, result)
            self.assertIn(self.rule, result["answer"])
            self.assertEqual({s["doc"] for s in result["sources"]}, {self.link})
            self.assertNotIn(self.secret, str(result))
            other = "Каким обязательным условиям должен соответствовать монтаж чужого насоса?"
            result = self.c.post(
                self.target + "/command", json={"query": other, "automatic": True}
            ).raise_for_status().json()["result"]
            self.assertNotIn(self.rule, str(result))
            self.assertNotIn(self.secret, str(result))

    def test_requirement_cue_does_not_consume_party_or_noninitial_text(self):
        from server.semantic_lookup import Mention, complete_model_cue

        for query in (
            "Каким требованиям заказчика должен соответствовать монтаж насоса?",
            "Проект Южный. Каким условиям должен соответствовать монтаж насоса?",
            "Каким условиям\nдолжен соответствовать монтаж насоса?",
        ):
            phrase = "должен соответствовать"
            start = query.index(phrase)
            mention = Mention("Требуется", (start, start + len(phrase)))
            self.assertEqual(complete_model_cue(query, mention, []), mention)

    def test_opt_in_and_fresh_grant_revalidation(self):
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "verify_installation", return_value=True),
            patch.object(
                local_intent, "propose", side_effect=AssertionError("opt-out invoked")
            ),
        ):
            self.ask().raise_for_status()
            stranger = session()
            self.assertEqual(
                stranger.post(
                    self.target + "/command",
                    json={"query": self.question, "automatic": True},
                ).status_code,
                404,
            )
            self.toggle(True).raise_for_status()
            self.c.post(
                self.target + "/command",
                json={"query": "Отправь файл заказчику", "automatic": True},
            ).raise_for_status()

        def propose_only_question(query):
            self.assertEqual(query, self.question)
            self.assertNotIn(self.rule, query)
            self.assertNotIn(self.secret, query)
            self.c.delete("/api/shared-library/" + self.rev).raise_for_status()
            phrase = "Каким обязательным условиям должен соответствовать"
            return [("Требуется", 0, len(phrase))]

        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "propose", side_effect=propose_only_question),
        ):
            response = self.ask()
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(self.rule, response.text)

    def test_version_change_or_disable_during_model_never_executes_stale_plan(self):
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "verify_installation", return_value=True),
        ):
            self.toggle(True).raise_for_status()

            def changed(query):
                self.toggle(False).raise_for_status()
                return [
                    (
                        "Требуется",
                        0,
                        len("Каким обязательным условиям должен соответствовать"),
                    )
                ]

            with patch.object(local_intent, "propose", side_effect=changed):
                response = self.ask()
            self.assertEqual(response.status_code, 409)
            self.assertFalse(snapshot(self.c, self.target)["project"]["drafts"])
            with patch.object(
                local_intent, "propose", side_effect=AssertionError("disabled invoked")
            ):
                self.ask().raise_for_status()

    def test_empty_first_plan_does_not_hide_mid_model_disable(self):
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "verify_installation", return_value=True),
        ):
            self.toggle(True).raise_for_status()

            def disabled(query):
                self.toggle(False).raise_for_status()
                return []

            with patch.object(local_intent, "propose", side_effect=disabled):
                response=self.ask()
        self.assertEqual(response.status_code,409)
        self.assertFalse(snapshot(self.c,self.target)["project"]["drafts"])
        self.assertNotIn(self.rule,response.text)

    def test_grant_changed_after_initial_plan_check_cannot_be_resnapshotted(self):
        from server import workflow

        def proposed(query):
            phrase="Каким обязательным условиям должен соответствовать"
            return [("Требуется",0,len(phrase))]

        original=workflow.interpret
        def during_route(query,proposal=None):
            # The first model has already returned and _command passed its
            # initial check; revocation between routing and next read must
            # still invalidate the original, not establish a fresh basis.
            self.c.delete("/api/shared-library/"+self.rev).raise_for_status()
            return original(query,proposal)

        with (
            patch.object(local_intent,"available",return_value=True),
            patch.object(local_intent,"verify_installation",return_value=True),
        ):
            self.toggle(True).raise_for_status()
            with (patch.object(local_intent,"propose",side_effect=proposed),
                  patch.object(workflow,"interpret",side_effect=during_route)):
                response=self.ask()
        self.assertEqual(response.status_code,409)
        self.assertNotIn(self.rule,response.text)
        self.assertFalse(snapshot(self.c,self.target)["project"]["drafts"])

    @unittest.skipUnless(
        local_intent.available(), "Опциональная локальная Qwen3-4B не установлена"
    )
    @synthetic_model_diagnostics
    def test_actual_qwen_semantic_gap_over_shared_knowledge(self):
        self.toggle(True).raise_for_status()
        response = self.ask().raise_for_status().json()["result"]
        self.assertEqual(response["method"], local_intent.METHOD, response)
        self.assertIn(self.rule, response["answer"])
        self.assertNotIn(self.secret, str(response))
        self.assertEqual({s["doc"] for s in response["sources"]}, {self.link})
        self.assertTrue(
            all(s["libraryRevision"] == self.rev for s in response["sources"])
        )
        supplier = "Фиктивный поставщик " + secrets.token_hex(4)
        doc = upload(
            self.c,
            self.target,
            "Поставка.txt",
            ("Работы: " + self.work + "\nПоставщик: " + supplier).encode(),
            "project",
            "site",
            "record",
        )
        other_query = (
            "Кто обеспечивал поставку для монтажа коллектора К-" + self.nonce + "?"
        )
        second = (
            self.c.post(
                self.target + "/command", json={"query": other_query, "automatic": True}
            )
            .raise_for_status()
            .json()["result"]
        )
        self.assertEqual(second["method"], local_intent.METHOD, second)
        self.assertIn(supplier, second["answer"])
        self.assertEqual({s["doc"] for s in second["sources"]}, {doc["id"]})
