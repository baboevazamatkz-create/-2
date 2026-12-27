"""Explicit, native-project document excerpt grants. No inherited project access."""

import json
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import Field, StrictBool, StrictInt

from . import collaboration, organizations
from .documents import confirmed
from .evidence import current_document
from .projects import Key, Model, require, uid
from .storage import Owner, database, project

router = APIRouter()
DENIED = "Источник недоступен"


class SourceGrant(Model):
    membership: Key
    doc: Key
    revision: Key
    projectVersion: int = Field(ge=0)
    lines: list[StrictInt] = Field(min_length=1, max_length=100)
    allowOriginal: StrictBool = False


def revoke_doc(con, owner, pid, doc):
    con.execute(
        "UPDATE collaboration_sources SET revoked=? WHERE owner=? AND project=? AND doc=? AND revoked IS NULL",
        (collaboration.clock(), owner, pid, doc),
    )


def revoke_membership(con, owner, pid, membership):
    con.execute(
        "UPDATE collaboration_sources SET revoked=? WHERE owner=? AND project=? AND membership=? AND revoked IS NULL",
        (collaboration.clock(), owner, pid, membership),
    )


def revoke_inactive(con, owner, p):
    live = {d["id"] for d in confirmed(p) if d["scope"] == "project"}
    for row in con.execute(
        "SELECT DISTINCT doc FROM collaboration_sources WHERE owner=? AND project=? AND revoked IS NULL",
        (owner, p["id"]),
    ).fetchall():
        if row["doc"] not in live:
            revoke_doc(con, owner, p["id"], row["doc"])


def revoke_block(con, owner, p, block):
    for doc in p["docs"]:
        if block in doc["blocks"]:
            revoke_doc(con, owner, p["id"], doc["id"])


def active_member(con, owner, pid, key):
    return con.execute(
        """SELECT m.id,m.member,b.block,b.role FROM project_collaboration m
        JOIN accounts a ON a.id=m.owner AND a.disabled=0
        JOIN accounts guest ON guest.id=m.member AND guest.disabled=0
        JOIN project_organization_bindings b ON b.project=m.project AND b.owner=m.owner AND b.block=m.block AND b.organization=m.organization AND b.role=m.construction_role
        WHERE m.owner=? AND m.project=? AND m.id=? AND m.state='accepted' AND m.capability='viewer_summary' """,
        (owner, pid, key),
    ).fetchone()


def live_card(p, member):
    return member and any(
        b["id"] == member["block"]
        and b["type"] == "organization"
        and b["kind"] == member["role"]
        for b in p["blocks"]
    )


def native(p, key):
    # No library grants, generated artifacts, rejected/superseded versions, or other scopes.
    return next(
        (
            d
            for d in confirmed(p)
            if d["id"] == key
            and d["scope"] == "project"
            and current_document(p["id"], d)
        ),
        None,
    )


def selection(doc, indices):
    require(
        isinstance(indices, list)
        and 1 <= len(indices) <= 100
        and all(type(i) is int and 0 <= i < len(doc["lines"]) for i in indices)
        and len(set(indices)) == len(indices),
        DENIED,
        404,
    )
    rows = []
    for i in indices:
        line = doc["lines"][i]
        require(
            isinstance(line.get("ref"), str)
            and isinstance(line.get("text"), str)
            and 0 < len(line["text"]) <= 8000
            and len(line["ref"]) <= 512,
            DENIED,
            404,
        )
        rows.append({"line": i, "ref": line["ref"], "text": line["text"]})
    require(sum(len(r["text"]) for r in rows) <= 64000, DENIED, 404)
    return rows


def fingerprint(doc, excerpts):
    value = {
        "id": doc["id"],
        "revision": doc["revision"],
        "digest": doc["digest"],
        "name": doc["name"],
        "scope": doc["scope"],
        "kind": doc["kind"],
        "blocks": sorted(doc["blocks"]),
        "excerpts": excerpts,
    }
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def original(con, p, doc):
    raw = con.execute(
        "SELECT data FROM files WHERE project=? AND doc=?", (p["id"], doc["id"])
    ).fetchone()
    require(
        raw
        and isinstance(raw[0], bytes)
        and sha256(raw[0]).hexdigest() == doc["digest"],
        DENIED,
        404,
    )
    return raw[0]


def resolved(con, p, row, *, with_bytes=False):
    require(row["revoked"] is None and row["project"] == p["id"], DENIED, 404)
    require(
        live_card(
            p, active_member(con, row["owner"], row["project"], row["membership"])
        ),
        DENIED,
        404,
    )
    doc = native(p, row["doc"])
    require(
        doc and doc["revision"] == row["revision"] and doc["digest"] == row["digest"],
        DENIED,
        404,
    )
    try:
        indices = json.loads(row["selection"])
    except (ValueError, TypeError, RecursionError):
        require(False, DENIED, 404)
    excerpts = selection(doc, indices)
    require(fingerprint(doc, excerpts) == row["pin"], DENIED, 404)
    raw = original(con, p, doc)
    result = {
        "id": row["id"],
        "name": doc["name"],
        "kind": doc["kind"],
        "revision": row["revision"],
        "lineCount": len(excerpts),
        "allowOriginal": bool(row["allow_original"]),
    }
    return (result, excerpts, raw if with_bytes else None)


@router.post("/api/p/{pid}/collaboration-sources")
def owner_create(pid: str, data: SourceGrant, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        collaboration.require_account(con, owner)
        p = project(con, owner, pid)
        organizations.expect_version(p, data.projectVersion)
        require(
            live_card(p, active_member(con, owner, pid, data.membership)), DENIED, 404
        )
        doc = native(p, data.doc)
        require(doc and doc["revision"] == data.revision, DENIED, 404)
        indices = sorted(data.lines)
        excerpts = selection(doc, indices)
        original(con, p, doc)
        require(
            not con.execute(
                "SELECT 1 FROM collaboration_sources WHERE membership=? AND owner=? AND project=? AND doc=? AND revoked IS NULL",
                (data.membership, owner, pid, data.doc),
            ).fetchone(),
            "Сначала отзовите действующий доступ",
            409,
        )
        require(
            con.execute(
                "SELECT count(*) FROM collaboration_sources WHERE owner=? AND project=?",
                (owner, pid),
            ).fetchone()[0]
            < 1000,
            "Лимит истории доступов",
            409,
        )
        require(
            con.execute(
                "SELECT count(*) FROM collaboration_sources WHERE membership=? AND revoked IS NULL",
                (data.membership,),
            ).fetchone()[0]
            < 40,
            "Лимит доступных участнику источников",
            409,
        )
        key = uid()
        con.execute(
            """INSERT INTO collaboration_sources(id,membership,owner,project,doc,revision,digest,selection,pin,allow_original,created) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                data.membership,
                owner,
                pid,
                data.doc,
                doc["revision"],
                doc["digest"],
                json.dumps(indices),
                fingerprint(doc, excerpts),
                int(data.allowOriginal),
                collaboration.clock(),
            ),
        )
        return {
            "id": key,
            "membership": data.membership,
            "doc": data.doc,
            "revision": doc["revision"],
            "lines": indices,
            "allowOriginal": data.allowOriginal,
        }


@router.get("/api/p/{pid}/collaboration-sources")
def owner_sources(
    pid: str,
    owner: Owner,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
):
    with database() as con:
        con.execute("BEGIN")
        collaboration.require_account(con, owner)
        p = project(con, owner, pid)
        result = []
        for row in con.execute(
            "SELECT * FROM collaboration_sources WHERE owner=? AND project=? ORDER BY created DESC,id LIMIT ? OFFSET ?",
            (owner, pid, limit, offset),
        ):
            active = False
            if row["revoked"] is None:
                try:
                    resolved(con, p, row)
                    active = True
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
            result.append(
                {
                    "id": row["id"],
                    "membership": row["membership"],
                    "doc": row["doc"],
                    "revision": row["revision"],
                    "lines": json.loads(row["selection"]),
                    "allowOriginal": bool(row["allow_original"]),
                    "active": active,
                    "revoked": row["revoked"],
                }
            )
        return result


@router.delete("/api/p/{pid}/collaboration-sources/{key}")
def owner_revoke(pid: str, key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        collaboration.require_account(con, owner)
        project(con, owner, pid)
        cur = con.execute(
            "UPDATE collaboration_sources SET revoked=? WHERE id=? AND owner=? AND project=? AND revoked IS NULL",
            (collaboration.clock(), key, owner, pid),
        )
        require(cur.rowcount == 1, DENIED, 404)
        return {"revoked": True}


def member_context(con, member, pid):
    collaboration.require_account(con, member)
    row = con.execute(
        "SELECT id,owner FROM project_collaboration WHERE project=? AND member=? AND state='accepted' AND capability='viewer_summary'",
        (pid, member),
    ).fetchone()
    require(row and active_member(con, row["owner"], pid, row["id"]), DENIED, 404)
    p = project(con, row["owner"], pid)
    require(live_card(p, active_member(con, row["owner"], pid, row["id"])), DENIED, 404)
    return row, p


def member_rows(con, member, pid, key=None):
    membership, p = member_context(con, member, pid)
    sql = "SELECT * FROM collaboration_sources WHERE owner=? AND project=? AND membership=? AND revoked IS NULL"
    args = (membership["owner"], pid, membership["id"])
    if key is not None:
        sql += " AND id=?"
        args += (key,)
    return p, con.execute(sql + " ORDER BY created DESC,id", args).fetchall()


def visible(con, p, rows):
    for row in rows:
        try:
            result = resolved(con, p, row)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            continue
        yield result


@router.get("/api/collaboration/projects/{pid}/sources")
def member_sources(pid: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        p, rows = member_rows(con, owner, pid)
        return [meta for meta, _, _ in visible(con, p, rows)]


@router.get("/api/collaboration/projects/{pid}/sources/search")
def member_search(
    pid: str, owner: Owner, q: Annotated[str, Query(min_length=1, max_length=128)]
):
    query = q.strip().casefold()
    require(query, "Введите поисковый запрос")
    with database() as con:
        con.execute("BEGIN")
        p, rows = member_rows(con, owner, pid)
        results = []
        for meta, excerpts, _ in visible(con, p, rows):
            for excerpt in excerpts:
                if query in excerpt["text"].casefold():
                    results.append({"source": meta, **excerpt})
                    if len(results) >= 40:
                        return {"results": results, "limited": True}
        return {"results": results, "limited": False}


@router.get("/api/collaboration/projects/{pid}/sources/{key}")
def member_excerpt(pid: str, key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        p, rows = member_rows(con, owner, pid, key)
        require(len(rows) == 1, DENIED, 404)
        meta, excerpts, _ = resolved(con, p, rows[0])
        return {
            **meta,
            "excerpts": excerpts,
            "provenance": "extracted_source_lines",
            "warning": "Выбранные владельцем извлечённые строки, не полная копия и не подтверждённые факты",
        }


@router.get("/api/collaboration/projects/{pid}/sources/{key}/file")
def member_original(pid: str, key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        p, rows = member_rows(con, owner, pid, key)
        require(len(rows) == 1 and rows[0]["allow_original"] == 1, DENIED, 404)
        _, _, raw = resolved(con, p, rows[0], with_bytes=True)
        return Response(
            raw,
            media_type="application/octet-stream",
            headers={"Content-Disposition": "attachment", "Cache-Control": "no-store"},
        )
