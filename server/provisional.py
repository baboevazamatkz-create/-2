"""Read-only excerpts from freshly extracted, *unreviewed* native sources.

Never creates an Evidence record, confirmed fact, persisted embedding, grant or
artifact dependency. Results quote the extractor's text, not interpreted facts.
"""
import math
from threading import Lock

from fastapi import HTTPException

from . import knowledge, matching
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


def retrieve(graph, limit=5):
    query = graph.query.strip()
    wanted = matching.terms(query) - STOP
    if graph.site:
        wanted -= matching.terms(graph.blocks[graph.site]["name"])
    if graph.company:
        wanted -= matching.terms(graph.blocks[graph.company]["name"])
    if not wanted or len(query) < 3:
        return []
    tokens = knowledge.terms(knowledge.mask(query))
    length = sum(n * n for n in tokens.values())
    rows = []
    for d in candidates(graph):
        for line in d["lines"]:
            raw = line["text"]
            if not raw.strip() or any(marker in raw for marker in ("{{", "[[", "___")):
                continue
            for start in range(0, len(raw), 500):
                excerpt = raw[start:start + 560]
                clean = knowledge.contextual_text(line, excerpt)
                terms = knowledge.terms(clean)
                lexical = sum(terms[k] * tokens[k] for k in terms.keys() & tokens.keys()) / math.sqrt(
                    max(1, length * sum(n * n for n in terms.values()))
                )
                words = matching.terms(clean)
                matched = wanted & words
                rows.append((lexical, len(matched), clean, d, line["ref"], excerpt))
    # Bound first-use E5 CPU and cache growth. The candidates are fresh native
    # excerpts, keyed by this one project in the existing in-memory vector cache.
    rows.sort(key=lambda row: (row[1], row[0]), reverse=True)
    top = rows[:192]
    semantic = {}
    if top and knowledge.semantic_enabled():
        try:
            scores = knowledge.neural_scores(
                graph.p["id"], query, [row[2] for row in top]
            )
            if len(scores) == len(top) and all(math.isfinite(v) for v in scores):
                semantic = dict(enumerate(scores))
        except (OSError, RuntimeError, ValueError, ImportError):
            pass
    hits = []
    seen = set()
    for i, (lexical, matched, _, doc, loc, excerpt) in enumerate(rows):
        score = semantic.get(i, 0)
        # Quotes are only possible matches, not an answer or a resolved entity.
        # Without E5 require an actual query word (not simply shared trigrams).
        if not (matched and lexical >= 0.12 or score >= 0.845):
            continue
        if (doc["id"], loc, excerpt) in seen:
            continue
        seen.add((doc["id"], loc, excerpt))
        warnings = [LABEL]
        if doc["ocr"]:
            warnings.append("OCR: возможны ошибки распознавания")
        if doc["warnings"]:
            warnings.append("Чтение может быть неполным: " + "; ".join(doc["warnings"])[:400])
        if loc in doc["uncertain"] and not doc["ocr"]:
            warnings.append("Участок распознан с низкой уверенностью")
        hits.append((
            lexical + 0.12 * matched + max(0, score - 0.78) * 5,
            dict(**ref(doc, loc), text=excerpt, provisional=True,
                 ranking="hybrid" if i in semantic else "lexical",
                 warning=". ".join(warnings)),
        ))
    return [hit for _, hit in sorted(hits, key=lambda x: -x[0])[:limit]]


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
                    if len(snippets) >= 192:
                        break
                if len(snippets) >= 192:
                    break
        if snippets:
            knowledge.neural_scores(pid, "Содержание документа", snippets)
    except (OSError, RuntimeError, ValueError, ImportError, HTTPException):
        # Extraction is already durable. The normal lexical path is available.
        pass
    finally:
        _WARMUP.release()
