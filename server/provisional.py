"""Read-only excerpts from freshly extracted, *unreviewed* native sources.

Never creates an Evidence record, confirmed fact, persisted embedding, grant or
artifact dependency. Results quote the extractor's text, not interpreted facts.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass
from threading import Lock

from fastapi import HTTPException

from . import knowledge, matching, source_lookup
from .documents import FORMS
from .evidence import mentioned, ref

LABEL = "Автоматически распознано, не проверено"
METHOD = "Локальный поиск · непроверенные выдержки"
STOP = matching.terms(
    "что где кто как какой какая какие какое сколько когда почему покажи найди "
    "скажи подскажи сведения информация указан указано предусмотрено документ "
    "документа документы проект объект объекта по на из для про это есть нужно "
    "найти согласно ли узнать узнать можно представляет"
)


def candidates(graph):
    if graph.blocked or graph.conflicts:
        return []
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    return [
        d for d in graph.pending
        if not d.get("shared") and d["status"] == "review"
        and d["id"] not in replaced
        and d["kind"] not in FORMS | {"archive"}
        # An unreviewed legal-validity flag is not authority or currency.
        and not any(f["key"] in {"Статус", "Действует с", "Действует до"}
                    for f in d["facts"])
        and not any(f["key"] == "Объект" and graph.site
                    and not mentioned(graph.blocks[graph.site]["name"], f["value"])
                    for f in d["facts"])
    ]


# Request-organizing words are useful *modifiers*, not standalone matches
# when the user also gives a subject. They remain searchable when they are
# the only subject in a request. Keep this local to preliminary retrieval.
_MODIFIER_ROOTS = (
    "услов", "поряд", "срок", "правил", "требован", "положен", "вопрос",
    "работ", "выполн", "осуществ", "производ", "установ", "определ",
    "предусмотр", "указан", "сведен", "информац", "значен", "содержан",
    "получен", "предостав", "оформлен", "применен", "согласован", "проведен",
    "допуст", "необходим", "основан", "размер", "количеств", "расчет",
    "мест", "действ", "состоя",
)
# Common construction operations are not evidence of the requested member or
# material. Unlike an unrestricted fuzzy search, a named work target must
# appear in the excerpt itself, including when embeddings give a high score.
_WORK_ACTIONS = (
    ("remove", r"демонтаж|разбор|снос"),
    ("install", r"монтаж|установ|устрой"),
    ("lay", r"уклад|проклад"),
    ("fabricate", r"изготавл|изготов|сборк"),
    ("repair", r"ремонт|восстанов"),
    ("replace", r"замен"),
    ("test", r"испыт|опробыв|опроб"),
    ("weld", r"свар"),
    ("paint", r"окрас|покрас"),
    ("concrete", r"бетонир"),
    ("excavate", r"разработ|выемк"),
)
_WORK_ACTION = re.compile(r"\b(?:" + "|".join(pattern for _, pattern in _WORK_ACTIONS) + r")\w*\b", re.I)
_WORK_CONTEXT = re.compile(r"\b(?:согласно|в соответствии|по (?:проекту|нормам|требованиям|документам)|"
                           r"на объекте|по объекту|из документов)\b", re.I)
_WORK_LABEL = re.compile(r"^\s*(?:(?:вид|виды)\s+)?работ\w*\s*[:—-]", re.I)
_WORK_WRAPPERS = ("обязател", "соответств", "долж", "требуем", "качеств", "норматив", "правил")


def _action_tag(word):
    return next((tag for tag, pattern in _WORK_ACTIONS if re.match(pattern, word, re.I)), None)


def _target_words(text):
    # Matching already folds common endings. Fold the remaining genitive /
    # plural suffixes locally (кабелей / кабели, линий / линии). Keep IDs exact.
    words = matching.terms(text)
    return {re.sub(r"(?<=[а-я]{3})(?:ей|ий)$", "", w) if w.isalpha() else w
            for w in words}


def _work_focus(query):
    action = _WORK_ACTION.search(query)
    if not action:
        return None, set()
    tail = _WORK_CONTEXT.split(query[action.end():], maxsplit=1)[0]
    words = {w for w in _target_words(tail) - STOP
             if not w.startswith(_MODIFIER_ROOTS + _WORK_WRAPPERS) and not _action_tag(w)}
    return _action_tag(action[0]), words


def _matches_work(excerpt, action, targets):
    if not targets:
        return True
    words = _target_words(excerpt)
    anchors = _anchors(targets, _topic_groups(targets), words)
    if not targets <= {term for term, strength in anchors.items() if strength >= 0.82}:
        return False
    # An explicitly different operation on the same member is not an
    # alternative work record. A clause without a work label may still be a
    # relevant requirement for the named member, provided its target matches.
    if _WORK_LABEL.match(excerpt):
        actual = {_action_tag(m[0]) for m in _WORK_ACTION.finditer(excerpt)}
        if actual and action not in actual:
            return False
    return True


_SEMANTIC_LIMIT = 96
_PAGE_LINE = re.compile(r"^Стр\. (\d+) · (\d+)$")
_PAGE = re.compile(r"^Стр\. (\d+)(?:$| · )")


def _identifier(word):
    return any(c.isdigit() for c in word)


_RUSSIAN_ROOT = re.compile(r"[а-я]{5,}")


def _topic_groups(topics):
    grouped = {}
    for term in topics:
        if _RUSSIAN_ROOT.fullmatch(term):
            grouped.setdefault(term[:5], []).append(term)
    return grouped


def _anchors(topics, groups, words):
    # Exact token or conservative Cyrillic inflection/root match. Never
    # fuzzy-match identifiers, numbers or Latin part markings. Group by five
    # literal leading letters so all row words are scanned once, rather than
    # comparing every source word with every query term.
    result = dict.fromkeys(topics & words, 1.0)
    for word in words:
        nearby = groups.get(word[:5])
        if not nearby or not _RUSSIAN_ROOT.fullmatch(word):
            continue
        for term in nearby:
            if result.get(term, 0) >= 0.82:
                continue
            short, long = sorted((term, word), key=len)
            if long.startswith(short) and len(long)-len(short) <= 8:
                result[term] = 0.82
            elif min(len(term), len(word)) >= 7 and term[:6] == word[:6]:
                result[term] = 0.65
    return result


def _cosine(tokens, length, terms, text_length):
    return sum(terms[k] * tokens[k] for k in terms.keys() & tokens.keys()) / math.sqrt(
        max(1, length * text_length)
    )


def _visible(raw):
    return bool(raw.strip()) and not any(marker in raw for marker in ("{{", "[[", "___"))


def _adjacent(doc):
    """Only complete, consecutively numbered text lines on the same PDF page.

    Never cross a page, table, image, document, or skipped placeholder line.
    A returned neighbor stays a separately cited literal excerpt.
    """
    if not doc["name"].casefold().endswith(".pdf"):
        return {}
    result = {}
    sequence = doc["lines"]
    for a, b in zip(sequence, sequence[1:]):
        la, lb = _PAGE_LINE.fullmatch(a["ref"]), _PAGE_LINE.fullmatch(b["ref"])
        if not la or not lb or la[1] != lb[1] or int(lb[2]) != int(la[2]) + 1:
            continue
        left, right = a["text"], b["text"]
        if not _visible(left) or not _visible(right):
            continue
        # A section or a distinct sentence is not automatically part of the
        # preceding clause. Only a conservative apparent line-wrap/continuation.
        if (left.rstrip().endswith((",", ":", ";", "—", "-"))
                or (not left.rstrip().endswith((".", "!", "?", "»", ")"))
                    and re.match(r"^[а-яё]", right.lstrip()))):
            result.setdefault(a["ref"], []).append((b["ref"], right[:260]))
            result.setdefault(b["ref"], []).append((a["ref"], left[-260:]))
    return result


@dataclass
class _Row:
    doc: dict
    loc: str
    excerpt: str
    clean: str
    anchors: dict
    lexical: float
    topical: float
    adjacent: tuple
    score: float = 0.0
    grade: int = 0


def _page_key(row):
    match = _PAGE.match(row.loc)
    return row.doc["id"], match[1] if match else row.loc.split(" · ", 1)[0]


def _pool(rows):
    # Spend most of the bounded local E5 work on the topical/trigram shortlist;
    # reserve a few slots for other physical pages and documents, rather than
    # embedding the first many pages of a single long contract by accident.
    if len(rows) <= _SEMANTIC_LIMIT:
        return rows
    head = _SEMANTIC_LIMIT * 3 // 4
    chosen = rows[:head]
    represented = {_page_key(row) for row in chosen}
    documents = {row.doc["id"] for row in chosen}
    used = {id(row) for row in chosen}
    # At least one promising snippet from another eligible document first.
    for row in rows[head:]:
        if row.doc["id"] not in documents:
            chosen.append(row)
            represented.add(_page_key(row))
            documents.add(row.doc["id"])
            used.add(id(row))
            if len(chosen) == _SEMANTIC_LIMIT:
                return chosen
    # Then reserve representation across the remaining page/source groups.
    # Spread samples over the ranked remainder rather than its first ties:
    # a paraphrase with no shared trigrams should not always be restricted
    # to the earliest pages of a long source.
    different = {}
    for row in rows[head:]:
        page = _page_key(row)
        if id(row) not in used and page not in represented:
            different.setdefault(page, row)
    groups = list(different.values())
    slots = min(len(groups), _SEMANTIC_LIMIT-len(chosen))
    for i in range(slots):
        row = groups[i * len(groups) // slots]
        chosen.append(row)
        used.add(id(row))
    return chosen + [row for row in rows[head:] if id(row) not in used][:_SEMANTIC_LIMIT-len(chosen)]


def _hit(row, ranking, *, contextual=False, loc=None, text=None):
    doc = row.doc
    loc = row.loc if loc is None else loc
    text = row.excerpt if text is None else text
    warnings = [LABEL]
    if contextual:
        warnings.append("Соседняя строка той же страницы; отдельная выдержка, связь не проверена")
    if doc["ocr"]:
        warnings.append("OCR: возможны ошибки распознавания")
    if doc["warnings"]:
        warnings.append("Чтение может быть неполным: " + "; ".join(doc["warnings"])[:400])
    if loc in doc["uncertain"] and not doc["ocr"]:
        warnings.append("Участок распознан с низкой уверенностью")
    return dict(**ref(doc, loc), text=text, provisional=True,
                ranking=ranking, warning=". ".join(warnings),
                **({"adjacentContext": True} if contextual else {}))


def retrieve(graph, limit=5):
    query = graph.query.strip()
    lookup = source_lookup.parse(query)
    wanted = (matching.terms(lookup.query) | lookup.dimensions) - STOP
    if graph.site:
        wanted -= matching.terms(graph.blocks[graph.site]["name"])
    if graph.company:
        wanted -= matching.terms(graph.blocks[graph.company]["name"])
    if not wanted or len(query) < 3 or limit <= 0:
        return []

    topics = {w for w in wanted
              if _identifier(w) or not w.startswith(_MODIFIER_ROOTS)} or wanted
    identifiers = {w for w in topics if _identifier(w)}
    work_action, work_targets = _work_focus(query)
    groups = _topic_groups(topics)
    tokens = knowledge.terms(knowledge.mask(query))
    topic_tokens = knowledge.terms(knowledge.mask(" ".join(sorted(topics))))
    length = sum(n*n for n in tokens.values())
    topic_length = sum(n*n for n in topic_tokens.values())
    rows = []
    frequency = Counter()
    for doc in candidates(graph):
        if not lookup.accepts(doc):
            continue
        adjacent = _adjacent(doc)
        for line in doc["lines"]:
            raw = line["text"]
            if not _visible(raw):
                continue
            for start in range(0, len(raw), 500):
                excerpt = raw[start:start+560]
                if not _matches_work(excerpt, work_action, work_targets):
                    continue
                clean = knowledge.contextual_text(line, excerpt)
                literal_words = matching.terms(knowledge.mask(excerpt))
                if identifiers:
                    literal_words.update(identifiers & (matching.terms(excerpt) | lookup.aliases(excerpt)))
                anchors = _anchors(topics, groups, literal_words)
                # Preserve visible native table labels/headers as a secondary
                # ranking cue. A heading from context cannot steal the rank
                # of a direct topical match in the quoted source line.
                context_anchors = {}
                if line.get("context"):
                    context_words = matching.terms(clean)
                    context_anchors = {term: strength * 0.5
                                       for term, strength in _anchors(topics, groups, context_words).items()
                                       if term not in anchors}
                matched = {**context_anchors, **anchors}
                if identifiers and not identifiers <= {w for w, v in matched.items() if v == 1.0}:
                    # A structural mark/number is literal and mandatory. A
                    # similar vector for another mark is not a substitute.
                    continue
                frequency.update(matched.keys())
                trigrams = knowledge.terms(clean)
                text_length = sum(n*n for n in trigrams.values())
                row = _Row(doc, line["ref"], excerpt, clean, matched,
                           _cosine(tokens, length, trigrams, text_length),
                           _cosine(topic_tokens, topic_length, trigrams, text_length),
                           tuple(adjacent.get(line["ref"], ())) if len(raw) <= 560 else ())
                rows.append(row)

    if not rows:
        return []
    # Corpus-adaptive distinctiveness: daily boilerplate and repeated section
    # titles count less than a rare query term, without a project dictionary.
    weights = {term: min(3.0, 1.0 + math.log((len(rows)+1)/(frequency[term]+1)))
               for term in topics}
    total_weight = sum(weights.values())
    # When several subject words occur, common words alone do not make a
    # strong match if a distinctly rarer subject word is also present.
    # Retain all words in the coverage score and semantic query, and only
    # demote *standalone* common-word hits. Unseen synonyms still get E5.
    observed = [frequency[k] for k in topics if frequency[k]]
    threshold = max(4, 4 * min(observed, default=1))
    foreground = identifiers | {k for k in topics if 0 < frequency[k] <= threshold}
    for row in rows:
        coverage = sum(weights[k] * v for k, v in row.anchors.items()) / total_weight
        strength = max((v for k, v in row.anchors.items() if k in foreground), default=0.0)
        row.grade = 2 if strength >= 0.82 else 1 if strength else 0
        row.score = coverage + 0.30 * row.topical + 0.12 * row.lexical
    rows.sort(key=lambda row: (row.grade, row.score, row.topical), reverse=True)

    semantic = {}
    top = _pool(rows)
    if top and knowledge.semantic_enabled():
        try:
            scores = knowledge.neural_scores(graph.p["id"], query, [row.clean for row in top])
            if len(scores) == len(top) and all(math.isfinite(v) for v in scores):
                semantic = {id(row): score for row, score in zip(top, scores)}
        except (OSError, RuntimeError, ValueError, ImportError):
            pass

    ranked = []
    direct = any(row.grade == 2 and (row.topical >= 0.08 or row.lexical >= 0.12)
                 for row in rows)
    for row in rows:
        sem = semantic.get(id(row), 0)
        lexical_match = row.grade and (identifiers or row.topical >= 0.08 or row.lexical >= 0.12)
        # E5 still recovers paraphrases/synonyms when there is no lexical
        # subject match. In its presence an unrelated generic cosine cannot
        # outrank a topical quote or fill all remaining hit slots.
        semantic_only = not identifiers and sem >= 0.845 and (
            not direct or (sem >= 0.90 and row.topical >= 0.14))
        if not lexical_match and not semantic_only:
            continue
        grade = row.grade if lexical_match else 0
        rank = row.score + 0.65 * max(0.0, sem-0.78) if lexical_match else sem
        ranked.append((grade, rank, row))

    selected = []
    seen = set()
    for _, _, row in sorted(ranked, key=lambda hit: hit[:2], reverse=True):
        # One identical OCR line repeated in running headers is not five hits.
        key = row.doc["id"], row.excerpt
        if key in seen:
            continue
        seen.add(key)
        selected.append(row)
        if len(selected) == limit:
            break

    hits = [_hit(row, "hybrid" if id(row) in semantic else "lexical") for row in selected]
    # Supply at most one separately referenced adjacent OCR continuation for
    # the leading direct match, and keep total result size bounded. It cannot
    # act as the topical anchor or become a confirmed evidence record.
    if hits and limit >= 2 and selected[0].grade and selected[0].adjacent:
        first = selected[0]
        covered = {(h["doc"], h["ref"]) for h in hits}
        for loc, text in first.adjacent:
            if (first.doc["id"], loc) not in covered:
                hits.insert(1, _hit(first, "lexical", contextual=True, loc=loc, text=text))
                break
    # The requester may want the certificate number as well as the exact
    # material dimensions. For one matching single-image certificate only,
    # show the first OCR row as a separate, unverified source excerpt. The
    # digits in that row are never interpreted as an actual certificate number.
    if (hits and limit >= 2 and lookup.kinds == {"certificate"} and lookup.dimensions
            and re.search(r"\bномер\w*\b", query, re.I)
            and len({row.doc["id"] for _, _, row in ranked}) == 1):
        first = selected[0]
        doc = first.doc
        if doc["ocr"] and doc["name"].casefold().endswith((".jpg", ".jpeg", ".png")):
            header = next((line for line in doc["lines"] if line["ref"] == "Скан · 1"), None)
            if (header and _visible(header["text"]) and len(header["text"]) <= 560
                    and any(c.isdigit() for c in header["text"])
                    and not any(h["ref"] == header["ref"] and h["doc"] == doc["id"] for h in hits)):
                context = _hit(first, "lexical", loc=header["ref"], text=header["text"])
                context["warning"] += (". Первая распознанная строка того же изображения; "
                                       "номер сертификата не установлен автоматически, сверьте оригинал")
                context["imageHeaderContext"] = True
                hits.insert(1, context)
    return hits[:limit]


def render(hits):
    return (
        "Подтверждённого ответа нет. Возможные выдержки из загруженных файлов "
        "(автоматически распознано, не проверено; сверьте оригинал):\n"
        + "\n".join(f'«{h["text"]}» — {h["name"]}, {h["ref"]}. {h["warning"]}' for h in hits[:3])
    )


# At most one best-effort upload-time warmup. The response is already sent;
# a second concurrent uploader does not queue behind the model. On-demand
# retrieval remains authoritative and can fill any missing lexical candidates.
_WARMUP = Lock()


def prewarm(owner, pid, key, revision):
    from .storage import database, project

    if not knowledge.semantic_enabled() or not _WARMUP.acquire(blocking=False):
        return
    try:
        with database() as con:
            p = project(con, owner, pid)
            doc = next((d for d in p["docs"] if d["id"] == key
                        and d["revision"] == revision and d["status"] == "review"), None)
            if not doc or doc["kind"] in FORMS | {"archive"}:
                return
            snippets = []
            for line in doc["lines"]:
                raw = line["text"]
                if not raw.strip() or any(marker in raw for marker in ("{{", "[[", "___")):
                    continue
                for start in range(0, len(raw), 500):
                    snippets.append(knowledge.mask(raw[start:start+560]))
                    if len(snippets) >= _SEMANTIC_LIMIT:
                        break
                if len(snippets) >= _SEMANTIC_LIMIT:
                    break
        if snippets:
            knowledge.neural_scores(pid, "Содержание документа", snippets)
    except (OSError, RuntimeError, ValueError, ImportError, HTTPException):
        # Extraction is already durable. The normal lexical path is available.
        pass
    finally:
        _WARMUP.release()
