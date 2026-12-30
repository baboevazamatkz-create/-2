"""Read-only, explicitly linked shared revisions. Never persist grant projections in a project."""

import json
from copy import deepcopy
from hashlib import sha256
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from . import organizations
from .documents import FORMS, SITES, confirmed, original_key
from .evidence import current_document
from .projects import Key, Model, find, now, require, uid
from .storage import project


class Promotion(Model):
    scope: Literal["knowledge", "organization"]
    block: Key
    revision: Key
    version: int = Field(ge=0)


class Grant(Model):
    revision: Key
    block: Key
    version: int = Field(ge=0)


def stable_scope(con, owner, p, block, scope):
    card = find(p["blocks"], block)
    if scope == "knowledge":
        require(card["type"] == "knowledge", "Выберите блок базы знаний")
        return None
    require(card["type"] == "organization", "Выберите карточку организации")
    b = organizations.current(con, owner, p["id"], block)
    require(
        b and b["role"] == card["kind"],
        "Сначала явно привяжите зарегистрированную организацию",
        409,
    )
    return b["organization"]


def library(con, owner, scope, organization):
    row = con.execute(
        "SELECT id FROM shared_libraries WHERE owner=? AND scope=? AND organization IS ?",
        (owner, scope, organization),
    ).fetchone()
    if row:
        return row["id"]
    key = uid()
    con.execute(
        "INSERT INTO shared_libraries(id,owner,scope,organization) VALUES (?,?,?,?)",
        (key, owner, scope, organization),
    )
    return key


def revision(con, owner, key):
    r = con.execute(
        """SELECT r.*,l.scope,l.organization,b.digest FROM shared_revisions r
    JOIN shared_libraries l ON l.owner=r.owner AND l.id=r.library
    JOIN shared_blobs b ON b.owner=r.owner AND b.id=r.blob
    WHERE r.owner=? AND r.id=?""",
        (owner, key),
    ).fetchone()
    require(r, "Редакция библиотеки не найдена", 404)
    return dict(r)


def available(con, owner, r):
    if r["revoked"]:
        return False
    try:
        source = project(con, owner, r["source_project"])
        d = next((d for d in confirmed(source) if d["id"] == r["source_doc"]), None)
        return bool(
            d
            and d["revision"] == r["source_revision"]
            and d["digest"] == r["digest"]
            and d["scope"] == r["scope"]
            and r["source_block"] in d["blocks"]
            and current_document(source["id"], d)
            and stable_scope(con, owner, source, r["source_block"], r["scope"])
            == r["organization"]
        )
    except HTTPException:
        return False


def public(con, owner, r):
    m = json.loads(r["metadata"])
    return {
        "id": r["id"],
        "library": r["library"],
        "scope": r["scope"],
        "organization": r["organization"],
        "name": m["name"],
        "kind": m["kind"],
        "digest": r["digest"],
        "size": m["size"],
        "sourceProject": r["source_project"],
        "sourceDoc": r["source_doc"],
        "sourceRevision": r["source_revision"],
        "created": r["created"],
        "available": available(con, owner, r),
        "revoked": bool(r["revoked"]),
    }


def listed(con, owner):
    return [
        public(con, owner, revision(con, owner, r["id"]))
        for r in con.execute(
            "SELECT id FROM shared_revisions WHERE owner=? ORDER BY created DESC,id",
            (owner,),
        )
    ]


def blob(con, owner, r):
    raw = con.execute(
        "SELECT data FROM shared_blobs WHERE owner=? AND id=?", (owner, r["blob"])
    ).fetchone()
    require(
        raw and sha256(raw["data"]).hexdigest() == r["digest"],
        "Оригинал библиотеки повреждён",
        409,
    )
    return raw["data"]


def promote(con, owner, p, key, data):
    organizations.expect_version(p, data.version)
    d = find(p["docs"], key)
    require(
        d["revision"] == data.revision
        and any(a["id"] == key for a in confirmed(p))
        and current_document(p["id"], d),
        "Выберите действующую подтверждённую редакцию",
        409,
    )
    allowed = FORMS | (
        {"standard"} if data.scope == "knowledge" else {"card", "authority"}
    )
    require(
        d["scope"] == data.scope and d["kind"] in allowed,
        "Этот вид источника нельзя перенести в общую базу",
    )
    require(data.block in d["blocks"], "Выберите связанный с источником блок")
    selected = stable_scope(con, owner, p, data.block, data.scope)
    cards = [b for b in p["blocks"] if b["id"] in d["blocks"]]
    require(
        not any(b["type"] in SITES for b in cards),
        "Отвяжите проектовые объекты от общего источника",
    )
    attached_orgs = {b["id"] for b in cards if b["type"] == "organization"}
    require(
        attached_orgs == ({data.block} if selected else set()),
        "Общий источник не должен быть связан с посторонними организациями",
    )
    lib = library(con, owner, data.scope, selected)
    prior = con.execute(
        """SELECT id FROM shared_revisions WHERE owner=? AND library=? AND source_project=? AND source_doc=? AND source_revision=? AND source_block=?""",
        (owner, lib, p["id"], key, data.revision, data.block),
    ).fetchone()
    if prior:
        return public(con, owner, revision(con, owner, prior["id"]))
    require(
        con.execute(
            "SELECT count(*) FROM shared_revisions WHERE owner=?", (owner,)
        ).fetchone()[0]
        < 200,
        "Достигнут лимит редакций библиотеки",
    )
    raw = con.execute(
        "SELECT data FROM files WHERE project=? AND doc=?", (p["id"], key)
    ).fetchone()
    require(
        raw and sha256(raw["data"]).hexdigest() == d["digest"],
        "Оригинал отсутствует или изменён",
        409,
    )
    stored = con.execute(
        "SELECT id FROM shared_blobs WHERE owner=? AND digest=?", (owner, d["digest"])
    ).fetchone()
    if stored:
        blobid = stored["id"]
    else:
        size = con.execute(
            "SELECT coalesce(sum(length(data)),0) FROM shared_blobs WHERE owner=?",
            (owner,),
        ).fetchone()[0]
        require(
            size + len(raw["data"]) <= 150 * 1024 * 1024, "Лимит библиотеки — 150 МБ"
        )
        blobid = uid()
        con.execute(
            "INSERT INTO shared_blobs(id,owner,digest,data) VALUES (?,?,?,?)",
            (blobid, owner, d["digest"], raw["data"]),
        )
    metadata = deepcopy(d)
    for i, f in enumerate(metadata["facts"]):
        f["source_key"] = original_key(d, i, d["facts"][i])
    # The original, approved form may be shared. A local derived-letter
    # nomination also records alternative specimens and their identities;
    # those separate originals were not granted to the destination project.
    for name in ("blocks", "sourceContext", "history", "replaces", "id", "revision", "letterDerived", "tableDerivedHistory", "tableDerived", "orderDerived"):
        metadata.pop(name, None)
    keyid = uid()
    con.execute(
        """INSERT INTO shared_revisions(id,owner,library,blob,source_project,source_doc,source_revision,source_block,metadata,created) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            keyid,
            owner,
            lib,
            blobid,
            p["id"],
            key,
            data.revision,
            data.block,
            json.dumps(metadata, ensure_ascii=False),
            now(),
        ),
    )
    return public(con, owner, revision(con, owner, keyid))


def grant(con, owner, p, data):
    organizations.expect_version(p, data.version)
    r = revision(con, owner, data.revision)
    require(
        available(con, owner, r), "Редакция больше не разрешена для использования", 409
    )
    require(
        stable_scope(con, owner, p, data.block, r["scope"]) == r["organization"],
        "В проекте выбрана другая зарегистрированная организация",
        403,
    )
    require(
        not any(d["digest"] == r["digest"] for d in p["docs"]),
        "Оригинал уже присутствует в проекте",
        409,
    )
    existing = con.execute(
        "SELECT id,block FROM shared_grants WHERE owner=? AND project=? AND revision=? AND revoked IS NULL",
        (owner, p["id"], r["id"]),
    ).fetchone()
    if existing:
        require(
            existing["block"] == data.block,
            "Сначала отключите прежнюю привязку источника",
            409,
        )
        return existing["id"]
    require(
        con.execute(
            "SELECT count(*) FROM shared_grants WHERE owner=? AND project=? AND revoked IS NULL",
            (owner, p["id"]),
        ).fetchone()[0]
        < 100,
        "Лимит подключённых источников — 100",
    )
    require(
        not any(d["digest"] == r["digest"] for d in active(con, owner, p)),
        "Этот оригинал уже подключён из библиотеки. Отключите прежнюю редакцию.",
        409,
    )
    key = uid()
    con.execute(
        "INSERT INTO shared_grants(id,owner,project,revision,block,created) VALUES (?,?,?,?,?,?)",
        (key, owner, p["id"], data.revision, data.block, now()),
    )
    return key


def resolve(con, owner, p, key):
    g = con.execute(
        "SELECT * FROM shared_grants WHERE owner=? AND project=? AND id=? AND revoked IS NULL",
        (owner, p["id"], key),
    ).fetchone()
    require(g, "Подключённый источник не найден", 404)
    r = revision(con, owner, g["revision"])
    require(available(con, owner, r), "Подключённый источник недоступен", 404)
    try:
        eligible = (
            stable_scope(con, owner, p, g["block"], r["scope"]) == r["organization"]
        )
    except HTTPException:
        eligible = False
    require(eligible, "Подключённый источник недоступен", 404)
    return g, r


def document(con, owner, p, key):
    g, r = resolve(con, owner, p, key)
    d = json.loads(r["metadata"])
    # Older published metadata must not expose project-local sample groups.
    d.pop("letterDerived", None)
    d.pop("tableDerivedHistory", None)
    d.pop("tableDerived", None)
    d.pop("orderDerived", None)
    d.pop("sourceContext", None)
    d.update(
        id=g["id"],
        revision=r["id"],
        blocks=[p["blocks"][0]["id"], g["block"]],
        shared=True,
        library=r["library"],
        libraryRevision=r["id"],
        sourceProject=r["source_project"],
        sourceDoc=r["source_doc"],
        sourceRevision=r["source_revision"],
        organization=r["organization"],
    )
    return d


def active(con, owner, p):
    docs = []
    for row in con.execute(
        "SELECT id FROM shared_grants WHERE owner=? AND project=? AND revoked IS NULL ORDER BY rowid",
        (owner, p["id"]),
    ):
        try:
            docs.append(document(con, owner, p, row["id"]))
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
    return docs


def readable(con, owner, p):
    docs = active(con, owner, p)
    n = con.execute(
        "SELECT count(*) FROM shared_grants WHERE owner=? AND project=? AND revoked IS NULL",
        (owner, p["id"]),
    ).fetchone()[0]
    require(
        len(docs) == n,
        "Некоторые общие источники недоступны. Проверьте редакции или отключите привязки.",
        409,
    )
    return docs


def read_view(p, docs):
    q = deepcopy(p)
    q["docs"].extend(docs)
    q["sharedContext"] = dependency_list(docs)
    return q


def compact(docs):
    keys = (
        "id",
        "name",
        "scope",
        "kind",
        "size",
        "status",
        "revision",
        "version",
        "blocks",
        "shared",
        "library",
        "libraryRevision",
        "organization",
        "sourceProject",
        "sourceDoc",
        "sourceRevision",
        "digest",
    )
    return [{k: d[k] for k in keys} for d in docs]


def annotate(sources, docs):
    by_id = {d["id"]: d for d in docs}
    for s in sources:
        d = by_id.get(s.get("doc"))
        if d:
            s.update(
                shared=True,
                libraryRevision=d["libraryRevision"],
                sourceProject=d["sourceProject"],
                sourceDoc=d["sourceDoc"],
                sourceRevision=d["sourceRevision"],
            )
    return sources


def has_grants(con, owner, pid):
    return bool(
        con.execute(
            "SELECT 1 FROM shared_grants WHERE owner=? AND project=? AND revoked IS NULL LIMIT 1",
            (owner, pid),
        ).fetchone()
    )


def listed_grants(con, owner, p):
    docs = {d["id"]: d for d in active(con, owner, p)}
    return [
        {**compact([docs[r["id"]]])[0], "available": True}
        if r["id"] in docs
        else {"id": r["id"], "block": r["block"], "available": False}
        for r in con.execute(
            "SELECT id,block FROM shared_grants WHERE owner=? AND project=? AND revoked IS NULL",
            (owner, p["id"]),
        )
    ]


def reject_output(con, owner, p):
    require(
        not has_grants(con, owner, p["id"]),
        "Эта операция с подключёнными общими источниками пока не поддерживается.",
        409,
    )


def revoke_grant(con, owner, p, key, version):
    organizations.expect_version(p, version)
    cur = con.execute(
        "UPDATE shared_grants SET revoked=? WHERE owner=? AND project=? AND id=? AND revoked IS NULL",
        (now(), owner, p["id"], key),
    )
    require(cur.rowcount == 1, "Подключённый источник не найден", 404)


def revoke_revision(con, owner, key):
    r = revision(con, owner, key)
    if not r["revoked"]:
        con.execute(
            "UPDATE shared_revisions SET revoked=? WHERE owner=? AND id=?",
            (now(), owner, key),
        )
        con.execute(
            "UPDATE shared_grants SET revoked=? WHERE owner=? AND revision=? AND revoked IS NULL",
            (now(), owner, key),
        )
        con.execute(
            "DELETE FROM shared_index WHERE owner=? AND revision=?", (owner, key)
        )
    return public(con, owner, revision(con, owner, key))


def revoke_for_unbind(con, owner, pid, block):
    con.execute(
        "UPDATE shared_grants SET revoked=? WHERE owner=? AND project=? AND block=? AND revoked IS NULL",
        (now(), owner, pid, block),
    )
    for r in con.execute(
        "SELECT id FROM shared_revisions WHERE owner=? AND source_project=? AND source_block=? AND revoked IS NULL",
        (owner, pid, block),
    ).fetchall():
        revoke_revision(con, owner, r["id"])


def revoke_source_doc(con, owner, pid, doc):
    for r in con.execute(
        "SELECT id FROM shared_revisions WHERE owner=? AND source_project=? AND source_doc=? AND revoked IS NULL",
        (owner, pid, doc),
    ).fetchall():
        revoke_revision(con, owner, r["id"])


def dependency_list(docs):
    return sorted(
        [
            {"grant": d["id"], "revision": d["libraryRevision"], "digest": d["digest"]}
            for d in docs
        ],
        key=lambda x: x["grant"],
    )


def project_view(con, owner, p, *, strict=True):
    docs = active(con, owner, p)
    live = con.execute(
        "SELECT count(*) FROM shared_grants WHERE owner=? AND project=? AND revoked IS NULL",
        (owner, p["id"]),
    ).fetchone()[0]
    incomplete = len(docs) != live
    if strict:
        require(
            not incomplete,
            "Некоторые общие источники недоступны. Проверьте редакции или отключите привязки.",
            409,
        )
    view = read_view(p, docs)
    view["sharedIncomplete"] = incomplete
    return view


def save_view(p, view):
    # Only server-generated order state survives, never shared document facts/bytes.
    for key in ("drafts", "activeTask", "journey", "preferences"):
        if key in view:
            p[key] = view[key]
        else:
            p.pop(key, None)


def source_bytes(con, p, source):
    # Caller already passed browser project ownership; re-resolve shared grant live.
    if source.get("shared"):
        owner = con.execute(
            "SELECT owner FROM projects WHERE id=?", (p["id"],)
        ).fetchone()
        require(owner, "Проект недоступен", 409)
        _, r = resolve(con, owner["owner"], p, source["id"])
        require(
            r["id"] == source["revision"] and r["digest"] == source["digest"],
            "Редакция общего источника изменена",
            409,
        )
        return blob(con, owner["owner"], r)
    raw = con.execute(
        "SELECT data FROM files WHERE project=? AND doc=?", (p["id"], source["id"])
    ).fetchone()
    require(
        raw and sha256(raw["data"]).hexdigest() == source["digest"],
        "Оригинал недоступен или изменён",
        409,
    )
    return raw["data"]


def dependency_digest(deps):
    return sha256(json.dumps(deps, sort_keys=True).encode()).hexdigest()


def validate_dependencies(con, pid, task, basis, expected, item):
    rows = [
        dict(row)
        for row in con.execute(
            "SELECT grant_id AS grant,revision,digest FROM artifact_shared_dependencies WHERE project=? AND task=? AND basis=? ORDER BY grant_id",
            (pid, task, basis),
        )
    ]
    require(rows == expected, "Основания общего источника не совпали", 409)
    if not expected:
        require(
            not item.get("sharedDependencies"),
            "Отсутствуют сохранённые зависимости общего источника",
            409,
        )
        return
    require(
        item.get("sharedDependencies") == dependency_digest(expected),
        "Контрольная сумма оснований общего источника не совпала",
        409,
    )
    owner = con.execute("SELECT owner FROM projects WHERE id=?", (pid,)).fetchone()
    require(owner, "Проект недоступен", 409)
    p = project(con, owner["owner"], pid)
    for dep in expected:
        try:
            _, r = resolve(con, owner["owner"], p, dep["grant"])
        except HTTPException as exc:
            raise HTTPException(
                409, "Общее основание отозвано. Создайте новое поручение."
            ) from exc
        require(
            r["id"] == dep["revision"] and r["digest"] == dep["digest"],
            "Общее основание изменено. Создайте новое поручение.",
            409,
        )
        blob(con, owner["owner"], r)
