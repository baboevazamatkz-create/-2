"""Optional exact-excerpt retrieval over confirmed synthetic project/library data."""

import json
import secrets
import unittest
from hashlib import sha256
from io import BytesIO
from unittest.mock import patch

from docx import Document
from test_shared_library import grant, project, promote, session, snapshot, upload

from synthetic_model_diagnostics import synthetic_model_diagnostics

from server import excerpt_intent, local_intent, rag, workflow
from server.shared_library import project_view
from server.storage import database
from server.storage import project as load_project


class ExcerptIntent(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.target = project(self.c, "Учебный объект")
        self.origin = project(self.c, "Учебная библиотека")
        self.query = "Каким способом избежать сухого хода?"
        self.quote = "Сухой режим агрегата предотвращается заполнением всасывающей магистрали жидкостью перед пуском."
        self.decoy = "Проверка сухого покрытия настила производится визуально по завершению смены."
        self.decoy2 = (
            "Для хранения насосов применяется закрытая тара в сухом помещении."
        )
        self.secret = "Сухой режим СЕКРЕТ-" + secrets.token_hex(4)
        d = upload(
            self.c,
            self.origin,
            "Норма.txt",
            self.quote.encode(),
            "knowledge",
            "rules",
            "standard",
        )
        self.revision = (
            promote(self.c, self.origin, d, "knowledge", "rules")
            .raise_for_status()
            .json()["id"]
        )
        self.link = (
            grant(self.c, self.target, self.revision, "rules")
            .raise_for_status()
            .json()["granted"]
        )
        upload(
            self.c,
            self.target,
            "Осмотр.txt",
            self.decoy.encode(),
            "project",
            "site",
            "record",
        )
        upload(
            self.c,
            self.target,
            "Склад.txt",
            self.decoy2.encode(),
            "organization",
            "company",
            "card",
        )
        upload(
            self.c,
            self.target,
            "Непроверенное.txt",
            self.secret.encode(),
            "knowledge",
            "rules",
            "standard",
            confirm=False,
        )
        upload(
            self.c,
            self.target,
            "Личное.txt",
            b"Dry mode contact: operator@example.invalid",
            "knowledge",
            "rules",
            "standard",
        )
        neighbor = project(self.c, "Соседний объект")
        upload(
            self.c,
            neighbor,
            "Норма.txt",
            self.secret.encode(),
            "knowledge",
            "rules",
            "standard",
        )

    def toggle(self, enabled=True, live=False):
        def post():
            return self.c.post(
                self.target + "/local-excerpts",
                json={
                    "enabled": enabled,
                    "version": snapshot(self.c, self.target)["project"]["version"],
                },
            ).raise_for_status()

        if live:
            return post()
        with patch.object(local_intent, "verify_installation", return_value=True):
            return post()

    def ask(self, query=None, c=None):
        return (c or self.c).post(
            self.target + "/command",
            json={"query": query or self.query, "automatic": True},
        )

    def fake(self, prompt, schema, mode, callback=None):
        self.assertEqual(mode, "excerpts")
        data = json.loads(prompt)
        self.assertEqual(set(data), {"question", "excerpts"})
        self.assertEqual(data["question"], self.query)
        self.assertNotIn(self.secret, prompt)
        self.assertNotIn("operator@example.invalid", prompt)
        self.assertNotIn(self.link, prompt)
        self.assertTrue(all(set(e) == {"handle", "excerpt"} for e in data["excerpts"]))
        texts = {e["excerpt"] for e in data["excerpts"]}
        self.assertIn(self.quote, texts)
        self.assertIn(self.decoy, texts)
        self.assertIn(self.decoy2, texts)
        if callback:
            callback()
        return json.dumps(
            {
                "handle": next(
                    e["handle"] for e in data["excerpts"] if e["excerpt"] == self.quote
                )
            }
        )

    def assert_quote(self, response):
        result = response.raise_for_status().json()["result"]
        self.assertEqual(result["kind"], "clarify", result)
        self.assertEqual(result["method"], excerpt_intent.METHOD)
        self.assertIn(self.quote, result["answer"])
        self.assertNotIn(self.decoy, result["answer"])
        self.assertIn("не подтверждённый вывод", result["answer"])
        (source,) = result["sources"]
        self.assertEqual(source["doc"], self.link)
        self.assertEqual(source["libraryRevision"], self.revision)
        self.assertEqual(source["text"], self.quote)
        self.assertEqual(
            source["excerptDigest"], sha256(self.quote.encode()).hexdigest()
        )
        self.assertFalse(response.json()["project"]["drafts"])

    def test_separate_opt_in_exact_quote_and_no_action_override(self):
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(
                local_intent, "complete", side_effect=AssertionError("no opt-in")
            ),
        ):
            baseline = self.ask().raise_for_status().json()["result"]
            self.assertEqual(baseline["answer"], rag.UNKNOWN)
            self.assertFalse(baseline["sources"])
        self.toggle()
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "complete", side_effect=self.fake),
        ):
            self.assert_quote(self.ask())
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(
                local_intent, "complete", side_effect=AssertionError("unapproved route")
            ),
        ):
            self.assertEqual(self.ask(c=session()).status_code, 404)
            self.assertEqual(
                self.ask("Отправь отчёт заказчику")
                .raise_for_status()
                .json()["result"]["intent"],
                "restricted",
            )
            self.assertNotEqual(
                self.ask("Покажи склад в сухом помещении")
                .raise_for_status()
                .json()["result"]["answer"],
                rag.UNKNOWN,
            )
            self.toggle(False)
            self.assertEqual(
                self.ask().raise_for_status().json()["result"]["answer"], rag.UNKNOWN
            )

    def test_forged_output_version_change_and_grant_revoke(self):
        self.toggle()
        with patch.object(local_intent, "available", return_value=True):
            for value in (
                '{"handle":"invented"}',
                '{"handle":"e1","answer":"fake"}',
                '{"handle":"e1","handle":"e2"}',
                '{"handle":["e1","e2"]}',
                '{"handle":""}',
            ):
                with patch.object(local_intent, "complete", return_value=value):
                    self.assertEqual(
                        self.ask().raise_for_status().json()["result"]["answer"],
                        rag.UNKNOWN,
                    )
            with patch.object(
                local_intent,
                "complete",
                side_effect=lambda *a: self.fake(
                    *a, callback=lambda: self.toggle(False)
                ),
            ):
                self.assertEqual(self.ask().status_code, 409)
            self.toggle()
            with patch.object(
                local_intent,
                "complete",
                side_effect=lambda *a: self.fake(
                    *a,
                    callback=lambda: self.c.delete(
                        "/api/shared-library/" + self.revision
                    ).raise_for_status(),
                ),
            ):
                self.assertEqual(self.ask().status_code, 409)
        self.assertFalse(snapshot(self.c, self.target)["project"]["drafts"])

    def test_literal_txt_only_and_no_normalized_or_hidden_content(self):
        normalized = upload(
            self.c,
            self.target,
            "Нормализованный.txt",
            "Сухой  режим агрегата требует осмотра.".encode(),
            "knowledge",
            "rules",
            "standard",
        )
        word = Document()
        paragraph = word.add_paragraph("Сухой режим — скрытая строка.")
        paragraph.runs[0].font.hidden = True
        raw = BytesIO()
        word.save(raw)
        hidden = upload(
            self.c,
            self.target,
            "Невидимое.docx",
            raw.getvalue(),
            "knowledge",
            "rules",
            "standard",
        )
        actor = sha256(self.c.headers["authorization"][7:].encode()).hexdigest()
        with database() as con:
            p = load_project(con, actor, self.target.split("/")[-1])
            view = project_view(con, actor, p)
            items = excerpt_intent.candidates(
                con, workflow.search_graph(view, self.query)
            )
            self.assertIn(self.link, {item.doc for item in items})
            self.assertNotIn(normalized["id"], {item.doc for item in items})
            self.assertNotIn(hidden["id"], {item.doc for item in items})

    @unittest.skipUnless(
        local_intent.available(), "Опциональная Qwen3-4B не установлена"
    )
    @synthetic_model_diagnostics
    def test_actual_local_qwen_selects_relevant_excerpt_not_decoys(self):
        self.toggle(live=True)
        self.assert_quote(self.ask())
