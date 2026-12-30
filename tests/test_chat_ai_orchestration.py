"""Synthetic independent acceptance: local model is mocked at the untrusted boundary."""
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_varied_holdout as varied
from test_varied_holdout import word
from server import chat_ai, workflow

KEY="c"*32
PROJECT={"localPlanner": True, "lastCommand":{"context":KEY},
         "chatReceipts":{KEY:{"contractAnchor":True,"repeat":{"result":{"sources":[{"doc":"contract"}]}}}},
         "docs":[{"id":"contract","kind":"contract"}]}
QUESTION="Сколькими неделями располагаем для реализации?"

class LanguageBoundary(unittest.TestCase):
    def command(self, q=QUESTION, **kwargs):
        return workflow.Command(query=q,automatic=True,**kwargs)

    def test_contextual_unfamiliar_question_is_typed_only(self):
        with patch("server.local_intent.available",return_value=True),              patch("server.local_intent.complete",return_value='{"topic":"work_schedule","mentions":[]}') as model:
            plan=chat_ai.plan(PROJECT,self.command(context=KEY))
        self.assertEqual(plan.route,"local-intent")
        self.assertEqual(plan.query,"срок выполнения работ")
        self.assertEqual(plan.context,KEY)
        self.assertEqual(model.call_args.args[2],"chat_intent")
        self.assertNotIn(KEY,model.call_args.args[0])
        self.assertNotIn('"contractAnchor"',model.call_args.args[0])

    def test_malformed_or_action_proposals_never_execute(self):
        for response in ('{"topic":"delete","mentions":[]}', '{"topic":"work_schedule","mentions":[],"action":"send"}',
                         '{"topic":"work_start","topic":"work_schedule","mentions":[]}',
                         '{"topic":["price"],"mentions":[]}', 'not json'):
            with self.subTest(response=response),patch("server.local_intent.available",return_value=True),                  patch("server.local_intent.complete",return_value=response):
                plan=chat_ai.plan(PROJECT,self.command(context=KEY))
                self.assertEqual(plan.query,QUESTION)
                self.assertEqual(plan.route,"core-fallback")

    def test_mutations_explicit_sources_and_negation_are_not_rewritten(self):
        for q in ("Удали договор", "Составь письмо", "Не цена, а срок", "Когда по договору № 123?", "Срок выполнения работ"):
            with self.subTest(q=q),patch("server.local_intent.available",return_value=True),                  patch("server.local_intent.complete",side_effect=AssertionError("unexpected model call")):
                self.assertEqual(chat_ai.plan(PROJECT,self.command(q,context=KEY)).query,q)

    def test_unavailable_model_changes_no_user_text(self):
        with patch("server.local_intent.available",return_value=False):
            p=chat_ai.plan(PROJECT,self.command(context=KEY))
        self.assertEqual(p.query,QUESTION)
        self.assertEqual(p.route,"core-fallback")

    def test_other_documents_keep_original_field_and_source_receipt(self):
        p={**PROJECT,"chatReceipts":{KEY:{"refs":[{"doc":"certificate","ref":"1"}]}}}
        q="А кем обеспечивалась поставка?"
        with patch("server.local_intent.available",return_value=True), \
             patch("server.local_intent.complete",return_value='{"topic":"same_source","mentions":[]}'):
            plan=chat_ai.plan(p,self.command(q,context=KEY))
        self.assertEqual(plan.query,q.rstrip("?")+" в этом документе?")
        self.assertEqual(plan.context,KEY)
        self.assertEqual(plan.route,"local-intent")

    def test_unknown_context_does_not_become_another_receipt(self):
        with patch("server.local_intent.available",return_value=True),              patch("server.local_intent.complete",side_effect=AssertionError("unknown receipt")):
            p=chat_ai.plan(PROJECT,self.command(context="a"*32))
        self.assertEqual(p.query,QUESTION)
        self.assertEqual(p.context,"a"*32)

    def test_general_query_retains_all_original_argument_text(self):
        q="Кто обеспечивал поставку для сборки узла ЛК-15?"
        p=dict(PROJECT,lastCommand={},chatReceipts={})
        span=[("Поставщик",0,23)]
        with patch("server.local_intent.available",return_value=True),              patch("server.semantic_lookup.wants_model",return_value=True),              patch("server.local_intent.propose",return_value=span):
            plan=chat_ai.plan(p,self.command(q))
        self.assertEqual(plan.query,q)
        self.assertEqual(plan.mentions,tuple(span))
        self.assertTrue(plan.attempted)

    def test_response_choice_cannot_change_number_or_sources(self):
        result={"result":{"kind":"answer","answer":"Срок 12 недель с момента подписания.","summary":"12 недель с момента подписания.","sources":[{"id":"source"}]}}
        original=json.loads(json.dumps(result))
        p=chat_ai.Plan(QUESTION,KEY,route="local-intent")
        with patch("server.local_intent.complete",return_value='{"choice":"complete","answer":"99 дней"}'):
            self.assertEqual(chat_ai.present(result,p),original)
        with patch("server.local_intent.complete",return_value='{"choice":"complete"}'):
            chat_ai.present(result,p)
        self.assertEqual(result["result"]["answer"],original["result"]["answer"])
        self.assertEqual(result["result"]["sources"],original["result"]["sources"])
        self.assertTrue(result["result"]["expanded"])
        self.assertEqual(result["result"]["aiRoute"],"local-intent+presentation")

class SyntheticHTTP(unittest.TestCase):
    setUp=varied.VariedContracts.setUp
    load=varied.VariedContracts.load

    def query(self,q,**kwargs):
        return self.c.post(self.p+"/command",json={"query":q,"automatic":True,"requestId":str(uuid4()),**kwargs}).raise_for_status().json()["result"]

    def test_actual_api_receipt_routes_local_model_to_same_contract(self):
        a=self.load("one.docx",word("Договор строительного подряда № КР-201",
             "Цена договора составляет 7 120 000 рублей.",
             "Срок выполнения работ составляет 12 календарных недель."))
        b=self.load("two.docx",word("Договор строительного подряда № КР-202",
             "Цена договора составляет 1 120 000 рублей.",
             "Срок выполнения работ составляет 36 календарных недель."))
        with patch.dict("os.environ",{"BIS_AUTO_LOCAL_AI":"1"}),              patch("server.local_intent.available",return_value=True),              patch("server.local_intent.complete",return_value='{"topic":"work_schedule","mentions":[]}') as model:
            first=self.query("Какая цена по договору № КР-201?")
            self.assertIn("7 120 000",first["answer"])
            self.assertTrue(first["context"])
            follow=self.query(QUESTION,context=first["context"])
        self.assertTrue(model.called)
        self.assertEqual(follow["aiRoute"],"local-intent")
        self.assertIn("12 календарных недель",follow["answer"])
        self.assertNotIn("36 календарных недель",follow["answer"])
        self.assertEqual({s["doc"] for s in follow["sources"]},{a["id"]})

if __name__=="__main__": unittest.main()
