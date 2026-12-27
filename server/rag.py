"""The local E5 store is a projection. Approved project data always controls visibility."""

import re
from threading import Lock

import numpy as np

from . import knowledge, matching
from .documents import FORMS, MANUAL_REFERENCE, confirmed
from .evidence import norm, unique, current_document
from .quantities import member, row_name

MODEL = "multilingual-e5-small-761b726d/v1"
# Striped locks bound memory, and serialize writers for the same project.
locks = [Lock() for _ in range(16)]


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


def indexed(con, p):
    valid = {d["id"]: d["revision"] for d in confirmed(p)}
    return {
        k: count
        for k, rev, count in con.execute(
            "SELECT doc,revision,n FROM local_index WHERE project=? AND model=?",
            (p["id"], MODEL),
        )
        if valid.get(k) == rev
    }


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
            for offset in range(0, len(rows), 16):
                batch = rows[offset : offset + 16]
                with knowledge.LOCK:
                    vectors = knowledge.encode(["passage: " + x[2] for x in batch])
                encoded.extend(
                    (pid, key, offset + i, v.astype("<f4").tobytes())
                    for i, v in enumerate(vectors)
                )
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


def retrieve(con, p, query, docs, limit=8):
    if not query.strip() or not docs:
        return []
    ready = indexed(con, p)
    terms = knowledge.terms(knowledge.mask(query))
    length = max(1, sum(v * v for v in terms.values()))
    q = None
    if ready and knowledge.semantic_enabled():
        with knowledge.LOCK:
            q = knowledge.encode(["query: " + knowledge.mask(query)])[0]
    hits = []
    for d in docs:
        if not current_document(p["id"], d):
            continue
        if d["kind"] in FORMS:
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
            vectors = con.execute(
                """SELECT v.idx,v.vector FROM local_vectors v JOIN local_index i
            ON i.project=v.project AND i.doc=v.doc WHERE v.project=? AND v.doc=? AND i.revision=? AND i.model=? ORDER BY v.idx""",
                (p["id"], d["id"], d["revision"], MODEL),
            ).fetchall()
            if len(vectors) == len(rows) and all(
                len(v) == q.nbytes for _, v in vectors
            ):
                a = np.frombuffer(b"".join(v for _, v in vectors), dtype="<f4").reshape(
                    len(rows), -1
                )
                scores = dict(enumerate(np.einsum("ij,j->i", a, q).tolist()))
        for i, (loc, text, _, t, size) in enumerate(rows):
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
            if lexical < 0.13 and semantic < 0.845 and not bonus:
                continue
            hits.append(
                (
                    lexical + max(0, semantic - 0.78) * 5 + bonus,
                    dict(
                        doc=d["id"],
                        name=d["name"],
                        version=d["version"],
                        revision=d["revision"],
                        ref=loc,
                        text=text,
                        scope=d["scope"],
                        kind=d["kind"],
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
    unknown = "В подтверждённых документах трёх баз ответа не нашёл."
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
    if roots:
        hits = [h for h in hits if any(w in norm(h["text"]) for w in roots)]
    if not hits:
        return unknown, []
    text = hits[0]["text"]
    quote = text[:550].rstrip(".") + ("…" if len(text) > 550 else "")
    if hits[0]["ref"].endswith(MANUAL_REFERENCE):
        return (
            "Ручное уточнение к документу «" + hits[0]["name"]
            + "» (не цитата из оригинала): " + quote + ".",
            hits[:3],
        )
    return "В документе «" + hits[0]["name"] + "» указано «" + quote + "».", hits[:3]
