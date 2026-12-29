"""Explicit human role decisions veto preliminary OCR parties in letter + AOSR."""
import unittest
import io
import json
from zipfile import ZipFile

from server import letter_addressee, forms
from test_contract_declared_aliases import LINES, projection
import test_letter_addressee as helpers
from test_letter_image_brand import raster_letter
from test_primary_work_request import completed_captions
from test_shared_library import session


def role_fact(key, value, state="pending", **changes):
    return dict(key=key,value=value,raw=value,group="",ref="Стр. 1 · 11",state=state,**changes)


class ReviewedRoleGate(unittest.TestCase):
    def test_pending_untouched_and_exact_confirmed_aliases_pass(self):
        d=projection(LINES)
        short="ООО «Вектор»"
        full="Общество с ограниченной ответственностью «Проектная Компания Северный Вектор»"
        for value in (short,full,full+" ("+short+")"):
            for state in ("pending","confirmed"):
                with self.subTest(value=value,state=state):
                    d["facts"]=[role_fact("Подрядчик",value,state)]
                    self.assertEqual(letter_addressee.pdf_preamble_gate(d)[1],"ok")
        # Unrelated edits do not suppress the name proof.
        d["facts"]=[role_fact("Сумма","999","rejected")]
        self.assertEqual(letter_addressee.pdf_preamble_gate(d)[1],"ok")

    def test_review_conflicts_veto_pair_and_do_not_adopt_relative_role(self):
        short="ООО «Вектор»"
        cases={
            "explicit rejection":role_fact("Подрядчик",short,"rejected"),
            "confirmed other name":role_fact("Подрядчик","ООО «Другая организация»","confirmed"),
            "confirmed other formal role":role_fact("Заказчик",short,"confirmed"),
            "manual value":dict(role_fact("Подрядчик",short,"confirmed"),value="ООО «Иное название»"),
            "manual name of field":dict(role_fact("Сумма",short,"confirmed"),source_key="Подрядчик"),
            "manual added same role":dict(role_fact("Подрядчик",short,"confirmed"),raw="",source_key="",ref="Вручную"),
            "mixed full short pair":role_fact("Подрядчик",
                "Общество с ограниченной ответственностью «Чужое полное название» (ООО «Вектор»)","confirmed"),
            "wrong legal type":role_fact("Подрядчик","АО «Вектор»","confirmed"),
        }
        for reason,decision in cases.items():
            with self.subTest(reason=reason):
                d=projection(LINES)
                d["facts"]=[decision]
                self.assertEqual(letter_addressee.pdf_preamble_gate(d),(None,"reviewed-party-conflict"))
        # Old revisions without source_key use the first review snapshot.
        d=projection(LINES)
        d["history"]=[{"facts":[role_fact("Подрядчик",short)]}]
        d["facts"]=[role_fact("Сумма",short,"confirmed")]
        self.assertEqual(letter_addressee.pdf_preamble_gate(d),(None,"reviewed-party-conflict"))


@unittest.skipUnless(helpers.extraction_ready(),"Actual Russian OCR required")
class ReviewedPdfPartyAPI(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask

    def test_real_ocr_preserve_pending_and_matching_review_then_reject_both_drafts(self):
        c=session();p=self.fresh_root(c)
        letter,_,_=raster_letter("Условная Линия")
        self.put_root(c,p,"Прежнее письмо.docx",letter,"organization")
        lines=[l.replace("Линия Света","Условная Линия") for l in LINES]+[
            "Подрядчик: ООО «Вектор»","Субподрядчик: ООО «Условная Линия»"
        ]
        pdf=helpers.scan_pdf(lines)
        contract=self.put_root(c,p,"Договор субподряда.pdf",pdf,"project")
        self.assertEqual(letter_addressee.pdf_preamble_gate(contract)[1],"ok")
        self.assertTrue(any(f["key"]=="Подрядчик" for f in contract["facts"]))
        self.assertTrue(any(f["key"]=="Субподрядчик" for f in contract["facts"]))
        sample=completed_captions("Акт освидетельствования скрытых работ",
                                  ["Подрядчик","Субподрядчик","Заказчик","Наименование скрытых работ"])
        self.put_root(c,p,"Форма скрытых работ.docx",sample,"knowledge")

        def issue():
            letter=self.ask(c,p,"Составь письмо на заказчика о проверке допуска")
            act=self.ask(c,p,"Составь АОСР на монтаж опор Ф-91")
            return letter,act

        def review(doc, reject=False, manual=False):
            facts=[{ "key":f["key"],"value":"ООО «Ручное изменение»" if manual and f["key"]=="Подрядчик" else f["value"],
                     "ref":f["ref"],"state":"rejected" if reject and f["key"]=="Подрядчик" else "confirmed"}
                   for f in doc["facts"]]
            c.post(p+"/docs/"+doc["id"]+"/review",json={
                "kind":"subcontract","scope":"project","status":"confirmed","version":doc["revision"],"facts":facts
            }).raise_for_status()
            return c.get(p+"/docs/"+doc["id"]).raise_for_status().json()

        pending_letter,pending_act=issue()
        self.assertIn("provisional",pending_letter["letterAddressee"])
        self.assertEqual({v["formalRole"] for v in pending_act["mappedParticipants"]["context"]},{"Подрядчик","Субподрядчик"})
        contract=review(contract)
        self.assertEqual(letter_addressee.pdf_preamble_gate(contract)[1],"ok")
        matching_letter,matching_act=issue()
        self.assertIn("provisional",matching_letter["letterAddressee"])
        self.assertEqual({v["formalRole"] for v in matching_act["mappedParticipants"]["context"]},{"Подрядчик","Субподрядчик"})
        for d in (matching_letter,matching_act):
            self.assertEqual(d["stage"],"verified",d.get("failure"))
            self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,200)

        contract=review(contract,reject=True)
        self.assertEqual(letter_addressee.pdf_preamble_gate(contract),(None,"reviewed-party-conflict"))
        for d in (matching_letter,matching_act):
            # Review may eagerly rebuild the active draft; old evidence is
            # either denied or replaced by a new safe blank-role artifact.
            for endpoint in ("word","package"):
                reply=c.get(p+"/orders/"+d["id"]+"/"+endpoint)
                if reply.status_code!=200:
                    self.assertEqual(reply.status_code,409)
                    continue
                if endpoint=="package":
                    with ZipFile(io.BytesIO(reply.content)) as z:
                        manifest=json.loads(z.read("manifest.json"))
                        self.assertFalse(manifest["mappedParticipants"],manifest["mappedParticipants"])
                        self.assertNotIn("provisional",manifest["letterAddressee"])
                        word=z.read("draft.docx")
                else:
                    word=reply.content
                with ZipFile(io.BytesIO(word)) as z:
                    text=" ".join(forms.content(p) for p in forms.xml(z.read("word/document.xml")).iter(forms.W+"p"))
                self.assertNotIn("ООО «Вектор»",text)
                self.assertNotIn("Проектная Компания Северный Вектор",text)
        stopped_letter,stopped_act=issue()
        self.assertNotIn("provisional",stopped_letter["letterAddressee"])
        self.assertEqual(stopped_act["mappedParticipants"],{})
        self.assertEqual(c.get(p+"/docs/"+contract["id"]+"/file").content,pdf)

        contract=review(contract,manual=True)
        self.assertEqual(letter_addressee.pdf_preamble_gate(contract),(None,"reviewed-party-conflict"))
        stopped_letter,stopped_act=issue()
        self.assertNotIn("provisional",stopped_letter["letterAddressee"])
        self.assertEqual(stopped_act["mappedParticipants"],{})


if __name__=="__main__":
    unittest.main()
