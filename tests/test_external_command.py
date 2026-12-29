"""Protocol-family parity through the real external-command FastAPI endpoint.

Only fictional fixtures and MockTransport; no API calls or model installation.
"""
import json
import unittest
from unittest.mock import patch

import httpx

import test_local_intent as fixture
from test_letter_drafting import QUERY, REQUESTS
from test_correspondence import stationery
from test_shared_library import project, upload, snapshot, session
from server import local_intent, providers


class ExternalCommand(unittest.TestCase):
    def setUp(self):
        fixture.IntentHTTP.setUp(self)
        self.key = "fictional-provider-key"
        self.proposal = json.dumps({"mentions": [
            {"key": "Требуется", "phrase": "Каким обязательным условиям должен соответствовать"}
        ]})
        self.sent = []

    def connector(self, protocol, p=None):
        p = p or self.target
        return self.c.post(p + "/integrations/links", json={
            "protocol": protocol,
            "url": "https://api.openai.com/v1/chat/completions",
            "model": "fictional-model", "label": "fixture", "secret": self.key,
        }).raise_for_status().json()["id"]

    def transport(self, protocol, raw, status=200, before=None):
        original = httpx.AsyncClient

        async def handle(request):
            data = json.loads(request.content)
            self.sent.append(data)
            self.assertNotIn(self.rule, str(data))
            self.assertNotIn(self.secret, str(data))
            self.assertNotIn(self.key, str(data))
            self.assertNotIn(self.source["id"], str(data))
            self.assertNotIn(self.rev, str(data))
            if before:
                before()
            if protocol == "chat":
                result = {"choices": [{"message": {"content": raw}}]}
                self.assertEqual(data["max_tokens"], 768)
            elif protocol == "anthropic":
                result = {"content": [{"type": "text", "text": raw}]}
                self.assertEqual(data["max_tokens"], 768)
            else:
                result = {"output": [{"type": "message", "content": [
                    {"type": "output_text", "text": raw}
                ]}]}
                self.assertEqual(data["max_output_tokens"], 768)
                self.assertFalse(data["store"])
            return httpx.Response(status, json=result)

        return patch.object(providers.httpx, "AsyncClient",
                           side_effect=lambda **kw: original(
                               transport=httpx.MockTransport(handle), **kw))

    def command(self, key, p=None, query=None, **kwargs):
        return self.c.post((p or self.target) + "/integrations/command", json={
            "channel": key, "query": query or self.question, "automatic": True,
            "authorizeQueryTransfer": True, **kwargs,
        })

    def test_three_protocols_same_grounded_result(self):
        for protocol in ("chat", "anthropic", "responses"):
            with self.subTest(protocol=protocol):
                key = self.connector(protocol)
                with self.transport(protocol, self.proposal):
                    value = self.command(key).raise_for_status().json()
                self.assertEqual(value["external"]["status"], "validated")
                result = value["result"]
                self.assertIn(self.rule, result["answer"])
                self.assertNotIn(self.secret, str(result))
                self.assertEqual({s["doc"] for s in result["sources"]}, {self.link})
                self.assertIn("Внешняя модель", result["method"])
        self.assertEqual(len(self.sent), 3)

    def test_invalid_result_and_rate_limit_fall_back(self):
        key = self.connector("chat")
        for raw, status in (
            ('{"mentions":[{"key":"Требуется","phrase":"invented"}]}', 200),
            ('{"mentions":[],"facts":"invented"}', 200),
            ("429", 429),
        ):
            with self.transport("chat", raw, status):
                value = self.command(key).raise_for_status().json()
            self.assertEqual(value["external"]["status"], "fallback")
            self.assertNotIn("invented", str(value["result"]))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.c.get(self.target + "/integrations").json()["links"][0]["usage"]["total"], 3)

    def test_explicit_opt_in_scope_and_known_local_task(self):
        key = self.connector("chat")
        with self.transport("chat", self.proposal):
            self.assertEqual(self.command(key, authorizeQueryTransfer=False).status_code, 422)
            other = project(self.c, "other")
            self.assertEqual(self.command(key, p=other).status_code, 404)
            self.assertEqual(self.command(key, version=-1).status_code, 409)
            ordinary = self.command(key, query="Отправь файл заказчику").raise_for_status().json()
            self.assertEqual(ordinary["external"]["status"], "not_needed")
        self.assertFalse(self.sent)

    def test_letter_uses_own_form_and_validated_wording(self):
        p = project(self.c, "Производственная площадка")
        form = upload(self.c, p, "Наша форма.docx", stationery(), "organization", "company", "letter_form")
        key = self.connector("anthropic", p)
        proposal = json.dumps({"requests": REQUESTS, "statements": [], "evidence": []})
        with self.transport("anthropic", proposal):
            value = self.command(key, p=p, query=QUERY).raise_for_status().json()
        self.assertEqual(value["external"]["status"], "validated")
        result = value["result"]
        draft = next(d for d in value["project"]["drafts"] if d["id"] == result["draft"])
        self.assertEqual(draft["activeTemplate"], form["id"])
        self.assertIn("согласовать режим доступа", draft["correspondenceText"])
        self.assertIn("Внешняя модель", draft["autoDraft"]["method"])
        self.assertNotIn(form["id"], str(self.sent))
        self.assertIsNotNone(draft.get("artifact"))

    def test_connection_removed_during_call(self):
        key = self.connector("responses")
        def remove():
            self.c.delete(self.target + "/integrations/links/" + key).raise_for_status()
        with self.transport("responses", self.proposal, before=remove):
            self.assertEqual(self.command(key).status_code, 409)
