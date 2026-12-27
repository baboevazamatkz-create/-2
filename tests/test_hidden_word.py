"""Reject invisible output in otherwise approved Word correspondence forms."""

import io
import unittest
from unittest.mock import patch

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from test_shared_library import project, session, upload


def form(mode):
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Контрольная шапка"
    doc.add_paragraph("Исходящая корреспонденция")
    run = doc.add_paragraph().add_run("{{Текст письма}}")
    if mode == "direct":
        run.font.hidden = True
    elif mode == "inherited":
        parent = doc.styles.add_style("AuditHiddenParent", WD_STYLE_TYPE.CHARACTER)
        parent.font.hidden = True
        child = doc.styles.add_style("AuditHiddenChild", WD_STYLE_TYPE.CHARACTER)
        child.base_style = parent
        run.style = child
    elif mode == "default":
        defaults = doc.styles.element.find(qn("w:docDefaults"))
        rpr = defaults.find(qn("w:rPrDefault")).find(qn("w:rPr"))
        rpr.append(OxmlElement("w:vanish"))
    elif mode == "moved":
        element = run._element
        paragraph = element.getparent()
        move = OxmlElement("w:moveFrom")
        move.set(qn("w:id"), "1")
        paragraph.replace(element, move)
        move.append(element)
    else:
        # An unused hidden style and explicit false are normal and harmless.
        doc.styles.add_style("AuditUnused", WD_STYLE_TYPE.PARAGRAPH).font.hidden = True
        run.font.hidden = False
    doc.add_paragraph("Подпись: {{Подписант}}")
    data = io.BytesIO()
    doc.save(data)
    return data.getvalue()


class VisibleWord(unittest.TestCase):
    def build(self, mode):
        client = session()
        path = project(client, "Контроль")
        upload(
            client,
            path,
            "Письмо.docx",
            form(mode),
            "organization",
            "company",
            "letter_form",
        )
        query = "Составь письмо заказчику о пропусках"
        response = (
            client.post(
                path + "/command",
                json={"query": query, "automatic": True},
            )
            .raise_for_status()
            .json()
        )
        draft = response["project"]["drafts"][0]
        data = (
            client.post(
                path + "/orders",
                params={"key": draft["id"], "version": response["project"]["version"]},
                json={
                    "type": "correspondence",
                    "query": query,
                    "template": draft["activeTemplate"],
                    "templateRevision": draft["templates"][0]["revision"],
                    "correspondenceText": "Просим подготовить пропуски.",
                    "partial": True,
                },
            )
            .raise_for_status()
            .json()["project"]["drafts"][0]
        )
        word = client.get(path + "/orders/" + data["id"] + "/word")
        return data, word

    def test_direct_inherited_and_default_hidden_slot_blocked(self):
        for mode in ("direct", "inherited", "default"):
            with self.subTest(mode=mode):
                draft, word = self.build(mode)
                self.assertFalse(draft["artifact"])
                self.assertIn("скрытый", draft["failure"])
                self.assertEqual(word.status_code, 409)

    def test_tracked_move_blocked(self):
        draft, word = self.build("moved")
        self.assertFalse(draft["artifact"])
        self.assertIn("Примите исправления", draft["failure"])
        self.assertEqual(word.status_code, 409)

    def test_preexisting_hidden_artifact_is_not_grandfathered(self):
        # Simulate a file created before the visibility validation existed.
        with patch("server.forms.visible_text_styles"):
            client = session()
            path = project(client, "Ранний скрытый бланк")
            upload(
                client,
                path,
                "Письмо.docx",
                form("direct"),
                "organization",
                "company",
                "letter_form",
            )
            query = "Составь письмо заказчику о пропусках"
            response = (
                client.post(
                    path + "/command",
                    json={"query": query, "automatic": True},
                )
                .raise_for_status()
                .json()
            )
            draft = response["project"]["drafts"][0]
            saved = (
                client.post(
                    path + "/orders",
                    params={
                        "key": draft["id"],
                        "version": response["project"]["version"],
                    },
                    json={
                        "type": "correspondence",
                        "query": query,
                        "template": draft["activeTemplate"],
                        "templateRevision": draft["templates"][0]["revision"],
                        "correspondenceText": "Просим подготовить пропуски.",
                        "partial": True,
                    },
                )
                .raise_for_status()
                .json()["project"]["drafts"][0]
            )
            self.assertEqual(saved["stage"], "verified")
        url = path + "/orders/" + saved["id"]
        self.assertEqual(client.get(url + "/word").status_code, 409)
        self.assertEqual(client.get(url + "/package").status_code, 409)

    def test_visible_slot_with_unused_hidden_style_and_false_is_allowed(self):
        draft, word = self.build("visible")
        self.assertEqual(draft["stage"], "verified")
        self.assertEqual(word.status_code, 200)
        doc = Document(io.BytesIO(word.content))
        runs = [r for p in doc.paragraphs for r in p.runs if "Просим" in r.text]
        self.assertEqual(len(runs), 1)
        self.assertIs(runs[0].font.hidden, False)
        self.assertIn("ЧЕРНОВИК", runs[0].text)
