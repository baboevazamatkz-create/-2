"""Completed native letter: discard ordinary links only; never reuse originals."""
import io
import json
import unittest
from zipfile import ZipFile

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi import HTTPException

from server import forms, letter_sample
from test_letter_sample import letter
from test_shared_library import project, session


def add_link(p, target, label="OLD LINK LABEL"):
    rid = p.part.relate_to(target, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rid)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = label
    run.append(text)
    link.append(run)
    p._p.append(link)
    return rid


def raw(doc):
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def link_letter(target="mailto:old@example.invalid"):
    doc = Document(io.BytesIO(letter("Петров", "ПРЕЖНИЙ")))
    # Typical executor/contact hyperlink below the signature.
    add_link(doc.add_paragraph(), target)
    return doc


class LetterSourceHyperlinks(unittest.TestCase):
    def assert_blocked(self, doc):
        data = raw(doc)
        self.assertIsNone(letter_sample.safe_inspect(data))
        self.assertEqual(letter_sample.raw_letter_state(data), "ambiguous")
        with self.assertRaises(HTTPException):
            with ZipFile(io.BytesIO(data)) as z:
                forms.verify_letter_reconstruction_source(z)

    def test_http_automatic_single_completed_letter_safe_clean_export(self):
        c = session()
        p = project(c, "Самостоятельное письмо")
        source = link_letter()
        # A visible linked label that matches own organization must not
        # cross into the new letter as a trusted stationery title.
        cell = source.tables[0].cell(0, 0)
        cell.text = ""
        add_link(cell.paragraphs[0], "https://old.example.invalid/contact", "ООО «Фиктивный Маяк»")
        original = raw(source)
        with ZipFile(io.BytesIO(original)) as z:
            with self.assertRaises(HTTPException):
                forms.verify_passive(z)  # no relaxation for reused package
            forms.verify_letter_reconstruction_source(z)
        doc_id = c.post(
            p + "/upload", params={"scope": "organization", "block": "company"},
            files={"file": ("О корректировке спецификации.docx", original)}
        ).raise_for_status().json()["uploaded"]
        c.post(
            p + "/upload", params={"scope": "project", "block": "site"},
            files={"file": ("Письмо другого участника.docx", letter("Иванов", "ЧУЖОЙ"))}
        ).raise_for_status()
        result = c.post(p + "/command", json={
            "query": "Составь письмо заказчику о направлении перечня замечаний.",
            "automatic": True,
        }).raise_for_status().json()
        self.assertEqual(result["result"]["kind"], "draft", result["result"])
        draft = result["project"]["drafts"][0]
        self.assertEqual(draft["activeTemplate"], doc_id)
        self.assertEqual(c.get(p + "/docs/" + doc_id + "/file").raise_for_status().content, original)
        # The actual export must be clean and retain neither old target nor
        # hyperlink text or relationship; all new old-data controls remain.
        url = p + "/orders/" + draft["id"]
        w = c.get(url + "/word")
        self.assertEqual(w.status_code, 200, w.text[:300] if w.status_code != 200 else "")
        z = c.get(url + "/package").raise_for_status()
        with ZipFile(io.BytesIO(w.content)) as output:
            forms.verify_passive(output)
            xml = "\n".join(output.read(n).decode() for n in output.namelist()
                            if n.endswith((".xml", ".rels")))
            for old in ("old@example.invalid", "old.example.invalid", "OLD LINK LABEL",
                        "Петров", "Иванов", "ПРЕЖНИЙ", "ЧУЖОЙ", "СТАРЫЙ",
                        "TargetMode=\"External\""):
                self.assertFalse(old in xml, old)
            self.assertFalse("ООО «Фиктивный Маяк»" in xml)
            for name in filter(forms.PART.fullmatch, output.namelist()):
                self.assertFalse(list(forms.xml(output.read(name)).iter(forms.W + "hyperlink")))
        with ZipFile(io.BytesIO(z.content)) as output:
            self.assertEqual(output.read("draft.docx"), w.content)
            manifest = json.loads(output.read("manifest.json"))
            self.assertFalse(manifest["sources"][doc_id]["originalIncluded"])
        self.assertEqual(len(Document(io.BytesIO(w.content)).tables[0].rows), 3)

    def test_unknown_schemes_local_and_dangerous_uri_are_blocked(self):
        for target in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                       "https://" + "fixture-user" + ":" + "fixture-not-a-password" + "@example.invalid", "https:///missing-host",
                       "mailto:old@example.invalid?subject=%0D%0Ainject",
                       "https://example.invalid/a%00x", "https://example.invalid:NaN",
                       "https://example.invalid/a%5Cx"):
            with self.subTest(target=target):
                self.assert_blocked(link_letter(target))

    def test_non_hyperlink_external_relationships_not_allowed(self):
        for kind in (RT.IMAGE, RT.OLE_OBJECT, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate"):
            with self.subTest(kind=kind):
                doc = Document(io.BytesIO(letter("Петров", "ПРЕЖНИЙ")))
                doc.part.relate_to("https://example.invalid/old", kind, is_external=True)
                self.assert_blocked(doc)

    def test_hyperlink_relationship_orphan_and_misused_reference_blocked(self):
        doc = Document(io.BytesIO(letter("Петров", "ПРЕЖНИЙ")))
        doc.part.relate_to("https://example.invalid/old", RT.HYPERLINK, is_external=True)
        self.assert_blocked(doc)
        doc = link_letter()
        rid = next(r.rId for r in doc.part.rels.values() if r.reltype == RT.HYPERLINK)
        drawing = next(doc.paragraphs[0]._p.iter(qn("a:blip")))
        drawing.set(qn("r:link"), rid)
        self.assert_blocked(doc)

    def test_field_code_still_blocked_even_with_valid_link(self):
        doc = link_letter()
        p = doc.add_paragraph()
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), 'INCLUDETEXT "file:///etc/passwd"')
        p._p.append(field)
        self.assert_blocked(doc)

    def test_valid_footer_and_body_links_are_discarded(self):
        source = link_letter("https://example.invalid/path")
        add_link(source.sections[0].footer.paragraphs[0], "mailto:other@example.invalid", "FOOTER-LINK")
        derived = letter_sample.derive(raw(source), preserve_logo=True, company_name="Фиктивный Маяк")
        self.assertIsNotNone(derived)
        with ZipFile(io.BytesIO(derived["raw"])) as z:
            forms.verify_passive(z)
            xml = "\n".join(z.read(n).decode() for n in z.namelist()
                            if n.endswith((".xml", ".rels")))
            self.assertNotIn("example.invalid", xml)
            self.assertNotIn("OLD LINK LABEL", xml)
            self.assertNotIn("FOOTER-LINK", xml)


class SingleExplicitOwnBanner(unittest.TestCase):
    def source(self):
        from PIL import Image
        from docx.shared import Inches
        image=io.BytesIO()
        Image.new("RGB",(1200,300),"white").save(image,format="PNG")
        d=Document()
        d.add_paragraph().add_run().add_picture(io.BytesIO(image.getvalue()),width=Inches(6))
        d.add_paragraph("Старый адресат")
        d.add_paragraph("Уважаемый старый адресат!")
        d.add_paragraph("Старое содержание: не относится к новому поручению.")
        d.add_paragraph("С уважением, прежний подписант")
        add_link(d.add_paragraph(),"mailto:old@example.invalid")
        return raw(d)

    def exercise(self, name):
        from unittest.mock import patch
        from server import letter_image_brand
        def read(logo):
            # Isolate the selection gate here; real raster extraction is
            # separately exercised by existing native OCR holdouts.
            if name is None:
                return None,"ocr-not-performed"
            return dict(full="Общество с ограниченной ответственностью «"+name+"»",
                        short="ООО «"+name+"»", abbreviationRead="ООО",
                        imageDigest=logo["digest"],originalImageDigest=logo["originalDigest"],
                        width=logo["width"],height=logo["height"],
                        graphicRef="Абзац 1 · ведущее изображение",rowHashes={},
                        lowConfidence=False,method="leading-raster-full-short-v1"),"ok"
        c=session()
        # The actual application accepts an ordinary display card with no
        # quotation marks around the legally typed organization title.
        result=c.post("/api/projects?own=company",json={
            "project":{"name":"Проверка явной собственной организации"},
            "blocks":[{"id":"site","type":"object","name":"Учебный объект"},
                      {"id":"company","type":"organization","kind":"Генподрядчик",
                       "name":"ООО Фиктивный Маяк"}],
        }).raise_for_status().json()
        p="/api/p/"+result["project"]["id"]
        doc_id=c.post(p+"/upload",params={"scope":"organization","block":"company"},
                      files={"file":("О согласовании.txt.docx",self.source())}).raise_for_status().json()["uploaded"]
        with patch.object(letter_image_brand,"read_gate",side_effect=read) as worker:
            result=c.post(p+"/command",json={"query":"Составь письмо о новом допуске",
                                              "automatic":True}).raise_for_status().json()
            if name not in (None,"Фиктивный Маяк"):
                self.assertEqual(result["result"]["kind"],"clarify")
                self.assertFalse(result["project"]["drafts"])
                return
            self.assertEqual(result["result"]["kind"],"draft")
            draft=result["project"]["drafts"][0]
            self.assertEqual(draft["activeTemplate"],doc_id)
            meta=c.get(p+"/docs/"+doc_id).raise_for_status().json()["letterDerived"]
            expect=name is not None
            self.assertEqual(meta["logoRetained"],expect)
            self.assertEqual(meta["singleImageRetained"],expect)
            w=c.get(p+"/orders/"+draft["id"]+"/word").raise_for_status()
            self.assertEqual(len(Document(io.BytesIO(w.content)).inline_shapes),int(expect))
            # Retained proof is independently read again on first delivery.
            if expect:
                self.assertGreaterEqual(worker.call_count,2)

    def test_only_exact_explicit_company_banner_is_retained(self):
        self.exercise("Фиктивный Маяк")

    def test_conflicting_banner_blocks_selection(self):
        self.exercise("Другая компания")

    def test_missing_banner_proof_keeps_geometry_without_image(self):
        self.exercise(None)

    def test_company_display_comparison_is_exact_including_legal_form(self):
        from server.letter_layout_class import known_company
        pair=[["ООО","условное имя"],["ООО","условное имя"]]
        for name in ("Условное имя","ООО Условное имя","ООО «Условное имя»"):
            self.assertTrue(known_company(pair,name),name)
        for name in ("АО Условное имя","ООО Условное имя плюс","ООО Условноеимя","Условное"):
            self.assertFalse(known_company(pair,name),name)
