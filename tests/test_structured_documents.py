"""Synthetic acts and large PDF: real parser, physical source, isolated rows."""
import io
import unittest
from PIL import Image, ImageDraw, ImageFont
from docx import Document
from docx.shared import Inches
from server.extraction import Reader, extract, DATA, PDF_MAX_PAGES
import shutil
import sys
from unittest.mock import patch


def native_pdf(count, repeat=1):
    """Minimal real PDF with an independently identifiable text on every page."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for page in range(1, count + 1):
        n = len(objects) + 1
        kids.append(f"{n} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {n+1} 0 R >>".encode())
        stream = ("BT /F1 12 Tf 30 740 Td (Synthetic page " + str(page) + ") Tj ET\n" +
            "\n".join(f"BT /F1 8 Tf 30 {700-i%65*10} Td (Row {i}: " + "X"*100 + ") Tj ET" for i in range(repeat-1))).encode()
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {count} >>".encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        out.extend(f"{offset:010} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF".encode())
    return bytes(out)


def make_act(with_image=False):
    doc = Document()
    doc.add_heading("Синтетический акт проверки")
    t = doc.add_table(rows=1, cols=4)
    t.rows[0].cells[0].merge(t.rows[0].cells[3]).text = "Перечень проверенных работ"
    for vals in [
        ["Работы", "Материал", "Сертификат", "Основание"],
        ["Монтаж короба А", "Сталь", "С-101", "Лист 1"],
        ["Монтаж короба Б", "Алюминий", "С-202", "Лист 2"],
    ]:
        cells = t.add_row().cells
        for c, v in zip(cells, vals):
            c.text = v
    t = doc.add_table(rows=0, cols=4)
    for vals in [
        ["Работы", "Монтаж гильзы", "Материал", "Медь"],
        ["Сертификат", "С-303", "Партия", "П-303"],
        ["Работы", "Монтаж муфты", "Материал", "Пластик"],
        ["Сертификат", "С-404", "Партия", "П-404"],
    ]:
        cells = t.add_row().cells
        for c, v in zip(cells, vals):
            c.text = v
    if with_image:
        img = Image.new("RGB", (1100, 350), "white")
        font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 45)
        draw = ImageDraw.Draw(img)
        draw.text((50, 50), "Сертификат: С-999", font=font, fill="black")
        buf = io.BytesIO()
        img.save(buf, "PNG"); buf.seek(0)
        doc.add_picture(buf, width=Inches(5))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


class StructuredDocuments(unittest.TestCase):
    def test_act_table_rows_and_explicit_pairs(self):
        result = extract("акт.docx", make_act())
        rows = {}
        for fact in result["facts"]:
            rows.setdefault(fact["group"], {})[fact["key"]] = fact["value"]
        for work, cert in [("Монтаж короба А", "С-101"), ("Монтаж короба Б", "С-202"), ("Монтаж гильзы", "С-303"), ("Монтаж муфты", "С-404")]:
            group = next(g for g,v in rows.items() if v.get("Работы") == work)
            self.assertEqual(rows[group]["Сертификат"], cert)
            self.assertTrue(group.startswith("Таблица "))
        self.assertTrue(any("объединённые ячейки" in w for w in result["warnings"]))
        for f in result["facts"]:
            self.assertEqual(f["state"], "pending")
            self.assertIn(f["ref"], [l["ref"] for l in result["lines"]])

    @unittest.skipUnless(shutil.which("tesseract") and (DATA / "rus.traineddata").exists(), "Local OCR required")
    def test_act_image_is_not_common_table_metadata(self):
        result = extract("акт.docx", make_act(with_image=True))
        image = next(f for f in result["facts"] if f["ref"].startswith("Рисунок Word"))
        self.assertEqual(image["group"], "Рисунок Word 1")
        self.assertNotEqual(image["group"], "")
        self.assertEqual(image["state"], "pending")
        self.assertTrue(any("связь с соседней строкой" in w for w in result["warnings"]))

    def test_api_review_keeps_work_records_separate_and_original(self):
        from test_shared_library import session, project, upload
        from server.evidence import records
        client = session()
        path = project(client, "Структура акта")
        original = make_act()
        doc = upload(client, path, "акт.docx", original, "project", "site", "journal", confirm=True)
        self.assertEqual(client.get(path + "/docs/" + doc["id"] + "/file").raise_for_status().content, original)
        for work, cert in [("Монтаж короба А", "С-101"), ("Монтаж короба Б", "С-202"), ("Монтаж гильзы", "С-303"), ("Монтаж муфты", "С-404")]:
            row = next(row for row in records(doc) if row.one("Работы") == work)
            self.assertEqual(row.one("Сертификат"), cert)
            self.assertTrue(row.facts["Сертификат"][0]["ref"].startswith("Таблица "))
            self.assertTrue(row.facts["Сертификат"][0]["original"])

    @unittest.skipUnless(shutil.which("tesseract") and (DATA / "rus.traineddata").exists(), "Local OCR required")
    def test_scanned_pdf_continues_beyond_twelve_pages(self):
        images = []
        font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 48)
        for i in range(1, 18):
            img = Image.new("RGB", (1000, 500), "white")
            draw = ImageDraw.Draw(img)
            draw.text((50, 40), f"Сертификат: ТЕСТ-{100+i}", font=font, fill="black")
            draw.text((120 if i%2 else 60, 180), "Монтаж выполнен", font=font, fill="black")
            images.append(img)
        out = io.BytesIO()
        images[0].save(out, "PDF", save_all=True, append_images=images[1:])
        checkpoints = []
        result = extract("scanned.pdf", out.getvalue(), progress=lambda n,total: checkpoints.append((n,total)))
        self.assertEqual(result["pdf_coverage"], dict(total=17, first=1, completed=17, incomplete=[]))
        self.assertGreaterEqual(len(checkpoints), 3)
        self.assertEqual(checkpoints[-1], (17,17))
        for i in range(1,18):
            rows = [l for l in result["lines"] if l["ref"].startswith(f"Стр. {i} · ")]
            self.assertEqual(len(rows), 2)
            self.assertIn(str(100+i), rows[0]["text"])
        refs = [l["ref"] for l in result["lines"]]
        self.assertEqual(len(refs), len(set(refs)))
        self.assertEqual(len([f for f in result["facts"] if f["key"] == "Сертификат"]),17)

    def test_worker_failure_reports_partial_coverage(self):
        from server.extraction import parse_worker
        def fail_second(ext, data, first, stop, **kwargs):
            if first > 1:
                raise ValueError("synthetic process failure")
            return parse_worker(ext, data, first, stop, **kwargs)
        with patch("server.extraction.parse_worker", side_effect=fail_second):
            result = extract("large.pdf", native_pdf(20))
        self.assertEqual(result["pdf_coverage"]["completed"], 8)
        self.assertEqual(len(result["lines"]), 8)
        self.assertTrue(any("Страницы 9–20 не прочитаны" in w for w in result["warnings"]))

    def test_native_pdf_above_old_page_limit(self):
        result = extract("large.pdf", native_pdf(180))
        self.assertEqual(len(result["lines"]), 180)
        self.assertEqual(result["lines"][-1]["ref"], "Стр. 180")
        self.assertFalse(any("прочитан частично" in w for w in result["warnings"]))

    def test_pdf_coverage_explicit_page_bound(self):
        result = extract("large.pdf", native_pdf(PDF_MAX_PAGES + 5))
        self.assertEqual(result["lines"][-1]["ref"], f"Стр. {PDF_MAX_PAGES}")
        self.assertTrue(any(f"{PDF_MAX_PAGES + 1}–{PDF_MAX_PAGES + 5}" in w for w in result["warnings"]))

    def test_pdf_text_budget_rolls_back_partial_page(self):
        result = extract("large.pdf", native_pdf(70, repeat=50))
        self.assertTrue(any("прочитан частично" in w for w in result["warnings"]), result["warnings"])
        last_ref = result["lines"][-1]["ref"].split(" · ")[0]
        self.assertEqual(sum(l["ref"].split(" · ")[0] == last_ref for l in result["lines"]), 50)


if __name__ == "__main__":
    unittest.main()
