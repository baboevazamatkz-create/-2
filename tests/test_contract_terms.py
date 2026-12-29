"""Independent literal terms holdouts, all organizations and contracts fictitious."""
import io
import os
import shutil
import sys
import unittest
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch

from server.contract_terms import readout, request
from server.workflow import classify, contractual_timing
from test_contract_clause import source, graph
import test_varied_holdout as varied
from test_varied_holdout import word


def scanned(*texts, status="review", doc_id="scan", kind="contract"):
    d=source(doc_id,status,kind)
    d["lines"]=[dict(ref=f"Стр. 1 · {i}",text=t) for i,t in enumerate(texts,1)]
    d["pdf_coverage"]=dict(total=1,completed=1,incomplete=[])
    return d


class ContractTermsScans(unittest.TestCase):
    def test_pending_scanned_payment_preserves_condition_contiguous_rows(self):
        d=scanned("Договор строительного подряда № К-708",
                  "4.2. Заказчик обязуется оплатить выполненные работы",
                  "в течение 15 (пятнадцати) банковских дней",
                  "после подписания обеими сторонами КС-2 и КС-3.",
                  "4.3. Аванс установлен в размере 20%.")
        q="В какой срок заказчик должен оплатить работы по договору?"
        g=graph([d],q)
        with patch("server.contract_terms.readout",return_value=None):
            old=contractual_timing(None,g)
        self.assertEqual(old.kind,"clarify")
        self.assertFalse(old.sources)
        r=readout(g)
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("15 (пятнадцати) банковских дней",r["answer"])
        self.assertIn("после подписания обеими сторонами КС-2 и КС-3",r["answer"])
        self.assertNotIn("20%",r["answer"])
        self.assertEqual([s["ref"] for s in r["sources"]],[f"Стр. 1 · {i}" for i in (2,3,4)])
        self.assertTrue(all(s["provisional"] and s["sourceStatus"]=="review" for s in r["sources"]))

    def test_cross_page_discontinuity_cannot_supply_date_or_condition(self):
        d=scanned("Договор подряда № К-709","3.1. Начало работ:",
                  "07.04.2028.","3.2. Окончание работ: 19.05.2028.")
        d["lines"][2]["ref"]="Стр. 2 · 1"
        d["lines"][3]["ref"]="Стр. 2 · 2"
        d["pdf_coverage"]["total"]=2; d["pdf_coverage"]["completed"]=2
        r=readout(graph([d],"Когда начало работ по договору?"))
        self.assertEqual(r["kind"],"clarify")
        self.assertFalse(r["sources"])

    def test_adjacent_unrelated_ocr_topic_is_not_joined_to_payment_heading(self):
        d=scanned("Договор поставки № Т-269","Срок оплаты",
                  "Уведомление о прибытии груза направляется за 10 дней.")
        r=readout(graph([d],"Какой срок оплаты по договору?"))
        self.assertEqual(r["kind"],"clarify")
        self.assertFalse(r["sources"])

    def test_incomplete_scan_cites_visible_condition_without_claiming_current(self):
        d=scanned("Договор поставки № Т-265","Поставка должна завершиться 16.06.2028.")
        d["pdf_coverage"]=dict(total=2,completed=1,incomplete=[2])
        r=readout(graph([d],"Когда завершение поставки по договору?"))
        self.assertEqual(r["kind"],"clarify",r)
        self.assertIn("16.06.2028",r["answer"])
        self.assertIn("не полностью",r["answer"])
        self.assertTrue(r["sources"][0]["provisional"])

    def test_actual_question_and_cost_are_not_contract_terms(self):
        for q in ("Когда фактически выполнены работы по договору?",
                  "Сколько стоили работы по договору?",
                  "Какая общая цена по договору?",
                  "Составь письмо о сроках выполнения работ по договору"):
            self.assertIsNone(request(q),q)

    def test_infinitive_in_read_only_question_does_not_enable_payment_or_sending(self):
        self.assertEqual(classify("Срок оплаты аванса по договору"),"search")
        self.assertEqual(classify("Какой размер аванса по договору?"),"advance")
        for q in ("Когда подрядчик должен оплатить по договору?",
                  "Когда нужно отправить уведомление по договору?"):
            self.assertEqual(classify(q),"search")
        for q in ("Оплатить по договору счет", "Оплати по договору счет",
                  "Когда подрядчик должен оплатить по договору?; оплати счет",
                  "Когда нужно оплатить договор и отправь письмо?",
                  "Оплатить по договору и подпиши документ"):
            self.assertEqual(classify(q),"restricted",q)

    def test_confirmed_ocr_source_status_preserved(self):
        d=scanned("Договор строительного подряда № Р-663",
                  "Подрядчик обязан приступить к работам не позднее 19 марта 2028 года.",
                  status="confirmed")
        r=readout(graph([d],"Когда подрядчик должен начать работы по договору?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("19 марта 2028",r["answer"])
        self.assertTrue(all(s["sourceStatus"]=="confirmed" and s["provisional"] for s in r["sources"]))

    def test_broad_pending_obligation_quotes_exact_clause_not_legal_summary(self):
        d=scanned("Договор подряда № У-924",
                  "Подрядчик обязан соблюдать сроки выполнения работ в соответствии с утверждённым графиком.")
        r=readout(graph([d],"Какие договорные обязательства предусмотрены для соблюдения сроков выполнения работ?"))
        self.assertEqual(r["kind"],"clarify",r)
        self.assertIn("соблюдать сроки выполнения работ",r["answer"])
        self.assertIn("не полный перечень",r["answer"])
        self.assertTrue(r["sources"][0]["provisional"])

    def test_notice_of_payment_is_not_payment_obligation_and_vice_versa(self):
        d=scanned("Договор поставки № П-723",
                  "Заказчик обязан уведомить поставщика об оплате в течение 3 дней.",
                  "Заказчик обязан оплатить поставку в течение 12 банковских дней после уведомления о готовности товара.")
        for q,want,absent in (
            ("Какой срок оплаты по договору?","12 банковских дней","3 дней"),
            ("Какой срок уведомления по договору?","3 дней","12 банковских дней"),
        ):
            r=readout(graph([d],q))
            self.assertEqual(r["kind"],"answer",r)
            self.assertIn(want,r["answer"])
            self.assertNotIn(absent,r["answer"])

    def test_event_based_validity_is_quoted_without_inventing_calendar_date(self):
        d=scanned("Договор поставки № М-235",
                  "Договор действует до полного исполнения обязательств сторонами.")
        r=readout(graph([d],"До какой даты действует договор?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("до полного исполнения обязательств",r["answer"])
        self.assertNotRegex(r["answer"],r"\d{2}\.\d{2}\.\d{4}")

    def test_specific_work_term_is_not_a_generic_completion_date(self):
        d=scanned("Договор подряда № Ц-412","Окончание работ: 15.11.2028.",
                  "Завершение монтажа вентиляционного канала: 17.09.2028.")
        r=readout(graph([d],"Когда завершение монтажа кабельной линии по договору?"))
        self.assertEqual(r["kind"],"clarify",r)
        self.assertFalse(r["sources"])
        r=readout(graph([d],"Когда завершение монтажа вентиляционного канала по договору?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("17.09.2028",r["answer"])
        self.assertNotIn("15.11.2028",r["answer"])

    def test_contract_revisions_and_wrong_company_clause(self):
        d=scanned("Договор строительного подряда № В-740",
                  "Заказчик уплачивает подрядчику пеню 0,02% за каждый день просрочки.",
                  "Подрядчик уплачивает заказчику неустойку 0,17% за каждый день просрочки.")
        old=deepcopy(d);old["id"]="old";old["revision"]="rev-old";old["lines"][2]["text"]="Подрядчик уплачивает заказчику 3% неустойки."
        d["replaces"]="old"
        r=readout(graph([old,d],"Какая неустойка подрядчика по договору № В-740?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("0,17%",r["answer"])
        self.assertNotIn("0,02%",r["answer"])
        self.assertNotIn("3%",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{"scan"})


class ContractTermsHttp(unittest.TestCase):
    setUp=varied.VariedContracts.setUp
    load=varied.VariedContracts.load
    ask=varied.VariedContracts.ask

    def test_native_pending_direct_short_queries_and_exact_id(self):
        doc=self.load("unknown-export.docx",word(
            "Договор строительного подряда № ЮВ-811",
            "2.1. Начало работ: 11.04.2028.",
            "2.2. Окончание работ: 27.08.2028.",
            "2.3. Срок выполнения работ составляет 105 календарных дней.",
            "3.1. Заказчик обязан оплатить работы в течение 12 банковских дней после подписания акта приёмки.",
            "5.1. Подрядчик обязан уведомить заказчика за пять рабочих дней до начала испытаний.",
            "6.1. Договор действует до 30.09.2028.",
            "7.1. Заказчик уплачивает подрядчику неустойку 0,07% за каждый день просрочки оплаты.",
            "7.2. Подрядчик уплачивает заказчику пеню 0,14% за каждый день просрочки завершения работ."
        ),confirm=False)
        other=self.load("other-export.docx",word(
            "Договор строительного подряда № ЮВ-812","Окончание работ: 31.12.2029."
        ),confirm=False)
        for q,value,absent in (
            ("Когда начало работ по договору № ЮВ-811?","11.04.2028","27.08.2028"),
            ("Какой срок начала работ по договору № ЮВ-811?","11.04.2028","27.08.2028"),
            ("Когда завершение работ по договору № ЮВ-811?","27.08.2028","31.12.2029"),
            ("Когда завершение работ по договору ЮВ-811?","27.08.2028","31.12.2029"),
            ("Какой срок выполнения работ по договору № ЮВ-811?","105 календарных дней","27.08.2028"),
            ("Какой срок оплаты по договору № ЮВ-811, пункт 3.1?","12 банковских дней","0,07%"),
            ("Срок оплаты по договору № ЮВ-811?","12 банковских дней","0,07%"),
            ("Какие сроки оплаты предусмотрены договором № ЮВ-811?","12 банковских дней","0,07%"),
            ("За сколько дней подрядчик обязан уведомить заказчика по договору № ЮВ-811?","пять рабочих дней","12 банковских"),
            ("До какой даты действует договор № ЮВ-811?","30.09.2028","27.08.2028"),
            ("Какая неустойка подрядчика по договору № ЮВ-811?","0,14%","0,07%"),
            ("Какая неустойка за просрочку оплаты по договору № ЮВ-811?","0,07%","0,14%"),
        ):
            with self.subTest(q=q):
                r=self.ask(q)
                self.assertEqual(r["kind"],"answer",r)
                self.assertIn(value,r["answer"])
                self.assertNotIn(absent,r["answer"])
                self.assertEqual({s["doc"] for s in r["sources"]},{doc["id"]})
                self.assertTrue(all(s["sourceStatus"]=="review" and s["provisional"] for s in r["sources"]))
        self.assertEqual(self.c.get(self.p+"/docs/"+doc["id"]).raise_for_status().json()["status"],"review")
        r=self.ask("Когда завершение работ по договору?")
        self.assertEqual(r["kind"],"clarify")
        self.assertFalse(r["sources"])

    def test_confirmed_ambiguous_payment_and_distinct_role(self):
        d=self.load("Договор поставки.docx",word(
            "Договор поставки № М-312",
            "Заказчик обязан оплатить аванс в течение 4 рабочих дней с даты подписания договора.",
            "Заказчик обязан оплатить остаток в течение 18 рабочих дней после приемки оборудования.",
            "Подрядчик обязан оплатить хранение в течение 6 календарных дней с момента получения счета."
        ))
        r=self.ask("Когда подрядчик должен оплатить по договору?")
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("6 календарных дней",r["answer"])
        self.assertNotIn("18 рабочих",r["answer"])
        r=self.ask("Когда заказчик должен оплатить по договору?")
        self.assertEqual(r["kind"],"clarify",r)
        self.assertIn("4 рабочих дней",r["answer"])
        self.assertIn("18 рабочих дней",r["answer"])
        self.assertNotIn("6 календарных",r["answer"])
        r=self.ask("Какой срок оплаты аванса по договору?")
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("4 рабочих дней",r["answer"])

    def test_relevant_amendment_cited_and_unrelated_ignored(self):
        base=self.load("Договор.docx",word("Договор строительного подряда № КР-742",
                      "Окончание работ: 16.05.2028."))
        other=self.load("Дополнительное соглашение чужое.docx",word(
            "Дополнительное соглашение № 1 к договору подряда № КР-743",
            "Окончание работ: 10.09.2028."
        ),"amendment",False)
        r=self.ask("Когда окончание работ по договору № КР-742?")
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("16.05.2028",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{base["id"]})
        amend=self.load("Дополнительное соглашение наше.docx",word(
            "Дополнительное соглашение № 2 к договору подряда № КР-742",
            "Пункт 3.2 изложить в следующей редакции:",
            "Окончание работ: 28.07.2028."
        ),"amendment")
        r=self.ask("Когда окончание работ по договору № КР-742?")
        self.assertEqual(r["kind"],"clarify",r)
        self.assertIn("28.07.2028",r["answer"])
        self.assertNotIn("16.05.2028",r["answer"])
        self.assertNotIn("10.09.2028",r["answer"])
        self.assertEqual({s["doc"] for s in r["sources"]},{amend["id"]})

    def test_real_raster_contract_pdf_direct_end_date(self):
        from PIL import Image, ImageDraw, ImageFont
        from server import extraction
        tessdata=Path(os.environ.get("BIS_TEST_TESSDATA",str(extraction.DATA)))
        if not shutil.which("tesseract") or not (tessdata/"rus.traineddata").is_file():
            self.skipTest("Local Russian OCR required")
        image=Image.new("RGB",(1500,1000),"white")
        font=ImageFont.truetype("arial.ttf" if sys.platform=="win32" else "DejaVuSans.ttf",58)
        draw=ImageDraw.Draw(image)
        for i,text in enumerate(("Договор подряда № 407",
                                 "3.1. Начало работ: 12.04.2028.",
                                 "3.2. Окончание работ: 27.11.2028.")):
            draw.text((80,100+130*i),text,font=font,fill="black")
        content=io.BytesIO()
        image.save(content,format="PDF",resolution=150)
        raw=content.getvalue()
        with patch.object(extraction,"DATA",tessdata):
            d=self.load("Договор.pdf",raw,confirm=False)
        self.assertTrue(d["ocr"],d.get("warnings"))
        self.assertTrue(any("27.11.2028" in r["text"] for r in d["lines"]),d["lines"])
        r=self.ask("Когда окончание работ по договору?")
        self.assertIn("27.11.2028",r["answer"],r)
        self.assertNotIn("12.04.2028",r["answer"])
        self.assertTrue(all(s["provisional"] and s["sourceStatus"]=="review" for s in r["sources"]))
        self.assertEqual({s["doc"] for s in r["sources"]},{d["id"]})
        self.assertEqual(self.c.get(self.p+"/docs/"+d["id"]+"/file").raise_for_status().content,raw)

    def test_notice_and_liability_are_not_payment_deadline(self):
        doc=self.load("Договор услуг.docx",word(
            "Договор оказания услуг № У-559",
            "За задержку оплаты заказчик уплачивает исполнителю пеню 0,12% за каждый день просрочки.",
            "Исполнитель уведомляет заказчика за 3 рабочих дня до доступа в помещение."
        ),confirm=False)
        r=self.ask("Какой срок оплаты по договору?")
        self.assertEqual(r["kind"],"clarify",r)
        self.assertNotIn("0,12%",r["answer"])
        self.assertNotIn("3 рабочих",r["answer"])
        self.assertFalse(r["sources"])
