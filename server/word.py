"""Create an explicitly labelled built-in draft. User forms are patched in forms.py."""

import re
from io import BytesIO

from docx import Document
from docx.shared import Pt

TAG = re.compile(r"\{\{\s*([^{}\n]+?)\s*\}\}")


def xml_text(text):
    return re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", text)


def fill(text, fields, *, blank_missing=False):
    return TAG.sub(
        lambda m: fields[m[1]]["value"] if fields.get(m[1]) else "" if blank_missing else f"⟦{m[1]}⟧", text
    )


def builtin(body):
    doc = Document()
    doc.styles["Normal"].font.size = Pt(12)
    doc.sections[0].header.paragraphs[0].text = "ЧЕРНОВИК · для проверки"
    for line in body.splitlines():
        doc.add_paragraph(xml_text(line))
    out = BytesIO()
    doc.save(out)
    return out.getvalue()
