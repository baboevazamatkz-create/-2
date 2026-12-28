"""Actual offline model proposal and fail-closed tests on synthetic stationery."""

import io
import json
import unittest
from unittest.mock import patch

from docx import Document
from fastapi import HTTPException
from test_correspondence import stationery
from test_shared_library import grant, project, promote, session, snapshot, upload

from synthetic_model_diagnostics import synthetic_model_diagnostics

from server import correspondence_suggestion as cs
from server import local_intent
from server.storage import identity

QUERY = "Подготовь письмо заказчику о согласовании цветовой маркировки кабельных лотков"
TOPIC = "о согласовании цветовой маркировки кабельных лотков"


class Wording(unittest.TestCase):
    def setUp(self):
        self.c = session()
        org = (
            self.c.post("/api/organizations", json={"name": "Фиктивный Маяк"})
            .raise_for_status()
            .json()["id"]
        )
        self.origin = project(self.c, "Учебная канцелярия", org)
        self.target = project(self.c, "Учебный объект", org)
        form = upload(
            self.c,
            self.origin,
            "Фирменный бланк.docx",
            stationery(),
            "organization",
            "company",
            "letter_form",
        )
        self.rev = (
            promote(self.c, self.origin, form, "organization", "company")
            .raise_for_status()
            .json()["id"]
        )
        self.link = (
            grant(self.c, self.target, self.rev, "company")
            .raise_for_status()
            .json()["granted"]
        )
        self.other = upload(
            self.c,
            self.target,
            "Закрытые данные.txt",
            b"PRIVATE-CANARY-371",
            "project",
            "site",
            "record",
        )
        s = (
            self.c.post(
                self.target + "/command", json={"query": QUERY, "automatic": False}
            )
            .raise_for_status()
            .json()
        )
        self.d = s["project"]["drafts"][0]
        self.assertEqual(s["result"]["intent"], "correspondence")
        self.url = self.target + "/orders/" + self.d["id"]
        self.assertEqual(self.d["stage"], "blocked")

    def toggle(self, enabled):
        return self.c.post(
            self.target + "/local-planner",
            json={
                "enabled": enabled,
                "version": snapshot(self.c, self.target)["project"]["version"],
            },
        )

    def propose(self, client=None, **kwargs):
        return (client or self.c).post(
            self.url + "/correspondence-suggestion",
            json={
                "version": snapshot(self.c, self.target)["project"]["version"],
                "template": self.link,
                "revision": self.rev,
                **kwargs,
            },
        )

    def test_refuse_unsafe_topics_and_unanchored_model_output(self):
        self.assertEqual(cs.topic_from(QUERY), TOPIC)
        for q in (
            "Подготовь письмо о стоимости работ 123 руб",
            "Подготовь письмо о подписании документа",
            "Подготовь письмо о том что работы завершены",
            "Подготовь письмо о выполненных работах",
            "Подготовь письмо о согласовании с Ивановым",
        ):
            self.assertEqual(cs.topic_from(q), "", q)
        valid = json.dumps({"act": "coordination", "phrase": TOPIC}, ensure_ascii=False)
        self.assertIn(TOPIC, cs.validate(TOPIC, valid)["text"])
        for raw in (
            json.dumps(
                {"act": "coordination", "phrase": "о том что выполнены работы"},
                ensure_ascii=False,
            ),
            json.dumps({"act": "send", "phrase": TOPIC}, ensure_ascii=False),
            json.dumps(
                {"act": "coordination", "phrase": TOPIC, "text": "Работы выполнены"},
                ensure_ascii=False,
            ),
            '{"act":"coordination","act":"action","phrase":' + json.dumps(TOPIC) + "}",
            valid + " trailing",
        ):
            self.assertIsNone(cs.validate(TOPIC, raw), raw)

    def test_disabled_cross_owner_and_race_no_stale_result(self):
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "verify_installation", return_value=True),
        ):
            with patch.object(
                local_intent,
                "complete",
                side_effect=AssertionError("model should not run"),
            ):
                self.assertEqual(self.propose().status_code, 409)
                self.assertEqual(self.propose(session()).status_code, 404)
                self.toggle(True).raise_for_status()
                self.assertEqual(self.propose(revision="stale").status_code, 409)

            def revoke(prompt, schema, mode):
                self.assertEqual(mode, "correspondence")
                self.assertEqual(json.loads(prompt), {"topic": TOPIC})
                self.assertNotIn("PRIVATE-CANARY", prompt)
                self.c.delete("/api/shared-library/" + self.rev).raise_for_status()
                return json.dumps(
                    {"act": "coordination", "phrase": TOPIC}, ensure_ascii=False
                )

            with patch.object(local_intent, "complete", side_effect=revoke):
                response = self.propose()
                self.assertEqual(response.status_code, 409)
                self.assertNotIn(TOPIC, response.text)
            self.assertFalse(
                snapshot(self.c, self.target)["project"]["drafts"][0]["artifact"]
            )

    def test_version_and_session_rechecked_after_model(self):
        valid = json.dumps({"act": "coordination", "phrase": TOPIC}, ensure_ascii=False)
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "verify_installation", return_value=True),
        ):
            self.toggle(True).raise_for_status()

            def changed(prompt, schema, mode):
                self.toggle(False).raise_for_status()
                return valid

            with patch.object(local_intent, "complete", side_effect=changed):
                self.assertEqual(self.propose().status_code, 409)
            self.toggle(True).raise_for_status()
            owner = identity(self.c.headers["Authorization"])
            # Simulate a real session revocation exactly after the external computation.
            with (
                patch.object(
                    cs,
                    "identity",
                    side_effect=[owner, HTTPException(401, "Сессия отозвана")],
                ),
                patch.object(local_intent, "complete", return_value=valid),
            ):
                result = self.propose()
                self.assertEqual(result.status_code, 401)
                self.assertNotIn(TOPIC, result.text)
            self.assertFalse(
                snapshot(self.c, self.target)["project"]["drafts"][0]["artifact"]
            )

    @unittest.skipUnless(
        local_intent.available(), "Опциональная Qwen3-4B не установлена"
    )
    @synthetic_model_diagnostics
    def test_actual_offline_model_unseen_topic_no_persist_until_save(self):
        self.toggle(True).raise_for_status()
        before = snapshot(self.c, self.target)["project"]
        result = self.propose().raise_for_status().json()["suggestion"]
        self.assertIsNotNone(result)
        self.assertEqual(result["method"], cs.METHOD)
        self.assertEqual(result["topic"], TOPIC)
        self.assertIn(TOPIC, result["text"])
        self.assertTrue(result["text"].startswith("Просим"))
        self.assertNotIn("PRIVATE-CANARY", str(result))
        after = snapshot(self.c, self.target)["project"]
        self.assertEqual(before["version"], after["version"])
        self.assertEqual(before["drafts"], after["drafts"])
        self.assertEqual(self.c.get(self.url + "/word").status_code, 409)
        d = (
            self.c.post(
                self.target + "/orders",
                params={"key": self.d["id"], "version": after["version"]},
                json={
                    "type": "correspondence",
                    "query": QUERY,
                    "template": self.link,
                    "templateRevision": self.rev,
                    "correspondenceText": result["text"],
                    "partial": True,
                },
            )
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )
        self.assertEqual(d["stage"], "verified", (d["warnings"], d.get("failure")))
        raw = self.c.get(self.url + "/word").raise_for_status().content
        body = "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)
        self.assertIn(result["text"], body)
        self.assertIsNone(d["fields"]["Подписант"])
        self.assertNotIn("PRIVATE-CANARY", body)
