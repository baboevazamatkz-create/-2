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
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi import HTTPException
from lxml.etree import XMLSyntaxError
from PIL import Image

from . import forms, party_names
from .extraction import ALIASES

SALUTE = re.compile(r"^(?:уважаем(?:ый|ая|ые)|добрый день|здравствуйте)\b", re.I)
SIGN = re.compile(r"^(?:с уважением\b|(?:генеральный |технический |исполнительный )?директор\b|руководитель\b|начальник\b)", re.I)
FORBID = re.compile(r"^\s*(?:приказ|доверенност|договор|аоср|акт|протокол|смет|ведомост|сертификат|паспорт|входящ|архивн)\w*", re.I)
INCOMING = re.compile(r"\b(?:входящ(?:ее|ий|ая)|архивн(?:ое|ый|ая))\b", re.I)
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
LAYOUT_VERSION = 6
LETTER_KEYS = {"Адресат", "Дата", "Исходящий номер", "Тема", "Обращение",
               "Подписант", "Реквизиты организации", "Текст письма"}
LETTER_ALIASES = {**ALIASES, **{key.casefold(): key for key in LETTER_KEYS}}


def possible(doc):
    name = doc["name"]
    if not name.lower().endswith(".docx") or FORBID.search(name) or INCOMING.search(name):
        return False
    # This is only a broad, bounded-read prefilter. A coarse kind can be
    # "offer_form" because of the subject, and layout text may join runs
    # across breaks (or be dropped when there are no map slots). Do not demand
    # a signature in that lossy projection. The original is authoritative.
    rows = [r["text"].strip() for r in doc.get("layout", []) + doc.get("lines", [])
            if r["ref"].startswith("Абзац") and "ячейка" not in r["ref"]]
    return any(SALUTE.match(t) for t in rows)


def raw_letter_state(raw):
    """Classify failure to inspect, without treating an unreadable letter as absent.

    A greet/sign fragment without substantive body is a definite non-target.
    A substantial possible letter whose signature/geometry cannot be resolved
    remains ambiguous and needs clarification, not silent exclusion.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            forms.verify_letter_reconstruction_source(z)
        doc=Document(io.BytesIO(raw))
        rows=[p.text.strip() for p in doc.paragraphs]
    except (ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile, HTTPException, XMLSyntaxError):
        return "ambiguous"
    greetings=[i for i,t in enumerate(rows) if SALUTE.match(t)]
    if not greetings:
        # A broad extracted salutation may be the result of lost formatting.
        # Never infer a letter layout without a genuine direct paragraph.
        return "nonletter"
    greeting=greetings[0]
    signers=[i for i,t in enumerate(rows) if i>greeting and SIGN.match(t)]
    end=signers[0] if signers else len(rows)
    return "ambiguous" if any(len(t)>=30 for t in rows[greeting+1:end]) else "nonletter"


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
    # Restrict to the very first body paragraph. A floated graphic anchored
    # there but positioned near the bottom of the page is not stationery.
    if any(n.tag == qn("w:tbl") for n in p._p.itersiblings(preceding=True)):
        return None
    drawings = list(p._p.iter(qn("w:drawing")))
    if len(drawings) != 1:
        return None
    drawing = drawings[0]
    containers = [n for n in drawing if n.tag in {WP+"anchor",WP+"inline"}]
    if len(containers)!=1:
        return None
    container=containers[0]
    anchor=container.tag==WP+"anchor"
    position=None
    if anchor:
        v=container.find(WP+"positionV")
        if v is None and container.get("simplePos") not in {"1","true"}:
            return None
        align=v.findtext(WP+"align") if v is not None else None
        relative=v.get("relativeFrom") if v is not None else ""
        if relative in {"bottomMargin","outsideMargin"} or align in {"bottom","outside"} or (align=="center" and relative in {"page","margin"}):
            return None
        try:
            offset=int(v.findtext(WP+"posOffset","0")) if v is not None else 0
            simple=container.find(WP+"simplePos")
            simple_y=int(simple.get("y","0")) if simple is not None and container.get("simplePos") in {"1","true"} else 0
        except ValueError:
            return None
        if offset>2_500_000 or simple_y>2_500_000:
            return None
        h=container.find(WP+"positionH")
        if h is not None:
            alignment=h.findtext(WP+"align")
            if alignment in {"left","center","right"}:
                position={"alignment":alignment}
            elif h.get("relativeFrom") in {"margin","column"}:
                try:
                    x=int(h.findtext(WP+"posOffset","0"))
                    if 0<=x<=3_000_000:
                        position={"offset":x}
                except ValueError:
                    pass
    blips = list(container.iter(A + "blip"))
    extents = list(container.iter(WP + "extent"))
    if len(blips) != 1 or len(extents) != 1:
        return None
    key = blips[0].get(R + "embed")
    try:
        # The anchor lives in word/document.xml; resolve only its own part's
        # relationship, never find a similarly named image in another part.
        part = p.part.related_parts[key]
        blob = part.blob
        w, h = int(extents[0].get("cx")), int(extents[0].get("cy"))
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    if part.content_type not in {"image/png","image/jpeg","image/gif","image/bmp","image/tiff"} or not 0 < len(blob) <= 4*1024*1024:
        return None
    page_width=int(doc.sections[0].page_width or 0)
    if not (0 < w <= min(10_000_000,page_width+300_000) and 0 < h <= 3_000_000):
        return None
    descriptions = " ".join((n.get("descr","") + " " + n.get("title","")) for n in container.iter(WP+"docPr"))
    if re.search(r"подпис|signature|stamp|печать|штамп", descriptions, re.I):
        return None
    clean=_clean_logo(blob)
    if not clean:
        return None
    digest=sha256(clean).hexdigest()
    for other in doc.element.iter(qn("w:drawing")):
        if other is drawing:
            continue
        for blip in other.iter(A+"blip"):
            try:
                later=_clean_logo(doc.part.related_parts[blip.get(R+"embed")].blob)
                if later and sha256(later).hexdigest() == digest:
                    return None
            except (KeyError,AttributeError):
                continue
    return dict(blob=clean, digest=digest, originalDigest=sha256(blob).hexdigest(), width=w, height=h, anchored=anchor,
                position=position, named=bool(re.search(r"\b(?:logo|логотип)\b", descriptions, re.I)))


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


def _format_fingerprint(table):
    tags={qn("w:"+n) for n in ("tblBorders","tcBorders","shd","tblLook","jc","tblLayout","vAlign")}
    entries=[]
    for node in table._tbl.iter():
        if node.tag in tags:
            entries.append((node.tag,[(child.tag,sorted(child.attrib.items())) for child in node.iter()]))
    return entries


def _pt(value):
    # 1 pt tolerance represents serialization/rounding differences only.
    return round(int(value or 0)/12700)


def inspect(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        forms.verify_letter_reconstruction_source(z)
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
    logo_position = dict(logo["position"] or {}) if logo else {}
    if "offset" in logo_position:
        logo_position["offset"] = _pt(logo_position["offset"])
    stationery = [
        [_pt(v) for v in metrics],
        [[len(t.rows),len(t.columns),[_pt(c.width) for c in t.columns],
          str(t.alignment),_cell_groups(t),_format_fingerprint(t)] for t in tables],
        [logo["digest"],_pt(logo["width"]),_pt(logo["height"]),logo_position] if logo else None,
    ]
    style = [_paragraph_style(ps[greeting]), _paragraph_style(ps[body[0]]),_paragraph_style(ps[sign])]
    digest=lambda v: sha256(json.dumps(v,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return dict(doc=doc, greeting=greeting, body=body[0], signer=sign, tables=tables,
                logo=logo, fingerprint=digest([stationery,style]),
                stationeryFingerprint=digest(stationery), metrics=metrics)


def _has_external_hyperlink(xml_node, part):
    for node in xml_node.iter(qn("w:hyperlink")):
        rid = node.get(R + "id")
        if rid and rid in part.rels and part.rels[rid].is_external:
            return True
    return False


def _cell_brand(cell, company_name):
    # A discarded source hyperlink must not transfer its visible label,
    # even when that label happens to equal the selected company name.
    return "" if _has_external_hyperlink(cell._tc, cell.part) else _brand_line(cell.text, company_name)


def equivalence(found, company_name):
    # A matching top image or exact own organization title justifies grouping
    # a common stationery despite incidental body/salutation/signature formats.
    brand = any(_cell_brand(cell,company_name)
                for t in found["tables"] for row in t.rows for cell in row.cells)
    return found["stationeryFingerprint"] if found["logo"] or brand else found["fingerprint"]


def _brand_line(text, company_name):
    def canonical(value):
        value = re.sub(r"^\s*(?:ООО|АО|ОАО|ПАО|ИП|ТОО)\b\s*", "", value, flags=re.I)
        return " ".join(re.findall(r"[^\W_]+", value.casefold().replace("ё","е")))
    expected=canonical(company_name)
    if len(expected)<4 or expected in {"генподрядчик","заказчик","организация","компания"}:
        return ""
    for line in text.splitlines():
        line=line.strip()
        # Copy only the company's exact display name as a stationery label,
        # never adjacent addresses/contacts, old recipient or old reference.
        if 0<len(line)<=140 and canonical(line)==expected and not re.search(r"[:@/;]",line):
            return line
    return ""


def _visible_brand_paragraph(p):
    # The letter's leading graphic is not itself a text identity. Examine
    # only ordinary direct paragraphs beneath it, not drawing/OCR content,
    # old recipient labels, hidden properties or an arbitrary table cell.
    w = forms.W
    if p._p.getparent().tag != w+"body" or _has_external_hyperlink(p._p, p.part):
        return False
    if any(n.tag in {w+t for t in ("drawing","pict","object","fldChar","instrText","ins","del","vanish","webHidden","specVanish")}
           for n in p._p.iter()):
        return False
    fonts = [p.style.font] if p.style is not None else []
    for run in p.runs:
        fonts.append(run.font)
        style = run.style
        visited = set()
        while style is not None and style.style_id not in visited:
            visited.add(style.style_id); fonts.append(style.font)
            style = style.base_style
    style=p.style
    visited=set()
    while style is not None and style.style_id not in visited:
        visited.add(style.style_id); fonts.append(style.font); style=style.base_style
    for font in fonts:
        if font.hidden or font.size is not None and font.size.pt < 8:
            return False
        color=font.color
        if color.rgb is not None and str(color.rgb).upper() in {"FFFFFF","FEFEFE"}:
            return False
        if color.theme_color is not None and str(color.theme_color).startswith(("BACKGROUND_","LIGHT_")):
            return False
    return True


def root_brand(found):
    """An own-base example needs redundant full/short names under its logo.

    No identity from old addressee, filename, body, or logo pixels alone.
    Keep exact paragraph positions and strings for regeneration verification.
    """
    if not found["logo"]:
        return None
    ps=found["doc"].paragraphs
    early=[(i,p) for i,p in enumerate(ps[1:found["greeting"]],1) if p.text.strip()][:2]
    for count in (1,2):
        group=early[:count]
        if len(group)!=count or not all(_visible_brand_paragraph(p) for _,p in group):
            continue
        pair=party_names.brand_pair(" ".join(p.text for _,p in group))
        if pair:
            return {**pair,"paragraphs":[{"index":i+1,"text":p.text} for i,p in group]}
    return None


def _clean_logo(blob):
    if not 0<len(blob)<=4*1024*1024:
        return None
    try:
        with Image.open(io.BytesIO(blob)) as image:
            if not 0 < image.width * image.height <= 4_000_000:
                return None
            image=image.convert("RGBA" if image.mode == "RGBA" or "transparency" in image.info else "RGB")
            out=io.BytesIO()
            image.save(out,format="PNG")  # intentionally strip EXIF, text and custom metadata
            return out.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError):
        return None


def derive(raw, preserve_logo=False, company_name=""):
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
    clean_logo = _clean_logo(logo["blob"]) if logo and (logo["named"] or preserve_logo) else None
    if clean_logo:
        p = out.add_paragraph()
        _apply_style(p, old.paragraphs[0])
        pos=logo.get("position") or {}
        if "alignment" in pos:
            p.alignment={"left":WD_ALIGN_PARAGRAPH.LEFT,"center":WD_ALIGN_PARAGRAPH.CENTER,"right":WD_ALIGN_PARAGRAPH.RIGHT}[pos["alignment"]]
        elif "offset" in pos:
            p.paragraph_format.left_indent=Emu(pos["offset"])
        p.add_run().add_picture(io.BytesIO(clean_logo), width=Emu(logo["width"]),height=Emu(logo["height"]))
    identity = root_brand(found)
    # A peer's old stationery cannot override an explicit company card.
    if identity and company_name and not (
        party_names.equal_identity(identity["short"],company_name)
        or _brand_line(identity["short"],company_name)
    ):
        identity=None
    brand_retained = bool(identity)
    if identity:
        brand=out.add_paragraph(identity["full"]+"\n"+identity["short"])
        _apply_style(brand,old.paragraphs[identity["paragraphs"][0]["index"]-1])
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
            brand = "" if brand_retained else _cell_brand(cell, company_name)
            brand_retained = brand_retained or bool(brand)
            dest.text=brand or ("{{Реквизиты организации}}" if not brand_retained and i==0 and j==0 else "")
            if cell.paragraphs:
                _apply_style(dest.paragraphs[0],cell.paragraphs[0])
    ps=old.paragraphs
    p=out.add_paragraph("{{Адресат}}")
    if found["greeting"] > 0:
        _apply_style(p,ps[found["greeting"]-1])
    out.add_paragraph("{{Дата}}")
    out.add_paragraph("{{Исходящий номер}}")
    out.add_paragraph("{{Тема}}")
    p=out.add_paragraph("{{Обращение}}")
    _apply_style(p,ps[found["greeting"]])
    p=out.add_paragraph("{{Текст письма}}")
    _apply_style(p,ps[found["body"]])
    p=out.add_paragraph("{{Подписант}}")
    _apply_style(p,ps[found["signer"]])
    out.sections[0].header.paragraphs[0].text="ЧЕРНОВИК · производная разметка письма"
    buf=io.BytesIO()
    out.save(buf)
    clean=buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(clean)) as z:
        forms.verify_passive(z)
    layout,slots=forms.inspect_word(clean,LETTER_ALIASES)
    return dict(raw=clean,layout=layout,slots=slots,fingerprint=found["fingerprint"],
                logoRetained=bool(clean_logo),brandRetained=brand_retained,brandIdentity=identity)


def safe_inspect(raw):
    try:
        return inspect(raw)
    except (ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile, HTTPException, XMLSyntaxError):
        return None
