"""Conservative verification of native exact excerpts, in a bounded worker.

Word: only plain body paragraphs, not drawings, table fields or revision marks.
PDF: exact native line must also be read from a raster of that same page.
None of these operations marks a fact or document as reviewed.
"""
import io
import json
import re
import subprocess
import sys
from time import monotonic
from zipfile import ZipFile

from . import forms
from .extraction import DATA, parser_environment

MAX_SOURCE = 24 * 1024 * 1024
MAX_WORKERS = 6
MAX_PDF_PAGES = 2
TIMEOUT = 18
TOTAL_SECONDS = 12
W = forms.W


def proof(data, ext, page=0, timeout=TIMEOUT):
    if len(data) > MAX_SOURCE or ext not in {"docx", "docx-draft", "pdf"}:
        return set()
    try:
        p = subprocess.run(
            [sys.executable, "-m", "server.excerpt_visibility", ext, str(page),
             str(min(timeout, TIMEOUT))],
            input=data, capture_output=True, timeout=min(timeout, TIMEOUT), check=False,
            env=parser_environment(),
        )
        if p.returncode != 0 or len(p.stdout) > 1_000_000:
            return set()
        result = json.loads(p.stdout)
        return {(loc, text) for loc, text in result}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return set()


def safe_properties(root):
    """Plain default text only. Reject color, shading, vanished/tiny or clipped text.

    The original style helper rejects hidden used styles. These additional strict
    checks avoid quoting disguised text from exotic layout or font settings.
    """
    allowed = {"docDefaults", "rPrDefault", "pPrDefault", "rPr", "pPr",
               "rFonts", "sz", "szCs", "lang", "spacing", "b", "i", "bCs", "iCs"}
    for node in root.iter():
        label = node.tag.removeprefix(W) if isinstance(node.tag, str) and node.tag.startswith(W) else ""
        if label not in allowed:
            return False
        if label in {"sz", "szCs"} and not (16 <= int(node.get(W + "val", 0)) <= 96):
            return False
        if label == "spacing":
            if node.get(W + "lineRule", "auto") != "auto":
                return False
            for key, value in node.attrib.items():
                if key not in {W + "after", W + "before", W + "line", W + "lineRule"}:
                    return False
                if key != W + "lineRule" and not 0 <= int(value) <= 720:
                    return False
        if label == "rFonts" and any(not k.lower().endswith("theme") and k != W+"hint" for k in node.attrib):
            # No custom symbol/hidden-font glyph mapping.
            return False
    return True


def word_lines(data, *, draft_pairs=False):
    with ZipFile(io.BytesIO(data)) as z:
        if len(z.infolist()) > 1500 or sum(i.file_size for i in z.infolist()) > 60_000_000:
            return set()
        forms.verify_passive(z)
        if draft_pairs:
            from .draft_visible_word import blocked_draft_package
            if blocked_draft_package(z):
                return set()
        root = forms.xml(z.read("word/document.xml"))
        body = root.find(W + "body")
        if body is None or root.find(W + "background") is not None:
            return set()
        # Drawing/shape/field overlays can conceal otherwise ordinary body text.
        prohibited = {W + t for t in ("drawing", "pict", "object", "sdt", "fldSimple",
                                     "fldChar", "instrText", "altChunk", "framePr", "tblpPr")}
        if any(path.startswith("word/fonts/") for path in z.namelist()):
            return set()
        # Ordinary theme Latin fonts only; arbitrary custom symbol/embedded
        # fonts are not evidence of visible original characters.
        a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
        for path in z.namelist():
            if path.startswith("word/theme/") and path.endswith(".xml"):
                theme = forms.xml(z.read(path))
                for scheme in theme.iter(a+"majorFont", a+"minorFont"):
                    latin = scheme.find(a+"latin")
                    if latin is not None and latin.get("typeface", "").casefold() not in {
                        "cambria", "calibri", "aptos", "aptos display", "arial",
                        "times new roman", "liberation serif", "liberation sans",
                    }:
                        return set()
        for path in z.namelist():
            if forms.PART.fullmatch(path):
                other = forms.xml(z.read(path))
                if any(n.tag in prohibited for n in other.iter()):
                    return set()
        # A default style can conceal text without explicit run-level marks.
        for path in ("word/styles.xml", "word/stylesWithEffects.xml"):
            if path not in z.namelist():
                continue
            styles = forms.xml(z.read(path))
            defaults = styles.find(W+"docDefaults")
            if defaults is not None and not safe_properties(defaults):
                return set()
            for style in styles.findall(W+"style"):
                if style.get(W+"default") not in {"1", "true", "on"}:
                    continue
                if style.get(W+"type") not in {"paragraph", "character"}:
                    continue
                if style.find(W+"basedOn") is not None:
                    return set()
                for prop in ("rPr", "pPr"):
                    item = style.find(W+prop)
                    if item is not None and not safe_properties(item):
                        return set()
        # Require conventional page geometry, with no section-level narrow columns.
        sections = list(root.iter(W+"sectPr"))
        if len(sections) != 1 or sections[0].getparent() is not body:
            return set()
        sec = sections[0]
        if any(n.tag not in {W+t for t in ("pgSz", "pgMar", "cols", "docGrid")} for n in sec):
            return set()
        size, margin = sec.find(W+"pgSz"), sec.find(W+"pgMar")
        if size is None or margin is None:
            return set()
        width, height = int(size.get(W+"w", "0")), int(size.get(W+"h", "0"))
        if not (7200 <= width <= 28800 and 7200 <= height <= 28800):
            return set()
        for sides, total in ((("left", "right"), width), (("top", "bottom"), height)):
            ms = [int(margin.get(W+side, "-1")) for side in sides]
            if min(ms) < 0 or total - sum(ms) < 5760:
                return set()
        cols = sec.find(W+"cols")
        if cols is not None and (cols.get(W+"num", "1") != "1" or len(cols)):
            return set()
        # Only exact, non-normalized text of simple ordinary main-body paragraphs.
        # No table cells, controls, tracked text, nested containers or alternate content.
        result = set()
        for index, p in enumerate(root.iter(W+"p"), 1):
            if p.getparent() is not body or any(n.tag != W+"r" for n in p):
                continue
            if any(n.tag not in {W+"r", W+"t", W+"rPr", W+"b", W+"i", W+"bCs", W+"iCs"}
                   for n in p.iterdescendants()):
                continue
            if any(not safe_properties(n) for n in p.iter(W+"rPr")):
                continue
            value = forms.content(p)
            if (4 if draft_pairs else 16) <= len(value) <= 350:
                result.add((f"Абзац {index}", value))
        if draft_pairs:
            from .draft_visible_word import table_rows
            text_width = width - int(margin.get(W+"left")) - int(margin.get(W+"right"))
            result.update(table_rows(z, body, text_width, safe_properties))
        return result


def pdf_lines(data, number, deadline):
    import os
    import shutil
    import pypdfium2 as pdf

    if not shutil.which("tesseract") or not (DATA / "rus.traineddata").is_file():
        return set()
    with pdf.PdfDocument(data) as doc:
        if not 1 <= number <= min(100, len(doc)):
            return set()
        page = doc[number-1]
        try:
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()
            textpage.close()
            if not text or len(text) > 150_000:
                return set()
            native = {}
            for n, line in enumerate(text.splitlines(), 1):
                value = line.strip()
                if 16 <= len(value) <= 350:
                    loc = f"Стр. {number} · {n}" if "\n" in text else f"Стр. {number}"
                    native.setdefault(value, set()).add(loc)
            if not native:
                return set()
            image = page.render(scale=min(3.2, 2700/max(page.get_size()))).to_pil().copy()
        finally:
            page.close()
    png = io.BytesIO()
    image.convert("RGB").save(png, format="PNG")
    remaining = deadline - monotonic()
    if remaining < 1:
        return set()
    try:
        out = subprocess.run(
            ["tesseract", "stdin", "stdout", "--tessdata-dir", str(DATA), "-l", "rus",
             "--psm", "6", "-c", "tessedit_create_tsv=1"],
            input=png.getvalue(), capture_output=True, check=True, timeout=min(8, remaining),
            env={**(parser_environment() or os.environ), "OMP_THREAD_LIMIT": "1"},
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    groups = {}
    for row in out.stdout.decode("utf-8").splitlines()[1:]:
        parts = row.split("\t", 11)
        if len(parts) == 12 and parts[0] == "5" and parts[11].strip():
            groups.setdefault(tuple(parts[1:5]), []).append((parts[11], float(parts[10])))
    result = set()
    for words in groups.values():
        original = " ".join(t for t, _ in words)
        confidence = [conf for _, conf in words]
        if min(confidence) >= 85 and sum(confidence) / len(confidence) >= 90 and original in native:
            # Page+line provenance from the verified native layer, corroborated
            # by pixels on this physical page. OCR text alone is never eligible.
            result.update((loc, original) for loc in native[original])
    return result


def main():
    if sys.platform == "linux":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (1_500_000_000, 1_500_000_000))
        resource.setrlimit(resource.RLIMIT_CPU, (15, 17))
    elif sys.platform == "win32":
        from .windows_limits import limit_worker
        limit_worker(1_500_000_000, 18, 4)
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        ext, number, budget = sys.argv[1:]
        deadline = monotonic() + min(float(budget), TIMEOUT) - 1.5
        data = sys.stdin.buffer.read(MAX_SOURCE+1)
        values = set()
        if len(data) <= MAX_SOURCE:
            values = word_lines(data, draft_pairs=ext == "docx-draft") if ext in {"docx", "docx-draft"} else pdf_lines(data, int(number), deadline) if ext == "pdf" else set()
        print(json.dumps(sorted(values), ensure_ascii=False))
    except Exception:
        # A malformed, complex or unavailable source is simply not eligible.
        print("[]")


if __name__ == "__main__":
    main()
