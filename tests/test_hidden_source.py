"""Word-hidden runs/used styles cannot become search passages or facts."""
import io
import unittest

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from server.extraction import extract


def native(mode):
    d = Document()
    d.add_paragraph("Обычная видимая строка")
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Заказчик"
    p = table.cell(0, 1).paragraphs[0]
    run = p.add_run("УЧЕБНЫЙ-КОНТЕКСТ")
    if mode == "direct":
        run.font.hidden = True
    elif mode == "style":
        parent = d.styles.add_style("HiddenParent", WD_STYLE_TYPE.CHARACTER)
        parent.font.hidden = True
        child = d.styles.add_style("HiddenChild", WD_STYLE_TYPE.CHARACTER)
        child.base_style = parent
        run.style = child
    else:
        d.styles.add_style("UnusedHidden", WD_STYLE_TYPE.PARAGRAPH).font.hidden = True
        run.font.hidden = False
    data = io.BytesIO()
    d.save(data)
    return extract("native.docx", data.getvalue())


class HiddenSource(unittest.TestCase):
    def test_direct_and_inherited_hidden_suppresses_all_native_evidence(self):
        for mode in ("direct", "style"):
            with self.subTest(mode=mode):
                d = native(mode)
                self.assertFalse(d["lines"])
                self.assertFalse(d["facts"])
                self.assertFalse(d["items"])
                self.assertTrue(any("скрытый" in w for w in d["warnings"]))
    def test_ordinary_formatting_and_unused_style_are_not_blocked(self):
        d = native("visible")
        self.assertTrue(any("УЧЕБНЫЙ-КОНТЕКСТ" in line["text"] for line in d["lines"]))
        self.assertTrue(any("Обычная видимая строка" in line["text"] for line in d["lines"]))
        self.assertFalse(any("скрытый" in w for w in d["warnings"]))
