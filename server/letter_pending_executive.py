"""Native organization-card proof for a *preliminary* printed executive label.

No appointment, signature, mandate, OCR-person extraction, or approved
Evidence is created. The source remains pending; the output is visibly
unverified and bound to independently proved own identity/current originals.
"""
import json
import re
from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from . import correspondence, draft_suggestions, draft_visible_word, party_names, provisional
from .documents import series
from .evidence import current_document, ref
from .extraction import ALIASES
from .projects import require

POSITION = "Генеральный директор"
REVIEW_LABEL = "[НЕ ПРОВЕРЕНО]"
CARD_CUE = re.compile(r"\bкарточка\s+(?:(?:своей|собственной)\s+)?(?:организации|предприятия|компании)\b", re.I)
# Explicitly reject filled letters, appointments, agreements, or historical
# references that have merely been named/typed as a card.
BAD_SOURCE = re.compile(
    r"^\s*(?:договор|дополнительное соглашение|приказ|доверенность|письмо|"
    r"уведомление|кому\s*[:=|]|адресат\s*[:=|]|получатель\s*[:=|]|"
    r"исходящий номер|исх\.?\s*(?:№|:)|уважаем\w*\b|с уважением\b)|"
    r"\b(?:бывш\w*|прежн\w*|предыдущ\w*)\s+(?:генеральн\w*\s+)?директор\w*\b",
    re.I,
)
PERSON = re.compile(
    r"^(?:[А-ЯЁ][А-ЯЁа-яё-]{1,45}\s+){1,3}[А-ЯЁ][А-ЯЁа-яё-]{1,45}$|"
    r"^[А-ЯЁ][А-ЯЁа-яё-]{1,45}\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.?$|"
    r"^[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][А-ЯЁа-яё-]{1,45}$"
)
NOT_PERSON = re.compile(
    r"\b(?:не|нет|неизвестн\w*|назначен\w*|не\s+указан\w*|уточнит\w*|"
    r"директор\w*|руководител\w*|исполняющ\w*|обязанност\w*|подпись|"
    r"подписант\w*|бывш\w*|прежн\w*|фио|сведения|отсутствует|"
    r"вакант\w*|временн\w*|уточняется|должность)\b",
    re.I,
)
_POLICY = "native-card-executive-v1"
_PROOFS = OrderedDict()
_LOCK = Lock()


def compact(value):
    return " ".join(value.split())


def exact_text(value):
    return compact(value).casefold()


def identity_context(graph, template):
    """Own block or independent leading brand proof, never a card alone."""
    from . import letter_addressee

    own, _ = letter_addressee.own_identity(graph, template)
    own_id = graph.p.get("own")
    if own_id and own:
        # Manual company node is independent of the uploaded pending card. A
        # duplicate display identity on other organization nodes is ambiguous.
        if any(b["type"] == "organization" and k != own_id
               and party_names.equal_identity(b["name"], own)
               for k, b in graph.blocks.items()):
            return None
        return {"method": "own-block", "block": own_id, "name": own}
    if len(graph.blocks) != 1 or not template or not template.get("derivedLayout"):
        return None
    meta = template.get("letterDerived", {})
    base = {"doc": template["id"], "revision": template["revision"],
            "sourceDigest": template["digest"]}
    if own and meta.get("brandIdentity"):
        brand = meta["brandIdentity"]
        return {**base, "method": "text-brand", "name": brand["short"],
                "full": brand["full"], "brand": brand}
    # The independent leading image is used ONLY to resolve a corporate name.
    # It can qualify only when the native card itself repeats the exact full
    # AND short legal forms. The executive's name never comes from OCR.
    image = meta.get("brandImageProof")
    if image and (image.get("sourceDigest"), image.get("doc"), image.get("revision")) == (
            template["digest"], template["id"], template["revision"]):
        proof = image.get("proof", {})
        short, full = proof.get("short", ""), proof.get("full", "")
        if (party_names.exact_identity(short) and
                party_names.exact_identity(short) == party_names.exact_identity(full)):
            return {**base, "method": "image-native-pair", "name": short, "full": full,
                    "image": image}
    return None


def _same_company(value, context):
    expected = context["name"]
    identity = party_names.exact_identity(value)
    if not identity:
        return False
    known = party_names.exact_identity(expected)
    if known:
        return identity == known
    # A manual project organization can have a plain display name; the
    # current card must still spell a complete legal company name.
    return context["method"] == "own-block" and identity[1] == exact_text(expected)


def _identity_label(label):
    label = draft_visible_word.card_label(label)
    canonical = ALIASES.get(label)
    return (label in draft_visible_word.CARD_IDENTITY_LABELS
            or canonical in set(party_names.ROLES.values()))


def _person(value):
    return (0 < len(value) <= 85 and value.isprintable() and
            bool(PERSON.fullmatch(value)) and not NOT_PERSON.search(value))


def _row(loc, label, value, text):
    return {"ref": loc, "label": label, "value": value,
            "sha256": draft_visible_word.proof_digest(text)}


def card_proof(doc, lines, identity, *, visibility=None):
    """Require a unique literal identity + person in a real native card.

    'lines' are the current extraction or an independent read of the original.
    For DOCX every relevant row must independently satisfy strict visibility.
    """
    companies, people, forms = [], [], set()
    heading = CARD_CUE.search(doc["name"]) is not None
    if len(lines) > 2500:
        return None
    for line in lines:
        loc, text = line["ref"], compact(line["text"])
        if not text:
            continue
        if BAD_SOURCE.search(text):
            return None
        heading |= CARD_CUE.fullmatch(text.rstrip(" :.")) is not None
        pair = draft_visible_word.card_pair(text)
        if pair:
            label, value = compact(pair[1]), compact(pair[2])
            normalized = draft_visible_word.card_label(label)
            if _identity_label(label):
                # All explicit corporate identity rows must agree. A second
                # participant or misleading company heading vetoes the card.
                if not _same_company(value, identity):
                    return None
                companies.append(_row(loc, label, value, text))
                paired = party_names.brand_pair(value)
                forms.update(exact_text(v) for v in (
                    (paired["full"], paired["short"]) if paired else (value,)))
            elif normalized == "генеральный директор":
                if not _person(value):
                    return None
                people.append(_row(loc, label, value, text))
            elif re.search(r"генеральн\w*\s+директор", normalized, re.I):
                # Mixed role/date/representative headings are not explicit
                # current executive slots.
                return None
        elif party_names.exact_identity(text):
            # A separate legal heading is safe only when consistent with all
            # explicit identity rows. It is NOT sufficient by itself.
            if not _same_company(text, identity):
                return None
    if not heading or not companies or len(people) != 1:
        return None
    if identity["method"] == "image-native-pair":
        if not {exact_text(identity["full"]), exact_text(identity["name"])} <= forms:
            return None
    rows = sorted(companies + people, key=lambda row: (row["ref"], row["label"]))
    if len(rows) > 16 or (visibility is not None and any(
            visibility.get(row["ref"]) != row["sha256"] for row in rows)):
        return None
    return {"policy": _POLICY, "rows": rows, "personRef": people[0]["ref"],
            "person": people[0]["value"]}


def _confirmed_personal_source(graph):
    """A manual/confirmed personal statement is not displaced by a pending card."""
    return any(
        d["kind"] in {"card", "authority"} and not d.get("shared")
        and correspondence.own_scope_document(graph,d)
        and current_document(graph.p["id"], d)
        and any(f["key"] in {"Подписант", "ФИО", "Должность"} and f["state"] == "confirmed"
                for f in d["facts"])
        for d in graph.docs
    )


def _slot(template, candidate):
    # Standalone explicitly named printed signer paragraph only. A table,
    # repeated marker, inline label or header could overflow/duplicate role.
    slots = [s for s in (template or {}).get("slots", []) if s["key"] == "Подписант"]
    if len(slots) != 1:
        return None
    slot = slots[0]
    if (slot["part"] != "word/document.xml" or not re.fullmatch(r"Абзац \d+", slot["ref"])
            or not slot["raw"] or slot.get("start") != 0 or len(display(candidate)) > 110):
        return None
    lines = [l["text"] for l in template.get("layout", []) if l["ref"] == slot["ref"]]
    return slot["id"] if lines == [slot["raw"]] else None


def resolve(graph, template):
    if graph.blocked or graph.conflicts or _confirmed_personal_source(graph):
        return {}
    identity = identity_context(graph, template)
    if not identity:
        return {}
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    cards = [d for d in graph.pending
             if d["kind"] == "card" and d["status"] == "review"
             and not d.get("shared") and d["id"] not in replaced
             and correspondence.own_scope_document(graph, d)]
    # Never select newest filename/date or ignore an inconvenient unproved
    # card. A single active card must stand on its own native evidence.
    if len(cards) != 1:
        return {"warning": "Руководитель не определён: несколько непроверенных карточек нашей организации."} if cards else {}
    doc = cards[0]
    if (doc not in provisional.candidates(graph) or not draft_suggestions.native(doc)
            or doc["ocr"] or doc["uncertain"] or doc["warnings"]
            or any(d["id"] != doc["id"] and d["id"] not in replaced and d["status"] != "rejected"
                   and series(graph.p, d) == series(graph.p, doc) for d in graph.p["docs"])):
        return {}
    visibility = doc.get("provisional_visibility", {}).get("lines", {}) if doc["name"].casefold().endswith(".docx") else None
    proof = card_proof(doc, doc["lines"], identity, visibility=visibility)
    if not proof:
        return {}
    candidate = {**ref(doc, proof["personRef"]), "sourceDigest": doc["digest"],
                 "key": "Подписант", "value": POSITION + " · " + proof["person"],
                 "provisional": True, "proof": proof, "ownIdentity": identity}
    candidate["slot"] = _slot(template, candidate)
    candidate["inCell"] = bool(candidate["slot"])
    return {"provisional": candidate,
            "warning": "НЕ ПРОВЕРЕНО: печатное ФИО генерального директора из нативной карточки своей организации "
                       + ("помещено в поле письма. " if candidate["inCell"] else "доступно в реестре; поле оставлено пустым. ")
                       + ("Принадлежность шапки сверена с полной и краткой формами в карточке; OCR относится только к организации. "
                          if identity["method"] == "image-native-pair" else "")
                       + "Актуальность имени, полномочия и подпись не подтверждены."}


def display(candidate):
    return REVIEW_LABEL + " " + candidate["value"]


def _original_lines(raw, doc):
    if doc["name"].casefold().endswith(".docx"):
        from . import excerpt_visibility
        return [{"ref":loc,"text":text} for loc,text in excerpt_visibility.proof(raw, "docx-draft", timeout=10)]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1251")
    return [{"ref": f"Текст · {i}" if "\n" in text else "Текст", "text":line}
            for i,line in enumerate(text.splitlines(),1)]


def verify(con, p, draft):
    """Current scope, exact original source and independent own proof at issue."""
    from . import letter_image_brand, letter_sample, shared_library
    from .evidence import Evidence

    candidate = draft.get("letterExecutive", {}).get("provisional")
    if not candidate:
        return
    require(draft["type"] == "correspondence" and not draft["fields"].get("Подписант"),
            "Непроверенное имя не является подтверждённым подписантом.",409)
    graph = Evidence(p, draft["query"], draft["activeBlock"], draft["activeCompany"])
    key = draft["activeTemplate"]
    eligible = correspondence.derived_layouts(graph,key) + correspondence.recognized_layouts(graph,key) + [
        d for d in graph.docs if d["id"] == key and correspondence.eligible(graph,d)]
    template = next((d for d in eligible if d["id"] == key),None)
    current = resolve(graph, template)
    require(template and current.get("provisional") == candidate,
            "Карточка руководителя или её привязка изменилась. Обновите черновик.",409)
    identity = candidate["ownIdentity"]
    if identity["method"] == "image-native-pair":
        letter_image_brand.verify(con,p,identity["image"])
    elif identity["method"] == "text-brand":
        own_raw = shared_library.source_bytes(con,p,template)
        found = letter_sample.safe_inspect(own_raw)
        require(found and letter_sample.root_brand(found) == identity["brand"],
                "Текстовая шапка собственной организации изменилась.",409)
    doc = next((d for d in p["docs"] if d["id"] == candidate["doc"]),None)
    require(doc and doc["revision"] == candidate["revision"] and doc["digest"] == candidate["sourceDigest"],
            "Редакция карточки руководителя изменилась.",409)
    raw = shared_library.source_bytes(con,p,doc)
    # Original bytes checked on every issue. Expensive native Word visibility
    # proof is reusable only for the exact verified digest and complete proof.
    proof_key = (doc["digest"], sha256(json.dumps(candidate["proof"], sort_keys=True,ensure_ascii=False).encode()).hexdigest())
    with _LOCK:
        if proof_key in _PROOFS:
            _PROOFS.move_to_end(proof_key)
            return
    try:
        checked = card_proof(doc, _original_lines(raw,doc), identity)
    except (ValueError, TypeError, UnicodeError):
        checked = None
    require(checked == candidate["proof"],
            "Имя руководителя или название организации не перепроверено в видимом оригинале.",409)
    with _LOCK:
        _PROOFS[proof_key] = True
        while len(_PROOFS)>12:
            _PROOFS.popitem(last=False)
