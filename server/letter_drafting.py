"""Conservative free-form local drafting: requests plus exact, attributed excerpts.

Model output is never an execution instruction. The draft is not an assertion
that the user's description or the applicability of a quoted source is true.
"""
import json
import re
from dataclasses import asdict
from hashlib import sha256

from . import correspondence, excerpt_intent, knowledge, local_intent, party_names
from .documents import FORMS
from .evidence import current_document

METHOD = "Локальная Qwen3-4B · автоматически составленный черновик"
EXTERNAL_METHOD = "Внешняя модель · проверенная формулировка запроса"
GROUNDED_METHOD = "Локальный черновик · точные просьбы и найденные выдержки"
COMPACT_METHOD = "Локальная Qwen3-4B · структура просьб и точные выдержки"
NEUTRAL_METHOD = "Локальный нейтральный черновик · точная тема поручения"
LITERAL_METHOD = "Локальный черновик · дословная просьба пользователя"


def provenance(meta):
    """Derive display provenance from the verified method, never model text."""
    if not meta:
        return "user"
    if meta.get("edited"):
        return "edited"
    return {
        METHOD: "local_model",
        COMPACT_METHOD: "local_model",
        EXTERNAL_METHOD: "external_model",
        GROUNDED_METHOD: "grounded",
        NEUTRAL_METHOD: "neutral",
        LITERAL_METHOD: "literal",
    }.get(meta.get("method"), "automatic")


MAX_REQUESTS = 3
MAX_SOURCES = 3
MAX_CITATION = 240
WORD = re.compile(r"[^\W_]+(?:[-/][^\W_]+)*", re.UNICODE)
# Only neutral connective words may be supplied by the model independently
# of a user's content. Actions are open-ended, not a registry of document types.
FUNCTION = set("просим а и или в на для к до с со у от по об о при также пожалуйста".split())
RECIPIENTS = {
    "заказчика": "заказчику", "подрядчика": "подрядчику", "генподрядчика": "генподрядчику",
    "субподрядчика": "субподрядчику", "поставщика": "поставщику", "исполнителя": "исполнителю",
    "проектировщика": "проектировщику", "руководителя": "руководителю",
}
# Prohibit factual side clauses, implied causal assertions, external commands,
# and wording that purports to sign/approve/confirm a real document.
ASSERTIVE = re.compile(
    r"\b(?:что|поскольку|так\s+как|в\s+связи\s+с|ввиду|из-за|"
    r"по\s+причине|несмотря|уже|нами|мы|был\w*|будет|является|"
    r"установлено|подтверждено|гарантируем|утверждаем|подписано)\b", re.I
)
# This is a deliberately limited morphological fold, not semantic equivalence.
# In particular no prefix-only similarity or embeddings can grant a new word.
SUFFIXES = sorted({
    "ировании", "ирования", "ирование", "ировать",
    "овании", "ования", "ование", "овать", "ованию",
    "ении", "ения", "ение", "ению", "ением",
    "ании", "ания", "ание", "анию", "анием",
    "ить", "ать", "ять", "или", "али", "яли",
    "ами", "ями", "ого", "ему", "ому", "ыми", "ими",
    "ых", "их", "ая", "ую", "ое", "ые", "ий", "ый", "ой",
    "ам", "ям", "ах", "ях", "ом", "ем", "ов", "ев",
    "а", "я", "ы", "и", "у", "ю", "е", "о",
}, key=lambda s: (-len(s), s))
TYPE = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:подготов|состав|оформ|сдела|созда|напиш|сформир|"
    r"сгенерир)\w*\b.{0,70}?\b(?:письм\w*|уведомлени\w*|запрос\w*)\b",
    re.I,
)
BASIS = re.compile(
    r"\b(?:на основании|согласно|ссылаясь на|из документов|по документам|"
    r"по договору|из базы|с уч[её]том|со ссылкой|по регламенту)\b", re.I
)


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def tail_from(query):
    if not isinstance(query, str) or not 0 < len(query) <= 600:
        return ""
    found = TYPE.match(query.strip())
    return query.strip()[found.end():].strip() if found else ""


def nominal_topic(query):
    """A subject alone does not authorize turning it into a factual notice
    or an instruction to stop/start work. Preserve it as a neutral question.
    """
    tail = tail_from(query).rstrip(".!?").strip()
    _, tail = party_names.recipient_prefix(tail)
    matched = re.search(r"(?:^|\s)((?:о|об|по вопросу)\s+.+)$", tail, re.I)
    if not matched:
        return ""
    before = tail[:matched.start(1)].strip()
    if before and not re.fullmatch(
        r"(?:заказчику|подрядчику|субподрядчику|генподрядчику|поставщику|"
        r"проектировщику|исполнителю|руководителю)", before, re.I
    ):
        return ""
    topic = matched[1]
    if (not 8 <= len(topic) <= 200 or len(topic.split()) > 24
            or not re.fullmatch(r"[а-яА-ЯёЁa-zA-Z0-9 /-]+", topic)
            or ASSERTIVE.search(topic) or re.search(r"\b(?:том|причине|обязан|должен|"
                r"подписано|утверждено|выполнено|произошло)\b", topic, re.I)):
        return ""
    return topic


def neutral_plan(query, selected_sources=()):
    topic = nominal_topic(query)
    if not topic:
        return None
    opening = ("Просим сообщить позицию " if topic.casefold().startswith("по вопросу ")
               else "Просим рассмотреть вопрос ")
    return {
        "requests": [opening + topic + ".", "Просим сообщить решение по данному вопросу."],
        "statements": [], "sources": list(selected_sources), "method": NEUTRAL_METHOD,
    }


def normword(word):
    return word.casefold().replace("ё", "е")


def folded(word):
    word = normword(word)
    if not re.fullmatch(r"[а-я]+", word):
        return word
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def anchored_word(word, anchors):
    # Preserve every ID, number, and proper name exactly. No new numbers,
    # spelling guesses or stemming of names/identifiers.
    if word in anchors or normword(word) in {normword(x) for x in anchors}:
        return True
    if any(c.isdigit() for c in word) or not word.islower():
        return False
    return folded(word) in {folded(x) for x in anchors if x.islower() and x.isalpha()}


def normalize_request(tail, entry):
    """Only harmless paragraph punctuation/recipient framing and stronger
    server re-anchoring. Never accept new model factual wording."""
    if not isinstance(entry, dict) or set(entry) != {"anchor", "sentence"}:
        return entry
    anchor, sentence = entry["anchor"], entry["sentence"]
    if not isinstance(anchor, str) or not isinstance(sentence, str):
        return entry
    sentence = sentence.strip()
    # The address belongs to the actual form, not the body. Remove only
    # an exact generic recipient role already in the user's wording.
    if sentence.startswith("Просим "):
        parts = sentence.split(maxsplit=2)
        if len(parts) == 3 and (
            parts[1].casefold() == "вас" or
            RECIPIENTS.get(parts[1].casefold(), "") in WORD.findall(tail.casefold())
        ):
            sentence = "Просим " + parts[2]
    if sentence and not sentence.endswith((".", "!", "?")):
        sentence += "."
    # Model sometimes repeats recipient context in each anchor, making it
    # non-contiguous. When the *entire* body action already occurs verbatim
    # once in the user request, the server can mint a tighter exact anchor.
    if tail.count(anchor) != 1 and sentence.startswith("Просим ") and sentence.endswith("."):
        exact = sentence[len("Просим "):-1]
        if len(exact) >= 8 and tail.count(exact) == 1:
            anchor = exact
    return {"anchor": anchor, "sentence": sentence}


def valid_request(tail, entry):
    if not isinstance(entry, dict) or set(entry) != {"anchor", "sentence"}:
        return False
    anchor, sentence = entry["anchor"], entry["sentence"]
    if not isinstance(anchor, str) or not 8 <= len(anchor) <= 240 or tail.count(anchor) != 1:
        return False
    start = tail.index(anchor)
    end = start + len(anchor)
    if ((start and tail[start - 1].isalnum() and anchor[0].isalnum())
            or (end < len(tail) and tail[end].isalnum() and anchor[-1].isalnum())):
        return False
    # A selected phrase must never drop an immediately preceding negation
    # or exception and turn it into an opposite request.
    if re.search(r"\b(?:не|без|кроме|исключая)\s+$", tail[:start], re.I):
        return False
    if not isinstance(sentence, str) or not 12 <= len(sentence) <= 250:
        return False
    if not sentence.startswith("Просим ") or not sentence.endswith("."):
        return False
    # A single request sentence, not generated assertions about circumstances.
    # Numeric dots, URLs, quotes and parenthesized claims are deliberately manual.
    body = sentence[len("Просим "):-1]
    # A comma is permitted only as a neutral coordination connector.
    if "," in re.sub(r",\s+(?:а также|и)\s+", " ", body):
        return False
    if not re.fullmatch(r"[а-яА-ЯёЁa-zA-Z0-9 ,/-]+", body) or ASSERTIVE.search(body):
        return False
    words = WORD.findall(body)
    if len(words) < 2 or len(words) > 30 or "  " in body:
        return False
    action = words[1] if words[0] == "не" and len(words) > 2 else words[0]
    if not re.fullmatch(r"[а-яё]+(?:ть|ти|чь|ться|тись)", action):
        return False
    anchors = set(WORD.findall(anchor))
    normalized_anchor = {normword(w) for w in anchors}
    normalized_body = {normword(w) for w in words}
    if ({"не", "без", "кроме", "исключая"} & normalized_anchor) != (
        {"не", "без", "кроме", "исключая"} & normalized_body
    ):
        return False
    if any(any(c.isdigit() for c in token) and token not in words for token in anchors):
        return False
    return all(normword(w) in FUNCTION or anchored_word(w, anchors) for w in words)


def explicit_body(query, *, allow_basis=False):
    """Complete explicit request only; never remove a qualifying side clause.

    Even when source candidates exist, retain the user's basis wording in
    the request. The source itself remains a separate exact quotation.
    """
    tail = tail_from(query)
    if not tail or (BASIS.search(query) and not allow_basis):
        return None
    _, delivery = party_names.recipient_prefix(tail)
    match = re.fullmatch(
        r"(?:(?:" + "|".join(RECIPIENTS.values()) + r")[, ]+)?"
        r"(?:с просьбой\s+|просим(?:\s+вас)?\s+|попроси(?:ть)?\s+)"
        r"(?P<body>.+)",
        delivery, re.I,
    )
    if not match:
        return None
    body = match.group("body").removesuffix(".")
    if (not body or re.search(
            r"\b(?:если|когда|пока|при\s+условии|в\s+случае|после\s+того\s+как|"
            r"вместо\s+того\s+чтобы|а\s+затем|затем|якобы|возможно|"
            r"подписан[аоы]?|утвержд[её]н[аоы]?|согласован[аоы]?|"
            r"выполнен[аоы]?|заверш[её]н[аоы]?|подписант[а-яё]*)\b",
            body, re.I)):
        return None
    entry = {"anchor": body, "sentence": "Просим " + body + "."}
    return body if valid_request(tail, entry) else None


def literal_plan(query):
    """Transfer a complete, explicitly requested action to a safe draft."""
    body = explicit_body(query)
    if not body:
        return None
    return {"requests": ["Просим " + body + "."], "statements": [], "sources": [],
            "method": LITERAL_METHOD}


# A deliberately conservative split grammar. Mere lists of nouns or a
# shared negation are left intact, not interpreted as independent actions.
COORDINATE = re.compile(
    r"(?:,\s+а\s+также\s+|\s+и\s+)(?=(?:не\s+)?"
    r"[а-яё]{3,}(?:ировать|овать|нуть|ить|ться|[бвгджзклмнпрстфхцчшщ]ти)\b)",
    re.I,
)


def compact_layouts(query):
    body = explicit_body(query, allow_basis=True)
    if not body:
        return {}
    layouts = {"one": ["Просим " + body + "."]}
    matches = list(COORDINATE.finditer(body))
    if not matches or len(matches) >= MAX_REQUESTS:
        return layouts
    # Do not reinterpret the scope of a negation, exception, or alternative.
    # A single complete sentence remains available in all such cases.
    if re.search(r"\b(?:не|без|кроме|исключая|или)\b", body, re.I):
        return layouts
    parts = COORDINATE.split(body)
    tail = tail_from(query)
    entries = [{"anchor": part, "sentence": "Просим " + part + "."} for part in parts]
    if len(entries) <= MAX_REQUESTS and all(valid_request(tail, entry) for entry in entries):
        # Repeated or overlapping action subphrases could duplicate or drop
        # meaning; unique exact spans in original order are required.
        positions = [tail.index(entry["anchor"]) for entry in entries]
        if all(a+len(entries[i]["anchor"]) <= b for i, (a, b) in
               enumerate(zip(positions, positions[1:]))):
            layouts["separate"] = [entry["sentence"] for entry in entries]
    return layouts


def compact_schema(layouts, items):
    return {
        "type": "object",
        "properties": {
            "layout": {"type": "string", "enum": list(layouts) + [""]},
            "evidence": {"type": "array", "maxItems": len(items),
                         "items": {"type": "string", "enum": [p["handle"] for p in public(items)] or [""]}},
        },
        "required": ["layout", "evidence"], "additionalProperties": False,
    }


def validate_compact(query, layouts, items, raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 1024:
        return None
    raw = raw.strip().removesuffix("[end of text]").strip()

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate")
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if (not isinstance(value, dict) or set(value) != {"layout", "evidence"}
            or not isinstance(value["layout"], str) or value["layout"] not in layouts
            or not isinstance(value["evidence"], list) or len(value["evidence"]) > len(items)):
        return None
    offered = {"e" + str(i): item for i, item in enumerate(items, 1)}
    evidence = value["evidence"]
    if (not all(isinstance(e, str) and e in offered for e in evidence)
            or len(set(evidence)) != len(evidence)):
        return None
    # Don't claim a successful evidence-grounded proposal with an empty
    # selection when candidate sources were available for an explicit basis.
    if items and BASIS.search(query) and not evidence:
        return None
    return {"requests": layouts[value["layout"]], "statements": [],
            "sources": [asdict(offered[e]) for e in evidence],
            "method": COMPACT_METHOD, "compactLayout": value["layout"]}


def strong_terms(text):
    """Exact words and conservative morphological stems for candidate coverage.

    This is not a semantic fact check. Require at least two meaningful word
    matches per explicit action, and never infer the applicability of a quote.
    Generic wrappers and basis cues cannot be the evidence for a match.
    """
    generic = FUNCTION | {"просим", "предоставить", "сообщить", "уточнить", "проверить",
                          "согласовать", "порядок", "документ", "документы", "регламенту",
                          "договору", "основании", "данному", "вопросу", "сведений"}
    return {folded(w).rstrip("ь") for w in WORD.findall(text.casefold())
            if normword(w) not in generic and w.isalpha() and len(folded(w).rstrip("ь")) >= 4}


def grounded_plan(query, layouts, items):
    """Fast exact-request draft with an unambiguous, exact quote per action.

    Multiple equally plausible sources are not resolved here. The small
    language model may propose their selection, but never generate facts.
    """
    if not layouts or not items or not BASIS.search(query):
        return None
    layout = "separate" if "separate" in layouts else "one"
    requests = layouts[layout]
    chosen = []
    # An ambiguous unsplit multi-action bundle cannot safely be matched
    # by two words from only one action. Leave it to the model.
    if layout == "one" and (COORDINATE.search(requests[0]) or
                            re.search(r"\b(?:и|а|или|не|без|кроме|исключая)\b", requests[0], re.I)):
        return None
    for request in requests:
        words = strong_terms(BASIS.split(request, maxsplit=1)[0])
        if len(words) < 2:
            return None
        eligible = [item for item in items if len(words & strong_terms(item.text)) >= 2]
        if len(eligible) != 1:
            return None
        if eligible[0] not in chosen:
            chosen.append(eligible[0])
    return {"requests": requests, "statements": [],
            "sources": [asdict(item) for item in chosen], "method": GROUNDED_METHOD,
            "compactLayout": layout}


def compact_propose(query, layouts, items):
    # An exact complete request without a requested source basis already has
    # all of its substantive content. Model selection of paragraph spacing is
    # not a useful inference. Keep the whole request, formatted into separate
    # paragraphs only where the safe split grammar allows it.
    if not items and not BASIS.search(query):
        if "separate" in layouts:
            return {"requests": layouts["separate"], "statements": [], "sources": [],
                    "method": LITERAL_METHOD, "literalLayout": "separate"}
        return literal_plan(query)
    exact = grounded_plan(query, layouts, items)
    if exact:
        return exact
    prompt = json.dumps({"request": tail_from(query),
                         "layouts": [{"id": k, "requests": v} for k, v in layouts.items()],
                         "excerpts": public(items)}, ensure_ascii=False)
    if len(prompt) > 3000:
        return literal_plan(query) if not items else None
    plan = validate_compact(query, layouts, items,
                            local_intent.complete(prompt, compact_schema(layouts, items), "drafting_compact"))
    return plan or (literal_plan(query) if not items else None)


def valid_statement(tail, value):
    # User-provided assertion only after an explicit "что ..." or direct quote.
    # The model cannot turn an arbitrary noun topic into a factual statement.
    if not isinstance(value, str) or not 12 <= len(value) <= 300 or tail.count(value) != 1:
        return False
    start = tail.index(value)
    before = tail[:start]
    return bool(re.search(r"\bчто\s+$|[«\"]$", before, re.I))


def source_candidates(con, graph):
    if (graph.blocked or graph.conflicts or not graph.p.get("localExcerpt")
            or not BASIS.search(graph.query)):
        return []
    candidates = [
        item for item in excerpt_intent.candidates(con, graph)
        if len(item.text) <= MAX_CITATION
    ]
    # A multi-part request should not expend its whole small budget on
    # adjacent fragments from one source. Keep the strongest retrieved hit
    # from distinct documents, then fill remaining slots by original rank.
    # This is a bounded candidate list; the model still chooses excerpts and
    # none of them is promoted to a fact.
    if len(compact_layouts(graph.query).get("separate", ())) > 1:
        distinct, seen = [], set()
        for item in candidates:
            if item.doc not in seen:
                distinct.append(item)
                seen.add(item.doc)
        candidates = distinct + [item for item in candidates if item not in distinct]
    return candidates[:MAX_SOURCES]


def public(items):
    return [{"handle": "e" + str(i), "excerpt": item.text}
            for i, item in enumerate(items, 1)]


def schema(items):
    return {
        "type": "object",
        "properties": {
            "requests": {
                "type": "array", "maxItems": MAX_REQUESTS,
                "items": {
                    "type": "object",
                    "properties": {
                        "anchor": {"type": "string", "maxLength": 240},
                        "sentence": {"type": "string", "maxLength": 250},
                    },
                    "required": ["anchor", "sentence"], "additionalProperties": False,
                },
            },
            "statements": {
                "type": "array", "maxItems": 2,
                "items": {"type": "string", "maxLength": 300},
            },
            "evidence": {
                "type": "array", "maxItems": len(items),
                "items": {"type": "string", "enum": [p["handle"] for p in public(items)] or [""]},
            },
        },
        "required": ["requests", "statements", "evidence"],
        "additionalProperties": False,
    }


def validate(query, items, raw):
    tail = tail_from(query)
    if not tail or not isinstance(raw, str) or len(raw.encode("utf-8")) > 8192:
        return None
    raw = raw.strip()
    if raw.endswith("[end of text]"):
        raw = raw[:-len("[end of text]")].strip()

    def unique(pairs):
        result = {}
        for k, v in pairs:
            if k in result:
                raise ValueError("duplicate")
            result[k] = v
        return result

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or set(value) != {"requests", "statements", "evidence"}:
        return None
    requests, statements, evidence = value["requests"], value["statements"], value["evidence"]
    if not all(isinstance(v, list) for v in (requests, statements, evidence)):
        return None
    if len(requests) > MAX_REQUESTS or len(statements) > 2 or len(evidence) > len(items):
        return None
    if not requests and not statements:
        return None
    requests = [normalize_request(tail, r) for r in requests]
    if not all(valid_request(tail, r) for r in requests):
        return None
    # Some model outputs duplicate a valid request in the statements array.
    # Drop that exact duplicate, not any factual claim or novel sentence.
    request_texts = {r["sentence"].rstrip(".") for r in requests}
    statements = [s for s in statements
                  if not isinstance(s, str) or s.strip().rstrip(".") not in request_texts]
    if not all(valid_statement(tail, s) for s in statements):
        return None
    if len({r["sentence"] for r in requests}) != len(requests) or len(set(statements)) != len(statements):
        return None
    offered = {"e" + str(i): item for i, item in enumerate(items, 1)}
    if not all(isinstance(s, str) and s in offered for s in evidence) or len(set(evidence)) != len(evidence):
        return None
    selected = [offered[s] for s in evidence]
    return {"requests": [r["sentence"] for r in requests],
            "statements": statements, "sources": [asdict(item) for item in selected]}


def propose(query, items):
    tail = tail_from(query)
    if not tail:
        return None
    # A nominal topic with no permissioned source candidates always yields
    # exactly the same neutral plan. Don't load the model merely to discard
    # its wording; when evidence candidates exist, preserve model selection.
    neutral_without_sources = neutral_plan(query)
    if neutral_without_sources and not items:
        return neutral_without_sources
    layouts = compact_layouts(query)
    if layouts:
        return compact_propose(query, layouts, items)
    prompt = json.dumps({"request": tail, "excerpts": public(items)}, ensure_ascii=False)
    if len(prompt) > 3000:
        return None
    plan = validate(query, items, local_intent.complete(prompt, schema(items), "drafting"))
    # A nominal topic must not silently turn into an imperative (e.g. a
    # request to cease works) or an assertion of what already happened.
    # A valid model selection of exact sources may still be retained.
    neutral = neutral_plan(query, plan["sources"] if plan else ())
    return neutral or plan or (literal_plan(query) if not items else None)


def omitted_terms(query, lines):
    """Warn if meaningful parts of the user's request were not retained.

    This conservative lexical check is an omission indicator, not a semantic
    proof of completeness. Source citations do not count as request coverage.
    """
    tail = tail_from(query)
    # Remove generic addressing/polite wrappers and explicit citation cues.
    _, tail = party_names.recipient_prefix(tail)
    tail = re.sub(r"^(?:заказчику|подрядчику|генподрядчику|субподрядчику|"
                  r"поставщику|проектировщику|исполнителю|руководителю)\s+", "", tail, flags=re.I)
    tail = re.sub(r"^(?:с просьбой|просим(?:\s+вас)?)\s+", "", tail, flags=re.I)
    tail = BASIS.split(tail, maxsplit=1)[0]
    expected = [t for t in WORD.findall(tail)
                if normword(t) not in FUNCTION | {"просьбой", "вопросу"}
                and (len(t) >= 3 or any(c.isdigit() for c in t))]
    actual = set(WORD.findall(" ".join(lines)))
    missing = []
    for token in expected:
        if token not in missing and not anchored_word(token, actual):
            missing.append(token)
    return missing[:12]


def materialize(query, graph, selected_template, plan):
    """Server renders exact quotes and keeps a provenance manifest. No AI facts."""
    if not plan or graph.blocked or graph.conflicts or not selected_template:
        return None
    sources = []
    lines = list(plan["requests"])
    lines += ["По сведениям из поручения (требуется проверить): «" + s + "»." for s in plan["statements"]]
    missing = omitted_terms(query, plan["requests"] + plan["statements"])
    for item in plan["sources"]:
        doc = next((d for d in graph.docs if d["id"] == item["doc"] and
                    d["revision"] == item["revision"] and d["digest"] == item["digest"]), None)
        if not doc:
            return None
        lines.append("Выдержка для сверки («" + doc["name"] + "», " + item["location"] +
                     "): «" + item["text"] + "».")
        sources.append({**item, "name": doc["name"]})
    try:
        value = correspondence.text("\n\n".join(lines))
    except Exception:
        return None
    if not value:
        return None
    return value, {
        "method": plan.get("method", METHOD), "queryDigest": digest(query), "textDigest": digest(value),
        "neutral": plan.get("method") == NEUTRAL_METHOD,
        "literal": plan.get("method") == LITERAL_METHOD,
        **({"literalLayout": plan["literalLayout"]} if plan.get("literalLayout") else {}),
        "grounded": plan.get("method") == GROUNDED_METHOD,
        **({"compactLayout": plan["compactLayout"]} if plan.get("method") in {COMPACT_METHOD, GROUNDED_METHOD} else {}),
        "template": selected_template["id"], "templateRevision": selected_template["revision"],
        "templateDigest": selected_template["digest"], "sources": sources,
        "omittedTerms": missing,
    }


def current(graph, selected, value, meta):
    """Recheck live authorized context on assembly and every artifact reissue."""
    if not isinstance(meta, dict) or graph.blocked or graph.conflicts or not selected:
        return False
    if (meta.get("method") not in {METHOD, EXTERNAL_METHOD, COMPACT_METHOD, GROUNDED_METHOD, NEUTRAL_METHOD, LITERAL_METHOD} or meta.get("queryDigest") != digest(graph.query)
            or meta.get("textDigest") != digest(value)
            or meta.get("template") != selected["id"]
            or meta.get("templateRevision") != selected["revision"]
            or meta.get("templateDigest") != selected["digest"]):
        return False
    sources = meta.get("sources")
    if (not isinstance(sources, list) or len(sources) > MAX_SOURCES
            or (meta.get("method") == EXTERNAL_METHOD and sources)):
        return False
    literal = meta.get("method") == LITERAL_METHOD
    if bool(meta.get("literal")) != literal or (literal and sources):
        return False
    if literal:
        original = literal_plan(graph.query)
        layout = meta.get("literalLayout")
        if layout is not None:
            layouts = compact_layouts(graph.query)
            if (layout != "separate" or not original or "separate" not in layouts):
                return False
            original = {"requests": layouts["separate"]}
        if not original or (not meta.get("edited") and value != "\n\n".join(original["requests"])):
            return False
    grounded = meta.get("method") == GROUNDED_METHOD
    if bool(meta.get("grounded")) != grounded or (grounded and not sources):
        return False
    compact = meta.get("method") in {COMPACT_METHOD, GROUNDED_METHOD}
    if compact:
        layouts = compact_layouts(graph.query)
        layout = meta.get("compactLayout")
        if not isinstance(layout, str) or layout not in layouts:
            return False
        # Rebuild the exact body after verifying each cited source below.
        expected_lines = list(layouts[layout])
    seen = set()
    for item in sources:
        if not isinstance(item, dict):
            return False
        doc = next((d for d in graph.docs if d["id"] == item.get("doc")), None)
        if not doc or doc["kind"] in FORMS | {"archive"} or doc["status"] != "confirmed":
            return False
        if (doc["revision"] != item.get("revision") or doc["digest"] != item.get("digest")
                or doc["name"] != item.get("name") or doc.get("warnings")
                or not current_document(graph.p["id"], doc)):
            return False
        text, location = item.get("text"), item.get("location")
        if (not isinstance(text, str) or not isinstance(location, str)
                or digest(text) != item.get("text_digest") or knowledge.mask(text) != text
                or location in doc.get("uncertain", [])
                or location in {f["ref"] for f in doc["facts"]}
                or (doc["id"], location, text) in seen):
            return False
        seen.add((doc["id"], location, text))
        if not any(loc == location and raw == text and clean == raw
                   for _, loc, raw, clean in knowledge.fragments(doc)):
            return False
        if compact:
            expected_lines.append("Выдержка для сверки («" + doc["name"] + "», " + location +
                                  "): «" + text + "».")
    if compact and not meta.get("edited") and value != "\n\n".join(expected_lines):
        return False
    return True
