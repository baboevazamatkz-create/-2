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
        value = json.loads(prompt)
        self.assertNotIn("PRIVATE-CANARY", prompt)
        self.assertNotIn(self.form["id"], prompt)
        selected = [item["handle"] for item in value["excerpts"] if item["excerpt"] == QUOTE]
        if mode == "drafting_compact":
            ids = {item["id"] for item in value["layouts"]}
            return json.dumps({"layout": "separate" if "separate" in ids else "one", "evidence": selected})
        self.assertEqual(mode, "drafting")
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
        self.assertEqual(initial["autoDraft"]["method"], ld.LITERAL_METHOD)
        self.assertEqual(initial["correspondenceText"], "Просим выделить помещение для хранения оборудования и согласовать режим доступа.")
        self.toggle()
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=AssertionError("must not overwrite literal body")
        ):
            same = self.draft(self.command())
        self.assertEqual(same["id"], initial["id"])
        self.assertEqual(same["correspondenceText"], initial["correspondenceText"])
        # A new project and new draft in the opted-in flow should not spend
        # a model invocation just to format a complete exact request.
        self.p = project(self.c, "Проверка независимого модельного черновика")
        self.form = upload(self.c, self.p, "Форма.docx", stationery(), "organization", "company", "letter_form")
        self.toggle()
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=AssertionError("complete exact request")
        ) as complete:
            d = self.draft(self.command())
        complete.assert_not_called()
        self.assertEqual(d["activeTemplate"], self.form["id"])
        self.assertEqual(d["autoDraft"]["method"], ld.LITERAL_METHOD)
        self.assertEqual(d["autoDraft"]["literalLayout"], "separate")
        self.assertIn("Просим выделить помещение", d["correspondenceText"])
        self.assertIn("Просим согласовать режим доступа", d["correspondenceText"])
        self.assertTrue(d["autoDraft"])
        self.assertTrue(d["artifact"], d["warnings"])
        raw = self.c.get(self.p + "/orders/" + d["id"] + "/word").raise_for_status().content
        text = "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)
        self.assertIn("дословной просьбы пользователя", text)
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
        self.assertEqual(d["autoDraft"]["provenance"], "local_model")
        self.assertIn("локальной моделью", d["fields"]["Текст письма"]["ref"])
        self.assertNotIn("внешней моделью", d["body"])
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
        self.assertEqual(edited["autoDraft"]["provenance"], "edited")
        self.assertIn("изменён пользователем", edited["fields"]["Текст письма"]["ref"])
        self.assertNotIn("предложен локальной моделью", " ".join(edited["warnings"]))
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
        query = "Подготовь письмо заказчику с просьбой согласовать график, поскольку работы уже завершены"
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", return_value=""
        ):
            d = self.draft(self.command(query))
        self.assertFalse(d["correspondenceText"])
        self.assertFalse(d["artifact"])
        self.assertFalse(d.get("autoDraft"))

    def test_literal_unseen_multiclause_without_model_actual_word_zip(self):
        examples = [
            ("Подготовь письмо проектировщику с просьбой согласовать размещение временного склада и предоставить схему подъездных путей",
             "Просим согласовать размещение временного склада и предоставить схему подъездных путей."),
            ("Составь письмо исполнителю с просьбой не закрывать люк, а также выдать ключи от щитовой",
             "Просим не закрывать люк, а также выдать ключи от щитовой."),
            ("Напиши письмо поставщику просим вас представить паспорт вентилятора и уточнить размер упаковки.",
             "Просим представить паспорт вентилятора и уточнить размер упаковки."),
        ]
        original = self.c.get(self.p + "/docs/" + self.form["id"] + "/file").raise_for_status().content
        for query, expected in examples:
            with self.subTest(query=query), patch.object(local_intent, "available", return_value=False), patch.object(
                local_intent, "complete", side_effect=AssertionError("model unavailable")
            ):
                d = self.draft(self.command(query))
                self.assertEqual(d["correspondenceText"], expected)
                self.assertEqual(d["activeTemplate"], self.form["id"])
                self.assertEqual(d["fields"]["Текст письма"]["doc"], "request")
                self.assertIsNone(d["fields"]["Подписант"])
                self.assertEqual(d["autoDraft"]["method"], ld.LITERAL_METHOD)
                self.assertTrue(d["autoDraft"]["literal"])
                self.assertFalse(d["autoDraft"]["neutral"])
                self.assertFalse(d["autoDraft"]["sources"])
                self.assertFalse(d["autoDraft"]["omittedTerms"])
                self.assertTrue(d["artifact"], d["warnings"])
                self.assertTrue(any("дословной просьбы" in w for w in d["warnings"]))
                url = self.p + "/orders/" + d["id"]
                raw = self.c.get(url + "/word").raise_for_status().content
                word = Document(io.BytesIO(raw))
                text = "\n".join(p.text for p in word.paragraphs)
                self.assertIn(expected, text)
                self.assertIn("дословной просьбы пользователя", text)
                self.assertNotIn("предложен локальной моделью", text)
                self.assertIn("не подписано", text)
                self.assertNotIn("⟦Подписант⟧", text)
                self.assertIn("СИНТЕТИКА-42", word.sections[0].header.paragraphs[0].text)
                self.assertEqual(word.tables[0].cell(0, 0).text, "Уникальный элемент формы")
                with ZipFile(io.BytesIO(self.c.get(url + "/package").raise_for_status().content)) as package:
                    self.assertEqual(package.read("draft.docx"), raw)
                    manifest = json.loads(package.read("manifest.json"))
                    self.assertIn("дословной просьбы", manifest["fields"]["Текст письма"]["ref"])
                    self.assertEqual(manifest["fields"]["Текст письма"]["doc"], "request")
                    self.assertIsNone(manifest["fields"]["Подписант"])
                self.assertEqual(self.c.get(url + "/word").raise_for_status().content, raw)
        self.assertEqual(self.c.get(self.p + "/docs/" + self.form["id"] + "/file").raise_for_status().content, original)

    def test_literal_preserves_edits_and_revoked_template_blocks_word(self):
        query = "Подготовь письмо заказчику с просьбой подтвердить перечень помещений и уточнить схему прохода"
        with patch.object(local_intent, "available", return_value=False):
            d = self.draft(self.command(query))
        self.assertTrue(d["autoDraft"]["literal"])
        old_body = d["correspondenceText"]
        url = self.p + "/orders/" + d["id"]
        modified = old_body + "\nПросим предоставить письменный ответ."
        response = self.c.post(self.p + "/orders", params={
            "key": d["id"], "version": snapshot(self.c, self.p)["project"]["version"]
        }, json={
            "type": "correspondence", "query": d["query"], "template": d["template"],
            "templateRevision": d["templateRevision"], "block": d["block"],
            "organization": d["organization"], "partial": True,
            "correspondenceText": modified
        }).raise_for_status().json()
        edited = next(o for o in response["project"]["drafts"] if o["id"] == d["id"])
        self.assertTrue(edited["autoDraft"]["edited"])
        self.assertEqual(edited["correspondenceText"], modified)
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=AssertionError("edited user text")
        ):
            repeated = self.draft(self.command(query))
        self.assertEqual(repeated["correspondenceText"], modified)
        self.c.get(url + "/word").raise_for_status()
        reviewed = self.c.get(self.p + "/docs/" + self.form["id"]).raise_for_status().json()
        self.c.post(self.p + "/docs/" + self.form["id"] + "/review", json={
            "version": reviewed["revision"], "status": "rejected", "facts": [],
        }).raise_for_status()
        self.assertEqual(self.c.get(url + "/word").status_code, 409)
        self.assertEqual(self.c.get(url + "/package").status_code, 409)

    def test_invalid_model_falls_back_to_literal_and_no_source_claim(self):
        self.toggle()
        query = "Подготовь письмо подрядчику с просьбой представить график испытаний и уточнить порядок доступа к оборудованию"
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", return_value='{"requests":[],"statements":[],"evidence":[]}'
        ) as complete:
            d = self.draft(self.command(query))
        complete.assert_not_called()
        self.assertEqual(d["autoDraft"]["method"], ld.LITERAL_METHOD)
        self.assertEqual(d["correspondenceText"], "Просим представить график испытаний.\n\nПросим уточнить порядок доступа к оборудованию.")
        self.assertFalse(d["autoDraft"]["sources"])
        self.assertTrue(d["artifact"], d["warnings"])
        # Do not leave out a requested source basis while pretending the
        # deterministic language supplied it.
        with patch.object(local_intent, "available", return_value=True), patch.object(local_intent, "complete", return_value=""):
            basis = self.draft(self.command(query + " по регламенту"))
        self.assertFalse(basis["correspondenceText"])
        self.assertFalse(basis["artifact"])

    def test_literal_rejects_ambiguous_or_unverified_full_tail(self):
        examples = [
            "Составь письмо заказчику с просьбой согласовать график, поскольку уже закупили материалы",
            "Составь письмо заказчику не с просьбой запускать установку",
            "Составь письмо заказчику с просьбой не запускать установку. Работы завершены",
            "Составь письмо заказчику с просьбой передать документы если разрешит начальник",
            "Составь письмо заказчику с просьбой уточнить дату по договору",
            "Составь письмо заказчику с просьбой согласовать график и что работы завершены",
            "Составь письмо заказчику с просьбой согласовать график и работы завершены",
            "Составь письмо заказчику с просьбой согласовать график и договор подписан",
            "Составь письмо заказчику с просьбой согласовать график и подписант Иванов",
            "Составь письмо заказчику с просьбой согласовать график и сообщить дату 12.12.2026",
            "Составь письмо заказчику с просьбой принять {{Подписант}}",
            "Составь письмо заказчику с просьбой согласовать график, а не передавать ключи",
            "Составь письмо заказчику о том что работы прекращены",
            "Составь письмо заказчику с просьбой представить график «из базы»",
        ]
        for query in examples:
            with self.subTest(query=query):
                self.assertIsNone(ld.literal_plan(query))
        self.assertEqual(ld.literal_plan(
            "Подготовь письмо с просьбой не запускать установку и передать акт осмотра"
        )["requests"], ["Просим не запускать установку и передать акт осмотра."])
        # Manual mode still opens the actual form without drafting text.
        query = "Составь письмо заказчику с просьбой согласовать график"
        with patch.object(local_intent, "available", return_value=False), patch.object(
            local_intent, "complete", side_effect=AssertionError("manual")
        ):
            d = self.draft(self.c.post(self.p + "/command", json={"query": query, "automatic": False}))
        self.assertFalse(d["correspondenceText"])
        self.assertFalse(d["artifact"])

    def test_disable_during_inference_cancels_stale_proposal(self):
        self.toggle()
        def disable(*args):
            self.toggle(False)
            return self.fake(*args)
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=disable
        ):
            response = self.command(SOURCE_QUERY)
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
        d1=upload(self.c,self.p,"Правила хранения.txt",QUOTE.encode(),"knowledge","rules","standard")
        self.toggle(live=True)
        self.c.post(self.p+"/local-excerpts",json={"enabled":True,
            "version":snapshot(self.c,self.p)["project"]["version"]}).raise_for_status()
        d = self.actual_draft(SOURCE_QUERY)
        self.assertTrue(d.get("autoDraft"), d)
        self.assertEqual([item["doc"] for item in d["autoDraft"]["sources"]],[d1["id"]])
        self.assertEqual(d["autoDraft"]["method"], ld.COMPACT_METHOD, "A literal fallback is not a live-model pass")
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
        d1=upload(self.c,self.p,"Правила комплектности.txt",
            "Паспорт вентилятора передают с оборудованием.".encode(),"knowledge","rules","standard")
        self.toggle(live=True)
        self.c.post(self.p+"/local-excerpts",json={"enabled":True,
            "version":snapshot(self.c,self.p)["project"]["version"]}).raise_for_status()
        d = self.actual_draft(
            "Подготовь письмо поставщику с просьбой предоставить паспорт вентилятора и уточнить размер упаковки по регламенту"
        )
        self.assertTrue(d.get("autoDraft"), d)
        self.assertEqual([item["doc"] for item in d["autoDraft"]["sources"]],[d1["id"]])
        self.assertEqual(d["autoDraft"]["method"], ld.COMPACT_METHOD, "A literal fallback is not a live-model pass")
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

    def test_compact_rejects_partial_model_output_and_keeps_complete_request(self):
        self.toggle()
        with patch.object(local_intent,"available",return_value=True), patch.object(
            local_intent,"complete",return_value=json.dumps({"requests":REQUESTS[:1],"statements":[],"evidence":[]})
        ):
            d=self.draft(self.command())
        self.assertEqual(d["autoDraft"]["method"],ld.LITERAL_METHOD)
        self.assertFalse(d["autoDraft"]["omittedTerms"])
        self.assertIn("выделить помещение",d["correspondenceText"])
        self.assertIn("согласовать режим",d["correspondenceText"])
        # The old general planner still warns where its valid partial output
        # does not cover the whole user instruction.
        partial=ld.validate(QUERY,[],json.dumps({"requests":REQUESTS[:1],"statements":[],"evidence":[]}))
        self.assertIn("согласовать",ld.omitted_terms(QUERY,partial["requests"]))

    def test_compact_full_body_two_independent_sources_and_no_invented_word(self):
        query=("Подготовь письмо подрядчику с просьбой проверить герметичность соединений "
               "и предоставить схему дренажа по регламенту")
        first="Перед испытанием требуется проверка герметичности соединений."
        second="Для согласования нужна схема дренажа с обозначением места отвода воды."
        d1=upload(self.c,self.p,"Регламент испытаний.txt",first.encode(),"knowledge","rules","standard")
        d2=upload(self.c,self.p,"Порядок согласования.txt",second.encode(),"knowledge","rules","standard")
        self.toggle()
        with patch.object(local_intent,"verify_installation",return_value=True):
            self.c.post(self.p+"/local-excerpts",json={"enabled":True,
                "version":snapshot(self.c,self.p)["project"]["version"]}).raise_for_status()
        started=time.monotonic()
        with patch.object(local_intent,"available",return_value=True),patch.object(
            local_intent,"complete",side_effect=AssertionError("exact independent anchors need no model")
        ) as complete:
            d=self.draft(self.command(query))
        complete.assert_not_called()
        print(f"Exact two-source grounded API elapsed: {time.monotonic()-started:.2f}s",flush=True)
        self.assertEqual(d["autoDraft"]["method"],ld.GROUNDED_METHOD)
        self.assertEqual(d["autoDraft"]["provenance"], "grounded")
        self.assertTrue(d["autoDraft"]["grounded"])
        self.assertEqual({item["doc"] for item in d["autoDraft"]["sources"]},{d1["id"],d2["id"]})
        self.assertFalse(d["autoDraft"]["omittedTerms"])
        self.assertIn("Просим проверить герметичность соединений.",d["correspondenceText"])
        self.assertIn("Просим предоставить схему дренажа по регламенту.",d["correspondenceText"])
        for item in (first,second):
            self.assertIn(item,d["correspondenceText"])
        self.assertIsNone(d["fields"]["Подписант"])
        url=self.p+"/orders/"+d["id"]
        raw=self.c.get(url+"/word").raise_for_status().content
        self.assertIn("из точных просьб и найденных выдержек",d["fields"]["Текст письма"]["ref"])
        self.assertNotIn("локальной моделью",d["fields"]["Текст письма"]["ref"])
        with ZipFile(io.BytesIO(self.c.get(url+"/package").raise_for_status().content)) as archive:
            manifest=json.loads(archive.read("manifest.json"))
            self.assertEqual(archive.read("draft.docx"),raw)
            for doc,quote in ((d1,first),(d2,second)):
                self.assertEqual(manifest["sources"][doc["id"]]["quotedExcerpts"][0]["text"],quote)
                self.assertFalse(manifest["sources"][doc["id"]]["originalIncluded"])
        layouts=ld.compact_layouts(query)
        for invalid in ('{"layout":"separate","evidence":["e1","e2"],"text":"Работы завершены"}',
                        '{"layout":"invented","evidence":[]}',
                        '{"layout":"one","layout":"separate","evidence":[]}',
                        '{"layout":"one","evidence":["e99"]}'):
            self.assertIsNone(ld.validate_compact(query,layouts,[],invalid))

    def test_grounded_ambiguous_sources_do_not_claim_automatic_choice(self):
        from server.excerpt_intent import Candidate
        query=("Составь письмо поставщику с просьбой проверить сварные соединения "
               "и предоставить паспорт вентилятора по регламенту")
        texts=["Сварные соединения проверяют перед монтажом.",
               "Проверяются сварные соединения перед испытанием.",
               "Паспорт вентилятора передают с оборудованием."]
        items=[Candidate(str(i),"rev","digest","Строка 1",t,ld.digest(t))
               for i,t in enumerate(texts,1)]
        layouts=ld.compact_layouts(query)
        self.assertIsNone(ld.grounded_plan(query,layouts,items))
        # The model may pick an authorized quote, but cannot turn it into
        # a factual assertion or drop any part of the request.
        with patch.object(local_intent,"complete",return_value='{"layout":"separate","evidence":["e2","e3"]}') as model:
            d=ld.propose(query,items)
        self.assertEqual(model.call_args.args[2],"drafting_compact")
        self.assertEqual(d["method"],ld.COMPACT_METHOD)
        self.assertEqual(d["requests"],layouts["separate"])
        self.assertEqual([x["text"] for x in d["sources"]],texts[1:])
        with patch.object(local_intent,"complete",return_value=""):
            self.assertIsNone(ld.propose(query,items))

    def test_compact_preserves_negation_or_ambiguous_scope_and_new_explicit_frame(self):
        for q in (
            "Составь письмо исполнителю с просьбой не закрывать люк, а также выдать ключи от щитовой",
            "Составь письмо с просьбой выделить проход или согласовать новый маршрут",
        ):
            self.assertEqual(list(ld.compact_layouts(q)),["one"])
        q="Напиши письмо поставщику, попроси подготовить паспорт насоса"
        self.assertEqual(ld.literal_plan(q)["requests"],["Просим подготовить паспорт насоса."])
        with patch.object(local_intent,"complete",side_effect=AssertionError("no extra decision possible")):
            self.assertEqual(ld.propose(q,[]),ld.literal_plan(q))
        for q in ("Составь письмо с просьбой представить план поскольку монтаж завершён",
                  "Подготовь письмо с просьбой заказать материал если согласован объём"):
            self.assertFalse(ld.compact_layouts(q))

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

class GroundedPureHoldouts(unittest.TestCase):
    def test_other_domains_two_sources_and_fast_no_worker(self):
        from server.excerpt_intent import Candidate
        examples = [
            ("Подготовь письмо исполнителю с просьбой проверить плотность закрытия ворот и предоставить схему вентиляции по регламенту",
             "Плотность закрытия ворот необходимо проверять перед вводом.",
             "Схема вентиляции требуется для согласования."),
            ("Составь письмо подрядчику с просьбой проверить крепление кабельного лотка и уточнить длину монтажного канала по документам",
             "Крепление кабельного лотка выполняют по монтажной схеме.",
             "Длина монтажного канала определяется по плану трассы."),
        ]
        for query,one,two in examples:
            with self.subTest(query=query):
                texts=[one,two,"Цвет фасадной отделки следует согласовать отдельно."]
                candidates=[Candidate(str(i),"rev","digest","Строка 1",value,ld.digest(value))
                            for i,value in enumerate(texts,1)]
                started=time.monotonic()
                with patch.object(local_intent,"complete",side_effect=AssertionError("unambiguous anchors")):
                    result=ld.propose(query,candidates)
                self.assertIsNone(ld.literal_plan(query))
                self.assertEqual(result["method"],ld.GROUNDED_METHOD)
                self.assertEqual([entry["text"] for entry in result["sources"]],texts[:2])
                self.assertFalse(ld.omitted_terms(query,result["requests"]))
                print(f"Another exact two-source plan: {time.monotonic()-started:.4f}s (no worker)",flush=True)

    def test_candidate_budget_prioritizes_distinct_document_for_multiple_actions(self):
        from server.excerpt_intent import Candidate
        from types import SimpleNamespace
        query="Подготовь письмо подрядчику с просьбой проверить герметичность соединений и предоставить схему дренажа по регламенту"
        original=[Candidate(doc,"rev","digest",str(i),"Проверочная выдержка "+str(i),"d")
                  for i,doc in enumerate(["a","a","a","b","c"],1)]
        graph=SimpleNamespace(blocked=False,conflicts=False,p={"localExcerpt":True},query=query)
        with patch.object(ld.excerpt_intent,"candidates",return_value=original):
            selected=ld.source_candidates(None,graph)
        self.assertEqual([item.doc for item in selected],["a","b","c"])

    def test_ambiguous_new_source_uses_selection_only_or_safe_blank(self):
        from server.excerpt_intent import Candidate
        query="Подготовь письмо с просьбой проверить сварные соединения и предоставить паспорт вентилятора по регламенту"
        texts=["Сварные соединения проверяют перед монтажом.",
               "Проверяются сварные соединения перед испытанием.",
               "Паспорт вентилятора передают с оборудованием."]
        items=[Candidate(str(i),"rev","digest","Строка 1",t,ld.digest(t))
               for i,t in enumerate(texts,1)]
        self.assertIsNone(ld.grounded_plan(query,ld.compact_layouts(query),items))
        with patch.object(local_intent,"complete",return_value='{"layout":"separate","evidence":["e2","e3"]}'):
            d=ld.propose(query,items)
        self.assertEqual(d["method"],ld.COMPACT_METHOD)
        self.assertEqual([x["text"] for x in d["sources"]],texts[1:])
        with patch.object(local_intent,"complete",return_value=""):
            self.assertIsNone(ld.propose(query,items))
