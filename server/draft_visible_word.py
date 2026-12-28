"""Strict optional proof of simple DOCX label/value table rows.

Only invoked after the existing conservative Word page/style/passivity proof.
No nested/merged cells, fixed heights, custom styles, floating tables, fields,
comments, drawing overlays or multi-paragraph cells can qualify. Ambiguous
layout stays available to ordinary source review, not provisional draft facts.
"""
import re
from . import forms

W = forms.W
# Visibility proof only, not extraction aliases or confirmed facts. The
# mapped participant resolver may use these exact labels solely in the
# current explicitly scoped organization card.
CARD_IDENTITY_LABELS = {
    "полное наименование": "full",
    "полное наименование организации": "full",
    "полное наименование юридического лица": "full",
    "сокращенное наименование": "short",
    "сокращенное наименование организации": "short",
    "сокращенное наименование юридического лица": "short",
    "наименование": "name",
    "наименование организации": "name",
    "наименование юридического лица": "name",
    "организация": "name",
    "наименование предприятия": "name",
    "наименование компании": "name",
    "краткое наименование": "short",
}


def card_identity_label(value):
    return CARD_IDENTITY_LABELS.get(card_label(value))


def card_label(value):
    return " ".join(value.casefold().replace("ё", "е").strip(" .:").split())


def card_pair(text):
    pair = re.fullmatch(r"(.{1,55}?)\s*[:=|]\s*(.+)", text)
    if pair is None:
        # A literal executive title with a dash is also a one-row printed
        # label. Do not interpret arbitrary prose as a title/name pair.
        pair = re.fullmatch(r"(генеральный директор)\s+[—–-]\s+(.+)", text, re.I)
    return pair


def plain_paragraph(p, safe_properties):
    if any(n.tag != W+"r" for n in p):
        return None
    if any(n.tag not in {W+"r", W+"t", W+"rPr", W+"b", W+"i", W+"bCs", W+"iCs"}
           for n in p.iterdescendants()):
        return None
    if any(not safe_properties(n) for n in p.iter(W+"rPr")):
        return None
    value = forms.content(p)
    return value if value and value.isprintable() and len(value) <= 350 else None


def ordinary_table_defaults(z, safe_properties):
    for path in ("word/styles.xml", "word/stylesWithEffects.xml"):
        if path not in z.namelist():
            continue
        root = forms.xml(z.read(path))
        for style in root.findall(W+"style"):
            if style.get(W+"type") != "table" or style.get(W+"default") not in {"1","true","on"}:
                continue
            if any(style.find(W+k) is not None for k in ("basedOn","tblStylePr","tcPr","trPr")):
                return False
            if any(not safe_properties(x) for k in ("pPr","rPr") for x in style.findall(W+k)):
                return False
            for tbl in style.findall(W+"tblPr"):
                for node in tbl:
                    if node.tag == W+"tblInd":
                        if node.get(W+"type") != "dxa" or node.get(W+"w") != "0":
                            return False
                    elif node.tag == W+"tblCellMar":
                        for margin in node:
                            if (margin.tag not in {W+k for k in ("top","bottom","left","right")}
                                    or margin.get(W+"type") != "dxa"
                                    or not 0 <= int(margin.get(W+"w","-1")) <= 240):
                                return False
                    else:
                        return False
    return True


def table_rows(z, body, text_width, safe_properties):
    """Return exact physical two-cell rows with unambiguous visibility."""
    if not ordinary_table_defaults(z, safe_properties):
        return set()
    result = set()
    for i, table in enumerate(body.findall(W+"tbl"), 1):
        if any(n.tag not in {W+"tblPr",W+"tblGrid",W+"tr"} for n in table):
            continue
        prop, grid = table.find(W+"tblPr"), table.find(W+"tblGrid")
        if prop is None or grid is None or len(grid) != 2:
            continue
        if any(n.tag not in {W+"tblW",W+"tblLook",W+"tblLayout"} for n in prop):
            continue
        widths = [int(n.get(W+"w","0")) for n in grid]
        if (any(n.tag != W+"gridCol" for n in grid) or min(widths) < 1200
                or sum(widths) > text_width):
            continue
        width = prop.find(W+"tblW")
        if width is None or not (
                width.get(W+"type") == "auto" and width.get(W+"w") == "0"
                or width.get(W+"type") == "dxa" and int(width.get(W+"w","0")) == sum(widths)):
            continue
        layout = prop.find(W+"tblLayout")
        if layout is not None and layout.get(W+"type") not in {"fixed","autofit"}:
            continue
        rows = table.findall(W+"tr")
        if len(rows) > 250:
            continue
        for j,row in enumerate(rows,1):
            cells = list(row)
            if len(cells) != 2 or any(c.tag != W+"tc" for c in cells):
                continue
            vals = []
            for k,c in enumerate(cells):
                if len(c) != 2 or c[0].tag != W+"tcPr" or c[1].tag != W+"p":
                    break
                cp = c[0]
                if len(cp) != 1 or cp[0].tag != W+"tcW":
                    break
                if cp[0].get(W+"type") != "dxa" or int(cp[0].get(W+"w","0")) != widths[k]:
                    break
                value = plain_paragraph(c[1],safe_properties)
                if not value or not value.strip():
                    break
                vals.append(" ".join(value.split()))
            if len(vals) == 2:
                result.add((f"Таблица {i} · строка {j}", " | ".join(vals)))
    return result


def blocked_draft_package(z):
    """Comments, review changes, old graphic signatures and uncertain layers
    cannot support a provisional draft value, even if another path can read them.
    """
    if any(re.search(r"(?i)^word/(?:comments|people|media/|embeddings/|charts/)",path)
           for path in z.namelist()):
        return True
    banned = {W+k for k in ("commentRangeStart","commentRangeEnd","commentReference",
                           "ins","del","moveFrom","moveTo","customXml","altChunk",
                           "sdt","hyperlink","bookmarkStart","bookmarkEnd","proofErr")}
    return any(n.tag in banned for path in z.namelist() if forms.PART.fullmatch(path)
               for n in forms.xml(z.read(path)).iter())

def proof_digest(text):
    from hashlib import sha256
    return sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def manifest(data, aliases):
    """Parser-worker-only metadata. It contains no extra copy of source text."""
    from hashlib import sha256
    from .excerpt_visibility import MAX_SOURCE, word_lines

    if len(data) > MAX_SOURCE:
        return {}
    try:
        visible = word_lines(data, draft_pairs=True)
    except Exception:
        # Optional strict proof cannot prevent ordinary ingestion.
        return {}
    rows = {}
    for location, raw in sorted(visible):
        text = " ".join(raw.split())
        pair = card_pair(text)
        if pair and (pair[1].lower().strip(" .:") in aliases or card_identity_label(pair[1])) and pair[2].isprintable():
            rows[location] = proof_digest(text)
        if len(rows) > 250:
            # No partially authoritative coverage.
            return {}
    return {"policy": "visible-word-pairs-v1", "digest": sha256(data).hexdigest(),
            "lines": rows} if rows else {}
