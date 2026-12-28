"""Resume explicit incomplete physical PDF pages without re-reading good pages.

Only the known v1/v2 reader's fully traversed, internally consistent output is
eligible. Unknown readers, partial traversal and ambiguous structures take the
ordinary full reread path. No new proof is asserted by a successful OCR retry.
"""
import copy
import time
from hashlib import sha256

from . import extraction as ex


COMPATIBLE_READERS = {"reread-v1", "reread-v2"}
INCOMPLETE_PREFIX = "PDF: неполное распознавание страниц "
NO_IMPROVEMENT_MESSAGE = "Повторное распознавание пропущенных страниц не улучшило чтение. Оригинал и прежняя редакция сохранены."
EMPTY_WARNING = "Текст не найден. Проверьте оригинал или добавьте поля вручную."
PARSED_PDF_KEYS = (*ex.PDF_PAGE_KEYS, "layout", "slots", "ocr", "warnings", "pdf_coverage")


class NoImprovement(Exception):
    """No replacement met the evidence-preserving constraints."""


def incomplete_warning(pages):
    return INCOMPLETE_PREFIX + ", ".join(map(str, pages)) + ". Сверьте оригинал."


def physical_row_page(key, entry):
    page = ex.pdf_row_page(key, entry)
    ref = entry if key == "uncertain" else entry["ref"]
    if page is None or not (ref == f"Стр. {page}" or ref.startswith(f"Стр. {page} · ")):
        raise ValueError("Invalid physical PDF reference")
    return page


def raw_facts(doc):
    # A review can change values/keys, add arbitrary manual facts, and create
    # semantic page groups. The first review snapshot has the raw reader
    # output; never migrate those later assertions to the new revision.
    history = doc.get("history", [])
    if history:
        if not isinstance(history, list) or history[0].get("status") != "review":
            return None
        return history[0].get("facts")
    if doc.get("status") != "review" or "checked" in doc or "reviewer" in doc:
        return None
    return doc.get("facts")


def compatible_snapshot(doc, data):
    """Return an isolated raw parser snapshot, or None for ordinary reread.

    The parent also verifies stored source bytes on enqueue, before run, and
    inside the publication transaction. This check gates selective reuse only.
    """
    try:
        if (not doc["name"].lower().endswith(".pdf")
                or doc.get("readerVersion") not in COMPATIBLE_READERS
                or doc.get("digest") != sha256(data).hexdigest()
                or doc.get("size") != len(data)
                or not data or len(data) > ex.MAX_BYTES
                or doc.get("provisional_visibility")
                or doc["layout"] != [] or doc["slots"] != []
                or type(doc["ocr"]) is not bool):
            return None
        coverage = doc["pdf_coverage"]
        if set(coverage) != {"total", "first", "completed", "incomplete"}:
            return None
        total, first, completed, missing = (coverage[k] for k in ("total", "first", "completed", "incomplete"))
        if (any(type(x) is not int for x in (total, first, completed))
                or not 1 <= total <= ex.PDF_MAX_PAGES
                or first != 1 or completed != total
                or not isinstance(missing, list) or not missing
                or any(type(n) is not int or not 1 <= n <= total for n in missing)
                or missing != sorted(set(missing))):
            return None
        parsed = {k: doc[k] for k in PARSED_PDF_KEYS}
        parsed["facts"] = raw_facts(doc)
        # Physical PDF aggregation is sorted by page within each channel.
        for key in ex.PDF_PAGE_KEYS:
            rows = parsed[key]
            if not isinstance(rows, list):
                return None
            pages = [physical_row_page(key, row) for row in rows]
            if pages != sorted(pages) or any(not 1 <= n <= total for n in pages):
                return None
        # Known reader row schemas. Unknown or manually edited extraction
        # cannot safely be reused. Complete pages must contain actual text.
        lines = parsed["lines"]
        if (len(lines) > ex.PDF_TOTAL_TEXT_LINES
                or any(set(l) != {"ref", "text"} or not isinstance(l["text"], str)
                       or not l["text"].strip() for l in lines)
                or sum(len(l["text"]) for l in lines) > ex.PDF_TOTAL_TEXT_CHARS):
            return None
        refs = {l["ref"] for l in lines}
        if (len(refs) != len(lines)
                or set(range(1, total + 1)) - set(missing)
                - {physical_row_page("lines", l) for l in lines}):
            return None
        if len(parsed["facts"]) > 250 or any(
                set(f) != {"key", "value", "raw", "state", "ref", "group"}
                or f["ref"] not in refs or f["key"] not in ex.KEYS
                or f["state"] != "pending" or f["raw"] != f["value"]
                or not isinstance(f["value"], str) or not 0 < len(f["value"]) <= 500
                or not isinstance(f["group"], str)
                or (f["group"] and physical_row_page("uncertain", f["group"]) != physical_row_page("facts", f))
                for f in parsed["facts"]):
            return None
        if len(parsed["items"]) > 1000 or any(
                set(item) != {"ref", "name", "unit", "qty"} or item["ref"] not in refs
                or any(not isinstance(item[k], str) or not item[k] for k in ("name", "unit", "qty"))
                or ex.quantity(item["qty"]) != item["qty"]
                for item in parsed["items"]):
            return None
        if any(ref not in refs for ref in parsed["uncertain"]):
            return None
        # The aggregate warning records the exact unresolved list. Verify the
        # independent page-specific cautions before trusting this snapshot.
        warnings = parsed["warnings"]
        if (not isinstance(warnings, list) or any(not isinstance(w, str) for w in warnings)
                or warnings != sorted(set(warnings))
                or [w for w in warnings if w.startswith(INCOMPLETE_PREFIX)] != [incomplete_warning(missing)]
                or any(w.startswith("PDF прочитан частично") or
                       (w.startswith("Стр.") and not 1 <= (ex.pdf_page_number(w) or 0) <= total)
                       for w in warnings)
                or bool(EMPTY_WARNING in warnings) != (not lines)):
            return None
        warned_pages = {
            ex.pdf_page_number(w) for w in warnings
            if any(marker in w for marker in ex.PDF_INCOMPLETE_MARKERS)
        }
        if warned_pages != set(missing):
            return None
        return copy.deepcopy(parsed)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def retry(doc, data, progress=None, previous_attempts=0):
    """Return improved parser output, None for full reread, or NoImprovement.

    Only the bounded worker helper changes rows. All complete pages and
    nonfailure warnings retain their exact values/order. The progress counts
    the subset actually retried, not the prior physical traversal.
    """
    result = compatible_snapshot(doc, data)
    if result is None:
        return None
    coverage = result["pdf_coverage"]
    missing = coverage["incomplete"]
    warnings = set(result["warnings"])
    # If the first bounded pass found no improvement, don't permanently starve
    # later missing pages. The same-revision failed receipts supply the count
    # of actually attempted pages. A successful publication starts a new list.
    offset = previous_attempts % len(missing)
    planned = missing[offset:] + missing[:offset]
    remaining = sorted(ex.retry_incomplete_pdf_pages(
        data, result, warnings, planned, coverage["total"], coverage["completed"],
        time.monotonic() + ex.PDF_GLOBAL_SECONDS, None,
        retry_progress=progress, skip_missing_language=False,
    ))
    if remaining == missing:
        # Nothing improved: don't revoke old grants or disturb existing
        # confirmations merely because a bounded optional retry failed.
        raise NoImprovement()
    warnings.discard(incomplete_warning(missing))
    if result["lines"]:
        warnings.discard(EMPTY_WARNING)
    if remaining:
        warnings.add(incomplete_warning(remaining))
    coverage["incomplete"] = remaining
    result["warnings"] = sorted(warnings)
    return result
