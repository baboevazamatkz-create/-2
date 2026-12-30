"""Protocol-family parity through the real external-command FastAPI endpoint.

Only fictional fixtures and MockTransport; no API calls or model installation.
"""
import io
import json
import unittest
from unittest.mock import patch

import httpx
from docx import Document

import test_local_intent as fixture
from test_letter_drafting import QUERY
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
        proposal = json.dumps({"layout": "separate", "evidence": []})
        with self.transport("anthropic", proposal):
            value = self.command(key, p=p, query=QUERY).raise_for_status().json()
        self.assertEqual(value["external"]["status"], "validated")
        result = value["result"]
        draft = next(d for d in value["project"]["drafts"] if d["id"] == result["draft"])
        self.assertEqual(draft["activeTemplate"], form["id"])
        self.assertIn("согласовать режим доступа", draft["correspondenceText"])
        self.assertIn("Внешняя модель", draft["autoDraft"]["method"])
        self.assertEqual(draft["autoDraft"]["provenance"], "external_model")
        self.assertIn("внешней моделью", draft["fields"]["Текст письма"]["ref"])
        self.assertIn("внешней моделью", " ".join(draft["warnings"]))
        self.assertNotIn("локальной моделью", draft["body"])
        raw = self.c.get(p + "/orders/" + draft["id"] + "/word").raise_for_status().content
        word = "\n".join(par.text for par in Document(io.BytesIO(raw)).paragraphs)
        self.assertIn("внешней моделью", word)
        self.assertNotIn("локальной моделью", word)
        self.assertIn("не подписано", word)
        self.assertNotIn(form["id"], str(self.sent))
        self.assertIsNotNone(draft.get("artifact"))
        self.assertIn("layouts", str(self.sent))
        self.assertIn("separate", str(self.sent))

    def test_connection_removed_during_call(self):
        key = self.connector("responses")
        def remove():
            self.c.delete(self.target + "/integrations/links/" + key).raise_for_status()
        with self.transport("responses", self.proposal, before=remove):
            self.assertEqual(self.command(key).status_code, 409)


    def enable_local(self, target=None):
        target = target or self.target
        for route in ("local-planner", "local-excerpts"):
            with patch.object(local_intent, "verify_installation", return_value=True):
                self.c.post(target + "/" + route, json={
                    "enabled": True,
                    "version": snapshot(self.c, target)["project"]["version"],
                }).raise_for_status()

    def test_selected_external_never_chains_local_llm(self):
        self.enable_local()
        key = self.connector("responses")
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "propose", side_effect=AssertionError("local planner invoked")) as local,
            patch.object(local_intent, "complete", side_effect=AssertionError("local model invoked")) as complete,
        ):
            for raw, expected in (
                (self.proposal, "validated"),
                ('{"mentions":[]}', "fallback"),
                ('{"mentions":[],"facts":"fake"}', "fallback"),
            ):
                with self.transport("responses", raw):
                    value = self.command(key).raise_for_status().json()
                self.assertEqual(value["external"]["status"], expected)
            local.assert_not_called()
            complete.assert_not_called()
        # The ordinary /command is still locally planned when opted in.
        phrase = "Каким обязательным условиям должен соответствовать"
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "propose", return_value=[("Требуется", 0, len(phrase))]) as local,
        ):
            result = self.c.post(self.target + "/command", json={
                "query": self.question, "automatic": True
            }).raise_for_status().json()["result"]
        local.assert_called_once_with(self.question)
        self.assertIn(self.rule, result["answer"])
        self.assertEqual(result["method"], local_intent.METHOD)

    def test_unsupported_contract_question_has_local_clarification(self):
        p = project(self.c, "Пустой объект для проверки")
        self.enable_local(p)
        key = self.connector("responses", p)
        question = "Какие договорные обязательства предусмотрены для соблюдения сроков выполнения работ?"
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "propose", side_effect=AssertionError("local planner invoked")),
            patch.object(local_intent, "complete", side_effect=AssertionError("local model invoked")),
            self.transport("responses", '{"mentions":[]}'),
        ):
            value = self.command(key, p=p, query=question).raise_for_status().json()
        self.assertEqual(value["external"]["status"], "not_needed")
        self.assertEqual(value["result"]["kind"], "clarify")
        self.assertIn("Уточните номер или раздел договора", value["result"]["answer"])
        self.assertFalse(value["result"]["sources"])
        # The missing source is a deterministic limitation, not a reason to
        # spend provider time or send the question outside the project.
        self.assertEqual(len(self.sent), 0)


    def test_contextual_contract_term_uses_same_source_without_external_call(self):
        p=project(self.c,"Независимая проверка сроков")
        key=self.connector("responses",p)
        doc=upload(self.c,p,"Договор.txt",
                   ("Договор строительного подряда № ВР-921\n"
                    "1.1. Цена договора составляет 671 000 рублей.\n"
                    "2.1. Окончание выполнения работ: 64 календарных дня с момента подписания договора.").encode(),
                   "project","site","contract")
        with (patch.object(local_intent,"propose",side_effect=AssertionError("local model invoked")),
              self.transport("responses",'{"mentions":[]}')):
            first=self.command(key,p=p,query="Какая общая цена по договору?").raise_for_status().json()
            self.assertEqual(first["external"]["status"],"not_needed")
            self.assertTrue(first["result"]["context"],first)
            next_=self.command(key,p=p,query="А срок выполнения работ?",
                               context=first["result"]["context"]).raise_for_status().json()
            self.assertEqual(next_["external"]["status"],"not_needed")
            self.assertIn("64 календарных дня",next_["result"]["answer"])
            self.assertEqual({src["doc"] for src in next_["result"]["sources"]},{doc["id"]})
        self.assertFalse(self.sent)


    def test_contract_timing_requires_contract_clauses_not_decoy_sources(self):
        p = project(self.c, "Объект с ложными похожими источниками")
        self.enable_local(p)
        key = self.connector("responses", p)
        decoy = "Условные данные: подрядчик обязан соблюдать сроки выполнения работ и график."
        upload(self.c, p, "Карточка предприятия.txt", decoy.encode(), "organization", "company", "card")
        upload(self.c, p, "Журнал.txt", decoy.encode(), "project", "site", "journal")
        queries = (
            "Какие договорные обязательства предусмотрены для соблюдения сроков выполнения работ?",
            "Какие обязанности подрядчика по графику предусмотрены контрактом?",
            "Что предусмотрено договором об ответственности при просрочке?",
        )
        with (
            patch.object(local_intent, "available", return_value=True),
            patch.object(local_intent, "propose", side_effect=AssertionError("local planner invoked")),
            patch.object(local_intent, "complete", side_effect=AssertionError("local model invoked")),
            self.transport("responses", '{"mentions":[]}'),
        ):
            for q in queries:
                with self.subTest(query=q):
                    result = self.command(key, p=p, query=q).raise_for_status().json()["result"]
                    self.assertEqual(result["kind"], "clarify")
                    self.assertFalse(result["sources"], result)
                    self.assertNotIn(decoy, result["answer"])
            # The same broad request may quote directly relevant confirmed contract text.
            clause = "Подрядчик обязан соблюдать сроки выполнения работ в соответствии с графиком."
            doc = upload(self.c, p, "Договор.txt",
                         ("Договор: Д-716\n" + clause).encode(),
                         "project", "site", "contract")
            result = self.command(key, p=p, query=queries[0]).raise_for_status().json()["result"]
            self.assertIn(clause, result["answer"])
            self.assertTrue(result["sources"])
            self.assertEqual({source["doc"] for source in result["sources"]}, {doc["id"]})
            # A schedule clause alone does not establish penalties.
            result = self.command(key, p=p, query=queries[2]).raise_for_status().json()["result"]
            self.assertFalse(result["sources"])
            self.assertNotIn(clause, result["answer"])


    def test_external_letter_unknown_layout_falls_back_to_exact_literal_request(self):
        p = project(self.c, "Площадка безопасной проверки письма")
        form = upload(self.c, p, "Наша форма.docx", stationery(), "organization", "company", "letter_form")
        key = self.connector("responses", p)
        with self.transport("responses", '{"layout":"invented","evidence":[]}'):
            value = self.command(key, p=p, query=QUERY).raise_for_status().json()
        self.assertEqual(value["external"]["status"], "fallback")
        draft_id = value["result"]["draft"]
        draft = next(d for d in value["project"]["drafts"] if d["id"] == draft_id)
        self.assertEqual(draft["activeTemplate"], form["id"])
        self.assertIn("согласовать режим доступа", draft["correspondenceText"])
        self.assertNotIn("invented", draft["correspondenceText"])
        self.assertEqual(draft["autoDraft"]["provenance"], "literal")
        self.assertIn("дословной просьбы", draft["fields"]["Текст письма"]["ref"])
        self.assertNotIn("моделью", draft["fields"]["Текст письма"]["ref"])
        raw = self.c.get(p + "/orders/" + draft["id"] + "/word").raise_for_status().content
        word = "\n".join(par.text for par in Document(io.BytesIO(raw)).paragraphs)
        self.assertIn("дословной просьбы", word)
        self.assertNotIn("предложен внешней моделью", word)
        self.assertNotIn("предложен локальной моделью", word)


    def test_external_validated_field_does_not_show_other_work_as_provisional(self):
        p = project(self.c, "Проверка разных видов монтажа")
        key = self.connector("responses", p)
        q = "Каким обязательным условиям должен соответствовать монтаж кабельных линий?"
        wrong = "Работы: монтаж стальной опоры."
        right = "Работы: монтаж кабельной линии."
        decoy = upload(self.c, p, "Непроверенная опора.txt", wrong.encode(),
                       "project", "site", "record", confirm=False)
        with self.transport("responses", self.proposal):
            result = self.command(key, p=p, query=q).raise_for_status().json()
        self.assertEqual(result["external"]["status"], "validated")
        self.assertNotIn(wrong, result["result"]["answer"])
        self.assertFalse(result["result"]["sources"])
        source = upload(self.c, p, "Непроверенная кабельная линия.txt", right.encode(),
                        "project", "site", "record", confirm=False)
        with self.transport("responses", self.proposal):
            result = self.command(key, p=p, query=q).raise_for_status().json()["result"]
        self.assertEqual({v["doc"] for v in result["sources"]}, {source["id"]}, result)
        self.assertIn(right, result["answer"])
        self.assertNotIn(wrong, result["answer"])
        self.assertTrue(all(v["provisional"] for v in result["sources"]))
        for doc in (decoy, source):
            latest = self.c.get(p + "/docs/" + doc["id"]).raise_for_status().json()
            self.assertEqual(latest["status"], "review")
            self.assertEqual(latest["revision"], doc["revision"])
