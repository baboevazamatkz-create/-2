"""Adversarial model-provider transport holdouts, no network or real secrets."""
import io
import json
import unittest
from unittest.mock import patch

import httpx
from docx import Document

import test_external_command as previous
from server import letter_drafting, local_intent, providers, workflow
from test_correspondence import stationery
from test_shared_library import project, snapshot, upload


class ModelInterop(unittest.TestCase):
    # Reuse the existing isolated source/grant fixture (not the inherited tests).
    setUp = previous.ExternalCommand.setUp
    command = previous.ExternalCommand.command
    enable_local = previous.ExternalCommand.enable_local

    def connector(self, protocol, p=None):
        # Each actual protocol uses its own family endpoint, with fake transport.
        urls = {
            "chat": "https://api.deepseek.com/chat/completions",
            "anthropic": "https://api.anthropic.com/v1/messages",
            "responses": "https://api.openai.com/v1/responses",
        }
        p = p or self.target
        return self.c.post(p + "/integrations/links", json={
            "protocol": protocol, "url": urls[protocol],
            "model": "fixture-model", "label": "transport fixture", "secret": self.key,
        }).raise_for_status().json()["id"]

    @staticmethod
    def envelope(protocol, raw):
        if protocol == "anthropic":
            return {"role": "assistant", "content": [{"type": "text", "text": raw}],
                    "stop_reason": "end_turn", "usage": {"input_tokens": 11, "output_tokens": 7}}
        if protocol == "responses":
            return {"status": "completed", "output": [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": raw}]}],
                    "usage": {"input_tokens": 11, "output_tokens": 7}}
        return {"choices": [{"message": {"role": "assistant", "content": raw},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7}}

    def transport(self, protocol, response, *, structured=True):
        original = httpx.AsyncClient

        async def handle(request):
            request_text = request.content.decode("utf-8")
            data = json.loads(request_text)
            self.sent.append(data)
            for forbidden in (self.rule, self.secret, self.key, self.source["id"], self.rev):
                self.assertNotIn(forbidden, request_text)
            if protocol == "anthropic":
                self.assertEqual(request.headers["x-api-key"], self.key)
                self.assertEqual(request.headers["anthropic-version"], "2023-06-01")
                self.assertNotIn("authorization", request.headers)
                if structured:
                    self.assertEqual(data["max_tokens"], 768)
            else:
                self.assertEqual(request.headers["authorization"], "Bearer " + self.key)
                self.assertNotIn("x-api-key", request.headers)
                if protocol == "responses":
                    self.assertFalse(data["store"])
                    if structured:
                        self.assertEqual(data["max_output_tokens"], 768)
                elif structured:
                    self.assertEqual(data["max_tokens"], 768)
            if isinstance(response, BaseException):
                raise response
            if isinstance(response, (dict, list)):
                # Escaped surrogate strings must reach the adapter, not crash MockTransport.
                return httpx.Response(200, content=json.dumps(response, ensure_ascii=True).encode("ascii"))
            if isinstance(response, bytes):
                return httpx.Response(200, content=response)
            return response

        return patch.object(providers.httpx, "AsyncClient",
                            side_effect=lambda **kw: original(
                                transport=httpx.MockTransport(handle), **kw))

    def fallbacks(self, protocol, key, response):
        with self.transport(protocol, response):
            result = self.command(key).raise_for_status().json()
        self.assertEqual(result["external"]["status"], "fallback")
        self.assertNotIn(self.key, str(result))
        self.assertNotIn(self.secret, str(result))
        return result

    def test_valid_protocols_and_exact_metering(self):
        for protocol in ("chat", "anthropic", "responses"):
            with self.subTest(protocol=protocol):
                key = self.connector(protocol)
                with self.transport(protocol, self.envelope(protocol, self.proposal)):
                    result = self.command(key).raise_for_status().json()
                self.assertEqual(result["external"]["status"], "validated")
                self.assertIn(self.rule, result["result"]["answer"])
                self.assertEqual({s["doc"] for s in result["result"]["sources"]}, {self.link})
                usage = next(row for row in self.c.get(self.target + "/integrations").json()["links"]
                             if row["id"] == key)["usage"]
                self.assertEqual((usage["total"], usage["finished"], usage["failed"],
                                  usage["prompt"], usage["response"]), (1, 1, 0, 11, 7))

    def test_completed_text_parts_and_reasoning_are_compatible(self):
        # Reasoning blocks are not output facts. Text pieces are joined without
        # adopting hidden analysis or tool content into the local command.
        for protocol in ("chat", "anthropic", "responses"):
            key = self.connector(protocol)
            response = self.envelope(protocol, self.proposal)
            # A compatible response may split text mid-JSON token. Preserve
            # the exact visible text across content parts, without adding a
            # newline or adopting reasoning blocks.
            first, second = self.proposal[:5], self.proposal[5:]
            if protocol == "chat":
                response["choices"][0]["message"]["content"] = [
                    {"type": "text", "text": first}, {"type": "text", "text": second}
                ]
            elif protocol == "anthropic":
                response["content"] = [{"type": "thinking", "thinking": "not a proposition"},
                                       {"type": "text", "text": first}, {"type": "text", "text": second}]
            else:
                response["output"][0]["content"] = [
                    {"type": "output_text", "text": first}, {"type": "output_text", "text": second}
                ]
                response["output"].insert(0, {"type": "reasoning", "summary": []})
            with self.subTest(protocol=protocol), self.transport(protocol, response):
                result = self.command(key).raise_for_status().json()
                self.assertEqual(result["external"]["status"], "validated")
                self.assertIn(self.rule, result["result"]["answer"])

    def test_malformed_provider_envelopes_never_crash(self):
        for protocol in ("chat", "anthropic", "responses"):
            key = self.connector(protocol)
            envelope = self.envelope(protocol, self.proposal)
            # This is only 6 KiB, below the transport size cap: depth is an independent risk.
            deep = b'{"nested":' + b'['*3000 + b'0' + b']'*3000 + b'}'
            duplicate = json.dumps(envelope, ensure_ascii=True)[:-1] + ',"status":"x","status":"y"}'
            invalid_unicode = self.envelope(protocol, self.proposal + "\ud800")
            nonfinite = json.dumps(envelope, ensure_ascii=True)[:-1] + ',"unused":1e999}'
            for response in (deep, invalid_unicode, duplicate.encode("ascii"), nonfinite.encode("ascii")):
                with self.subTest(protocol=protocol, response=str(response)[:50]):
                    self.fallbacks(protocol, key, response)
            usage = next(row for row in self.c.get(self.target + "/integrations").json()["links"]
                         if row["id"] == key)["usage"]
            self.assertEqual((usage["total"], usage["failed"]), (4, 4))

    def test_truncation_refusal_and_tool_calls_fall_back(self):
        for protocol in ("chat", "anthropic", "responses"):
            key = self.connector(protocol)
            for reason in ("length", "refusal", "tool"):
                response = self.envelope(protocol, self.proposal)
                if protocol == "chat":
                    response["choices"][0]["finish_reason"] = {
                        "length": "length", "refusal": "content_filter", "tool": "tool_calls"
                    }[reason]
                    if reason == "refusal":
                        response["choices"][0]["message"]["refusal"] = "fixture"
                elif protocol == "anthropic":
                    response["stop_reason"] = {
                        "length": "max_tokens", "refusal": "refusal", "tool": "tool_use"
                    }[reason]
                else:
                    if reason == "length":
                        response["status"] = "incomplete"
                    elif reason == "refusal":
                        response["output"][0]["content"].append({"type": "refusal", "refusal": "fixture"})
                    else:
                        response["output"].append({"type": "function_call", "name": "fixture", "arguments":"{}"})
                with self.subTest(protocol=protocol, reason=reason):
                    self.fallbacks(protocol, key, response)

    def test_timeout_redirect_and_missing_local_worker_do_not_chain(self):
        self.enable_local()
        key = self.connector("responses")
        with (patch.object(local_intent, "available", return_value=False),
              patch.object(local_intent, "propose", side_effect=AssertionError("local worker invoked")),
              patch.object(local_intent, "complete", side_effect=AssertionError("local worker invoked"))):
            self.fallbacks("responses", key, httpx.ReadTimeout("fake timeout secret " + self.key))
            self.fallbacks("responses", key, httpx.Response(307, headers={"Location": "https://untrusted.invalid/"}))
        self.assertEqual(len(self.sent), 2)
        usage = next(row for row in self.c.get(self.target + "/integrations").json()["links"]
                     if row["id"] == key)["usage"]
        self.assertEqual((usage["total"], usage["finished"], usage["failed"]), (2, 2, 2))

    def test_provider_cannot_use_other_scope_as_own_form_or_invent_evidence(self):
        p = project(self.c, "Синтетический склад нового типа")
        query = ("Подготовь письмо заказчику с просьбой согласовать график доставки "
                 "и организовать временное ограждение")
        layouts = letter_drafting.compact_layouts(query)
        self.assertIn("one", layouts)
        raw = json.dumps({"layout": "one", "evidence": []})
        key = self.connector("anthropic", p)
        unrelated = upload(self.c, p, "Чужая копия формы.docx", stationery(),
                           "project", "site", "letter_form")
        with self.transport("anthropic", self.envelope("anthropic", raw)):
            result = self.command(key, p=p, query=query).raise_for_status().json()
        self.assertEqual(result["external"]["status"], "validated")
        # A valid provider plan cannot establish the local owner's stationery.
        self.assertEqual(result["result"]["kind"], "clarify")
        self.assertFalse(result["project"]["drafts"])
        self.assertNotIn(unrelated["id"], str(self.sent))

        own = Document(io.BytesIO(stationery()))
        own.sections[0].footer.paragraphs[0].text = "Уникальный собственный колонтитул"
        own_bytes = io.BytesIO()
        own.save(own_bytes)
        form = upload(self.c, p, "Свой бланк.docx", own_bytes.getvalue(),
                      "organization", "company", "letter_form")
        invented = json.dumps({"layout": "one", "evidence": ["secret-source-handle"]})
        with self.transport("anthropic", self.envelope("anthropic", invented)):
            result = self.command(key, p=p, query=query).raise_for_status().json()
        self.assertEqual(result["external"]["status"], "fallback")
        draft = next(d for d in result["project"]["drafts"] if d["id"] == result["result"]["draft"])
        self.assertEqual(draft["activeTemplate"], form["id"])
        self.assertIn("согласовать график доставки", draft["correspondenceText"])
        self.assertIn("организовать временное ограждение", draft["correspondenceText"])
        self.assertNotIn("secret-source-handle", str(draft))
        self.assertNotIn("Внешняя модель", draft["autoDraft"]["method"])
        self.assertTrue(draft["artifact"])
        self.assertNotIn(form["id"], str(self.sent))

    def test_legacy_check_does_not_claim_invalid_intent_json_is_structured(self):
        key = self.connector("chat")
        link = self.target + "/integrations/links/" + key
        for raw in ('{"intent":"letter","intent":"search"}', "["*3000 + "0" + "]"*3000):
            with self.transport("chat", self.envelope("chat", raw), structured=False):
                value = self.c.post(link + "/check").raise_for_status().json()
            self.assertFalse(value["capabilities"]["intent_json"])
        self.assertIsNone(workflow.parse_proposal('{"intent":"search","intent":"letter"}'))
