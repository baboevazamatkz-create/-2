"""The local E5 store is a projection. Approved project data always controls visibility."""

import json
import re
from hashlib import sha256
from threading import Lock

import numpy as np
from fastapi import HTTPException

from . import knowledge, matching, source_lookup
from .documents import FORMS, MANUAL_REFERENCE, confirmed
from .evidence import current_document, norm, unique
from .projects import require
from .quantities import member, row_name

MODEL = "multilingual-e5-small-761b726d/v1"
UNKNOWN = "В подтверждённых документах трёх баз ответа не нашёл."
IDENTITY_UNKNOWN = "Не найдено подтверждение, кто именно. Найдены только сведения о работах или характеристиках."
# An entity/work label may be an excellent retrieval match but not identify
# a person or company performing an action. Only guard explicitly classified
# lines; free prose can contain a valid identity without a named schema field.
SUBJECT_FIELDS = {
    "Работы", "Материал", "Конструкция", "Участок", "Оси", "Отметка",
    "Объём", "Единица", "Фундамент", "Опора", "Объект", "Дата работ",
    "Чертёж", "Лист", "Редакция", "Партия",
}


def subject_only_hits(hits, docs):
    by_id = {d["id"]: d for d in docs}
    for hit in hits:
        facts = [f for f in by_id.get(hit["doc"], {}).get("facts", [])
                 if f.get("ref") == hit["ref"] and f.get("state") == "confirmed"]
        if not facts or any(f.get("key") not in SUBJECT_FIELDS for f in facts):
            return False
        # A free-form line associated with a factual value can still carry
        # the answer. Require an exact standalone key/value fragment.
        text = norm(hit["text"])
        if len(facts) != 1 or not any(
            text == norm(str(label) + ": " + str(value))
            for label in (facts[0].get("source_key"), facts[0].get("key"))
            for value in (facts[0].get("raw"), facts[0].get("value"))
            if label and value
        ):
            return False
    return bool(hits)

# Striped locks bound memory, and serialize writers for the same project.
locks = [Lock() for _ in range(16)]
shared_locks = [Lock() for _ in range(16)]
E5_DIM = 384


def passages(d):
    if d["kind"] in FORMS:
        yield (
            "Бланк",
            d["name"]
            + " · "
            + ", ".join(s["key"] or s["label"] for s in d.get("slots", []))[:400],
            d["name"],
        )
    for _, loc, text, clean in knowledge.fragments(d):
        if clean.strip():
            yield loc, text, clean


def fragment_hash(rows):
    # Bind the persisted vector sequence to exact immutable source text/locations.
    return sha256(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def shared_source(con, p, d):
    from . import shared_library

    # Internal only: callers already checked browser ownership of p. Re-resolve
    # the current grant, never accept a library revision from a search parameter.
    actor = con.execute("SELECT owner FROM projects WHERE id=?", (p["id"],)).fetchone()
    require(actor, "Проект недоступен", 409)
    try:
        live = shared_library.document(con, actor["owner"], p, d["id"])
    except HTTPException as exc:
        raise HTTPException(409, "Общий источник недоступен для поиска") from exc
    require(
        live["revision"] == d["revision"] and live["digest"] == d["digest"],
        "Редакция общего источника изменилась",
        409,
    )
    return actor["owner"], live


def shared_ready(con, owner, d, rows):
    key = (owner, d["libraryRevision"], MODEL)
    item = con.execute(
        "SELECT n,fragment_hash FROM shared_index WHERE owner=? AND revision=? AND model=?",
        key,
    ).fetchone()
    if (
        not item
        or item["n"] != len(rows)
        or item["fragment_hash"] != fragment_hash(rows)
    ):
        return False
    n, lo, hi, bad = con.execute(
        """SELECT count(*),min(idx),max(idx),coalesce(sum(CASE WHEN length(vector)!=? THEN 1 ELSE 0 END),0)
        FROM shared_vectors WHERE owner=? AND revision=? AND model=?""",
        (E5_DIM * 4, *key),
    ).fetchone()
    return n == len(rows) and not bad and (not n or (lo == 0 and hi == n - 1))


def shared_vectors(con, owner, d, n):
    rows = con.execute(
        "SELECT idx,vector FROM shared_vectors WHERE owner=? AND revision=? AND model=? ORDER BY idx",
        (owner, d["libraryRevision"], MODEL),
    ).fetchall()
    if len(rows) != n or any(
        row["idx"] != i or len(row["vector"]) != E5_DIM * 4
        for i, row in enumerate(rows)
    ):
        return None
    a = np.frombuffer(b"".join(row["vector"] for row in rows), dtype="<f4").reshape(
        n, E5_DIM
    )
    return a if np.isfinite(a).all() else None


def indexed(con, p):
    valid = {d["id"]: d["revision"] for d in confirmed(p) if not d.get("shared")}
    ready = {
        k: count
        for k, rev, count in con.execute(
            "SELECT doc,revision,n FROM local_index WHERE project=? AND model=?",
            (p["id"], MODEL),
        )
        if valid.get(k) == rev
    }
    for d in confirmed(p):
        if d.get("shared"):
            owner, live = shared_source(con, p, d)
            rows = list(passages(live))
            if (
                shared_ready(con, owner, live, rows)
                and shared_vectors(con, owner, live, len(rows)) is not None
            ):
                ready[d["id"]] = len(rows)
    return ready


def sync_shared(owner, pid):
    from . import shared_library
    from .storage import database, project

    with database() as con:
        con.execute("BEGIN")
        p = project(con, owner, pid)
        docs = shared_library.active(con, owner, p)
    if not knowledge.semantic_enabled():
        return
    for candidate in docs:
        key = candidate["id"]
        with shared_locks[
            hash((owner, candidate["libraryRevision"])) % len(shared_locks)
        ]:
            with database() as con:
                con.execute("BEGIN")
                p = project(con, owner, pid)
                try:
                    d = shared_library.document(con, owner, p, key)
                except HTTPException as exc:
                    if exc.status_code == 404:
                        continue
                    raise
                rows = list(passages(d))
                if (
                    shared_ready(con, owner, d, rows)
                    and shared_vectors(con, owner, d, len(rows)) is not None
                ):
                    continue
            encoded = []
            try:
                for offset in range(0, len(rows), 16):
                    batch = rows[offset : offset + 16]
                    with knowledge.LOCK:
                        vectors = knowledge.encode(["passage: " + x[2] for x in batch])
                    if (
                        vectors.shape != (len(batch), E5_DIM)
                        or not np.isfinite(vectors).all()
                    ):
                        raise ValueError("Неверное измерение вектора E5")
                    encoded.extend(
                        (
                            owner,
                            d["libraryRevision"],
                            MODEL,
                            offset + i,
                            v.astype("<f4").tobytes(),
                        )
                        for i, v in enumerate(vectors)
                    )
            except (OSError, RuntimeError, ValueError):
                # No partial index publication. Search can still use lexical ranking.
                continue
            with database() as con:
                con.execute("BEGIN IMMEDIATE")
                p = project(con, owner, pid)
                try:
                    live = shared_library.document(con, owner, p, key)
                except HTTPException as exc:
                    if exc.status_code == 404:
                        continue
                    raise
                if live["revision"] != d["revision"] or fragment_hash(
                    list(passages(live))
                ) != fragment_hash(rows):
                    continue
                if (
                    shared_ready(con, owner, live, rows)
                    and shared_vectors(con, owner, live, len(rows)) is not None
                ):
                    continue
                params = (owner, live["libraryRevision"], MODEL)
                con.execute(
                    "DELETE FROM shared_index WHERE owner=? AND revision=? AND model=?",
                    params,
                )
                con.execute(
                    "INSERT INTO shared_index(owner,revision,model,n,fragment_hash) VALUES (?,?,?,?,?)",
                    (*params, len(rows), fragment_hash(rows)),
                )
                con.executemany(
                    "INSERT INTO shared_vectors VALUES (?,?,?,?,?)", encoded
                )


def sync(owner, pid):
    from .storage import database, project

    # No project write transaction while ONNX works. Recheck revision before publication.
    with locks[hash(pid) % len(locks)]:
        with database() as con:
            p = project(con, owner, pid)
            ready = indexed(con, p)
            for (key,) in con.execute(
                "SELECT doc FROM local_index WHERE project=?", (pid,)
            ).fetchall():
                if key not in ready:
                    clear(con, pid, key)
        if not knowledge.semantic_enabled():
            return
        for d in confirmed(p):
            key = d["id"]
            if key in ready:
                continue
            rows = list(passages(d))
            encoded = []
            try:
                for offset in range(0, len(rows), 16):
                    batch = rows[offset : offset + 16]
                    with knowledge.LOCK:
                        vectors = knowledge.encode(["passage: " + x[2] for x in batch])
                    if vectors.shape != (len(batch), E5_DIM) or not np.isfinite(vectors).all():
                        raise ValueError("Неверное измерение вектора E5")
                    encoded.extend(
                        (pid, key, offset + i, v.astype("<f4").tobytes())
                        for i, v in enumerate(vectors)
                    )
            except (OSError, RuntimeError, ValueError, ImportError):
                # Review is already committed. Do not publish a partial index
                # or fail the HTTP background task because an optional model broke.
                return
            with database() as con:
                con.execute("BEGIN IMMEDIATE")
                live = project(con, owner, pid)
                if not any(
                    a["id"] == key and a["revision"] == d["revision"]
                    for a in confirmed(live)
                ):
                    continue
                clear(con, pid, key)
                con.executemany("INSERT INTO local_vectors VALUES (?,?,?,?)", encoded)
                con.execute(
                    "INSERT INTO local_index VALUES (?,?,?,?,?)",
                    (pid, key, d["revision"], MODEL, len(rows)),
                )


def clear(con, pid, key):
    con.execute("DELETE FROM local_vectors WHERE project=? AND doc=?", (pid, key))
    con.execute("DELETE FROM local_index WHERE project=? AND doc=?", (pid, key))


def retrieve(con, p, query, docs, limit=8, *, lexical_floor=0.13, semantic_floor=0.845, semantic_rank=False):
    if not query.strip() or not docs:
        return []
    lookup = source_lookup.parse(query)
    exact_source_id = bool(lookup.kinds and lookup.identifiers)
    ready = indexed(con, p)
    terms = knowledge.terms(knowledge.mask(query))
    length = max(1, sum(v * v for v in terms.values()))
    q = None
    if ready and knowledge.semantic_enabled():
        try:
            with knowledge.LOCK:
                q = knowledge.encode(["query: " + knowledge.mask(query)])[0]
            if q.shape != (E5_DIM,) or not np.isfinite(q).all():
                q = None
        except (OSError, RuntimeError, ValueError):
            q = None
    hits = []
    for d in docs:
        owner = None
        shared = d.get("shared")
        if shared:
            owner, d = shared_source(con, p, d)
        if not current_document(p["id"], d) or not lookup.accepts(d):
            continue
        if shared or d["kind"] in FORMS:
            rows = [
                (loc, text, clean, knowledge.terms(clean), None)
                for loc, text, clean in passages(d)
            ]
        else:
            rows = [
                row
                for row in knowledge.indexed(p["id"], d, terms, True, False)
                if row[2].strip()
            ]
        scores = {}
        if q is not None and ready.get(d["id"]) == len(rows) and rows:
            if shared:
                # Only the authorized revision is eligible before any vector bytes are read.
                if shared_ready(con, owner, d, list(passages(d))):
                    a = shared_vectors(con, owner, d, len(rows))
                    if a is not None:
                        scores = dict(enumerate(np.einsum("ij,j->i", a, q).tolist()))
            else:
                vectors = con.execute(
                    """SELECT v.idx,v.vector FROM local_vectors v JOIN local_index i
                    ON i.project=v.project AND i.doc=v.doc WHERE v.project=? AND v.doc=? AND i.revision=? AND i.model=? ORDER BY v.idx""",
                    (p["id"], d["id"], d["revision"], MODEL),
                ).fetchall()
                if len(vectors) == len(rows) and all(
                    len(v) == q.nbytes for _, v in vectors
                ):
                    a = np.frombuffer(
                        b"".join(v for _, v in vectors), dtype="<f4"
                    ).reshape(len(rows), -1)
                    if np.isfinite(a).all():
                        scores = dict(enumerate(np.einsum("ij,j->i", a, q).tolist()))
        for i, (loc, text, _, t, size) in enumerate(rows):
            if exact_source_id and not lookup.contains_identifiers(text):
                continue
            lexical = (
                sum(t[k] * terms[k] for k in terms.keys() & t.keys())
                / (
                    max(1, size if size is not None else sum(v * v for v in t.values()))
                    * length
                )
                ** 0.5
            )
            if len(query.strip()) < 3 and query.lower() in text.lower():
                lexical = 1
            semantic = scores.get(i, 0)
            bonus = (
                0.55
                if "подпис" in query.lower() and text.startswith("Подписант:")
                else 0
            )
            if lexical < lexical_floor and semantic < semantic_floor and not bonus and not exact_source_id:
                continue
            # The general passage retriever needs a semantic shortlist as well
            # as the existing hybrid shortlist. Do not let repeated words in a
            # long contract swamp the semantic ranking. Legacy callers unchanged.
            if semantic_rank and scores:
                rank=semantic+0.06*lexical
            elif semantic_rank:
                rank=0.60+0.20*lexical
            else:
                rank=lexical+max(0,semantic-0.78)*5+bonus
            hits.append(
                (
                    rank,
                    dict(
                        doc=d["id"],
                        name=d["name"],
                        version=d["version"],
                        revision=d["revision"],
                        ref=loc,
                        text=text,
                        scope=d["scope"],
                        kind=d["kind"],
                        **(
                            {
                                "ranking": "hybrid" if scores else "lexical",
                                "shared": True,
                                "libraryRevision": d["libraryRevision"],
                            }
                            if shared
                            else {}
                        ),
                    ),
                )
            )
    return [h for _, h in sorted(hits, key=lambda x: -x[0])[:limit]]


def answer(con, graph):
    if graph.blocked:
        return " ".join(graph.issues + graph.conflicts), []
    linked = matching.linked_answer(graph)
    if linked is not None:
        return linked
    docs = [d for d in graph.docs if d["kind"] not in FORMS | {"archive"}]
    hits = retrieve(con, graph.p, graph.query, docs)
    q = norm(graph.query)
    unknown = UNKNOWN
    target = member(q)
    if target:
        links = {
            (row.doc["id"], f["ref"])
            for rows in graph.by_kind.values()
            for row in rows
            if member(row_name(row)) == target
            for fields in row.facts.values()
            for f in fields
            if f["key"]
            in {"Работы", "Материал", "Чертёж", "Объём", "Дата работ", "Фундамент"}
        }
        hits = [
            h
            for h in hits
            if member(h["text"]) == target or (h["doc"], h["ref"]) in links
        ]
    # Exact lookups resolve conflicts on reviewed values even if a single chunk ranks first.
    key = ""
    if re.search(r"реквизит|контакт|\bбин\b|\bинн\b", q) and "заказчик" in q:
        key = "Контакты" if "контакт" in q else "Реквизиты"
    elif re.match(r"кто\b", q) and not re.search(
        "выпол|строи[лт]|отвеч|должен|плат", q
    ):
        key = next(
            (
                k
                for k in (
                    "Субподрядчик",
                    "Генподрядчик",
                    "Проектировщик",
                    "Заказчик",
                    "Застройщик",
                )
                if norm(k) in q
            ),
            "",
        )
    elif "номер договор" in q:
        key = "Договор"
    if key and not target:
        options = graph.participants(key)
        if len(graph.contract_ids) > 1:
            return " ".join(graph.conflicts), []
        fact = unique(options)
        if fact:
            return key + " — " + fact["value"] + ".", [fact]
        if options:
            return "В документах разные значения для поля «" + key + "».", options
    if not hits:
        return unknown, []
    # A context word alone ("проект", "договор") is not an answer.
    roots = {
        w[:5]
        for w in re.findall("[а-яa-z]{4,}", q)
        if not w.startswith(
            (
                "како",
                "каки",
                "когда",
                "зачем",
                "почему",
                "сколь",
                "котор",
                "покаж",
                "расска",
                "найди",
                "нужн",
                "наше",
                "этог",
                "проект",
                "докум",
                "договор",
                "указа",
                "объект",
                "можно",
                "есть",
                "сведен",
                "информ",
                "сообщ",
                "приве",
                "извест",
                "содер",
            )
        )
    }
    lookup = source_lookup.parse(graph.query)
    if roots and not (lookup.kinds and lookup.identifiers):
        hits = [h for h in hits if any(w in norm(h["text"]) for w in roots)]
    if not hits:
        return unknown, []
    if re.match(r"(?:кто|какая организация|какое предприятие|какая компания)\b", q) and subject_only_hits(hits, docs):
        return IDENTITY_UNKNOWN, hits[:3]
    text = hits[0]["text"]
    quote = text[:550].rstrip(".") + ("…" if len(text) > 550 else "")
    if hits[0]["ref"].endswith(MANUAL_REFERENCE):
        return (
            "Ручное уточнение к документу «"
            + hits[0]["name"]
            + "» (не цитата из оригинала): "
            + quote
            + ".",
            hits[:3],
        )
    return "В документе «" + hits[0]["name"] + "» указано «" + quote + "».", hits[:3]
