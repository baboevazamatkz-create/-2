"""Unseen independent topics and adversarial model responses, no actual API."""
import json
import unittest
from unittest.mock import patch

from server import grounded_answer as g


def row(text,ref,doc="docA",version=1,revision="revA",**extra):
    return dict(text=text,ref=ref,doc=doc,revision=revision,version=version,
                name="hidden-in-prompt.docx",kind="contract",scope="project",**extra)


def group(*rows):
    return {"text":"\n".join(r["text"] for r in rows),"sources":list(rows)}


def proposal(*handles,status="answer",answer=None):
    return json.dumps({"status":status,"evidence":list(handles),
                       "answer":answer if answer is not None else "По документу: "+"\n".join("["+e+"]" for e in handles)},ensure_ascii=False)


class GroundedBoundary(unittest.TestCase):
    def setUp(self):
        self.first=group(
            row("2.3. Эксплуатация временного проезда разрешается","Стр. 4 · 17"),
            row("только при температуре не ниже −18 °C","Стр. 4 · 18"),
            row("и после письменного допуска технического надзора.","Стр. 4 · 19"),
        )
        self.second=group(
            row("Резервуар РС-502 промывают раствором концентрации 4,7 %.","Стр. 2 · 5",doc="docB",revision="revB"),
            row("Затем выполняют гидроиспытание в течение 13 минут.","Стр. 2 · 6",doc="docB",revision="revB"),
        )
        self.segments=g.prepare([self.first,self.second])

    def test_any_topic_multiple_rows_exact_numbers_negation_conditions(self):
        result=g.validate(self.segments,proposal("e1"))
        self.assertEqual(result["kind"],"answer")
        self.assertIn("−18 °C",result["answer"])
        self.assertIn("не ниже",result["answer"])
        self.assertIn("после письменного допуска",result["answer"])
        self.assertEqual(result["sources"],self.first["sources"])
        self.assertNotIn("4,7",result["answer"])

    def test_unrelated_document_topic_select_exact_other_source(self):
        result=g.validate(self.segments,proposal("e2"))
        self.assertIn("4,7 %",result["answer"])
        self.assertIn("13 минут",result["answer"])
        self.assertIn("РС-502",result["answer"])
        self.assertEqual({s["doc"] for s in result["sources"]},{"docB"})

    def test_cross_source_multi_evidence_preserves_order_and_all_rows(self):
        result=g.validate(self.segments,proposal("e2","e1",answer="Кратко: [e2]\nТакже: [e1]"))
        self.assertEqual(result["sources"],self.second["sources"]+self.first["sources"])
        self.assertLess(result["answer"].index("РС-502"),result["answer"].index("проезда"))

    def test_fabrication_or_changed_conditions_rejected(self):
        for answer in ("17 минут [e2]","Не требуется допуск: [e1]","[e1] — допускается до −28 °C",
                       "Заказчик: [e1]","[e1] [e1]","[e3]","[e1] [e2]","[e1] или [e1]",
                       "Да: [e1]","[e1] и подрядчик оплатит","[e1] # markdown"):
            with self.subTest(answer=answer):
                self.assertIsNone(g.validate(self.segments,proposal("e1",answer=answer)))

    def test_invalid_json_wrong_handle_duplicate_keys_or_arbitrary_action(self):
        for raw in ('{"status":"answer","evidence":["e1"],"answer":"[e1]","action":"send"}',
                    '{"status":"answer","status":"unclear","evidence":["e1"],"answer":"[e1]"}',
                    proposal("e3"),proposal("e1","e1"),
                    '{"status":"answer","evidence":[{"doc":"docA"}],"answer":"[e1]"}',
                    '{"status":"answer","evidence":["e1"],"answer":NaN}',""):
            self.assertIsNone(g.validate(self.segments,raw))

    def test_heading_only_and_cross_revision_rejected(self):
        bad=group(row("1. ПРЕДМЕТ ДОГОВОРА","p:1"))
        mixed=group(row("Проезд разрешён","p:2"),row("после допуска.","p:3",revision="revB"))
        altered={**self.first,"text":self.first["text"].replace("−18","−28")}
        self.assertEqual(g.prepare([bad,mixed,altered]),())

    def test_group_with_heading_and_numeric_cell_keeps_context(self):
        item=group(row("ТЕПЛОВЫЕ ИСПЫТАНИЯ","p:1"),
                   row("Количество циклов:","p:2"),row("5","p:3"))
        segments=g.prepare([item])
        result=g.validate(segments,proposal("e1"))
        self.assertIn("Количество циклов:\n5",result["answer"])
        self.assertEqual(len(result["sources"]),3)

    def test_ocr_provisional_and_unknown_never_promote(self):
        provisional=group(row("Отвод 75 мм","стр. 3 · 6",provisional=True,sourceStatus="review"))
        result=g.validate(g.prepare([provisional]),proposal("e1"))
        self.assertEqual(result["kind"],"clarify")
        self.assertIn("75 мм",result["answer"])
        self.assertIn("сверьте оригинал",result["answer"])
        self.assertIsNone(g.validate(self.segments,json.dumps({"status":"unclear","evidence":[],"answer":""})))
        uncertain=g.validate(self.segments,proposal("e2",status="unclear"))
        self.assertEqual(uncertain["kind"],"clarify")
        self.assertIn("Однозначный ответ не подтверждён",uncertain["answer"])

    def test_private_metadata_and_contacts_excluded_from_prompt(self):
        private=group(row("Телефон: +7 999 123 45 67","p:7"))
        segments=g.prepare([private,self.first])
        self.assertEqual(len(segments),1)
        prompt=g.prompt("Какова температура?",segments,context="прошлый запрос x@sample.test")
        self.assertNotIn("docA",prompt)
        self.assertNotIn("revA",prompt)
        self.assertNotIn("hidden-in-prompt",prompt)
        self.assertNotIn("x@sample.test",prompt)
        self.assertNotIn("999",prompt)
        self.assertIn("−18",prompt)

    def test_adapter_actual_local_boundary_and_fallback(self):
        with patch("server.local_intent.available",return_value=True), \
             patch("server.local_intent.complete",return_value=proposal("e2")) as model, \
             patch("server.local_intent.executed_model_name",return_value="test-local"):
            answer=g.propose("Как обслуживают резервуар перед использованием?",self.segments,context="предыдущий вопрос о выполнении работ")
        self.assertEqual(model.call_args.args[2],"grounded_answer")
        self.assertEqual(answer["model"],"test-local")
        self.assertEqual({s["doc"] for s in answer["sources"]},{"docB"})
        with patch("server.local_intent.available",return_value=False), \
             patch("server.local_intent.complete",side_effect=AssertionError("no model")):
            self.assertIsNone(g.propose("Как обслуживают резервуар?",self.segments))
        with patch("server.local_intent.available",return_value=True), \
             patch("server.local_intent.complete",side_effect=TimeoutError()):
            self.assertIsNone(g.propose("Как обслуживают резервуар?",self.segments))
        with patch("server.local_intent.complete",side_effect=AssertionError("mutation")):
            self.assertIsNone(g.propose("Удали документ",self.segments))


if __name__=="__main__":
    unittest.main()
