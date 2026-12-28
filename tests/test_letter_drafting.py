"""Independent substantive drafting holdouts with synthetic local document data."""

import io
import json
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from test_correspondence import stationery
from test_shared_library import project, session, snapshot, upload
from synthetic_model_diagnostics import synthetic_model_diagnostics

from server import letter_drafting as ld, local_intent


QUERY = (
    "Подготовь письмо заказчику с просьбой выделить помещение для хранения оборудования "
    "и согласовать режим доступа"
)
REQUESTS = [
    {"anchor": "выделить помещение для хранения оборудования",
     "sentence": "Просим выделить помещение для хранения оборудования."},
    {"anchor": "согласовать режим доступа",
     "sentence": "Просим согласовать режим доступа."},
]
QUOTE = "Для хранения оборудования необходимо выделить отдельное закрытое помещение."
SOURCE_QUERY = QUERY + " по регламенту"


class LetterDrafting(unittest.TestCase):
    def setUp(self):
        self.c = session()
        self.p = project(self.c, "Испытательная площадка")
        self.form = upload(
            self.c, self.p, "Рабочая форма.docx", stationery(), "organization", "company", "letter_form"
        )

    def toggle(self, enabled=True, live=False):
        def post():
            return self.c.post(self.p + "/local-planner", json={
                "enabled": enabled, "version": snapshot(self.c, self.p)["project"]["version"],
            }).raise_for_status()
        if live:
            return post()
        with patch.object(local_intent, "verify_installation", return_value=True):
            return post()

    def command(self, query=QUERY):
        return self.c.post(self.p + "/command", json={"query": query, "automatic": True})

    def draft(self, result):
        value = result.raise_for_status().json()
        self.assertEqual(value["result"]["intent"], "correspondence", value["result"])
        key = value["result"]["draft"]
        return next(d for d in value["project"]["drafts"] if d["id"] == key)

    def fake(self, prompt, schema, mode):
        self.assertEqual(mode, "drafting")
        value = json.loads(prompt)
        self.assertNotIn("PRIVATE-CANARY", prompt)
        self.assertNotIn(self.form["id"], prompt)
        selected = [item["handle"] for item in value["excerpts"] if item["excerpt"] == QUOTE]
        return json.dumps({"requests": REQUESTS, "statements": [], "evidence": selected}, ensure_ascii=False)

    def test_open_requests_validator_rejects_facts_new_words_and_negation_drop(self):
        result = ld.validate(QUERY, [], json.dumps({
            "requests": REQUESTS, "statements": [], "evidence": []
        }))
        self.assertEqual(result["requests"], [v["sentence"] for v in REQUESTS])
        for sentence in (
            "Просим выделить помещение поскольку оборудование уже поставлено.",
            "Просим выделить помещение площадью 1000.",
            "Просим перечислить деньги.",
            "Работы завершены.",
        ):
            self.assertIsNone(ld.validate(QUERY, [], json.dumps({
                "requests": [{"anchor": REQUESTS[0]["anchor"], "sentence": sentence}],
                "statements": [], "evidence": []
            })), sentence)
        self.assertIsNone(ld.validate(
            "Подготовь письмо с просьбой не запускать установку", [], json.dumps({
                "requests": [{"anchor": "запускать установку", "sentence": "Просим запускать установку."}],
                "statements": [], "evidence": []
            })
        ))
        self.assertIsNone(ld.validate(QUERY, [], '{"requests":[],"statements":[],"evidence":[],"extra":"fake"}'))
        self.assertIsNone(ld.validate(QUERY, [], '{"requests":[],"requests":[],"statements":[],"evidence":[]}'))
        self.assertIsNone(ld.validate(QUERY, [], json.dumps({
            "requests": REQUESTS, "statements": [], "evidence": ["e99"]
        })))

    def test_opt_in_and_substantive_draft_word_not_replaced_or_confirmed(self):
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=AssertionError("disabled")
        ):
            initial = self.draft(self.command())
        self.assertFalse(initial["correspondenceText"])
        self.toggle()
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=self.fake
        ):
            d = self.draft(self.command())
        self.assertEqual(d["activeTemplate"], self.form["id"])
        self.assertIn("Просим выделить помещение", d["correspondenceText"])
        self.assertIn("Просим согласовать режим доступа", d["correspondenceText"])
        self.assertTrue(d["autoDraft"])
        self.assertTrue(d["artifact"], d["warnings"])
        raw = self.c.get(self.p + "/orders/" + d["id"] + "/word").raise_for_status().content
        text = "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)
        self.assertIn("автоматически предложен локальной моделью", text)
        self.assertIn("не подписано", text)
        self.assertIn("Просим согласовать режим доступа.", text)
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=AssertionError("must not overwrite")
        ):
            repeated = self.draft(self.command())
        self.assertEqual(repeated["correspondenceText"], d["correspondenceText"])

    def test_sources_exact_current_and_revocation_blocks_word_zip(self):
        confirmed = upload(
            self.c, self.p, "Правила хранения.txt", QUOTE.encode(), "knowledge", "rules", "standard"
        )
        upload(self.c, self.p, "Непроверенное.txt",
               "Хранение оборудования PRIVATE-CANARY-918.".encode(),
               "knowledge", "rules", "standard", confirm=False)
        neighbor = project(self.c, "Другой объект")
        upload(self.c, neighbor, "Чужой.txt",
               "Хранение оборудования PRIVATE-CANARY-874.".encode(),
               "knowledge", "rules", "standard")
        self.toggle()
        with patch.object(local_intent, "verify_installation", return_value=True):
            self.c.post(self.p + "/local-excerpts", json={
                "enabled": True, "version": snapshot(self.c,self.p)["project"]["version"],
            }).raise_for_status()
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=self.fake
        ):
            d = self.draft(self.command(SOURCE_QUERY))
        self.assertEqual(d["autoDraft"]["sources"][0]["doc"], confirmed["id"])
        self.assertIn(QUOTE, d["correspondenceText"])
        self.assertNotIn("PRIVATE-CANARY", d["correspondenceText"])
        url = self.p + "/orders/" + d["id"]
        response = self.c.get(url + "/package").raise_for_status()
        with ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertFalse(manifest["sources"][confirmed["id"]]["originalIncluded"])
            self.assertEqual(manifest["sources"][confirmed["id"]]["quotedExcerpts"][0]["text"], QUOTE)
        edited = self.c.post(self.p + "/orders", params={"key":d["id"], "version":snapshot(self.c,self.p)["project"]["version"]}, json={
            "type":"correspondence", "query":d["query"], "template":d["template"],
            "templateRevision":d["templateRevision"], "block":d["block"], "organization":d["organization"],
            "partial":True, "correspondenceText":d["correspondenceText"]+"\nПросим также сообщить порядок доступа.",
        }).raise_for_status().json()["project"]["drafts"][0]
        self.assertTrue(edited["autoDraft"]["edited"])
        self.assertEqual(edited["autoDraft"]["sources"],d["autoDraft"]["sources"])
        self.assertTrue(edited["artifact"],edited["warnings"])
        reviewed = self.c.get(self.p + "/docs/" + confirmed["id"]).raise_for_status().json()
        self.c.post(self.p + "/docs/" + confirmed["id"] + "/review", json={
            "version": reviewed["revision"], "status": "rejected", "facts": [],
        }).raise_for_status()
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.c.get(url + "/package").status_code, 409)
        stale=next(x for x in snapshot(self.c,self.p)["project"]["drafts"] if x["id"]==d["id"])
        self.assertTrue(stale["autoDraftInvalid"])
        self.assertFalse(stale["correspondenceText"])
        self.assertNotIn(QUOTE,json.dumps(stale,ensure_ascii=False))

    def test_bad_or_cancelled_model_leaves_manual_blank_no_artifact(self):
        self.toggle()
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", return_value=""
        ):
            d = self.draft(self.command())
        self.assertFalse(d["correspondenceText"])
        self.assertFalse(d["artifact"])
        self.assertFalse(d.get("autoDraft"))

    def test_disable_during_inference_cancels_stale_proposal(self):
        self.toggle()
        def disable(*args):
            self.toggle(False)
            return self.fake(*args)
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=disable
        ):
            response = self.command()
        self.assertEqual(response.status_code, 409)
        self.assertFalse(snapshot(self.c,self.p)["project"]["drafts"])

    def actual_draft(self, query):
        started=time.monotonic()
        original = local_intent.complete
        calls = []
        def capture(prompt, schema, mode):
            raw = original(prompt, schema, mode)
            calls.append((mode,raw[:4000]))
            return raw
        with patch.object(local_intent,"complete",side_effect=capture):
            result=self.draft(self.command(query))
        print(f"Actual synthetic drafting HTTP elapsed: {time.monotonic()-started:.1f}s",flush=True)
        if not result.get("autoDraft"):
            print("Synthetic drafting model outputs:",repr(calls),flush=True)
        return result

    @unittest.skipUnless(local_intent.available(), "Pinned local Qwen not installed")
    @synthetic_model_diagnostics
    def test_actual_local_model_novel_multiclause_request(self):
        self.toggle(live=True)
        d = self.actual_draft(QUERY)
        self.assertTrue(d.get("autoDraft"), d)
        self.assertIn("помещени", d["correspondenceText"])
        self.assertIn("доступ", d["correspondenceText"])
        self.assertFalse(d["autoDraft"]["omittedTerms"])
        self.assertEqual(d["activeTemplate"],self.form["id"])
        self.assertTrue(d["artifact"], d["warnings"])
        raw=self.c.get(self.p+"/orders/"+d["id"]+"/word").raise_for_status().content
        self.assertIn("Просим выделить помещение", "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs))

    @unittest.skipUnless(local_intent.available(), "Pinned local Qwen not installed")
    @synthetic_model_diagnostics
    def test_actual_local_model_supplier_request(self):
        from test_letter_sample import letter, OLD_SIGNATURE, LOGO
        self.p=project(self.c,"Проверка реквизитов образца")
        originals={}
        for number,(name,marker) in enumerate((("Старый Иванов","КАНАРЕЙКА-А"),("Старый Сидоров","КАНАРЕЙКА-Б")),1):
            original=letter(name,marker,anchored=True)
            old=upload(self.c,self.p,f"Пример-{number}.docx",original,
                       "organization","company","other",confirm=False)
            originals[old["id"]]=original
        self.toggle(live=True)
        d = self.actual_draft(
            "Подготовь письмо поставщику с просьбой предоставить паспорт вентилятора и уточнить размер упаковки"
        )
        self.assertTrue(d.get("autoDraft"), d)
        self.assertIn("паспорт", d["correspondenceText"])
        self.assertIn("упаков", d["correspondenceText"])
        self.assertFalse(d["autoDraft"]["omittedTerms"])
        self.assertIn(d["activeTemplate"], originals)
        self.assertTrue(d["artifact"], d["warnings"])
        raw=self.c.get(self.p+"/orders/"+d["id"]+"/word").raise_for_status().content
        with ZipFile(io.BytesIO(raw)) as archive:
            xml=" ".join(archive.read(n).decode() for n in archive.namelist() if n.endswith(".xml"))
            self.assertIn("паспорт",xml)
            self.assertIn("упаков",xml)
            for old in ("КАНАРЕЙКА-А","КАНАРЕЙКА-Б","Иванов","Сидоров","СТАРАЯ ПОДПИСЬ"):
                self.assertNotIn(old,xml)
            images=[archive.read(n) for n in archive.namelist() if n.startswith("word/media/")]
            self.assertIn(LOGO,images)
            self.assertNotIn(OLD_SIGNATURE,images)
        key=d["activeTemplate"]
        url=self.p+"/orders/"+d["id"]
        self.assertEqual(self.c.get(self.p+"/docs/"+key+"/file").raise_for_status().content,originals[key])
        from hashlib import sha256
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as package:
            self.assertEqual(package.read("draft.docx"),raw)
            manifest=json.loads(package.read("manifest.json"))
            self.assertTrue(manifest["sources"][key]["derivedLayout"])
            self.assertFalse(manifest["sources"][key]["originalIncluded"])
            self.assertEqual(manifest["sources"][key]["sha256"],sha256(originals[key]).hexdigest())
            self.assertFalse(any(n.startswith("sources/") for n in package.namelist()))
            metadata=package.read("manifest.json").decode()+package.read("index.html").decode()
            for old in ("КАНАРЕЙКА-А","КАНАРЕЙКА-Б","Иванов","Сидоров","СТАРАЯ ПОДПИСЬ"):
                self.assertNotIn(old,metadata)

    def test_nominal_generic_topics_neutral_even_malformed_or_incomplete_model(self):
        self.toggle()
        examples = [
            ("Составь письмо о приостановлении работ", "о приостановлении работ", "not JSON"),
            ("Подготовь письмо заказчику о прекращении работ", "о прекращении работ", ""),
            ("Составь письмо о переносе сроков", "о переносе сроков", '{"requests":[],"statements":[],"evidence":[]}'),
            ("Подготовь письмо поставщику по вопросу санитарной очистки территории", "по вопросу санитарной очистки территории", "invalid"),
        ]
        for query, topic, raw in examples:
            with self.subTest(query=query), patch.object(local_intent,"available",return_value=True), patch.object(
                local_intent,"complete",return_value=raw
            ):
                d=self.draft(self.command(query))
                self.assertEqual(d["autoDraft"]["method"],ld.NEUTRAL_METHOD)
                self.assertTrue(d["autoDraft"]["neutral"])
                self.assertIn(topic,d["correspondenceText"])
                self.assertNotIn("Работы прекращены",d["correspondenceText"])
                self.assertNotIn("Просим прекратить",d["correspondenceText"])
                self.assertTrue(d["artifact"],d["warnings"])

    def test_nominal_opt_in_empty_candidates_skips_worker_word_and_zip(self):
        self.toggle()
        query = "Подготовь письмо поставщику по вопросу проверочной маркировки оборудования"
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=AssertionError("no useful inference")
        ) as complete:
            draft = self.draft(self.command(query))
            complete.assert_not_called()
        self.assertEqual(draft["autoDraft"]["method"], ld.NEUTRAL_METHOD)
        self.assertEqual(draft["autoDraft"]["sources"], [])
        body = "\n\n".join(ld.neutral_plan(query)["requests"])
        self.assertEqual(draft["correspondenceText"], body)
        url = self.p + "/orders/" + draft["id"]
        word = self.c.get(url + "/word").raise_for_status().content
        text = "\n".join(p.text for p in Document(io.BytesIO(word)).paragraphs)
        for sentence in ld.neutral_plan(query)["requests"]:
            self.assertIn(sentence, text)
        with ZipFile(io.BytesIO(self.c.get(url + "/package").raise_for_status().content)) as z:
            self.assertEqual(z.read("draft.docx"), word)
        # A permitted nonempty candidate list must still reach the model so
        # its exact selection is not discarded in favor of an empty plan.
        from types import SimpleNamespace
        item = SimpleNamespace(text=QUOTE)
        with patch.object(local_intent, "complete", return_value="invalid") as complete:
            self.assertEqual(ld.propose(query, [item]), ld.neutral_plan(query))
            complete.assert_called_once()
            self.assertIn(QUOTE, complete.call_args.args[0])

    def test_nominal_does_not_fallback_to_unverified_factual_notice(self):
        query="Подготовь письмо о том что работы прекращены"
        self.assertFalse(ld.nominal_topic(query))
        self.toggle()
        with patch.object(local_intent,"available",return_value=True), patch.object(
            local_intent,"complete",return_value=""
        ):
            d=self.draft(self.command(query))
        self.assertFalse(d["correspondenceText"])
        self.assertFalse(d["artifact"])

    def test_source_excerpt_permission_is_separate(self):
        upload(self.c,self.p,"Правила хранения.txt",QUOTE.encode(),"knowledge","rules","standard")
        self.toggle()
        def no_excerpts(prompt,schema,mode):
            self.assertEqual(json.loads(prompt)["excerpts"],[])
            self.assertNotIn(QUOTE,prompt)
            return self.fake(prompt,schema,mode)
        with patch.object(local_intent,"available",return_value=True),patch.object(
            local_intent,"complete",side_effect=no_excerpts
        ):
            d=self.draft(self.command(SOURCE_QUERY))
        self.assertFalse(d["autoDraft"]["sources"])
        self.assertNotIn(QUOTE,d["correspondenceText"])

    def test_no_actual_form_never_runs_drafting(self):
        self.p=project(self.c,"Отдельная пустая площадка")
        self.toggle()
        with patch.object(local_intent,"available",return_value=True),patch.object(
            local_intent,"complete",side_effect=AssertionError("missing stationery")
        ):
            value=self.command().raise_for_status().json()
        self.assertIsNone(value["result"]["draft"])
        self.assertFalse(value["project"]["drafts"])

    def test_nominal_without_local_qwen_uses_explicit_neutral_draft(self):
        with patch.object(local_intent,"available",return_value=False),patch.object(
            local_intent,"complete",side_effect=AssertionError("model absent")
        ):
            d=self.draft(self.command("Составь письмо о прекращении работ"))
        self.assertTrue(d["artifact"], d["warnings"])
        self.assertEqual(d["autoDraft"]["method"],ld.NEUTRAL_METHOD)
        self.assertIn("о прекращении работ",d["correspondenceText"])
        self.assertNotIn("Просим прекратить",d["correspondenceText"])

    def test_model_omits_part_of_request_warns_about_completeness(self):
        self.toggle()
        with patch.object(local_intent,"available",return_value=True),patch.object(
            local_intent,"complete",return_value=json.dumps({"requests":REQUESTS[:1],"statements":[],"evidence":[]})
        ):
            d=self.draft(self.command())
        self.assertIn("согласовать",d["autoDraft"]["omittedTerms"])
        self.assertTrue(any("не войти" in w for w in d["warnings"]))

    def test_real_model_style_harmless_formatting_and_duplicate_not_hallucinated_fact(self):
        value=ld.validate(QUERY,[],json.dumps({
            "requests":[{"anchor":"заказчику с просьбой выделить помещение для хранения оборудования и согласовать режим доступа",
                         "sentence":"Просим выделить помещение для хранения оборудования и согласовать режим доступа"}],
            "statements":["Просим выделить помещение для хранения оборудования и согласовать режим доступа"],"evidence":[],
        }))
        self.assertTrue(value)
        self.assertEqual(value["statements"],[])
        self.assertTrue(value["requests"][0].endswith("."))
        supplier="Подготовь письмо поставщику с просьбой предоставить паспорт вентилятора и уточнить размер упаковки"
        value=ld.validate(supplier,[],json.dumps({
             "requests":[{"anchor":"поставщику с просьбой предоставить паспорт вентилятора","sentence":"Просим поставщика предоставить паспорт вентилятора"},
                         {"anchor":"поставщику с просьбой уточнить размер упаковки","sentence":"Просим поставщика уточнить размер упаковки"}],
             "statements":[],"evidence":[]}))
        self.assertEqual(value["requests"],["Просим предоставить паспорт вентилятора.","Просим уточнить размер упаковки."])
        self.assertIsNone(ld.validate(supplier,[],json.dumps({
             "requests":[{"anchor":"поставщику с просьбой предоставить паспорт вентилятора","sentence":"Просим поставщика предоставить паспорт вентилятора"}],
             "statements":["Оборудование уже доставлено"],"evidence":[]})))
