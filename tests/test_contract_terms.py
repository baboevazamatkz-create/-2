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
    def test_notice_subject_and_recipient_do_not_select_unrelated_termination(self):
        d=scanned("Договор строительного подряда № К-708",
            "3.1. При увеличении цены материалов исполнитель обязан письменно сообщить заказчику",
            "в течение 7 рабочих дней с момента получения уведомления.",
            "8.2. Заказчик вправе направить уведомление исполнителю об отказе от договора за 2 дня.")
        q="Какой срок для сообщения заказчику об увеличении цены договора?"
        r=readout(graph([d],q))
        self.assertIn("7 рабочих дней",r["answer"],r)
        self.assertNotIn("2 дня",r["answer"],r)

    def test_modal_natural_followup(self):
        from server.contract_terms import followup_request
        self.assertEqual(followup_request("а когда нужно завершить работы?")["topic"],"end")
        self.assertEqual(followup_request("а когда надо начать работы?")["topic"],"start")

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
                  "Когда производится оплата при выставлении счета позднее установленного срока?",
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


class DirectContractClauseHoldouts(unittest.TestCase):
    def test_schedule_anchor_beats_cross_reference_remedy_and_other_duties(self):
        d=scanned("Договор строительного подряда № СЛ-22",
                  "2.1.1. Начало выполнения работ: с даты подписания договора;",
                  "2.1.2. Окончание выполнения работ: 9 недель с момента подписания договора.",
                  "4.3. До даты окончания выполнения работ, указанной в пункте 2.1.2, подрядчик обязан",
                  "вернуть временные пропуска не позднее 4 календарных дней после завершения работ.",
                  "5.4. Нарушение начального и конечного сроков выполнения работ более чем на 43 дня",
                  "дает заказчику право отказаться от договора.",
                  "6.2. По окончании выполнения работ подрядчик в течение 5 рабочих дней передает документы.",
                  "6.3. Подрядчик обязан согласовать оборудование за 15 дней до начала работ.")
        for q,want,refs in (
            ("Когда начало работ по договору?","с даты подписания договора",["Стр. 1 · 2"]),
            ("Когда окончание работ по договору?","9 недель",["Стр. 1 · 3"]),
            ("Какой срок выполнения работ по договору?","9 недель",["Стр. 1 · 3"]),
        ):
            r=readout(graph([d],q))
            self.assertEqual(r["kind"],"answer",r)
            self.assertIn(want,r["answer"])
            self.assertEqual([s["ref"] for s in r["sources"]],refs)
            self.assertNotIn("43 дня",r["answer"])
            self.assertNotIn("пропуска",r["answer"])

    def test_distinct_direct_work_deadlines_remain_ambiguous(self):
        d=scanned("Договор подряда № ЦО-13",
                  "2.1. Окончание работ: 12.05.2029.",
                  "2.2. Работы должны быть завершены не позднее 19.06.2029.",
                  "2.3. По завершении работ подрядчик обязан передать ключи в течение 3 дней.")
        r=readout(graph([d],"Когда окончание работ по договору?"))
        self.assertEqual(r["kind"],"clarify",r)
        self.assertIn("12.05.2029",r["answer"])
        self.assertIn("19.06.2029",r["answer"])
        self.assertNotIn("3 дней",r["answer"])

    def test_performed_work_payment_not_actual_fact_and_exact_clause_conditions(self):
        d=scanned("Договор строительного подряда № РО-49",
                  "3.2.1. Расчет за фактически выполненные работы производится в течение 21 (двадцати одного) рабочих дней с даты",
                  "подписания акта приемки оборудования и отчета монтажной организации,",
                  "предъявления счета и исполнительной схемы на основании счета, выставленного",
                  "исполнителем.",
                  "3.2.2. Непредвиденные работы оплачиваются за фактически выполненные работы. Объем работ,",
                  "выполняемый исполнителем, должен предварительно согласовываться за 8 календарных дней до поставки.",
                  "3.3. Аванс перечисляется в течение 4 банковских дней.")
        r=readout(graph([d],"В какой срок оплачиваются фактически выполненные работы по договору?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("21 (двадцати одного) рабочих дней",r["answer"])
        self.assertIn("исполнительной схемы",r["answer"])
        self.assertNotIn("8 календарных",r["answer"])
        self.assertNotIn("4 банковских",r["answer"])
        self.assertEqual([s["ref"] for s in r["sources"]],[f"Стр. 1 · {i}" for i in range(2,6)])
        self.assertIsNone(request("Когда фактически оплачены работы по договору?"))
        self.assertIsNone(request("Когда оплачены работы по договору?"))
        self.assertEqual(request("Когда должны быть завершены работы по договору?")["topic"],"end")

    def test_other_sentence_date_cannot_supply_payment_deadline(self):
        d=scanned("Договор подряда № АС-42",
                  "4.1. Оплата производится по счету № 17. Выполнение работ завершится 11.06.2029.")
        r=readout(graph([d],"Какой срок оплаты по договору?"))
        self.assertEqual(r["kind"],"clarify",r)
        self.assertFalse(r["sources"])

    def test_guarantee_provision_distinct_from_clause_number_validity_and_replacement(self):
        d=scanned("Договор строительного подряда № АП-47",
                  "5.6.27. Предоставить заказчику банковские гарантии в соответствии с разделом 9 договора.",
                  "3.4. Подрядчик обязан в течение 18 (восемнадцати) календарных дней с даты, следующей за датой начала",
                  "выполнения работ, указанной в пункте 2.1.1 договора, предоставить заказчику банковскую гарантию надлежащего",
                  "исполнения договора.",
                  "6.8. Срок действия банковской гарантии — 40 календарных дней после завершения работ.",
                  "6.9. Подрядчик обязан предоставить новую банковскую гарантию в течение 6 рабочих дней.")
        r=readout(graph([d],"В какой срок по договору необходимо предоставить банковскую гарантию?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("18 (восемнадцати) календарных дней",r["answer"])
        self.assertNotIn("5.6.27",r["answer"])
        self.assertNotIn("40 календарных",r["answer"])
        self.assertNotIn("6 рабочих",r["answer"])
        self.assertEqual([s["ref"] for s in r["sources"]],[f"Стр. 1 · {i}" for i in (3,4,5)])

    def test_arbitrary_named_obligation_does_not_fall_back_to_work_deadline(self):
        d=scanned("Договор подряда № МХ-63",
                  "2.1. Окончание работ: 12.10.2029.",
                  "5.1. Подрядчик обязан представить заказчику исполнительную документацию в течение 7 рабочих дней после приемки работ.",
                  "5.2. Подрядчик должен предоставить паспорт оборудования в течение 3 календарных дней.")
        r=readout(graph([d],"В какой срок по договору необходимо предоставить исполнительную документацию?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("7 рабочих дней",r["answer"])
        self.assertNotIn("12.10.2029",r["answer"])
        self.assertNotIn("3 календарных",r["answer"])
        r=readout(graph([d],"В какой срок по договору нужно предоставить протокол замеров?"))
        self.assertEqual(r["kind"],"clarify",r)
        self.assertFalse(r["sources"])

    def test_generic_penalty_multiple_parenthetical_rates_and_fixed_fine(self):
        d=scanned("Договор поставки № ПЛ-52",
                  "7.1. За просрочку оплаты заказчик уплачивает неустойку в размере",
                  "0,08 (ноль целых восемь сотых) процента от просроченной суммы за каждый день просрочки.",
                  "7.2. Поставщик обязан уплатить пеню в размере 0,16 (ноль целых шестнадцать сотых) процента",
                  "от стоимости поставки за каждый день просрочки.",
                  "7.3. Поставщик уплачивает штраф в размере",
                  "23 000 (двадцати трех тысяч) рублей за нарушение упаковки.")
        r=readout(graph([d],"Какой размер неустойки по договору?"))
        self.assertEqual(r["kind"],"clarify",r)
        for value in ("0,08","0,16","23 000"):
            self.assertIn(value,r["answer"])
        r=readout(graph([d],"Какая неустойка за просрочку оплаты по договору?"))
        self.assertEqual(r["kind"],"answer",r)
        self.assertIn("0,08",r["answer"])
        self.assertNotIn("0,16",r["answer"])
        self.assertNotIn("23 000",r["answer"])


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
