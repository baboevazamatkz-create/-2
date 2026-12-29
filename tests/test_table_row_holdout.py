"""Independent physical-table holdouts; never derive a quantity from the last column."""
import csv
import io
import unittest

from docx import Document
from openpyxl import Workbook
from server.evidence import records
from server.extraction import extract
from test_shared_library import project, session, snapshot, upload


def xlsx(rows):
    book = Workbook()
    book.active.title = "Работы"
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


def csv_bytes(rows):
    out = io.StringIO()
    csv.writer(out, delimiter=";").writerows(rows)
    return out.getvalue().encode()


class PhysicalTableHoldout(unittest.TestCase):
    def test_multiline_excel_and_csv_rows_remain_exact_physical_citations(self):
        rows = [
            ["Наименование", "Ед. изм.", "Количество"],
            ["Демонтаж воздуховода\nУчасток В-147", "м", 41],
            ["Демонтаж воздуховода\nУчасток В-148", "м", 53],
        ]
        for ext, raw in (("xlsx", xlsx(rows)), ("csv", csv_bytes(rows))):
            with self.subTest(ext=ext):
                parsed = extract("field." + ext, raw)
                self.assertEqual(len(parsed["lines"]), 3)
                source = {line["ref"]: line["text"] for line in parsed["lines"]}
                for fact in parsed["facts"]:
                    self.assertIn(fact["ref"], source)
                    self.assertIn(fact["value"], source[fact["ref"]])
                for item in parsed["items"]:
                    self.assertIn(item["ref"], source)
                    self.assertIn(item["name"], source[item["ref"]])
                self.assertEqual([item["qty"] for item in parsed["items"]], ["41", "53"])
                self.assertEqual(len({item["ref"] for item in parsed["items"]}), 2)

    def test_distinct_plan_actual_payment_columns_never_become_one_generic_qty(self):
        variants = [
            ["Количество по плану", "Количество выполнено", "Количество к оплате"],
            ["Количество по плану"],
            ["Объём", "Объём плановый"],
            ["Фактический объём", "Проектный объём"],
        ]
        for qty in variants:
            with self.subTest(qty=qty):
                rows = [
                    ["Наименование", "Ед. изм.", *qty],
                    ["Монтаж насосной рамки РК-37", "шт", *[100, 32, 50][:len(qty)]],
                ]
                parsed = extract("compare.xlsx", xlsx(rows))
                self.assertEqual(parsed["items"], [])
                self.assertFalse(any(f["key"] == "Объём" for f in parsed["facts"]))
                self.assertTrue(any(f["key"] == "Работы" and "РК-37" in f["value"] for f in parsed["facts"]))
                self.assertTrue(any("единый объём" in warning for warning in parsed["warnings"]))
                self.assertIn("100", parsed["lines"][1]["text"])
                self.assertTrue(any(c["text"] == qty[0] for c in parsed["lines"][1]["context"]))

    def test_merged_word_section_preserves_rows_without_confusing_quantities(self):
        doc = Document()
        table = doc.add_table(rows=3, cols=5)
        table.rows[0].cells[0].merge(table.rows[0].cells[4]).text = "Акт сверки количества"
        for i, text in enumerate(["Наименование", "Ед. изм.", "Количество по плану", "Количество выполнено", "Количество к оплате"]):
            table.cell(1, i).text = text
        for i, text in enumerate(["Гидроизоляция цоколя С-71", "м2", "80", "60", "40"]):
            table.cell(2, i).text = text
        out = io.BytesIO()
        doc.save(out)
        result = extract("act.docx", out.getvalue())
        self.assertTrue(any(line["ref"] == "Таблица 1 · строка 3" and "С-71" in line["text"] for line in result["lines"]))
        self.assertEqual(result["items"], [])
        self.assertFalse(any(f["key"] == "Объём" for f in result["facts"]))
        self.assertTrue(any("единый объём" in w for w in result["warnings"]))

    def test_real_upload_review_and_specification_keep_same_row_source_and_no_ambiguous_amount(self):
        c = session()
        p = project(c, "Синтетический мост М-621")
        raw = xlsx([
            ["Наименование", "Ед. изм.", "Количество"],
            ["Монтаж труб\nП-47", "м", 41],
            ["Монтаж труб\nП-48", "м", 53],
        ])
        doc = upload(c, p, "Ведомость работ.xlsx", raw, "project", "site", "estimate", confirm=True)
        self.assertEqual(c.get(p + "/docs/" + doc["id"] + "/file").raise_for_status().content, raw)
        source = {line["ref"]: line["text"] for line in doc["lines"]}
        for record in records(doc):
            for items in record.facts.values():
                for fact in items:
                    self.assertIn(fact["ref"], source)
                    self.assertIn(fact["value"], source[fact["ref"]])
        before = snapshot(c, p)["project"]["spec"]
        self.assertEqual({r["qty"] for r in before}, {"41", "53"})
        ambiguous = xlsx([
            ["Наименование", "Ед. изм.", "Количество по плану", "Количество выполнено", "Количество к оплате"],
            ["Гидроизоляция шахты ПЗ-35", "м2", 100, 32, 50],
        ])
        doc2 = upload(c, p, "Сверка объёмов.xlsx", ambiguous, "project", "site", "journal", confirm=True)
        self.assertEqual(c.get(p + "/docs/" + doc2["id"] + "/file").raise_for_status().content, ambiguous)
        self.assertFalse(any(f["key"] == "Объём" for f in doc2["facts"]))
        self.assertEqual(snapshot(c, p)["project"]["spec"], before)


if __name__ == "__main__":
    unittest.main()
