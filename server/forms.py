"""Stable coordinates into a passive Word package. No Office automation or field execution."""

import io
import re
import zipfile
from collections import Counter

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


def inspect_word(data, aliases):
    lines = []
    slots = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for part in sorted(filter(PART.fullmatch, z.namelist())):
            root = xml(z.read(part))
            for i, p in enumerate(root.iter(W + "p"), 1):
                value = content(p)
                ref = address(part, i, p)
                if value.strip():
                    lines.append({"ref": ref, "text": value})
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
                            ).strip(" :.")
                            if label.casefold() in aliases:
                                markers = [None]
                                lines.append(
                                    {"ref": ref, "text": label + " · пустая ячейка"}
                                )
                for index, m in enumerate(markers):
                    raw = m[0] if m else ""
                    hint = (
                        (m[1] or m[2] or re.split(r"[;|\n]", value[: m.start()])[-1])
                        if m
                        else label
                    )
                    hint = hint.strip(" :.№–-")[-100:]
                    key = aliases.get(hint.casefold(), "")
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


def verify_passive(z):
    require(len(z.namelist()) == len(set(z.namelist())), "В пакете Word есть дубликаты")
    for path in z.namelist():
        require(
            not re.search(
                r"(?i)vbaproject|activex|embeddings/|_xmlsignatures|\.bin$", path
            ),
            "Активные вложения или цифровые подписи в бланке не поддерживаются",
        )
        if path.endswith(".rels"):
            for rel in xml(z.read(path)):
                require(
                    rel.get("TargetMode", "").lower() != "external",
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


def signature(root):
    return Counter(
        (n.tag, tuple(sorted(n.attrib.items())))
        for n in root.iter()
        if n.tag in {W + s for s in STRUCTURE}
    )


def render(template, fields, slots):
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(template)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        verify_passive(src)
        parts = {s["part"] for s in slots}
        require(parts and parts.issubset(src.namelist()), "Нет проверенной карты полей")
        for name in src.namelist():
            data = src.read(name)
            if name in parts:
                root = xml(data)
                ps = list(root.iter(W + "p"))
                for slot in reversed(slots):
                    if slot["part"] != name or not slot["key"]:
                        continue
                    key = slot["key"]
                    f = fields.get(key)
                    value = f["value"] if f else "⟦" + key + "⟧"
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
    return out.getvalue()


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
    return "\n".join(rows.values())
