"""Derive a new passive draft layout from a completed own-organization letter.

The original is never edited or copied as a package. Only page/table geometry,
selected visual paragraph styles, and an explicitly identified or repeatedly
matching leading logo may cross into the clean document. No original recipient,
subject, dates, signatures, prose, embedded attachments, or metadata is copied.
"""
import io
import json
import re
import zipfile
from copy import deepcopy
from hashlib import sha256

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Emu
from fastapi import HTTPException

from . import forms
from .extraction import ALIASES

SALUTE = re.compile(r"^(?:уважаем(?:ый|ая|ые)|добрый день|здравствуйте)\b", re.I)
SIGN = re.compile(r"^(?:с уважением\b|(?:генеральный |технический |исполнительный )?директор\b|руководитель\b|начальник\b)", re.I)
FORBID = re.compile(r"^\s*(?:приказ|доверенност|договор|аоср|акт|протокол|смет|ведомост|сертификат|паспорт|входящ|архивн)\w*", re.I)
INCOMING = re.compile(r"\b(?:входящ(?:ее|ий|ая)|архивн(?:ое|ый|ая))\b", re.I)
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def possible(doc):
    name = doc["name"]
    if not name.lower().endswith(".docx") or FORBID.search(name) or INCOMING.search(name):
        return False
    if doc["kind"] not in {"other", "record", "letter_form", "archive", "custom_form"} and not re.search(r"\bписьм\w*|исходящ", name, re.I):
        return False
    rows = [r["text"].strip() for r in doc.get("layout", []) if r["ref"].startswith("Абзац")]
    return any(SALUTE.match(t) for t in rows) and any(SIGN.match(t) for t in rows)


def _paragraph_style(paragraph):
    fmt = paragraph.paragraph_format
    vals = [
        str(paragraph.alignment), str(fmt.first_line_indent),
        str(fmt.left_indent), str(fmt.right_indent), str(fmt.space_before),
        str(fmt.space_after), str(fmt.line_spacing), str(fmt.keep_with_next),
    ]
    run = next((r for r in paragraph.runs if r.text.strip()), None)
    if run:
        vals += [str(run.bold), str(run.italic),str(run.font.name),str(run.font.size)]
    return vals


def _apply_style(target, source):
    # No source XML, hyperlinks, custom fields, bookmarks, or inherited content.
    target.alignment = source.alignment
    p, q = target.paragraph_format, source.paragraph_format
    for name in ("first_line_indent", "left_indent", "right_indent",
                 "space_before", "space_after", "line_spacing", "keep_with_next"):
        setattr(p, name, getattr(q, name))
    if target.runs:
        old = next((r for r in source.runs if r.text.strip()), None)
        if old:
            new = target.runs[0]
            new.bold, new.italic = old.bold, old.italic
            new.font.name, new.font.size = old.font.name, old.font.size


def _leading_logo(doc):
    if not doc.paragraphs:
        return None
    p = doc.paragraphs[0]
    if p.text.strip():
        return None
    drawings = list(p._p.iter(qn("w:drawing")))
    if len(drawings) != 1:
        return None
    drawing = drawings[0]
    blips = list(drawing.iter(A + "blip"))
    extents = list(drawing.iter(WP + "extent"))
    if len(blips) != 1 or len(extents) != 1:
        return None
    key = blips[0].get(R + "embed")
    try:
        part = doc.part.related_parts[key]
        blob = part.blob
        w, h = int(extents[0].get("cx")), int(extents[0].get("cy"))
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    if part.content_type not in {"image/png","image/jpeg"} or not 0 < len(blob) <= 4*1024*1024:
        return None
    # Leading photograph/signature is not automatically a logo just because it
    # is an image. Retention requires explicit logo semantics or matching samples.
    if not (0 < w <= 7500000 and 0 < h <= 2500000):
        return None
    descriptions = " ".join((n.get("descr","") + " " + n.get("title","")) for n in drawing.iter(WP+"docPr"))
    if re.search(r"подпис|signature|stamp|печать|штамп", descriptions, re.I):
        return None
    digest = sha256(blob).hexdigest()
    for other in doc.element.iter(qn("w:drawing")):
        if other is drawing:
            continue
        for blip in other.iter(A+"blip"):
            try:
                if sha256(doc.part.related_parts[blip.get(R+"embed")].blob).hexdigest() == digest:
                    return None
            except (KeyError,AttributeError):
                continue
    return dict(blob=blob, digest=digest, width=w, height=h,
                named=bool(re.search(r"\b(?:logo|логотип)\b", descriptions, re.I)))


def _cell_groups(table):
    rows,cols=len(table.rows),len(table.columns)
    groups={}
    for i,row in enumerate(table.rows):
        if len(row.cells)!=cols:
            return None
        for j,cell in enumerate(row.cells):
            groups.setdefault(cell._tc,[]).append((i,j))
    result=[]
    for positions in groups.values():
        i,j=min(positions)
        im=max(x[0] for x in positions)
        jm=max(x[1] for x in positions)
        if set(positions)!={(a,b) for a in range(i,im+1) for b in range(j,jm+1)}:
            return None
        result.append((i,j,im,jm))
    return sorted(result)


def _copy_properties(target, source, names):
    """Copy only known formatting properties, no field text or relationships."""
    if source is None:
        return
    for node in source:
        if node.tag not in {qn("w:"+n) for n in names}:
            continue
        # The selected property trees have no textual payloads; do not carry a
        # malformed one or any relationship to an old package part.
        if any(n.text and n.text.strip() or any(k.startswith(R) for k in n.attrib) for n in node.iter()):
            continue
        orig=target.find(node.tag)
        if orig is not None:
            target.remove(orig)
        target.append(deepcopy(node))


def inspect(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        forms.verify_passive(z)
    doc = Document(io.BytesIO(raw))
    if len(doc.sections) != 1 or len(doc.paragraphs) > 300 or len(doc.tables) > 4:
        return None
    ps = doc.paragraphs
    greetings = [i for i,p in enumerate(ps) if SALUTE.match(p.text.strip())]
    if len(greetings) != 1:
        return None
    greeting = greetings[0]
    signers = [i for i,p in enumerate(ps) if i > greeting and SIGN.match(p.text.strip())]
    if not signers:
        return None
    # Common layout may have "С уважением" then role/name. Treat both as old
    # signature area, but reject multiple distinct signature groups.
    sign = signers[0]
    if any(i > sign + 3 for i in signers[1:]):
        return None
    body = [i for i in range(greeting+1, sign) if len(ps[i].text.strip()) >= 15]
    if not body or not any(len(ps[i].text.strip()) >= 30 for i in body):
        return None
    if any(FORBID.match(p.text.strip()) for p in ps[:greeting] if p.text.strip()):
        return None
    tables = []
    greeting_node = ps[greeting]._p
    # Only leading tables (layout) are reusable. Tables in old letter content
    # are not carried over at all.
    for t in doc.tables:
        if not any(x is t._tbl for x in greeting_node.itersiblings(preceding=True)):
            continue
        rows, cols = len(t.rows), len(t.columns)
        if not rows or not cols or rows > 12 or cols > 8:
            return None
        if _cell_groups(t) is None:
            return None
        tables.append(t)
    section = doc.sections[0]
    metrics = [int(getattr(section,k) or 0) for k in ("page_width","page_height","top_margin","bottom_margin","left_margin","right_margin","header_distance","footer_distance")]
    if not all(v > 0 for v in metrics[:2]):
        return None
    logo = _leading_logo(doc)
    fingerprint = sha256(json.dumps([
        metrics, [[len(t.rows),len(t.columns),[int(c.width or 0) for c in t.columns],
                   str(t.alignment),_cell_groups(t)] for t in tables],
        _paragraph_style(ps[greeting]), _paragraph_style(ps[body[0]]),
        _paragraph_style(ps[sign]), logo["digest"] if logo else None,
    ], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return dict(doc=doc, greeting=greeting, body=body[0], signer=sign, tables=tables,
                logo=logo, fingerprint=fingerprint, metrics=metrics)


def derive(raw, preserve_logo=False):
    found = inspect(raw)
    if found is None:
        return None
    old = found["doc"]
    out = Document()
    for k, value in zip(("page_width","page_height","top_margin","bottom_margin","left_margin","right_margin","header_distance","footer_distance"),found["metrics"]):
        setattr(out.sections[0],k,Emu(value))
    out.core_properties.title = "Черновик письма · производная разметка"
    out.core_properties.author = ""
    out.core_properties.last_modified_by = ""
    out.core_properties.comments = ""
    logo = found["logo"]
    if logo and (logo["named"] or preserve_logo):
        p = out.add_paragraph()
        _apply_style(p, old.paragraphs[0])
        p.add_run().add_picture(io.BytesIO(logo["blob"]), width=Emu(logo["width"]),height=Emu(logo["height"]))
    for t in found["tables"]:
        fresh=out.add_table(rows=len(t.rows), cols=len(t.columns))
        fresh.alignment=t.alignment
        fresh.autofit=t.autofit
        for idx,c in enumerate(t.columns):
            if c.width:
                fresh.columns[idx].width=c.width
        _copy_properties(fresh._tbl.tblPr,t._tbl.tblPr,{
            "tblW","jc","tblInd","tblBorders","shd","tblLayout","tblCellMar","tblLook"
        })
        for i,row in enumerate(t.rows):
            fresh.rows[i].height=row.height
            fresh.rows[i].height_rule=row.height_rule
        for i,j,im,jm in _cell_groups(t):
            dest=fresh.cell(i,j)
            if (i,j)!=(im,jm):
                dest=dest.merge(fresh.cell(im,jm))
            cell=t.cell(i,j)
            dest.width=cell.width
            _copy_properties(dest._tc.get_or_add_tcPr(),cell._tc.tcPr,{
                "tcW","tcBorders","shd","tcMar","vAlign","textDirection","noWrap"
            })
            # Keep geometry and formatting, not any previous table text.
            dest.text="⟦Реквизиты организации⟧" if i==0 and j==0 else ""
            if cell.paragraphs:
                _apply_style(dest.paragraphs[0],cell.paragraphs[0])
    ps=old.paragraphs
    p=out.add_paragraph("⟦Адресат⟧")
    if found["greeting"] > 0:
        _apply_style(p,ps[found["greeting"]-1])
    out.add_paragraph("⟦Дата / исходящий номер⟧")
    out.add_paragraph("⟦Тема⟧")
    p=out.add_paragraph("⟦Обращение⟧")
    _apply_style(p,ps[found["greeting"]])
    p=out.add_paragraph("{{Текст письма}}")
    _apply_style(p,ps[found["body"]])
    p=out.add_paragraph("⟦Подписант⟧")
    _apply_style(p,ps[found["signer"]])
    out.sections[0].header.paragraphs[0].text="ЧЕРНОВИК · производная разметка письма"
    buf=io.BytesIO()
    out.save(buf)
    clean=buf.getvalue()
    layout,slots=forms.inspect_word(clean,ALIASES)
    return dict(raw=clean,layout=layout,slots=slots,fingerprint=found["fingerprint"],
                logoRetained=bool(logo and (logo["named"] or preserve_logo)))


def safe_inspect(raw):
    try:
        return inspect(raw)
    except (ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile, HTTPException):
        return None
