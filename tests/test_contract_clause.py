"""Contract clause readouts stay literal, scoped and visibly preliminary."""
import unittest
from copy import deepcopy
from unittest.mock import patch

from server.contract_clause import information_readout, total_readout
from server.evidence import Evidence
from server.quantities import cost
from test_shared_library import project, session, upload


def source(doc_id="contract", status="review", kind="subcontract"):
    text=[
        "Договор субподряда № С-418",
        "ООО «Омега» (далее — «Подрядчик»), и",
        "ООО «Меридиан» (далее — «Субподрядчик») заключили договор.",
        "3. Цена договора и порядок расчётов",
        "3.1. Цена договора согласно приложению № 2 является",
        "предельной и составляет 12 345 600 (двенадцать миллионов) рублей 00",
        "копеек, без учёта НДС, который начисляется дополнительно.",
        "3.2. Аванс составляет 1 234 560 рублей.",
        "8. Адреса и платежные реквизиты сторон",
    ]
    rows=[dict(ref=f"Стр. 1 · {i}",text=t) for i,t in enumerate(text,1)]
    rows += [dict(ref="Стр. 2 · 1",text="ООО «Омега» ООО «Меридиан»"),
             dict(ref="Стр. 2 · 2",text="ИНН: 12345 ИНН: 98765")]
    return dict(id=doc_id,name=doc_id+".pdf",scope="project",kind=kind,
                status=status,version=1,revision="rev-"+doc_id,digest="fake",
                blocks=["site"],lines=rows,facts=[],warnings=[],uncertain=[],ocr=True,
                pdf_coverage=dict(total=2,completed=2,incomplete=[]))


def graph(docs, q="Какая общая цена по договору?"):
    p=dict(id="synthetic",blocks=[dict(id="root",type="project",name="Город"),
                                 dict(id="site",type="object",name="Площадка")],
           links=[],docs=docs)
    return Evidence(p,q)


class ContractClause(unittest.TestCase):
    def test_joint_declared_roles_and_identity_from_header_only(self):
        doc=source()
        answer,refs=information_readout(graph([doc],"Кто подрядчик и субподрядчик по договору?"))
        self.assertIn("Омега",answer)
        self.assertIn("Меридиан",answer)
        doc["lines"][0]["text"]="Договор субподряда № С-418 от 18.08.2028"
        # Date regex is scoped to heading/preamble, not a later appendix.
        answer,refs=information_readout(graph([doc],"Какой номер и дата договора?"))
        self.assertIn("С-418",answer)
        self.assertIn("18.08.2028",answer)
        doc["lines"][0]["text"]="Договор субподряда №"
        doc["name"]="Договор от 14.06.2028.pdf"
        answer,refs=information_readout(graph([doc],"Какой номер и дата договора?"))
        self.assertIn("не удалось",answer)
        self.assertIn("не подтверждение",answer)
        self.assertIn("14.06.2028",answer)

    def test_pending_scanned_total_across_adjacent_rows(self):
        g=graph([source()])
        answer, refs=cost(g,[])
        self.assertIn("12 345 600 рублей",answer)
        self.assertIn("без учёта НДС",answer)
        self.assertIn("сверьте оригинал",answer)
        self.assertNotIn("1 234 560",answer)
        self.assertTrue(all(r["provisional"] and r["sourceStatus"]=="review" for r in refs))
        self.assertEqual([r["ref"] for r in refs],
                         ["Стр. 1 · 5","Стр. 1 · 6","Стр. 1 · 7"])
        self.assertFalse(g.docs)  # no graph fact promotion

    def test_confirmed_ocr_remains_provisional_but_retains_actual_source_status(self):
        answer, refs = total_readout(graph([source(status="confirmed")]))
        self.assertIn("12 345 600",answer)
        self.assertTrue(all(r["provisional"] and r["sourceStatus"]=="confirmed" for r in refs))

    def test_never_use_unrelated_amount_or_work_query(self):
        doc=source()
        doc["lines"][4]["text"]="3.1. Аванс согласно приложению № 2 является"
        self.assertIsNone(total_readout(graph([doc])))
        self.assertIsNone(total_readout(graph([source()], "Сколько стоит монтаж кабелей по договору?")))
        doc=source()
        doc["lines"][6]["ref"]="Стр. 2 · 1"
        doc["lines"][5]["ref"]="Стр. 1 · 15" # physically discontinuous rows
        self.assertIsNone(total_readout(graph([doc])))

    def test_unreviewed_amendments_and_competing_scans_fail_closed(self):
        self.assertIsNone(total_readout(graph([source(),source("other")])))
        self.assertIsNone(total_readout(graph([source(),source("change",kind="amendment")])))
        doc=source();doc["pdf_coverage"]["incomplete"]=[2]
        self.assertIsNone(total_readout(graph([doc])))
        doc=source();doc["scope"]="knowledge"
        self.assertIsNone(total_readout(graph([doc])))

    def test_incomplete_other_page_keeps_literal_price_and_parties_without_promoting(self):
        from server.contract_clause import partial_total_readout
        doc=source()
        doc["pdf_coverage"]["incomplete"]=[2]
        self.assertIsNone(total_readout(graph([doc])))
        answer,refs=partial_total_readout(graph([doc]))
        self.assertIn("12 345 600",answer)
        self.assertIn("актуальность всей суммы не установлена",answer)
        self.assertTrue(all(r["unresolvedPrice"] and r["provisional"] for r in refs))
        self.assertIn("12 345 600",cost(graph([doc]),[])[0])
        answer,refs=information_readout(graph([doc],"Кто стороны договора?"))
        self.assertIn("Омега",answer)
        self.assertIn("Договор прочитан не полностью",answer)
        self.assertTrue(all(r["partialRead"] and r["provisional"] for r in refs))
        doc["pdf_coverage"]["incomplete"]=[1]
        self.assertIsNone(partial_total_readout(graph([doc])))
        self.assertIsNone(information_readout(graph([doc],"Кто стороны договора?")))
        doc["pdf_coverage"]["incomplete"]=[2]
        doc["uncertain"]=["Стр. 1 · 6"]
        self.assertIsNone(partial_total_readout(graph([doc])))
        self.assertIsNone(partial_total_readout(graph([doc,source("change",kind="amendment")])))

    def test_direct_party_query_has_formal_roles_and_original_rows(self):
        q="Кто стороны договора?"
        answer,refs=information_readout(graph([source()],q))
        self.assertIn("Подрядчик: ООО «Омега»",answer)
        self.assertIn("Субподрядчик: ООО «Меридиан»",answer)
        self.assertNotIn("Заказчик:",answer)
        self.assertTrue(all(r["provisional"] for r in refs))

    def test_natural_language_party_and_requisites_variants(self):
        for q in ("Какие организации являются сторонами договора?", "Кто является подрядчиком по договору?",
                  "Назови участников договора", "Кто заключил договор?"):
            with self.subTest(q=q):
                answer, _ = information_readout(graph([source()],q))
                self.assertIn("Омега",answer)
                self.assertIn("Меридиан",answer)
        for q in ("Назови реквизиты сторон договора", "Дай юридические реквизиты из договора",
                  "Перечисли реквизиты организаций по договору"):
            with self.subTest(q=q):
                answer, _ = information_readout(graph([source()],q))
                self.assertIn("странице 2",answer)
        for q in ("Какова ответственность сторон договора?", "Кто подписал договор?",
                  "Когда стороны договора должны оплатить аванс?"):
            self.assertIsNone(information_readout(graph([source()],q)))

    def test_malformed_ocr_number_and_competing_amount_are_not_salvaged(self):
        bad=source()
        bad["lines"][4]["text"]="3.1. Цена договора составляет 12 34 567 рублей."
        bad["lines"][5]["text"]="Окончание пункта."
        self.assertIsNone(total_readout(graph([bad])))
        bad=source()
        bad["lines"][4]["text"]="3.1. Цена договора составляет 1 000 рублей, включая НДС 200 рублей; 300 рублей."
        bad["lines"][5]["text"]="Окончание пункта."
        self.assertIsNone(total_readout(graph([bad])))

    def test_requisites_dont_assign_flattened_ocr_digits(self):
        answer,refs=information_readout(graph([source()],"Какие реквизиты сторон договора?"))
        self.assertIn("странице 2",answer)
        self.assertNotIn("12345",answer)
        self.assertNotIn("98765",answer)
        self.assertTrue(any(r["ref"]=="Стр. 2" for r in refs))

    def test_api_new_unreviewed_native_contract_clauses(self):
        c=session(); p=project(c,"Новый объект")
        raw="""Договор субподряда № С-22
Цена договора в соответствии с приложением составляет 18 765 432 рубля без НДС."""
        d=upload(c,p,"Договор субподряда.txt",raw.encode(),"project","site","subcontract",confirm=False)
        with patch("server.providers.ask",side_effect=AssertionError), patch("server.providers.remote",side_effect=AssertionError):
            result=c.post(p+"/command",json={"query":"Какая общая цена по договору?"}).raise_for_status().json()["result"]
        self.assertIn("18 765 432 рубля",result["answer"],result)
        self.assertTrue(result["sources"])
        self.assertTrue(result["sources"][0]["provisional"])
        self.assertEqual(c.get(p+"/docs/"+d["id"]).json()["status"],"review")
