"""Stable coordinates into a passive Word package. No Office automation or field execution."""

import io
import re
import zipfile
from collections import Counter
from urllib.parse import unquote, urlsplit

from lxml import etree as ET

from .projects import require

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
PART = re.compile(r"word/(document|header\d*|footer\d*)\.xml$")
SLOT = re.compile(
    r"\{\{\s*([^{}\n]{1,100}?)\s*\}\}|\[\[\s*([^\[\]\n]{1,100}?)\s*\]\]|_{3,}"
)
STRUCTURE = (
    "tbl",
    "tr",
    "tc",
    "gridSpan",
    "vMerge",
    "drawing",
    "sectPr",
    "numPr",
    "pict",
    "headerReference",
    "footerReference",
    "bookmarkStart",
)


def xml(data):
    root = ET.fromstring(
        data,
        parser=ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False),
    )
    if root.getroottree().docinfo.doctype:
        raise ValueError("Недопустимая разметка Word")
    return root


def text_nodes(p):
    return [n for n in p.iter(W + "t") if next(n.iterancestors(W + "p"), None) is p]


def content(p):
    return "".join(t.text or "" for t in text_nodes(p))


def address(part, i, p):
    name = part[5:-4]
    label = (
        "Абзац"
        if name == "document"
        else (
            "Верхний колонтитул " if name.startswith("header") else "Нижний колонтитул "
        )
        + name[6:]
        + " · абзац"
    )
    ref = f"{label} {i}"
    cell = next(p.iterancestors(W + "tc"), None)
    if cell is not None:
        row = cell.getparent()
        r = 1 + sum(1 for _ in row.itersiblings(W + "tr", preceding=True))
        c = 1 + sum(1 for _ in cell.itersiblings(W + "tc", preceding=True))
        ref += f" · ячейка {r}.{c}"
    return ref


def normalize_label(label):
    """Normalize typography, not the meaning of a form label."""
    return " ".join(label.strip(" :.,;|–—-\t\n\r").split())


def alias_key(label, aliases):
    label = normalize_label(label)
    # A number sign on a printed caption is typographical, not a different
    # field. Never guess a key from a substring of arbitrary prose.
    return aliases.get(label.casefold(), "") or (
        aliases.get(normalize_label(label[:-1]).casefold(), "") if label.endswith("№") else ""
    )


def slot_label(value, marker, previous=0):
    if marker[1] or marker[2]:
        return normalize_label(marker[1] or marker[2])
    # Each underscore is a separate physical field. In ordinary Word
    # forms adjacent labels are frequently inline without semicolons.
    # Restrict the next label to text since the previous marker: never
    # inherit an earlier field, and never guess a suffix of a sentence.
    return normalize_label(re.split(r"[;|\n\r\t]", value[previous:marker.start()])[-1])


def inspect_word(data, aliases):
    lines = []
    slots = []
    blank_body = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for part in sorted(filter(PART.fullmatch, z.namelist())):
            root = xml(z.read(part))
            for i, p in enumerate(root.iter(W + "p"), 1):
                value = content(p)
                ref = address(part, i, p)
                if value.strip():
                    lines.append({"ref": ref, "text": value})
                # Ordinary stationery often has a blank body, instead of template tags.
                # Offer coordinates only: never infer which empty paragraph is the letter body.
                if (
                    part == "word/document.xml"
                    and p.getparent().tag == W + "body"
                    and not value.strip()
                    and all(n.tag in {W + x for x in ("p", "r", "t", "pPr", "rPr")}
                            or any(a.tag in {W + "pPr", W + "rPr"} for a in n.iterancestors())
                            for n in p.iter())
                ):
                    blank_body.append((i, ref, len(lines)))
                markers = list(SLOT.finditer(value))
                label = ""
                # First empty paragraph in a table cell following a known label.
                if not value.strip() and not list(p.iter(W + "drawing")):
                    cell = next(p.iterancestors(W + "tc"), None)
                    if (
                        cell is not None
                        and next(cell.iter(W + "p"), None) is p
                        and not any((t.text or "").strip() for t in cell.iter(W + "t"))
                    ):
                        prev = next(cell.itersiblings(W + "tc", preceding=True), None)
                        if prev is not None:
                            label = "".join(
                                t.text or "" for t in prev.iter(W + "t")
                            )
                            label = normalize_label(label)
                            if alias_key(label, aliases):
                                markers = [None]
                                lines.append(
                                    {"ref": ref, "text": label + " · пустая ячейка"}
                                )
                previous = 0
                for index, m in enumerate(markers):
                    raw = m[0] if m else ""
                    hint = slot_label(value, m, previous) if m else label
                    if m:
                        previous = m.end()
                    key = alias_key(hint, aliases)
                    hint = hint[-100:]
                    slots.append(
                        dict(
                            id=f"{part}:{i}:{index}",
                            part=part,
                            paragraph=i,
                            start=m.start() if m else 0,
                            raw=raw,
                            label=hint or "Поле без подписи",
                            key=key,
                            ref=ref,
                        )
                    )
                    if len(slots) > 250:
                        raise ValueError("Более 250 мест заполнения. Разделите форму.")
    letter_heading = any(re.search(r"письм|исходящ|корреспонденц|бланк", l["text"], re.I) for l in lines[:30])
    company_frame = any(
        "колонтитул" in l["ref"].lower()
        and re.search(r"\b(?:ООО|АО|ОАО|ПАО|ИП|ТОО|ИНН|КПП|БИН)\b|фирменн|организаци|компани|@|телефон", l["text"], re.I)
        for l in lines
    )
    if (not slots or letter_heading or company_frame) and not any(s["key"] == "Текст письма" for s in slots):
        for i, ref, index in reversed(blank_body[:20]):
            # The blank location is metadata, never a fabricated OCR/source line.
            lines.insert(index, {"ref": ref, "text": ""})
            slots.append(dict(id=f"word/document.xml:{i}:body", part="word/document.xml",
                              paragraph=i, start=0, raw="", label="Пустой абзац",
                              key="", ref=ref, plainBody=True))
    return lines, slots


def replace(p, start, raw, value):
    """Change text only, right to left. Keep drawing and run properties intact."""
    nodes = text_nodes(p)
    if not raw:
        require(not content(p).strip(), "Ячейка уже заполнена")
        nodes = [ET.SubElement(ET.SubElement(p, W + "r"), W + "t")]
    else:
        require(
            content(p)[start : start + len(raw)] == raw,
            "Шаблон изменился. Перепроверьте карту.",
        )
    pos = 0
    for t in nodes:
        old = t.text or ""
        end = pos + len(old)
        if not raw or (end > start and pos < start + len(raw)):
            t.text = (
                old[: max(0, start - pos)]
                + (value if pos <= start else "")
                + old[max(0, start + len(raw) - pos) :]
            )
            space = "{http://www.w3.org/XML/1998/namespace}space"
            t.set(space, "preserve")
            # Word requires w:br, a newline inside w:t is collapsed by some readers.
            # Keep all fragments inside the existing run to retain its style.
            lines = t.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            t.text = lines[0]
            for line in lines[1:]:
                br = ET.Element(W + "br")
                t.addnext(br)
                t = ET.Element(W + "t")
                t.set(space, "preserve")
                t.text = line
                br.addnext(t)
        pos = end


HIDDEN = {W + name for name in ("vanish", "webHidden", "specVanish")}
HIDDEN_MESSAGE = (
    "Бланк содержит скрытый текст или скрытый используемый стиль. "
    "Сделайте копию в Word, включите отображение скрытого текста, "
    "отключите скрытие текста и повторно загрузите бланк."
)


def enabled(node):
    """OOXML OnOff: absent or unknown value is conservatively enabled."""
    return node.get(W + "val", "true").lower() not in ("0", "false", "off")


def hidden(root):
    return any(node.tag in HIDDEN and enabled(node) for node in root.iter())


def visible_text_styles(z, roots):
    """Reject explicit hiding and hidden properties in the effective style chain.

    This deliberately does not try to reproduce Word's visual layout or style
    toggle semantics: encountering enabled hiding in a used ancestor is enough
    to require a visible copy. Unused style definitions do not invalidate forms.
    """
    for root in roots:
        require(not hidden(root), HIDDEN_MESSAGE)
    explicit = {
        node.get(W + "val")
        for root in roots
        for node in root.iter(W + "pStyle", W + "rStyle", W + "tblStyle")
        if node.get(W + "val")
    }
    defaults = {
        kind
        for root in roots
        for kind, tag, path in (
            ("paragraph", "p", "pPr/pStyle"),
            ("character", "r", "rPr/rStyle"),
            ("table", "tbl", "tblPr/tblStyle"),
        )
        if any(
            node.find("/".join(W + part for part in path.split("/"))) is None
            for node in root.iter(W + tag)
        )
    }
    for part in ("word/styles.xml", "word/stylesWithEffects.xml"):
        if part not in z.namelist():
            continue
        root = xml(z.read(part))
        require(
            all(not hidden(node) for node in root.iter(W + "docDefaults")),
            HIDDEN_MESSAGE,
        )
        styles = {
            node.get(W + "styleId"): node
            for node in root.iter(W + "style")
            if node.get(W + "styleId")
        }
        used = set(explicit)
        used.update(
            name
            for name, style in styles.items()
            if style.get(W + "type") in defaults
            and style.get(W + "default", "false").lower() in ("1", "true", "on")
        )
        visited = set()
        while used:
            name = used.pop()
            if name in visited:
                continue
            visited.add(name)
            style = styles.get(name)
            if style is None:
                continue
            require(not hidden(style), HIDDEN_MESSAGE)
            used.update(
                parent.get(W + "val")
                for parent in style.findall(W + "basedOn")
                if parent.get(W + "val")
            )


def verify_passive(z):
    # Original/reused packages must never carry external relationships.
    _verify_form_package(z, discard_letter_links=False)


def verify_letter_reconstruction_source(z):
    """Inspect a source for geometry-only reconstruction, never render it.

    Ordinary visible text links in a completed letter may be discarded.
    The original package is not reused, opened in Office, or dereferenced.
    All other passive-package restrictions still apply.
    """
    _verify_form_package(z, discard_letter_links=True)


def _verify_form_package(z, *, discard_letter_links):
    # A readable document body does not prove the whole package is a
    # reusable form. Keep XML parsing strict, but report damaged parts as
    # a controlled form-verification failure rather than an API 500.
    try:
        _verify_passive(z, discard_letter_links=discard_letter_links)
    except ET.XMLSyntaxError:
        require(False, "Бланк содержит повреждённую XML-разметку Word.", 409)


_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_HYPERLINK = _R[1:-1] + "/hyperlink"
_LETTER_REL_PART = re.compile(r"word/_rels/((?:document|header\d*|footer\d*)\.xml)\.rels$")


def _safe_discarded_link_uri(target):
    # No access or URL resolution. Reject local paths, arbitrary schemes,
    # credentials, malformed authorities, controls, and backslashes even
    # though these links will never appear in the reconstructed document.
    if not target or len(target) > 2048 or any(c.isspace() for c in target):
        return False
    decoded = unquote(target)
    if "\\" in decoded or any(not c.isprintable() for c in decoded):
        return False
    try:
        parsed = urlsplit(target)
        if parsed.scheme.lower() in {"http", "https"}:
            if parsed.username is not None or parsed.password is not None:
                return False
            # Accessing port also validates the authority's port syntax.
            parsed.port
            return bool(parsed.netloc and parsed.hostname)
        if parsed.scheme.lower() == "mailto":
            return bool(not parsed.netloc and not parsed.query and not parsed.fragment
                        and re.fullmatch(r"[^@\s/?#]+@[^@\s/?#]+", unquote(parsed.path)))
    except ValueError:
        return False
    return False


def _discardable_letter_link(z, path, relationships, rel):
    # Only explicit ordinary w:hyperlink references in the actual owning
    # part qualify. An image/embedding/template falsely typed as a link,
    # duplicate relationship ID, or an orphan relationship does not.
    part = _LETTER_REL_PART.fullmatch(path)
    rid = rel.get("Id")
    if (not part or not rid or rel.tag != _REL + "Relationship"
            or rel.get("Type") != _HYPERLINK
            or sum(r.get("Id") == rid for r in relationships) != 1
            or not _safe_discarded_link_uri(rel.get("Target", ""))):
        return False
    owner_part = "word/" + part[1]
    if owner_part not in z.namelist():
        return False
    refs = [(node, attr) for node in xml(z.read(owner_part)).iter()
            for attr, value in node.attrib.items()
            if attr.startswith(_R) and value == rid]
    return bool(refs) and all(
        node.tag == W + "hyperlink" and attr == _R + "id"
        and all(desc.tag not in {W + x for x in ("drawing", "pict", "object", "altChunk")}
                for desc in node.iter())
        for node, attr in refs
    )


def _verify_passive(z, *, discard_letter_links=False):
    require(len(z.namelist()) == len(set(z.namelist())), "В пакете Word есть дубликаты")
    discarded = 0
    for path in z.namelist():
        require(
            not re.search(
                r"(?i)vbaproject|activex|embeddings/|_xmlsignatures|\.bin$", path
            ),
            "Активные вложения или цифровые подписи в бланке не поддерживаются",
        )
        if path.endswith(".rels"):
            relationships = xml(z.read(path))
            for rel in relationships:
                if discard_letter_links and rel.get("TargetMode", "").lower() == "external":
                    discarded += 1
                    require(discarded <= 32, "В образце письма слишком много внешних ссылок.")
                require(
                    rel.get("TargetMode", "").lower() != "external"
                    or (discard_letter_links and _discardable_letter_link(z, path, relationships, rel)),
                    "В бланке есть внешние ссылки. Удалите их в копии.",
                )
        if path.startswith("word/") and path.endswith(".xml"):
            root = xml(z.read(path))
            require(
                not any(
                    n.tag
                    in (
                        W + "altChunk",
                        W + "object",
                        W + "del",
                        W + "ins",
                        W + "moveFrom",
                        W + "moveTo",
                        W + "moveFromRangeStart",
                        W + "moveFromRangeEnd",
                        W + "moveToRangeStart",
                        W + "moveToRangeEnd",
                        W + "dataBinding",
                    )
                    for n in root.iter()
                ),
                "Примите исправления и уберите активные объекты из бланка",
            )
            for n in root.iter(W + "instrText", W + "fldSimple"):
                require(
                    re.fullmatch(
                        r"\s*(?:PAGE|NUMPAGES|SECTIONPAGES)(?:\s+\\\*\s+(?:MERGEFORMAT|Arabic))?\s*",
                        n.get(W + "instr") or n.text or "",
                        re.I,
                    ),
                    "Бланк содержит непроверяемое поле Word",
                )
    visible_text_styles(
        z, [xml(z.read(path)) for path in z.namelist() if PART.fullmatch(path)]
    )


def signature(root):
    return Counter(
        (n.tag, tuple(sorted(n.attrib.items())))
        for n in root.iter()
        if n.tag in {W + s for s in STRUCTURE}
    )


MAPPED_MISSING_MARKER = "[уточнить]"
MAPPED_MISSING_POLICY = "native-word-clean-draft-v2"
MAPPED_STATIC_OLD_MARKER = "⟦Уточнить значение⟧"


def slot_value(fields, key, compact_missing, blank_missing):
    field = fields.get(key)
    return field["value"] if field else ("" if key in blank_missing else MAPPED_MISSING_MARKER
                                          if key in compact_missing else "?" + key + "?")


def _break_offsets(paragraph):
    """Physical controls occupy a location but not the w:t offset map."""
    pos = 0
    offsets = []
    for node in paragraph.iter(W + "t", W + "br", W + "cr", W + "tab"):
        if next(node.iterancestors(W + "p"), None) is not paragraph:
            continue
        if node.tag == W + "t":
            pos += len(node.text or "")
        else:
            offsets.append((pos, node.tag))
    return offsets


def slot_receipt(template, fields, slots, compact_missing=(), blank_missing=()):
    """Compile an exact independent expected paragraph for all mapped slots.

    A value copied elsewhere in a document does not prove the intended field
    was populated. The plan uses immutable source text and positions, not a
    search over the rendered document or coordinates supplied by a model.
    """
    by_part = {}
    for slot in slots:
        if slot["key"]:
            by_part.setdefault(slot["part"], {}).setdefault(slot["paragraph"], []).append(slot)
    receipt = {}
    with zipfile.ZipFile(io.BytesIO(template)) as src:
        for part, groups in by_part.items():
            require(PART.fullmatch(part) and part in src.namelist(), "Некорректная часть поля Word", 409)
            ps = list(xml(src.read(part)).iter(W + "p"))
            for number, group in groups.items():
                require(1 <= number <= len(ps), "Абзац поля Word отсутствует", 409)
                paragraph = ps[number - 1]
                source = content(paragraph)
                controls = _break_offsets(paragraph)
                expected = source
                expected_controls = list(controls)
                cursor = len(source)
                for slot in sorted(group, key=lambda x: x["start"], reverse=True):
                    start, raw, key = slot["start"], slot["raw"], slot["key"]
                    value = slot_value(fields,key,compact_missing,blank_missing).replace("\r\n", "\n").replace("\r", "\n")
                    lines = value.split("\n")
                    relative_breaks = []
                    offset = 0
                    for line in lines[:-1]:
                        offset += len(line)
                        relative_breaks.append(offset)
                    value = "".join(lines)
                    if not raw:
                        require(len(group) == 1 and start == 0 and not source.strip(),
                                "Неоднозначная пустая ячейка Word", 409)
                        expected = source + value
                        expected_controls.extend((len(source)+offset,W+"br") for offset in relative_breaks)
                        continue
                    end = start + len(raw)
                    require(0 <= start < end <= cursor and source[start:end] == raw
                            and not any(start < offset < end for offset, _ in controls),
                            "Перекрывающиеся или изменившиеся поля Word", 409)
                    expected = expected[:start] + value + expected[end:]
                    delta = len(value)-len(raw)
                    expected_controls = [(offset+delta if offset>=end else offset,tag)
                                         for offset,tag in expected_controls]
                    expected_controls.extend((start+offset,W+"br") for offset in relative_breaks)
                    cursor = start
                receipt[(part,number)] = (expected, sorted(expected_controls))
    return receipt


def verify_slot_receipt(data, receipt):
    """Check exact text and physical control positions, including cleared fields."""
    with zipfile.ZipFile(io.BytesIO(data)) as result:
        paragraphs = {}
        for (part, number), (expected, controls) in receipt.items():
            if part not in paragraphs:
                require(part in result.namelist(), "Часть Word исчезла после заполнения", 409)
                paragraphs[part] = list(xml(result.read(part)).iter(W + "p"))
            ps = paragraphs[part]
            require(1 <= number <= len(ps) and content(ps[number - 1]) == expected
                    and sorted(_break_offsets(ps[number - 1])) == controls,
                    "Заполненное поле Word не совпадает с проверенным планом", 409)


def render(template, fields, slots, *, compact_missing=(), blank_missing=(), mapped_missing=False, receipt=None):
    # Keep precise field identifiers in the draft/manifest, never print them
    # inside a mapped specimen's physical caption or unresolved value cell.
    if mapped_missing:
        blank_missing = set(blank_missing) | {s["key"] for s in slots if s["key"]}
    expected_slots = slot_receipt(template, fields, slots, compact_missing, blank_missing)
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(template)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        verify_passive(src)
        parts = {s["part"] for s in slots}
        require((parts or mapped_missing) and parts.issubset(src.namelist()), "Нет проверенной карты полей")
        for name in src.namelist():
            data = src.read(name)
            if name in parts or mapped_missing and PART.fullmatch(name):
                root = xml(data)
                ps = list(root.iter(W + "p"))
                if mapped_missing:
                    # The derived schema can also contain this exact legacy
                    # static marker in a paragraph without mapped slots. Clean
                    # only template text before any value substitution; never
                    # rewrite an original label in a mapped paragraph or any
                    # supplied/confirmed/provisional value.
                    protected = {s["paragraph"] for s in slots if s["part"] == name and s["key"]}
                    for index, paragraph in enumerate(ps, 1):
                        if index in protected:
                            continue
                        text = content(paragraph)
                        positions = [m.start() for m in re.finditer(re.escape(MAPPED_STATIC_OLD_MARKER), text)]
                        for start in reversed(positions):
                            replace(paragraph, start, MAPPED_STATIC_OLD_MARKER, "")
                        if positions:
                            parts.add(name)
                if name not in parts:
                    target.writestr(name, data)
                    continue
                for slot in sorted(slots, key=lambda x: (x["paragraph"], x["start"]), reverse=True):
                    if slot["part"] != name or not slot["key"]:
                        continue
                    key = slot["key"]
                    f = fields.get(key)
                    value = f["value"] if f else ("" if key in blank_missing else MAPPED_MISSING_MARKER if key in compact_missing else "⟦" + key + "⟧")
                    replace(
                        ps[slot["paragraph"] - 1], slot["start"], slot["raw"], value
                    )
                data = ET.tostring(
                    root, encoding="UTF-8", xml_declaration=True, standalone=True
                )
            target.writestr(name, data)
    with (
        zipfile.ZipFile(io.BytesIO(template)) as src,
        zipfile.ZipFile(io.BytesIO(out.getvalue())) as dst,
    ):
        require(
            src.namelist() == dst.namelist() and dst.testzip() is None,
            "Ошибка проверки пакета",
        )
        for name in src.namelist():
            if name in parts:
                require(
                    signature(xml(src.read(name))) == signature(xml(dst.read(name))),
                    "Изменилась структура формы",
                )
            else:
                require(src.read(name) == dst.read(name), "Изменилось вложение формы")
    result = out.getvalue()
    verify_slot_receipt(result,expected_slots)
    if receipt is not None:
        receipt.update(expected_slots)
    return result


def form_text(lines, slots):
    rows = {l["ref"]: l["text"] for l in lines}
    for s in reversed(slots):
        if s["key"]:
            text = rows[s["ref"]]
            pos = s["start"]
            tag = "{{" + s["key"] + "}}"
            rows[s["ref"]] = (
                text[:pos] + tag + text[pos + len(s["raw"]) :] if s["raw"] else tag
            )
    for slot in slots:
        if slot.get("plainBody") and not slot["key"]:
            rows.pop(slot["ref"], None)
    return "\n".join(rows.values())
