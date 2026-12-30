"""Owner-authorized re-reading of an immutable local original.

The job never modifies the source bytes. Work is outside write transactions;
publication is a compare-and-swap of one document revision plus atomic
archive/index/grant changes. Historical extraction is owner-only, not evidence.
"""
import json
from hashlib import sha256

from fastapi import HTTPException

from . import collaboration_sources, documents, knowledge, pdf_reread, provisional, rag, shared_library
from .extraction import extract
from .projects import Key, Model, find, now, require, uid
from .storage import database, project

READER_VERSION = "reread-v2"
MAX_HISTORY = 20
MAX_HISTORY_BYTES = 100 * 1024 * 1024
MAX_ACTIVE_OWNER = 4
MAX_ACTIVE_GLOBAL = 12
PARSED_KEYS = {"lines", "layout", "slots", "facts", "items", "ocr", "uncertain", "warnings", "pdf_coverage", "provisional_visibility", "native_estimate"}
RESET_KEYS = {"checked", "reviewer", "formProfile", "letterLayout", "letterDerived", "tableDerived", "tableDerivedHistory", "history"} | PARSED_KEYS


class Start(Model):
    revision: Key


class Cancelled(Exception):
    pass


def auto_corrected_kind(old, parsed):
    """Correct an untouched old automatic contract classification, never a choice.

    An explicit title on physical PDF page one is stronger than an agreement
    number in the filename. Do not interpret an incomplete page or an
    incidental mention, and preserve every previously reviewed/assigned type.
    """
    kind = old.get("kind")
    if (kind not in {"contract", "subcontract"} or old.get("scope") != "project"
            or old.get("status") != "review" or not old["name"].lower().endswith(".pdf")
            or old.get("history") or old.get("previousReading") or old.get("rereadAt")
            or "checked" in old or "reviewer" in old or old.get("formProfile")
            or any(f.get("state") != "pending" or f.get("raw") != f.get("value")
                   for f in old.get("facts", []))):
        return kind
    coverage = parsed.get("pdf_coverage") or {}
    completed, total, missing = (coverage.get(k) for k in ("completed", "total", "incomplete"))
    if (type(coverage.get("first")) is not int or coverage["first"] != 1
            or type(completed) is not int or type(total) is not int
            or not 1 <= completed <= total or not isinstance(missing, list)
            or any(type(n) is not int or not 1 <= n <= total for n in missing)
            or 1 in missing):
        return kind
    if documents.design_cover({**old, "lines": parsed.get("lines", [])}):
        return "design"
    return kind


def fingerprint(d):
    # Includes placement and profile edits that do not always bump revision.
    return sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def public(row):
    return {k: row[k] for k in ("id", "doc", "revision", "state", "processed", "total",
                               "created", "updated", "error", "result_revision")}


def job(con, owner, pid, key, job_id):
    row = con.execute(
        "SELECT * FROM reread_jobs WHERE owner=? AND project=? AND doc=? AND id=?",
        (owner,pid,key,job_id),
    ).fetchone()
    require(row, "Повторное чтение не найдено", 404)
    return row


def history_limit(con, owner, pid, doc, record_size):
    require(
        con.execute("SELECT count(*) FROM reading_history WHERE owner=? AND project=? AND doc=?",
                    (owner,pid,doc)).fetchone()[0] < MAX_HISTORY,
        "Достигнут предел истории чтения; оригинал сохранён.", 409,
    )
    used = con.execute("SELECT coalesce(sum(length(CAST(record AS BLOB))),0) FROM reading_history WHERE owner=? AND project=?",
                       (owner,pid)).fetchone()[0]
    require(used + record_size <= MAX_HISTORY_BYTES, "Достигнут предел объёма истории чтения проекта.", 409)


def enqueue(owner, pid, key, expected):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        p = project(con, owner, pid)
        d = find(p["docs"], key)  # shared or collaborative projections do not qualify
        require(d["revision"] == expected, "Документ изменился. Откройте его заново.", 409)
        current = con.execute(
            "SELECT * FROM reread_jobs WHERE owner=? AND project=? AND doc=? AND state IN ('queued','running')",
            (owner,pid,key),
        ).fetchone()
        if current:
            require(current["revision"] == expected and current["fingerprint"] == fingerprint(d),
                    "Уже выполняется чтение предыдущей редакции", 409)
            return public(current), False
        history_limit(con, owner, pid, key, len(json.dumps(d, ensure_ascii=False).encode()))
        # Verify exact bytes before accepting the job, then again before publication.
        shared_library.source_bytes(con,p,d)
        require(con.execute("SELECT count(*) FROM reread_jobs WHERE owner=? AND state IN ('queued','running')",
                            (owner,)).fetchone()[0] < MAX_ACTIVE_OWNER, "Очередь повторного чтения заполнена.",409)
        require(con.execute("SELECT count(*) FROM reread_jobs WHERE state IN ('queued','running')").fetchone()[0]
                < MAX_ACTIVE_GLOBAL, "Очередь повторного чтения заполнена.",409)
        # Keep at most the latest 50 finished job receipts per document. History
        # of successful extraction is stored separately and never discarded here.
        con.execute("""DELETE FROM reread_jobs WHERE owner=? AND project=? AND doc=?
                      AND state NOT IN ('queued','running') AND id NOT IN
                      (SELECT id FROM reread_jobs WHERE owner=? AND project=? AND doc=?
                       ORDER BY created DESC,rowid DESC LIMIT 50)""",
                    (owner,pid,key,owner,pid,key))
        jid, timestamp = uid(), now()
        con.execute("""INSERT INTO reread_jobs(id,owner,project,doc,revision,fingerprint,state,created,updated)
                       VALUES (?,?,?,?,?,?,'queued',?,?)""",
                    (jid,owner,pid,key,expected,fingerprint(d),timestamp,timestamp))
        return public(job(con,owner,pid,key,jid)), True


def latest(owner,pid,key):
    with database() as con:
        p = project(con,owner,pid)
        find(p["docs"],key)
        row = con.execute("""SELECT * FROM reread_jobs WHERE owner=? AND project=? AND doc=?
                             ORDER BY created DESC,rowid DESC LIMIT 1""",(owner,pid,key)).fetchone()
        return public(row) if row else None


def status(owner,pid,key,jid):
    with database() as con:
        find(project(con,owner,pid)["docs"],key)
        return public(job(con,owner,pid,key,jid))


def cancel(owner,pid,key,jid):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        find(project(con,owner,pid)["docs"],key)
        row = job(con,owner,pid,key,jid)
        if row["state"] in ("queued","running"):
            con.execute("UPDATE reread_jobs SET state='cancelled',updated=? WHERE id=?",(now(),jid))
        return public(job(con,owner,pid,key,jid))


def recover_interrupted():
    # Single-host application: receipts from a stopped server must not remain
    # indefinitely queued. No original/source was changed before publication.
    with database() as con:
        con.execute("""UPDATE reread_jobs SET state='failed',updated=?,error=?
                       WHERE state IN ('queued','running')""",
                    (now(),"Предыдущее чтение прервано перезапуском. Запустите повторно."))


def fail(owner,pid,key,jid,message):
    with database() as con:
        con.execute("""UPDATE reread_jobs SET state='failed',updated=?,error=?
                       WHERE owner=? AND project=? AND doc=? AND id=? AND state IN ('queued','running')""",
                    (now(),message,owner,pid,key,jid))


def progress(owner,pid,key,jid,done,total):
    with database() as con:
        cursor = con.execute("""UPDATE reread_jobs SET processed=?,total=?,updated=?
                              WHERE owner=? AND project=? AND doc=? AND id=? AND state='running'""",
                             (done,total,now(),owner,pid,key,jid))
        if cursor.rowcount != 1:
            raise Cancelled()


def run(owner,pid,key,jid,workers,edit):
    """Background task. The request does not wait on parsing or indexing."""
    old_revision = None
    new_revision = None
    try:
        # Same global semaphore as ordinary uploads, limiting hostile parsers.
        with workers:
            with database() as con:
                con.execute("BEGIN IMMEDIATE")
                row = job(con,owner,pid,key,jid)
                if row["state"] != "queued":
                    return
                d = find(project(con,owner,pid)["docs"],key)
                require(fingerprint(d) == row["fingerprint"], "Источник изменился во время ожидания",409)
                original = shared_library.source_bytes(con,{"id":pid},d)
                con.execute("UPDATE reread_jobs SET state='running',updated=? WHERE id=?",(now(),jid))
                name = d["name"]
                previous_attempts = con.execute(
                    """SELECT coalesce(sum(processed),0) FROM reread_jobs
                       WHERE owner=? AND project=? AND doc=? AND revision=? AND fingerprint=?
                         AND state='failed' AND error=?""",
                    (owner,pid,key,row["revision"],row["fingerprint"],pdf_reread.NO_IMPROVEMENT_MESSAGE),
                ).fetchone()[0]
            checkpoint = lambda n,total: progress(owner,pid,key,jid,n,total)
            parsed = pdf_reread.retry(d, original, progress=checkpoint, previous_attempts=previous_attempts)
            if parsed is None:
                parsed = extract(name,original,progress=checkpoint)
        with edit(owner,pid) as (con,p):
            row = job(con,owner,pid,key,jid)
            if row["state"] != "running":
                raise Cancelled()
            d = find(p["docs"],key)
            require(fingerprint(d) == row["fingerprint"], "Документ изменился во время чтения. Повторите запрос.",409)
            require(sha256(shared_library.source_bytes(con,p,d)).hexdigest() == sha256(original).hexdigest(),
                    "Оригинал изменился во время чтения",409)
            archived = json.dumps(d,ensure_ascii=False)
            history_limit(con,owner,pid,key,len(archived.encode()))
            old_revision = d["revision"]
            fresh_kind = auto_corrected_kind(d, parsed)
            stamp = now()
            con.execute("INSERT INTO reading_history VALUES (?,?,?,?,?,?)",
                        (owner,pid,key,old_revision,stamp,archived))
            # Preserve identity, original filename/digest/size, scope, membership,
            # placement, version, replacements and user-created graph/drafts.
            for field in RESET_KEYS:
                d.pop(field,None)
            d.update({k:v for k,v in parsed.items() if k in PARSED_KEYS})
            if fresh_kind is not None:
                d["kind"] = fresh_kind
            new_revision = uid()
            d.update(status="review",revision=new_revision,readerVersion=READER_VERSION,
                     rereadAt=stamp,previousReading=old_revision)
            # Old immutable grants are revoked, not retargeted to the new text.
            shared_library.revoke_source_doc(con,owner,pid,key)
            collaboration_sources.revoke_doc(con,owner,pid,key)
            collaboration_sources.revoke_inactive(con,owner,p)
            rag.clear(con,pid,key)
            con.execute("""UPDATE reread_jobs SET state='completed',updated=?,result_revision=?
                           WHERE id=? AND state='running'""",(stamp,new_revision,jid))
            # Do not regenerate or edit active drafts: their basis checks use the
            # new revision and reject stale artifacts until explicitly rebuilt.
    except Cancelled:
        return
    except pdf_reread.NoImprovement:
        fail(owner,pid,key,jid,pdf_reread.NO_IMPROVEMENT_MESSAGE)
        return
    except HTTPException as exc:
        detail = str(exc.detail)
        fail(owner,pid,key,jid,detail[:250])
        return
    except Exception:
        fail(owner,pid,key,jid,"Повторное чтение не завершено. Оригинал и прежняя редакция сохранены.")
        return
    if new_revision:
        # Old lexical cache keys are unreachable by the new revision; discard
        # cached old passages too. Exact unchanged embeddings can be reused.
        with knowledge.INDEX_LOCK:
            knowledge.POSTINGS.pop((pid,key,old_revision),None)
        provisional.prewarm(owner,pid,key,new_revision)


def history(owner,pid,key):
    with database() as con:
        find(project(con,owner,pid)["docs"],key)
        rows = con.execute("""SELECT revision,archived,record FROM reading_history
                             WHERE owner=? AND project=? AND doc=? ORDER BY archived DESC,rowid DESC""",
                           (owner,pid,key))
        result=[]
        for row in rows:
            old=json.loads(row["record"])
            result.append(dict(revision=row["revision"],archived=row["archived"],status=old["status"],
                               warningCount=len(old.get("warnings",[])),factCount=len(old.get("facts",[]))))
        return result


def historical(owner,pid,key,revision):
    with database() as con:
        find(project(con,owner,pid)["docs"],key)
        row=con.execute("""SELECT record,archived FROM reading_history WHERE owner=? AND project=?
                           AND doc=? AND revision=?""",(owner,pid,key,revision)).fetchone()
        require(row,"Прежнее чтение не найдено",404)
        return dict(historical=True,archived=row["archived"],document=json.loads(row["record"]))
