"""Rebuild approved DOCX content with basic formatting and no active objects."""

import re
from io import BytesIO

from docx import Document
from docx.shared import Pt
from docx.table import Table

TAG = re.compile(r"\{\{\s*([^{}\n]+?)\s*\}\}")


def xml_text(text):
    return re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", text)


def fill(text, fields):
    return TAG.sub(
        lambda m: fields[m[1]]["value"] if fields.get(m[1]) else f"⟦{m[1]}⟧", text
    )


def copy_line(src, dest, fields):
    dest.alignment = src.alignment
    if src.style and src.style.name in ("Heading 1", "Heading 2", "Title", "Subtitle"):
        dest.style = src.style.name
    # A Word tag can span multiple runs. Treat it as a single placeholder.
    if src.text != "".join(run.text for run in src.runs) or len(
        TAG.findall(src.text)
    ) != sum(len(TAG.findall(run.text)) for run in src.runs):
        dest.add_run(xml_text(fill(src.text, fields)))
        return
    for run in src.runs:
        out = dest.add_run(xml_text(fill(run.text, fields)))
        out.bold = run.bold
        out.italic = run.italic
        out.underline = run.underline
        out.font.size = run.font.size
        out.font.name = run.font.name


def word_export(draft, template=None):
    doc = Document()
    doc.styles["Normal"].font.size = Pt(12)
    doc.sections[0].header.paragraphs[0].text = "ЧЕРНОВИК · для проверки"
    if template:
        original = Document(BytesIO(template))
        for block in original.iter_inner_content():
            if isinstance(block, Table):
                target = doc.add_table(rows=len(block.rows), cols=len(block.columns))
                target.style = "Table Grid"
                for r, row in enumerate(block.rows):
                    for c, cell in enumerate(row.cells):
                        if c >= len(block.columns):
                            break
                        dest = target.cell(r, c)
                        for index, paragraph in enumerate(cell.paragraphs):
                            copy_line(
                                paragraph,
                                dest.add_paragraph() if index else dest.paragraphs[0],
                                draft["fields"],
                            )
            else:
                copy_line(block, doc.add_paragraph(), draft["fields"])
    else:
        for line in draft["body"].splitlines():
            doc.add_paragraph(xml_text(line))
    out = BytesIO()
    doc.save(out)
    return out.getvalue()
