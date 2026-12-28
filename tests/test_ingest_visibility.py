"""Untrusted native sources cannot silently index hidden content."""
import io
import unittest
import zipfile
from openpyxl import Workbook
from server.extraction import extract
from server.knowledge import fragments
from test_excerpt_visibility import pdf


class IngestVisibility(unittest.TestCase):
    def test_xlsx_hidden_rows_columns_formats_and_formula(self):
        wb = Workbook()
        ws = wb.active
        ws.title = "Ведомость"
        ws.append(["Наименование", "Единица", "Количество", "Скрытый столбец"])
        ws.append(["Материал нормальный", "м", 12, "ТАЙНЫЙ-СТОЛБЕЦ"])
        ws.append(["ТАЙНАЯ-СТРОКА", "м", 999, ""])
        ws.append(["Материал формула", "шт", "=2+3", ""])
        ws.append(["ТАЙНЫЙ-ФОРМАТ", "шт", 17, ""])
        ws.row_dimensions[3].hidden = True
        ws.column_dimensions["D"].hidden = True
        ws["A5"].number_format = ";;;"
        s = wb.create_sheet("Тайный лист")
        s.sheet_state = "hidden"
        s.append(["ТАЙНЫЙ-ЛИСТ"])
        out = io.BytesIO(); wb.save(out)
        result = extract("test.xlsx", out.getvalue())
        texts = str(result["lines"])+str(result["facts"])+str(result["items"])
        for secret in ("ТАЙНЫЙ-СТОЛБЕЦ", "ТАЙНАЯ-СТРОКА", "ТАЙНЫЙ-ФОРМАТ", "ТАЙНЫЙ-ЛИСТ", "999"):
            self.assertNotIn(secret,texts)
        self.assertTrue(any(l["ref"] == "Ведомость · строка 4" for l in result["lines"]))
        self.assertIn("Ведомость · строка 4", result["uncertain"])
        self.assertTrue(any("формул не имеет сохранённого значения" in w for w in result["warnings"]))
        self.assertEqual([i["qty"] for i in result["items"]],["12"])
        self.assertNotIn("ТАЙН",str(list(fragments(result))))

    def test_pdf_invisible_native_not_indexed(self):
        hidden = "INVISIBLE-SENSITIVE-837145"
        result = extract("test.pdf",pdf(hidden,3))
        self.assertNotIn(hidden, str(result["lines"])+str(result["facts"]))
        self.assertTrue(any("невидимый" in w for w in result["warnings"]))
        self.assertEqual(result["pdf_coverage"]["incomplete"],[1])
        visible = extract("test.pdf",pdf("VISIBLE-837145",0))
        self.assertIn("VISIBLE-837145",str(visible["lines"]))
        self.assertFalse(visible["ocr"])

if __name__ == "__main__":
    unittest.main()
