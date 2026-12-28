"""Model-assisted form suggestion: no evidence, execution or auto-approval."""

import json
import re
from dataclasses import dataclass

from pydantic import Field

from . import form_profiles, local_intent, matching
from .evidence import Evidence, current_document
from .projects import Key, Model, require

METHOD = "Локальная Qwen3-4B · предложение формы (требует подтверждения)"
MAX_CANDIDATES = 8


class Choice(Model):
    id: Key
    revision: str = Field(min_length=1, max_length=64)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Suggestion(Choice):
    title: str = Field(min_length=1, max_length=150)
    query: str = Field(min_length=1, max_length=600)


@dataclass(frozen=True)
class Candidate:
    id: str
    revision: str
    digest: str
    title: str
    purpose: str
    source_revision: str
    library_revision: str


def candidates(p, query):
    graph = Evidence(p, query)
    result = []
    for doc in graph.docs:
        if doc["kind"] != "custom_form" or not current_document(p["id"], doc):
            continue
        profile = form_profiles.profile_for(doc)
        title = matching.heading(doc)
        if not profile or not matching.terms(title) or any(ord(c) < 32 for c in title):
            continue
        orgs = [
            b["id"]
            for b in graph.blocks.values()
            if b["id"] in doc["blocks"] and b["type"] == "organization"
        ]
        if orgs and (len(orgs) != 1 or (p.get("own") or graph.company) not in orgs):
            continue
        result.append(
            Candidate(
                doc["id"],
                str(doc["revision"]),
                doc["digest"],
                title,
                profile["purpose"],
                str(doc.get("sourceRevision", "")),
                str(doc.get("libraryRevision", "")),
            )
        )
    return sorted(result, key=lambda c: c.id)


def wants(p, query, intent):
    if matching.form_reference(query) or not matching.creation(query) or not (
        intent in {"search", "purpose", "partial", "cost"}
        or intent.startswith("suggest_")
    ):
        return []
    # Preserve all exact approved form routes, including older unprofiled forms.
    graph = Evidence(p, query)
    if any(
        d["kind"] == "custom_form" and matching.title_score(d, query)
        for d in graph.docs
    ) or matching.pending_layouts(graph):
        return []
    return candidates(p, query)


def public_catalogue(items):
    return [
        {"candidate": "c" + str(i), "title": c.title, "purpose": c.purpose}
        for i, c in enumerate(items, 1)
    ]


def request_phrase(query):
    # A bounded document-type phrase before an explicit work/entity separator.
    # Never remove the entity from the user's request based on model output.
    found = re.search(matching.CREATE.pattern, query, re.IGNORECASE)
    if not found:
        return ""
    tail = query[found.end() :]
    boundary = re.search(
        r"\s+(?:для|по|на|согласно|в отношении)\s+", tail, re.IGNORECASE
    )
    if not boundary or not tail[boundary.end() :].strip():
        return ""
    phrase = tail[: boundary.start()].strip()
    if (
        not phrase
        or len(phrase) > 160
        or query.count(phrase) != 1
        or matching.creation(phrase)
    ):
        return ""
    return phrase


def validate(query, items, raw):
    if (
        not items
        or len(items) > MAX_CANDIDATES
        or not isinstance(raw, str)
        or len(raw) > 16384
    ):
        return None
    raw = raw.strip()
    if raw.endswith("[end of text]"):
        raw = raw[: -len("[end of text]")].strip()

    def unique(pairs):
        d = {}
        for key, value in pairs:
            if key in d:
                raise ValueError("duplicate key")
            d[key] = value
        return d

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or set(value) != {"candidate", "phrase"}:
        return None
    handle, phrase = value["candidate"], value["phrase"]
    if (
        not isinstance(handle, str)
        or not isinstance(phrase, str)
        or not phrase.strip()
        or len(phrase) > 160
        or any(ord(c) < 32 for c in phrase)
    ):
        return None
    match = next((c for i, c in enumerate(items, 1) if handle == "c" + str(i)), None)
    if not match:
        return None
    if phrase != request_phrase(query):
        return None
    start = query.find(phrase)
    if start < 0 or query.find(phrase, start + 1) >= 0:
        return None
    end = start + len(phrase)
    if (start and query[start - 1].isalnum() and phrase[0].isalnum()) or (
        end < len(query) and query[end].isalnum() and phrase[-1].isalnum()
    ):
        return None
    if matching.creation(phrase):
        return None
    rewritten = query[:start] + match.title + query[end:]
    if len(rewritten) > 600 or not matching.creation(rewritten):
        return None
    return Suggestion(
        id=match.id,
        revision=match.revision,
        digest=match.digest,
        title=match.title,
        query=rewritten,
    )


def propose(query, items):
    phrase = request_phrase(query)
    if not items or len(items) > MAX_CANDIDATES or not phrase:
        return None
    public = public_catalogue(items)
    schema = {
        "type": "object",
        "properties": {
            "candidate": {
                "type": "string",
                "enum": [""] + [c["candidate"] for c in public],
            },
            "phrase": {"type": "string", "enum": ["", phrase]},
        },
        "required": ["candidate", "phrase"],
        "additionalProperties": False,
    }
    prompt = json.dumps(
        {"query": query, "request_phrase": phrase, "catalogue": public},
        ensure_ascii=False,
    )
    return validate(query, items, local_intent.complete(prompt, schema, "forms"))


def confirmed(p, query, choice):
    require(
        matching.creation(query),
        "Подтвердите только создание локального черновика",
        409,
    )
    found = next((c for c in candidates(p, query) if c.id == choice.id), None)
    require(
        found
        and found.revision == choice.revision
        and found.digest == choice.digest
        and matching.terms(found.title) <= matching.terms(query),
        "Форма или её профиль изменились либо недоступны. Выберите заново.",
        409,
    )
    return found.id
