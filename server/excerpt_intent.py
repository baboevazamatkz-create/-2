"""Opt-in local reranking of small, exact authorized excerpts; never model facts."""

import json
import re
import unicodedata
from dataclasses import dataclass
from hashlib import sha256
from time import monotonic

from . import excerpt_visibility, knowledge, local_intent, rag, shared_library
from .documents import FORMS, MANUAL_REFERENCE
from .evidence import ref

METHOD = "Локальная Qwen3-4B · возможная выдержка, не подтверждённый ответ"
MAX_EXCERPTS = 6
MAX_TEXT = 350
MAX_TOTAL = 1900


@dataclass(frozen=True)
class Candidate:
    doc: str
    revision: str
    digest: str
    location: str
    text: str
    text_digest: str


def candidates(con, graph):
    if graph.blocked or graph.conflicts:
        return []
    docs = {
        d["id"]: d
        for d in graph.docs
        if d["kind"] not in FORMS | {"archive"}
        and not d.get("warnings")
        and d["status"] == "confirmed"
        and d["name"].lower().endswith((".txt", ".docx", ".pdf"))
        and (d["name"].lower().endswith(".txt") or (
            not d.get("ocr") and d["size"] <= excerpt_visibility.MAX_SOURCE
        ))
    }
    # Only this opt-in path has a more permissive coarse recall threshold.
    # Legacy ranking/answer thresholds are not changed.
    hits = rag.retrieve(
        con,
        graph.p,
        graph.query,
        list(docs.values()),
        limit=32,
        lexical_floor=0.03,
        semantic_floor=0.74,
    )
    seen, originals, result, total = set(), {}, [], 0
    fragments, verified = {}, {}
    deadline = monotonic() + excerpt_visibility.TOTAL_SECONDS
    pdf_pages = 0
    for hit in hits:
        d = docs[hit["doc"]]
        location, text = hit["ref"], hit["text"]
        if (
            not 16 <= len(text) <= MAX_TEXT
            or location.endswith(MANUAL_REFERENCE)
            or location in d.get("uncertain", [])
            or any(unicodedata.category(c) in {"Cc", "Cf"} for c in text)
        ):
            continue
        # Facts and manual edits are deliberately excluded: only exact raw
        # line fragments with no masking/private replacement are quotations.
        if d["id"] not in fragments:
            raw_locations = {
                line["ref"]
                for line in d["lines"]
                if line["ref"] not in {f["ref"] for f in d["facts"]}
            }
            fragments[d["id"]] = {
                (loc, value)
                for _, loc, value, clean in knowledge.fragments(d)
                if loc in raw_locations and clean == value
            }
        if (location, text) not in fragments[d["id"]] or knowledge.mask(text) != text:
            continue
        # Avoid sending quoted duplicates, hidden/masked contacts or duplicate chunks.
        fingerprint = sha256(text.encode()).hexdigest()
        if fingerprint in seen or total + len(text) > MAX_TOTAL:
            continue
        ext = d["name"].rsplit(".", 1)[-1].lower()
        key = None
        if ext != "txt":
            page = 0
            if ext == "pdf":
                m = re.fullmatch(r"Стр\. (\d+)(?: · \d+)?", location)
                if not m:
                    continue
                page = int(m[1])
            elif not re.fullmatch(r"Абзац \d+", location):
                continue
            key = (d["id"], page)
            if key not in verified and (
                len(verified) >= excerpt_visibility.MAX_WORKERS
                or ext == "pdf" and pdf_pages >= excerpt_visibility.MAX_PDF_PAGES
                or monotonic() + 1 >= deadline
            ):
                continue
        if d["id"] not in originals:
            raw = shared_library.source_bytes(
                con, graph.p, d
            )  # verifies physical source digest
            if ext == "txt":
                try:
                    original = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    try:
                        original = raw.decode("cp1251")
                    except UnicodeDecodeError:
                        continue
                originals[d["id"]] = original
            else:
                originals[d["id"]] = raw
        if ext == "txt":
            # Exact raw data, never normalized text advertised as quotation.
            if text not in originals[d["id"]]:
                continue
        else:
            # Format-specific proof from the original. No OCR-only candidate,
            # hidden Word run, normalized line or guessed table reconstruction.
            if key not in verified:
                pdf_pages += int(ext == "pdf")
                verified[key] = excerpt_visibility.proof(
                    originals[d["id"]], ext, page,
                    timeout=max(0.1, deadline - monotonic()),
                )
            if (location, text) not in verified[key]:
                continue
        seen.add(fingerprint)
        result.append(
            Candidate(d["id"], d["revision"], d["digest"], location, text, fingerprint)
        )
        total += len(text)
        if len(result) == MAX_EXCERPTS:
            break
    return result


def validate(items, raw):
    if not items or not isinstance(raw, str) or len(raw) > 1024:
        return None
    raw = raw.strip()
    if raw.endswith("[end of text]"):
        raw = raw[: -len("[end of text]")].strip()

    def unique(pairs):
        d = {}
        for k, v in pairs:
            if k in d:
                raise ValueError("duplicate key")
            d[k] = v
        return d

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(value, dict)
        or set(value) != {"handle"}
        or not isinstance(value["handle"], str)
    ):
        return None
    return next(
        (item for i, item in enumerate(items, 1) if value["handle"] == "e" + str(i)),
        None,
    )


def propose(query, items):
    if not items or len(items) > MAX_EXCERPTS:
        return None
    public = [
        {"handle": "e" + str(i), "excerpt": item.text}
        for i, item in enumerate(items, 1)
    ]
    schema = {
        "type": "object",
        "properties": {
            "handle": {"type": "string", "enum": [""] + [c["handle"] for c in public]}
        },
        "required": ["handle"],
        "additionalProperties": False,
    }
    prompt = json.dumps({"question": query, "excerpts": public}, ensure_ascii=False)
    return validate(items, local_intent.complete(prompt, schema, "excerpts"))


def render(graph, item):
    doc = next(
        d for d in graph.docs if d["id"] == item.doc and d["revision"] == item.revision
    )
    verification = {
        "txt": "Точный исходный текст",
        "docx": "Точная строка обычного абзаца Word",
        "pdf": "Точная строка текстового слоя, сверенная с изображением страницы (OCR)",
    }[doc["name"].rsplit(".", 1)[-1].lower()]
    source = dict(
        ref(doc, item.location), text=item.text, excerptDigest=item.text_digest,
        excerptVerification=verification,
    )
    return (
        "Возможная выдержка для проверки в «"
        + doc["name"]
        + "»:\n«"
        + item.text
        + "»\n"
        + verification + ". "
        "Это цитата, выбранная по смыслу, а не подтверждённый вывод. Проверьте применимость и полноту оригинала."
        + ("\n" + " ".join(graph.issues) if graph.issues else ""),
        [source],
    )
