"""Independent HTTP holdouts: contextual source receipt, not keyword training."""
import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

tmp=tempfile.TemporaryDirectory()
os.environ["STROYSVOD_DB"]=str(Path(tmp.name)/"conversation.sqlite3")
from server.main import app


def client():
    c=TestClient(app,client=("127.0.0.1",50000))
    c.headers["Authorization"]="Bearer "+c.post("/api/session").json()["token"]
    return c


class Conversation(unittest.TestCase):
    def setUp(self):
        self.c=client()
        self.new("Стенд Сирень")

    def new(self,title):
        state=self.c.post("/api/projects?own=org",json=dict(
            project=dict(name=title),
            blocks=[dict(id="site",type="object",name=title),
                    dict(id="org",type="organization",kind="Генподрядчик",name="Учебный")],
            links=[{"from":"site","to":"org","relation":"генподряд"}])).raise_for_status().json()
        self.url="/api/p/"+state["project"]["id"]

    def upload(self,name,body):
        a=self.c.post(self.url+"/upload",params={"scope":"project","block":"site"},
                      files={"file":(name,body.encode())}).raise_for_status().json()
        d=self.c.get(self.url+"/docs/"+a["uploaded"]).raise_for_status().json()
        return self.review(d)

    def review(self,d,**changes):
        self.c.post(self.url+"/docs/"+d["id"]+"/review",json=dict(
            status="confirmed",version=d["revision"],
            facts=[dict(key=f["key"],ref=f["ref"],value=f["value"],state="confirmed") for f in d["facts"]], **changes
        )).raise_for_status()
        return self.c.get(self.url+"/docs/"+d["id"]).raise_for_status().json()

    def ask(self,query,context=None):
        result=self.c.post(self.url+"/command",json=dict(query=query,context=context,automatic=True)).raise_for_status().json()
        self.assertNotIn("chatReceipts",result["project"])
        return result

    def sources(self):
        d=self.upload("Договор Сирень.txt","Договор: СИ-47\nАванс: 18 %\nСрок монтажа оборудования составляет 47 рабочих дней.")
        self.upload("Инструкция.txt","Какой срок по этому договору? Срок хранения документации составляет 99 рабочих дней.")
        first=self.ask("Какой аванс по договору?")["result"]
        self.assertIn("18",first["answer"])
        self.assertTrue(first["context"],first)
        return d,first

    def test_completeness_answer_keeps_all_requested_checklist_positions(self):
        from server.conversation import present
        from server.workflow import Result
        rows=[name+" — нет подтверждения в проверенных источниках" for name in (
            "Объект","Работы","Дата работ","Чертёж","Материал","Партия","Сертификат","Исполнительная схема","Протокол","Подписант")]
        r=Result(kind="answer",intent="checklist",answer="Инженерная проверка:\n"+"\n".join(rows))
        self.assertGreater(len(r.answer),280)
        present(r)
        self.assertIn("Исполнительная схема",r.summary or r.answer)
        self.assertIn("Подписант",r.summary or r.answer)

    def test_actual_context_excludes_decoy_and_supports_ordinal(self):
        d,first=self.sources()
        second=self.ask("А по этому договору какой срок?",first["context"])["result"]
        self.assertIn("47 рабочих дней",second["answer"])
        self.assertNotIn("99 рабочих",second["answer"])
        self.assertTrue(all(s["doc"]==d["id"] for s in second["sources"]))
        self.assertTrue(second["context"])
        pronoun=self.ask("А по нему какой срок?",first["context"])["result"]
        self.assertIn("47 рабочих дней",pronoun["answer"])
        self.assertNotIn("99 рабочих",pronoun["answer"])
        ordinal=self.ask("Уточни по первому источнику",first["context"])["result"]
        self.assertTrue(ordinal["sources"],ordinal)
        self.assertTrue(all(s["doc"]==d["id"] for s in ordinal["sources"]))
        no_next=self.ask("Уточни по пятому источнику",first["context"])["result"]
        self.assertFalse(no_next["sources"])

    def test_elliptical_contract_terms_use_prior_source_without_model(self):
        from unittest.mock import patch
        d=self.upload("Договор Контур.txt",
            "Договор строительного подряда № КР-803\n"
            "1.1. Цена договора составляет 875 000 рублей.\n"
            "2.1. Начало выполнения работ: с даты подписания договора.\n"
            "2.2. Окончание выполнения работ: 17 недель с момента подписания договора.\n"
            "3.1. Оплата производится в течение 23 банковских дней после подписания акта.\n")
        self.upload("Инструкция.txt","Срок выполнения работ: 99 недель.")
        first=self.ask("Какая общая цена по договору?")["result"]
        self.assertTrue(first["context"],first)
        with patch("server.local_intent.propose",side_effect=AssertionError("model must not run")):
            for query,expected in (("Нет, срок выполнения работ","17 недель"),
                                   ("срок работы","17 недель"),
                                   ("а срок работ","17 недель"),
                                   ("сколько недель на выполнение работ","17 недель"),
                                   ("когда заканчиваются работы","17 недель"),
                                   ("А окончание работ?","17 недель"),
                                   ("Уточни срок оплаты","23 банковских дней")):
                r=self.ask(query,first["context"])["result"]
                self.assertEqual(r["kind"],"answer",r)
                self.assertIn(expected,r["answer"])
                self.assertNotIn("99 недель",r["answer"])
                self.assertTrue(r["sources"])
                self.assertEqual({src["doc"] for src in r["sources"]},{d["id"]})
            wrong=self.ask("Нет, срок выполнения работ","invalid")["result"]
            self.assertEqual(wrong["kind"],"clarify")
            self.assertFalse(wrong["sources"])
        self.review(d)
        stale=self.ask("А срок выполнения работ?",first["context"])["result"]
        self.assertEqual(stale["kind"],"clarify")
        self.assertFalse(stale["sources"])

    def test_bare_deadline_and_single_word_refinement_chain(self):
        d=self.upload("Контракт Кварц.txt",
            "Договор строительного подряда № КВ-57\n"
            "1.1. Цена договора составляет 543 200 рублей.\n"
            "2.1. Начало выполнения работ: с даты подписания договора.\n"
            "2.2. Окончание выполнения работ: 19 недель с момента подписания договора.\n"
            "3.1. Оплата производится в течение 16 рабочих дней после подписания акта.\n"
            "4.1. Подрядчик сообщает заказчику о повышении цены за 4 календарных дня.\n"
            "5.1. Подрядчик обязан оплатить страховую премию в течение 2 рабочих дней.\n")
        self.upload("Журнал.txt","Работ;\nСрок выполнения работ 99 недель.")
        first=self.ask("какая цена по договору")["result"]
        second=self.ask("а сроки?",first["context"])["result"]
        self.assertIn("19 недель",second["summary"] or second["answer"],second)
        self.assertNotIn("4 календарных",second["answer"])
        self.assertTrue(second["context"])
        third=self.ask("работ",second["context"])["result"]
        self.assertIn("19 недель",third["summary"] or third["answer"],third)
        self.assertNotIn("99 недель",third["answer"])
        self.assertEqual({s["doc"] for s in third["sources"]},{d["id"]})
        fourth=self.ask("оплаты",third["context"])["result"]
        self.assertIn("16 рабочих дней",fourth["summary"] or fourth["answer"],fourth)
        self.assertNotIn("19 недель",fourth["answer"])
        for q,wanted in (("по срокам", "19 недель"),("сколько по времени?", "19 недель"),
                         ("когда сдавать?", "19 недель"),("когда нам заплатят?", "16 рабочих дней"),
                         ("по оплате", "16 рабочих дней"),("а по работам", "19 недель")):
            r=self.ask(q,fourth["context"])["result"]
            self.assertIn(wanted,r["summary"] or r["answer"],(q,r))
            self.assertEqual({x["doc"] for x in r["sources"]},{d["id"]})
        wrong=self.ask("работ",first["context"])["result"]
        self.assertFalse(wrong["sources"])
        self.review(d)
        stale=self.ask("работ",third["context"])["result"]
        self.assertFalse(stale["sources"])

    def test_typo_robustness_through_command_entry_point(self):
        d=self.upload("Договор Маяк.txt",
            "Договор строительного подряда № МК-810\n"
            "1.1. Цена договора составляет 798 400 рублей.\n"
            "2.1. Начало выполнения работ: с даты подписания договора.\n"
            "2.2. Окончание выполнения работ: 28 календарных дней с момента подписания договора.\n"
            "3.1. Оплата производится в течение 13 рабочих дней после подписания акта.\n"
            "4.1. Подрядчик оплачивает страховую премию в течение 2 рабочих дней.\n")
        self.upload("Памятка.txt","Цена материалов: 999 999 рублей. Срок хранения 98 недель.")
        for q in ("цена по договорову какая?", "какова суммма договра", "по договру сколко цена",
                  "общая стоимсть договора какая", "сколько договор стоит", "ценна договора какая"):
            r=self.ask(q)["result"]
            self.assertIn("798 400",r["answer"],(q,r))
            self.assertNotIn("999 999",r["answer"])
            self.assertEqual({src["doc"] for src in r["sources"]},{d["id"]})
        for q,value in (("а слоки?","28 календарных"),("рабт","28 календарных"),
                        ("оплты","13 рабочих"),("когда сдавать?","28 календарных")):
            r=self.ask(q,r["context"])["result"]
            self.assertIn(value,r["summary"] or r["answer"],(q,r))
            self.assertEqual({src["doc"] for src in r["sources"]},{d["id"]})
        # Different doc revision still invalidates the same typo-tolerant receipt.
        self.review(d)
        self.assertFalse(self.ask("рабт",r["context"])["result"]["sources"])

    def test_context_switches_different_fact_classes_and_contract_identity(self):
        for number,amount,duration in (("ЗВ-701","1 101 000","38"),("ЗВ-702","9 902 000","91")):
            body=("Договор строительного подряда № "+number+"\n"
                  "1.1. Цена договора составляет "+amount+" рублей, без учёта НДС.\n"
                  "2.1. Окончание выполнения работ: "+duration+" календарных дней с момента подписания договора.\n"
                  "3.1. Оплата производится в течение 14 рабочих дней после подписания акта.\n")
            self.c.post(self.url+"/upload",params={"scope":"project","block":"site"},
                        files={"file":("Договор "+number+".txt",body.encode())}).raise_for_status()
        original=self.ask("цена договора № ЗВ-701 какая?")["result"]
        self.assertIn("1 101 000",original["answer"],original)
        self.assertNotIn("9 902 000",original["answer"])
        self.assertTrue(original["context"],original)
        deadline=self.ask("а слоки?",original["context"])["result"]
        self.assertIn("38 календарных",deadline["summary"] or deadline["answer"],deadline)
        self.assertNotIn("91 календарных",deadline["answer"])
        direct_vat=self.ask("а ндс?",deadline["context"])["result"]
        self.assertIn("без учёта НДС",direct_vat["answer"],direct_vat)
        self.assertEqual({s["doc"] for s in direct_vat["sources"]},{s["doc"] for s in original["sources"]})
        self.assertNotIn("9 902 000",direct_vat["answer"])
        price=self.ask("а суммма?",direct_vat["context"])["result"]
        self.assertIn("1 101 000",price["answer"],price)
        self.assertNotIn("9 902 000",price["answer"])
        vat=self.ask("ндс",price["context"])["result"]
        self.assertTrue(vat["sources"],vat)
        self.assertEqual({s["doc"] for s in vat["sources"]},{s["doc"] for s in original["sources"]})
        number=self.ask("а номр?",vat["context"])["result"]
        self.assertIn("ЗВ-701",number["answer"],number)
        self.assertNotIn("ЗВ-702",number["answer"])
        payment=self.ask("оплты",number["context"])["result"]
        self.assertIn("14 рабочих",payment["summary"] or payment["answer"],payment)
        wrong=self.ask("а цена?","bogus")["result"]
        self.assertFalse(wrong["sources"],wrong)

    def test_historical_signing_date_is_not_current_draft_signers(self):
        from server.workflow import classify
        from server.contract_clause import information_requested
        for q in ("а когда подписан договор?", "Когда был заключён договор?",
                  "какого числа заключили контракт?", "В какую дату договор подписан?",
                  "а дата подписания договора?"):
            self.assertEqual(classify(q),"search",q)
            self.assertEqual(information_requested(q),"identity",q)
        self.assertEqual(classify("кто должен подписать этот акт?"),"signers")
        self.assertEqual(classify("кто подписал договор?"),"search")
        self.assertEqual(classify("кем подписан акт?"),"search")
        self.assertEqual(classify("подпиши договор"),"restricted")
        self.assertNotEqual(classify("составь письмо о подписании договора"),"search")
        doc=self.upload("Договор Н-419.txt","Договор строительного подряда № Н-419\nг. Казань «17» 04 2024 г.\nЦена договора составляет 3 150 000 рублей.\n")
        self.c.post(self.url+"/orders",json={"type":"letter","query":"Уведомление о паузе","template":"builtin","partial":True}).raise_for_status()
        for q in ("а когда подписан договор?", "Когда договор был заключен?", "какого числа заключили контракт?"):
            r=self.ask(q)["result"]
            self.assertIn("17.04.2024",r["answer"],r)
            self.assertNotEqual(r["intent"],"signers")
            self.assertEqual({x["doc"] for x in r["sources"]},{doc["id"]})
        self.upload("Договор Н-420.txt","Договор строительного подряда № Н-420\nг. Омск «27» 02 2025 г.\nЦена договора составляет 6 270 000 рублей.\n")
        first=self.ask("цена договора № Н-419 какая?")["result"]
        self.assertTrue(first["context"],first)
        for q in ("а когда подписан договор?","когда его подписали?"):
            r=self.ask(q,first["context"])["result"]
            self.assertIn("17.04.2024",r["answer"],r)
            self.assertNotIn("27.02.2025",r["answer"])
            self.assertEqual({x["doc"] for x in r["sources"]},{doc["id"]})

    def test_independent_contract_topics_randomized_order_and_source_pin(self):
        from random import Random
        from server.contract_terms import advance_amount_requested, _advance_value
        from server.conversation import contract_fact_subject
        from server.workflow import classify
        amount_forms=("а аванс?", "размеры аванса", "каков размер предоплаты", "сколько процентов предоплаты?",
                      "а сумма аванса?", "какой аванс по договору?", "аванс какой?", "предусмотрен ли аванс?", "предоплата какая?", "какая сумма аванса?")
        for query in amount_forms:
            self.assertTrue(advance_amount_requested(query),query)
            self.assertEqual(contract_fact_subject(query),"Размер аванса по договору")
        for query in ("когда перечислят аванс?", "срок оплаты аванса", "сколько дней до аванса",
                      "составь письмо на заказчика об авансе", "фактически получили аванс?",
                      "сколько аванс по другому договору?"):
            self.assertFalse(advance_amount_requested(query),query)
        for phrase,expected in (
            ("Аванс установлен в размере 21%.",True),
            ("Предоплата в сумме 1 245 000 руб.",True),
            ("Аванс не предусмотрен.",True),
            ("Возврат аванса в размере 90%",False),
            ("НДС, уплаченный дополнительно к авансу в размере 20%",False),
            ("Аванс перечисляется в течение 4 банковских дней.",False),
            ("Банковская гарантия возврата аванса составляет 40%.",False)):
            self.assertEqual(_advance_value(phrase.lower()),expected,phrase)
        self.assertEqual(classify("составь письмо о дополнительном авансе"),"correspondence")
        # Two different contracts with competing values, changed order and
        # wording on each run. None of these are the user's original file.
        fixtures=[
            ("РТ-317","3 765 000","17","43","11","6","21.05.2024","ООО Веста"),
            ("РТ-318","8 625 000","36","72","19","9","04.02.2025","ООО Альта"),
        ]
        docs=[]
        for number,price,adv,days,pay,advance_days,date,party in fixtures:
            body=(f"Договор строительного подряда № {number}\nг. Казань {date}\n"
                  f"Заказчик: {party}\nГенподрядчик: ООО Учебный\n"
                  f"1.1. Цена договора составляет {price} рублей, без учёта НДС.\n"
                  f"2.1. Окончание выполнения работ: {days} календарных дней с момента подписания договора.\n"
                  f"3.1. Аванс установлен в размере {adv}%.\n"
                  f"3.2. Аванс перечисляется в течение {advance_days} банковских дней.\n"
                  f"3.3. Оплата за выполненные работы производится в течение {pay} рабочих дней после подписания акта.\n"
                  f"4.1. Гарантийный срок на работы составляет {int(advance_days)+15} месяцев.\n"
                  f"4.2. Банковская гарантия предоставляется в течение {int(advance_days)+2} календарных дней.\n"
                  f"5.1. Неустойка составляет {int(adv)/100:.2f}% за каждый день просрочки.\n")
            docs.append(self.upload("Договор "+number+".txt",body))
        for index,(number,price,adv,days,pay,advance_days,date,party) in enumerate(fixtures):
            other=fixtures[1-index]
            first=self.ask(f"Какая цена по договору № {number}?")["result"]
            self.assertIn(price,first["answer"],first)
            receipt=first["context"]
            tasks=[
                (amount_forms[index],adv+"%"),
                ("какого числа подписан договор?",date),
                ("а оплата?",pay+" рабочих"),
                ("срок аванса",advance_days+" банковских"),
                ("а ндс?","без учёта НДС"),
                ("а сумма?",price),
                ("а номер?",number),
                ("а стороны?",party),
                ("а сроки?",days+" календарных"),
                (amount_forms[3+index],adv+"%"),
                ("когда его подписали?",date),
                ("а оплты?",pay+" рабочих"),
                ("а неустойка?",f"{int(adv)/100:.2f}%"),
                ("гарантия на работы",str(int(advance_days)+15)+" месяцев"),
                ("срок банковской гарантии",str(int(advance_days)+2)+" календарных"),
                ("а гарантия?", "банковскую гарантию"),
            ]
            Random(239+index).shuffle(tasks)
            # Force advance directly after price in one chain; subsequent
            # transitions deliberately mix amount, tax, date, parties, time.
            tasks.insert(0,(amount_forms[5+index],adv+"%"))
            for query,wanted in tasks:
                r=self.ask(query,receipt)["result"]
                self.assertIn(wanted,r["answer"],(query,r))
                self.assertEqual({v["doc"] for v in r["sources"]},{docs[index]["id"]},(query,r))
                self.assertTrue(r["context"],(query,r))
                self.assertNotIn(other[1],r["answer"],(query,r))
                receipt=r["context"]

    def test_advance_amount_missing_does_not_inherit_deadline_or_lose_contract(self):
        doc=self.upload("Договор Д-501.txt",
            "Договор строительного подряда № Д-501\nЦена договора составляет 2 300 000 рублей.\n"
            "Окончание выполнения работ: 18 календарных дней.\n"
            "Заказчик требует возврат аванса при нарушении условий.\n")
        first=self.ask("Какая цена по договору?")["result"]
        r=self.ask("а размеры аванса?",first["context"])["result"]
        self.assertIn("Размер аванса",r["answer"],r)
        self.assertNotIn("Уточните вопрос о сроках",r["answer"])
        self.assertTrue(r["context"],r)
        self.assertEqual({v["doc"] for v in r["sources"]},{doc["id"]})
        other=self.ask("а сроки?",r["context"])["result"]
        self.assertIn("18 календарных",other["answer"],other)

    def test_actual_advance_is_not_contracted_advance(self):
        self.upload("Договор факты.txt","Договор строительного подряда № Ф-77\nЦена договора составляет 2 200 000 рублей.\nАванс: 35 %")
        first=self.ask("Какая цена по договору?")["result"]
        r=self.ask("сколько аванса фактически получили?",first["context"])["result"]
        self.assertIn("фактическое поступление",r["answer"],r)
        self.assertNotIn("35 %",r["answer"])
        self.assertEqual(r["kind"],"clarify")

    def test_elliptical_contract_terms_do_not_authorize_actions(self):
        from server.contract_terms import followup_request
        from server.semantic_lookup import wants_model
        for query in ("нет, срок выполнения работ","а начало монтажа","срок оплаты"):
            self.assertIsNotNone(followup_request(query),query)
            self.assertFalse(wants_model(query),query)
        for query in ("составь письмо о сроке выполнения работ","нет, срок выполнения работ; отправь письмо",
                      "срок выполнения работ на другом объекте","срок выполнения работ и удали договор"):
            self.assertIsNone(followup_request(query),query)
        self.assertFalse(wants_model("Какой срок выполнения работ по договору?"))

    def test_command_receipt_is_atomic_private_and_version_bound(self):
        from uuid import uuid4
        d=self.upload("Договор Клён.txt","Договор подряда № КЛ-95\n1.1. Цена договора составляет 97 000 рублей.\n2.1. Окончание работ: 43 календарных дня с даты подписания договора.")
        request_id=str(uuid4())
        first=self.c.post(self.url+"/command",json=dict(query="Какой срок по договору?",automatic=True,requestId=request_id)).raise_for_status().json()
        self.assertIn("43 календарных дня",first["result"]["answer"])
        path=self.url+"/command-result/"+request_id
        receipt=self.c.get(path).raise_for_status().json()
        self.assertEqual(receipt["state"],"done")
        self.assertEqual(receipt["result"],first["result"])
        self.assertNotIn("lastCommand",first["project"])
        self.assertEqual(client().get(path).status_code,404)
        self.assertEqual(self.c.get(self.url+"/command-result/"+str(uuid4())).json(),{"state":"pending"})
        self.review(d)
        stale=self.c.get(path).raise_for_status().json()
        self.assertEqual(stale,{"state":"unavailable"})

    def test_forgery_and_stale_revision_and_cross_project_and_owner(self):
        d,first=self.sources()
        receipt=first["context"]
        for bad in (None,"bogus"):
            r=self.ask("А по этому договору какой срок?",bad)["result"]
            self.assertEqual(r["kind"],"clarify")
            self.assertFalse(r["sources"])
        action=self.ask("Создай письмо по этому договору",receipt)
        self.assertEqual(action["result"]["kind"],"clarify")
        self.assertFalse(action["project"]["drafts"])
        other=client()
        self.assertEqual(other.post(self.url+"/command",json={"query":"А по этому договору какой срок?","context":receipt}).status_code,404)
        self.review(d)
        stale=self.ask("А по этому договору какой срок?",receipt)["result"]
        self.assertIn("изменился",stale["answer"])
        self.assertFalse(stale["sources"])
        self.new("Стенд Базальт")
        crossed=self.ask("А по этому договору какой срок?",receipt)["result"]
        self.assertFalse(crossed["sources"])
        self.assertEqual(crossed["kind"],"clarify")

    def test_receipt_requires_same_organization_scope(self):
        _,first=self.sources()
        r=self.ask("А по этому договору какой срок по объекту Чужой?",first["context"])["result"]
        self.assertFalse(r["sources"])
        self.assertEqual(r["kind"],"clarify")


    def test_colloquial_repeat_detail_pending_contract_and_scope(self):
        body=("Договор субподряда № Х-218\n"
              "3.1. Цена договора согласно приложению № 2 составляет 12 345 600 рублей, "
              "без учёта НДС. Начисление производится дополнительно.\n")
        r=self.c.post(self.url+"/upload",params={"scope":"project","block":"site"},
                      files={"file":("Договор субподряда.txt",body.encode())}).raise_for_status().json()
        d=self.c.get(self.url+"/docs/"+r["uploaded"]).raise_for_status().json()
        first=self.ask("Какая общая цена по договору?")["result"]
        self.assertIn("12 345 600",first["answer"])
        self.assertIn("без учёта НДС",first["summary"])
        self.assertLess(len(first["summary"]),len(first["answer"]))
        self.assertTrue(first["context"],first)
        self.assertTrue(first["sources"][0]["provisional"])
        again=self.ask("Ну, чё там?",first["context"])["result"]
        self.assertEqual(first["answer"],again["answer"])
        self.assertEqual(first["sources"],again["sources"])
        self.assertFalse(again["expanded"])
        # Server also knows the immediate previous receipt after tab closure.
        detail=self.ask("Подробнее")["result"]
        self.assertEqual(detail["answer"],first["answer"])
        self.assertTrue(detail["expanded"])
        # Confirming the source creates a new revision/status: old answer is stale.
        self.review(d)
        stale=self.ask("Ну чё там",first["context"])["result"]
        self.assertEqual(stale["kind"],"clarify")
        self.assertFalse(stale["sources"])
        other=client()
        self.assertEqual(other.post(self.url+"/command",json={"query":"Ну чё там","context":first["context"]}).status_code,404)
        self.new("Стенд Облако")
        crossed=self.ask("Подробнее",first["context"])["result"]
        self.assertEqual(crossed["kind"],"clarify")
        self.assertFalse(crossed["sources"])

    def test_no_fallback_to_older_unrelated_receipt(self):
        _,first=self.sources()
        self.assertTrue(first["context"])
        self.ask("По этому договору создай письмо",first["context"])
        r=self.ask("Ну чё там")["result"]
        self.assertEqual(r["kind"],"clarify")
        self.assertFalse(r["sources"])


    def test_replacement_invalidates_previous_repeat(self):
        first,answer=self.sources()
        a=self.c.post(self.url+"/upload",params={"scope":"project","block":"site"},
                      files={"file":("Договор Сирень.txt","Договор: СИ-47\nАванс: 22 %".encode())}).raise_for_status().json()
        d=self.c.get(self.url+"/docs/"+a["uploaded"]).raise_for_status().json()
        self.review(d,replaces=first["id"])
        stale=self.ask("Подробней",answer["context"])["result"]
        self.assertEqual(stale["kind"],"clarify")
        self.assertFalse(stale["sources"])
        self.assertNotIn("18 %",stale["answer"])
