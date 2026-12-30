"""Scoped explicit full/short aliases in contract OCR; no global fuzzy matching."""
import io
import json
import unittest
from hashlib import sha256
from zipfile import ZipFile

from server import letter_addressee, party_names
import test_letter_addressee as helpers
from test_letter_image_brand import raster_letter
from test_shared_library import session

LINES=[
    "ДОГОВОР СУБПОДРЯДА № ОП-34",
    "г. Учебный",
    "Общество с ограниченной ответственностью",
    "«Проектная Компания Северный Вектор»",
    "(ООО «Вектор») (далее —",
    "«Подрядчик»), в лице уполномоченного лица,",
    "Общество с ограниченной ответственностью «Линия Света»",
    "(ООО «Линия Света») (далее —",
    "«Субподрядчик»), в лице уполномоченного лица,",
    "заключили настоящий договор о нижеследующем.",
]


def projection(lines):
    return {"name":"Договор субподряда.pdf","ocr":True,
            "lines":[{"ref":f"Стр. 1 · {i}","text":v} for i,v in enumerate(lines,1)],
            "pdf_coverage":{"total":85,"first":1,"completed":85,"incomplete":[5,10,15]},
            "uncertain":[],"warnings":["PDF прочитан частично: отдельные страницы не прочитаны."]}


class ExplicitAliases(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask
    assert_slot=helpers.LetterRecipient.assert_slot

    def test_scoped_aliases_and_complete_first_page_of_partial_contract(self):
        doc=projection(LINES)
        proof,reason=letter_addressee.pdf_preamble_gate(doc)
        self.assertEqual(reason,"ok")
        self.assertEqual(len(proof["parties"]),2)
        upstream=proof["parties"][0]
        self.assertEqual(upstream["company"],"ООО «Вектор»")
        self.assertEqual(upstream["displayCompany"],"Общество с ограниченной ответственностью «Проектная Компания Северный Вектор» (ООО «Вектор»)")
        self.assertEqual(upstream["role"],"Подрядчик")
        self.assertIn("Стр. 1 · 4",upstream["rowHashes"])
        self.assertIn("Стр. 1 · 5",upstream["rowHashes"])
        self.assertIn("Стр. 1 · 6",upstream["rowHashes"])
        # The explicit pair is never installed as a global synonym.
        self.assertFalse(party_names.equal_identity(upstream["fullCompany"],upstream["company"]))
        hit,relative=letter_addressee.target(proof["parties"],"ООО «Линия Света»","",
            "Заказчик",strict=True,own_full="Общество с ограниченной ответственностью «Линия Света»")
        self.assertEqual(hit["company"],"ООО «Вектор»")
        self.assertTrue(relative)
        self.assertIsNone(letter_addressee.target(proof["parties"],"ООО «Линия Света»","",
            "Заказчик",strict=True,own_full="Общество с ограниченной ответственностью «Иной Линия Света»"))
        doc["pdf_coverage"]["incomplete"].append(1)
        self.assertEqual(letter_addressee.pdf_preamble_gate(doc)[1],"incomplete-first-page")

    def test_unquoted_user_cards_match_exact_contract_alias_not_fuzzy(self):
        from types import SimpleNamespace
        parties=letter_addressee.pdf_preamble(projection(LINES))["parties"]
        own={"id":"our","type":"organization","kind":"Генподрядчик","name":"ООО Линия Света"}
        client={"id":"client","type":"organization","kind":"Заказчик","name":"ООО Вектор"}
        g=SimpleNamespace(blocks={"our":own,"client":client},p={"own":"our"})
        hit,relative=letter_addressee.target(parties,own["name"],own["kind"],"Заказчик",graph=g)
        self.assertTrue(relative)
        self.assertEqual(hit["company"],"ООО «Вектор»")
        self.assertIsNone(party_names.exact_identity(own["name"]))
        client["name"]="АО Вектор"
        self.assertIsNone(letter_addressee.target(parties,own["name"],own["kind"],"Заказчик",graph=g))
        client["name"]="ООО Векторы"
        self.assertIsNone(letter_addressee.target(parties,own["name"],own["kind"],"Заказчик",graph=g))

    def test_overlapping_and_incompatible_aliases_fail_closed(self):
        duplicate=LINES.copy()
        duplicate[4]="(ООО «Линия Света») (далее —"
        self.assertEqual(letter_addressee.pdf_preamble_gate(projection(duplicate))[1],"same-or-overlapping-legal-party")
        different_type=LINES.copy()
        different_type[4]="(АО «Вектор») (далее —"
        self.assertIsNone(letter_addressee.pdf_preamble(projection(different_type)))
        # Cross aliases are conflicting even when short names differ.
        overlapping=LINES.copy()
        overlapping[3]="«Линия Света»"
        self.assertEqual(letter_addressee.pdf_preamble_gate(projection(overlapping))[1],"same-or-overlapping-legal-party")

    def test_real_raster_brand_and_distinct_contract_alias_word_zip(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Южная Линия")
        self.put_root(c,p,"Прежний бланк письма.docx",raw,"organization")
        pdf=helpers.scan_pdf([line.replace("Линия Света","Южная Линия") for line in LINES])
        contract=self.put_root(c,p,"Договор субподряда.pdf",pdf,"project")
        proof,reason=letter_addressee.pdf_preamble_gate(contract)
        self.assertEqual(reason,"ok",contract["lines"])
        d=self.ask(c,p,"Составь письмо на заказчика о доп авансировании")
        self.assertIn("provisional",d["letterAddressee"],d["warnings"])
        value="Общество с ограниченной ответственностью «Проектная Компания Северный Вектор» (ООО «Вектор»)"
        candidate=d["letterAddressee"]["provisional"]
        self.assertEqual(candidate["value"],value)
        self.assertEqual(candidate["formalRole"],"Подрядчик")
        self.assertIsNone(d["fields"]["Адресат"])
        self.assertEqual(candidate["sourceDigest"],sha256(pdf).hexdigest())
        self.assertEqual(candidate["ownImageProof"]["proof"]["short"],"ООО «Южная Линия»")
        self.assert_slot(c,p,d,"Адресат",value)
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["letterAddressee"]["provisional"],candidate)
            self.assertFalse(any(n.startswith("sources/") for n in z.namelist()))
        active=self.ask(c,p,"Составь письмо на заказчика о проверке допуска")
        self.assertEqual(active["letterAddressee"]["provisional"]["value"],value)
        c.post(p+"/docs/"+contract["id"]+"/review",json={"status":"rejected","version":contract["revision"],"facts":[]}).raise_for_status()
        # The active draft is eagerly regenerated after a review. Its
        # refreshed file is blank in this slot; the inactive stale file
        # cannot be issued at all.
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)
        word=self.assert_slot(c,p,active,"Адресат","")
        self.assertNotIn(value," ".join(helpers.forms.content(para) for para in helpers.contents(word)))
