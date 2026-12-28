"""Independent holdouts: visible native lines only, not hidden or OCR-only text."""
import io
import json
import shutil
import unittest
from hashlib import sha256
from unittest.mock import patch

from docx import Document
from docx.shared import RGBColor
from test_shared_library import session, project, snapshot, upload
from server import excerpt_intent, excerpt_visibility, local_intent, rag, workflow
from server.extraction import DATA
from server.shared_library import project_view
from server.storage import database, project as load_project


def word(line, hidden=False, white=False):
    d = Document()
    p = d.add_paragraph(line)
    if hidden:
        p.runs[0].font.hidden = True
    if white:
        p.runs[0].font.color.rgb = RGBColor(255, 255, 255)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def pdf(text, mode=0):
    # Minimal valid native PDF, with optional invisible rendering mode.
    content = f"BT /F1 28 Tf 50 740 Td {mode} Tr ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for n, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{n} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        out.extend(f"{offset:010} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{start}\n%%EOF".encode())
    return bytes(out)


class VisibleExcerpts(unittest.TestCase):
    def setUp(self):
        self.client = session()
        self.url = project(self.client, "Учебная документация")

    def native(self, name, data, confirm=True):
        return upload(self.client, self.url, name, data, "knowledge", "rules", "standard", confirm=confirm)

    def inspect(self, question, select):
        owner = sha256(self.client.headers["authorization"][7:].encode()).hexdigest()
        with database() as con:
            p = load_project(con, owner, self.url.split("/")[-1])
            graph = workflow.search_graph(project_view(con, owner, p), question)
            items = excerpt_intent.candidates(con, graph)
            texts = [item.text for item in items]
            def choose(prompt, schema, mode):
                self.assertEqual(mode, "excerpts")
                values = json.loads(prompt)["excerpts"]
                return json.dumps({"handle": next(v["handle"] for v in values if v["excerpt"] == select)})
            with patch.object(local_intent, "complete", side_effect=choose):
                item = excerpt_intent.propose(question, items)
            answer, source = excerpt_intent.render(graph, item)
            self.assertIn(select, answer)
            self.assertIn("не подтверждённый вывод", answer)
            self.assertEqual(source[0]["text"], select)
            return texts, source[0]

    def test_docx_own_visible_text_not_hidden_whitespace_or_neighbor(self):
        quote = "Перед продувкой фильтра перекрывается питающая магистраль."
        hidden = "Перед продувкой фильтра раскрываются секретные сведения."
        white = "Перед продувкой фильтра передается пароль."
        normalized = "Перед продувкой  фильтра открывается задвижка."
        doc = self.native("Инструкция.docx", word(quote))
        self.native("Скрытая.docx", word(hidden, hidden=True))
        self.native("Белая.docx", word(white, white=True))
        self.native("Нормализованная.docx", word(normalized))
        self.native("Непроверенная.docx", word("Перед продувкой фильтра упраздняется регламент."), confirm=False)
        texts, source = self.inspect("Что перед продувкой фильтра?", quote)
        self.assertEqual(source["doc"], doc["id"])
        self.assertEqual(source["ref"], "Абзац 1")
        self.assertEqual(source["excerptVerification"], "Точная строка обычного абзаца Word")
        self.assertNotIn(hidden, texts)
        self.assertNotIn(white, texts)
        self.assertNotIn(" ".join(normalized.split()), texts)
        self.assertNotIn("Перед продувкой фильтра упраздняется регламент.", texts)
        # Direct proof must not depend on retrieval ordering.
        self.assertFalse(excerpt_visibility.proof(word(hidden, hidden=True), "docx"))
        self.assertFalse(excerpt_visibility.proof(word(white, white=True), "docx"))

    def test_novel_paraphrase_http_fallback_only_on_opt_in(self):
        question = "Как подготовить резервуар к ремонту?"
        quote = "Перед ремонтом ёмкость полностью освобождают от рабочей жидкости."
        doc = self.native("Подготовка.docx", word(quote))
        hidden = "Перед ремонтом раскрывается секретная информация."
        self.native("Невидимый раздел.docx", word(hidden, hidden=True))
        neighbor = project(self.client, "Соседняя документация")
        upload(self.client, neighbor, "Скрытое.docx", word(hidden, hidden=True),
               "knowledge", "rules", "standard")
        with patch.object(local_intent, "complete", side_effect=AssertionError("not enabled")):
            initial = self.client.post(self.url + "/command", json={
                "query": question, "automatic": True
            }).raise_for_status().json()
            self.assertEqual(initial["result"]["answer"], rag.UNKNOWN)
        with patch.object(local_intent, "verify_installation", return_value=True):
            self.client.post(self.url + "/local-excerpts", json={
                "enabled": True, "version": snapshot(self.client, self.url)["project"]["version"],
            }).raise_for_status()
        def choose(prompt, schema, mode):
            self.assertEqual(mode, "excerpts")
            self.assertNotIn(hidden, prompt)
            items = json.loads(prompt)["excerpts"]
            return json.dumps({"handle": next(item["handle"] for item in items if item["excerpt"] == quote)})
        with patch.object(local_intent, "available", return_value=True), patch.object(
            local_intent, "complete", side_effect=choose,
        ):
            result = self.client.post(self.url + "/command", json={
                "query": question, "automatic": True
            }).raise_for_status().json()
        self.assertFalse(result["project"]["drafts"])
        self.assertEqual(result["result"]["kind"], "clarify")
        self.assertEqual(result["result"]["method"], excerpt_intent.METHOD)
        source, = result["result"]["sources"]
        self.assertEqual(source["doc"], doc["id"])
        self.assertEqual(source["excerptDigest"], sha256(quote.encode()).hexdigest())
        self.assertEqual(source["text"], quote)

    @unittest.skipUnless(shutil.which("tesseract") and (DATA / "rus.traineddata").is_file(), "Russian OCR needed")
    def test_pdf_native_text_agrees_with_raster_hidden_pdf_excluded(self):
        quote = "12345 / 67890 / 24680"
        hidden = "12345 / 67890 / 98765"
        doc = self.native("Обозначения.pdf", pdf(quote))
        self.native("Невидимая.pdf", pdf(hidden, 3))
        texts, source = self.inspect("Какие обозначения 12345 / 67890?", quote)
        self.assertEqual(source["doc"], doc["id"])
        self.assertEqual(source["ref"], "Стр. 1")
        self.assertIn("OCR", source["excerptVerification"])
        self.assertNotIn(hidden, texts)
        self.assertFalse(excerpt_visibility.proof(pdf(hidden, 3), "pdf", 1))
