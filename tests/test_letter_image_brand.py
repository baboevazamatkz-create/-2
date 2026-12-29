"""HTTP/Word proof on a raster-only leading company banner, no user records."""
import io
import json
import unittest
from hashlib import sha256
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from docx.shared import Inches
from PIL import Image, ImageDraw, ImageFont

from server import extraction, forms, party_names
import test_letter_addressee as helpers
from test_shared_library import session


def graphic(lines):
    image=Image.new("RGB",(1824,534),"white")
    font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",38)
    draw=ImageDraw.Draw(image)
    for i,line in enumerate(lines):
        draw.text((55,50+i*86),line,font=font,fill="black")
    out=io.BytesIO();image.save(out,format="PNG")
    return out.getvalue()


def raster_letter(company="Линия Света",short=None):
    main=graphic(["МАРКА ОРГАНИЗАЦИИ",
                  "Общество с ограниченной ответственностью «"+company+"»",
                  "000 «"+(short or company)+"»]",
                  "Филиал. Учебный адрес"])
    decoy=graphic(["Общество с ограниченной ответственностью «Старый адресат»",
                   "ООО «Старый адресат»"])
    d=Document()
    d.add_paragraph().add_run().add_picture(io.BytesIO(main),width=Inches(6))
    d.add_paragraph("")
    table=d.add_table(rows=1,cols=2)
    table.cell(0,0).text="Прежняя дата"
    table.cell(0,1).text="Прежний номер"
    d.add_paragraph("Кому: старый адресат")
    d.add_paragraph().add_run().add_picture(io.BytesIO(decoy),width=Inches(5))
    d.add_paragraph("Уважаемый прежний руководитель!")
    d.add_paragraph("Прежнее содержание письма не имеет отношения к новому поручению.")
    d.add_paragraph("С уважением, СТАРАЯ ПОДПИСЬ")
    out=io.BytesIO();d.save(out)
    return out.getvalue(), main, decoy


class ImageBrand(unittest.TestCase):
    fresh_root=helpers.LetterRecipient.fresh_root
    put_root=helpers.LetterRecipient.put_root
    ask=helpers.LetterRecipient.ask
    assert_slot=helpers.LetterRecipient.assert_slot

    def test_raster_only_form_and_scanned_contract_both_provisional(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,main,decoy=raster_letter()
        form=self.put_root(c,p,"Прежнее письмо.docx",raw,"organization")
        pdf=helpers.scan_pdf(helpers.PREAMBLE)
        contract=self.put_root(c,p,"Договор субподряда.pdf",pdf,"project")
        with patch.object(extraction,"parse_worker",wraps=extraction.parse_worker) as worker:
            d=self.ask(c,p,"Составь письмо на заказчика о доп авансировании")
            self.assertIn("provisional",d["letterAddressee"],d["warnings"])
            candidate=d["letterAddressee"]["provisional"]
            self.assertIsNone(d["fields"]["Адресат"])
            self.assertTrue(d["autoDraft"]["neutral"])
            self.assertEqual(candidate["value"],"ООО «Северный Мост»")
            self.assertEqual(candidate["formalRole"],"Подрядчик")
            self.assertTrue(candidate["relative"])
            self.assertEqual(candidate["sourceDigest"],sha256(pdf).hexdigest())
            self.assertEqual(candidate["doc"],contract["id"])
            own=candidate["ownImageProof"]
            self.assertEqual(own["proof"]["short"],"ООО «Линия Света»")
            self.assertEqual(own["sourceDigest"],sha256(raw).hexdigest())
            self.assertEqual(own["proof"]["originalImageDigest"],sha256(main).hexdigest())
            self.assertEqual(own["doc"],form["id"])
            self.assertEqual(d["letterAddressee"]["ownImageProof"],own)
            word=self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Северный Мост» (Подрядчик по договору)")
            self.assertGreaterEqual(sum(call.args[0]=="png" for call in worker.call_args_list),2)
        with ZipFile(io.BytesIO(word)) as z:
            header=" ".join(forms.content(para) for n in z.namelist() if n.startswith("word/header") and n.endswith(".xml") for para in forms.xml(z.read(n)).iter(forms.W+"p"))
            self.assertIn("[НЕ ПРОВЕРЕНО] Принадлежность шапки и адресат — OCR",header)
            imgs=[sha256(z.read(n)).hexdigest() for n in z.namelist() if n.startswith("word/media/")]
            self.assertEqual(len(imgs),1)
            self.assertNotIn(sha256(decoy).hexdigest(),imgs)
        text=" ".join(forms.content(para) for para in helpers.contents(word))
        self.assertNotIn("СТАРАЯ ПОДПИСЬ",text)
        self.assertNotIn("старый адресат",text)
        self.assertNotIn("⟦",text)
        self.assertIn("о доп авансировании",text)
        with ZipFile(io.BytesIO(c.get(p+"/orders/"+d["id"]+"/package").raise_for_status().content)) as z:
            m=json.loads(z.read("manifest.json"))
            self.assertEqual(m["letterAddressee"]["ownImageProof"],own)
            self.assertEqual(m["letterAddressee"]["provisional"],candidate)
            self.assertNotIn(contract["id"],m["sources"])
            self.assertFalse(m["sources"][form["id"]]["originalIncluded"])
        self.assertEqual(c.get(p+"/docs/"+form["id"]+"/file").content,raw)
        self.assertEqual(c.get(p+"/docs/"+contract["id"]+"/file").content,pdf)
        c.post(p+"/docs/"+form["id"]+"/review",json={"status":"rejected","version":form["revision"],"facts":[]}).raise_for_status()
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
        self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)

    def test_raster_proof_disagreement_and_exact_name_no_fuzzy_match(self):
        self.assertIsNone(party_names.image_brand_pair('Общество с ограниченной ответственностью «Линия Света» 000 «Линия Свето»]'))
        self.assertIsNone(party_names.image_brand_pair('Общество с ограниченной ответственностью «Ёлка» 000 «Елка»]'))
        self.assertEqual(party_names.image_brand_pair('Лого Общество с ограниченной ответственностью «Линия Света» 000 «Линия Света»]')["short"],"ООО «Линия Света»")
        self.assertIsNone(party_names.image_brand_pair('Общество с ограниченной ответственностью «Линия Света» 000 «Линия Света»] ООО «Другая компания»'))
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Линия Света","Линия Свето")
        self.put_root(c,p,"Прежнее письмо.docx",raw,"organization")
        self.put_root(c,p,"Договор.txt",(
            "Договор: Н-1\nСубподрядчик: ООО «Линия Света»\nПодрядчик: ООО «Северный Мост»"
        ).encode(),"project")
        d=self.ask(c,p,"Составь письмо на заказчика о допуске")
        self.assertIsNone(d["fields"]["Адресат"])
        self.assertNotIn("provisional",d["letterAddressee"])
        self.assert_slot(c,p,d,"Адресат","")

    def test_reviewed_contract_still_provisional_if_own_sender_is_raster_only(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Новый Каскад")
        self.put_root(c,p,"Письмо иной компании.docx",raw,"organization")
        # Root-only attachment. A reviewed contract cannot confirm the
        # inferred sender merely because its own party facts are reviewed.
        contract=self.put_root(c,p,"Договор.txt",(
            "Договор: П-17\nСубподрядчик: ООО «Новый Каскад»\nПодрядчик: ООО «Пробная Сфера»"
        ).encode(),"project")
        c.post(p+"/docs/"+contract["id"]+"/review",json={
            "status":"confirmed","kind":"contract","scope":"project","version":contract["revision"],
            "facts":[{"key":f["key"],"value":f["value"],"ref":f["ref"],"state":"confirmed"} for f in contract["facts"]]
        }).raise_for_status()
        d=self.ask(c,p,"Составь письмо в адрес заказчика о допуске")
        self.assertIsNone(d["fields"]["Адресат"])
        a=d["letterAddressee"]["provisional"]
        self.assertEqual(a["proofKind"],"reviewed-contract")
        self.assertEqual(a["value"],"ООО «Пробная Сфера»")
        self.assert_slot(c,p,d,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Пробная Сфера» (Подрядчик по договору)")

    def test_independent_image_reproof_mismatch_blocks_word(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        from server import letter_image_brand
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Северная Линия")
        self.put_root(c,p,"Письмо другой компании.docx",raw,"organization")
        self.put_root(c,p,"Договор.txt",(
            "Договор: Н-4\nСубподрядчик: ООО «Северная Линия»\nПодрядчик: ООО «Контур Проверки»"
        ).encode(),"project")
        read=letter_image_brand.read_gate
        calls=[]
        def changed(logo):
            proof,reason=read(logo)
            calls.append(proof)
            if proof and len(calls)>1:
                return {**proof,"rowHashes":{}},reason
            return proof,reason
        with patch.object(letter_image_brand,"read_gate",side_effect=changed):
            d=self.ask(c,p,"Составь письмо заказчику о согласовании")
            self.assertIn("provisional",d["letterAddressee"],d["warnings"])
            self.assertGreaterEqual(len(calls),2)
            self.assertEqual(c.get(p+"/orders/"+d["id"]+"/word").status_code,409)
            self.assertEqual(c.get(p+"/orders/"+d["id"]+"/package").status_code,409)


    def test_transient_ocr_failure_does_not_permanently_cache_missing_addressee(self):
        if not helpers.extraction_ready():
            self.skipTest("Optional actual OCR resources unavailable")
        from server import letter_image_brand
        c=session();p=self.fresh_root(c)
        raw,_,_=raster_letter("Тестовый Маяк")
        self.put_root(c,p,"Старое письмо организации.docx",raw,"organization")
        self.put_root(c,p,"Договор.txt",(
            "Договор: П-24\nСубподрядчик: ООО «Тестовый Маяк»\nПодрядчик: ООО «Учебная Сфера»"
        ).encode(),"project")
        with patch.object(letter_image_brand,"read_gate",return_value=(None,"ocr-worker-failed")):
            d=self.ask(c,p,"Составь письмо на заказчика о допуске")
            self.assertIsNone(d["fields"]["Адресат"])
            self.assertEqual(d["letterAddressee"]["diagnostic"]["brandImage"],"ocr-worker-failed")
        fresh=self.ask(c,p,"Составь письмо на заказчика о другом допуске")
        self.assertEqual(fresh["letterAddressee"]["provisional"]["value"],"ООО «Учебная Сфера»")
        self.assert_slot(c,p,fresh,"Адресат","[НЕ ПРОВЕРЕНО] ООО «Учебная Сфера» (Подрядчик по договору)")
