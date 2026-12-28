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

    def test_complex_physical_word_rows_and_context(self):
        d = Document()
        t = d.add_table(rows=6, cols=3)
        t.cell(0,0).merge(t.cell(0,2)).text = "Контроль герметичности"
        t.cell(1,0).merge(t.cell(2,0)).text = "Группа испытаний"
        t.cell(1,1).text = "Первый участок"
        t.cell(1,2).text = "Кольцо А"
        t.cell(2,1).text = "Второй участок"
        t.cell(2,2).text = "Кольцо Б"
        t.cell(3,0).merge(t.cell(3,2)).text = "Номер протокола:"
        t.cell(4,0).merge(t.cell(4,2)).text = "ПР-757"
        t.cell(5,0).merge(t.cell(5,2)).text = "Отдельный раздел"
        nested = t.cell(5,0).add_table(rows=1, cols=2)
        nested.cell(0,0).text = "Условие"
        nested.cell(0,1).text = "Без осадков"
        out = io.BytesIO(); d.save(out)
        data = extract("nested.docx", out.getvalue())
        lines = {line["ref"]: line for line in data["lines"]}
        row = lines["Таблица 1 · строка 3"]
        self.assertNotIn("Группа испытаний", row["text"])
        self.assertEqual(row["cells"][0]["anchor"], "Таблица 1 · строка 2 · ячейка 1")
        self.assertEqual(row["cells"][0]["text"], "")
        self.assertEqual(row["cells"][1]["column"], 2)
        self.assertTrue(any(c["relation"] == "merged-above" for c in row["context"]))
        self.assertTrue(any(c["text"] == "Контроль герметичности" for c in row["context"]))
        val = lines["Таблица 1 · строка 5"]
        self.assertEqual(val["text"], "ПР-757")
        self.assertTrue(any(c["relation"] == "label-above" and c["text"] == "Номер протокола:" for c in val["context"]))
        self.assertFalse(any(f["value"] == "ПР-757" for f in data["facts"])) # unknown label, no fabricated fact
        self.assertTrue(any("Без осадков" in l["text"] and "таблица 1" in l["ref"] for l in data["lines"]))
        from server.knowledge import contextual_text, fragments
        self.assertIn("Номер протокола", contextual_text(val,val["text"]))
        row_fragment = next((raw,clean) for _,loc,raw,clean in fragments(data) if loc == val["ref"])
        self.assertEqual(row_fragment[0], "ПР-757")
        self.assertIn("Номер протокола", row_fragment[1])
        self.assertEqual(val["text"], "ПР-757")

    def test_explicit_multicolumn_header_context_only(self):
        d = Document()
        t = d.add_table(rows=2, cols=2)
        t.cell(0,0).text = "Обозначение:"
        t.cell(0,1).text = "Результат:"
        t.cell(1,0).text = "Зона 17"
        t.cell(1,1).text = "Герметично"
        out = io.BytesIO(); d.save(out)
        result = extract("table.docx",out.getvalue())
        row = next(l for l in result["lines"] if l["ref"] == "Таблица 1 · строка 2")
        self.assertEqual(row["text"], "Зона 17 | Герметично")
        self.assertEqual(row["cells"][1]["header"], "Таблица 1 · строка 1 · ячейка 2")
        self.assertTrue(any(c["relation"] == "column-header" and c["text"] == "Результат:" for c in row["context"]))
        self.assertEqual(result["facts"], [])

    @unittest.skipUnless(shutil.which("tesseract") and (DATA / "rus.traineddata").exists(), "Local OCR required")
    def test_image_in_word_table_has_physical_cell(self):
        d = Document()
        t = d.add_table(rows=1, cols=2)
        t.cell(0,0).text = "Фотография проверки"
        img = Image.new("RGB", (1100, 350), "white")
        font = ImageFont.truetype("arial.ttf" if sys.platform == "win32" else "DejaVuSans.ttf", 45)
        ImageDraw.Draw(img).text((50, 50), "Сертификат: С-717", font=font, fill="black")
        buf = io.BytesIO(); img.save(buf,"PNG"); buf.seek(0)
        t.cell(0,1).paragraphs[0].add_run().add_picture(buf, width=Inches(2))
        out = io.BytesIO(); d.save(out)
        result = extract("table.docx",out.getvalue())
        image = next(f for f in result["facts"] if f["ref"].startswith("Рисунок Word"))
        self.assertIn("Таблица 1 · строка 1 · ячейка 2", image["ref"])
        self.assertEqual(image["state"], "pending")

    def test_native_pdf_above_old_page_limit(self):
        result = extract("large.pdf", native_pdf(180))
        self.assertEqual(len(result["lines"]), 180)
        self.assertEqual(result["lines"][-1]["ref"], "Стр. 180")
        self.assertFalse(any("прочитан частично" in w for w in result["warnings"]))

    def test_pdf_coverage_explicit_page_bound(self):
        result = extract("large.pdf", native_pdf(PDF_MAX_PAGES + 5))
        self.assertEqual(result["lines"][-1]["ref"], f"Стр. {PDF_MAX_PAGES}")
        self.assertTrue(any(f"{PDF_MAX_PAGES + 1}–{PDF_MAX_PAGES + 5}" in w for w in result["warnings"]))

    def test_pdf_total_text_exceeds_one_worker_budget(self):
        result = extract("large.pdf", native_pdf(70, repeat=50))
        self.assertEqual(result["pdf_coverage"]["completed"], 70)
        self.assertGreater(sum(len(l["text"]) for l in result["lines"]), 150000)

    def test_pdf_text_budget_rolls_back_partial_page(self):
        with patch("server.extraction.PDF_TOTAL_TEXT_CHARS", 150000):
            result = extract("large.pdf", native_pdf(70, repeat=50))
        self.assertTrue(any("прочитан частично" in w for w in result["warnings"]), result["warnings"])
        last_ref = result["lines"][-1]["ref"].split(" · ")[0]
        self.assertEqual(sum(l["ref"].split(" · ")[0] == last_ref for l in result["lines"]), 50)


if __name__ == "__main__":
    unittest.main()
