"""Explicit metadata-only collaboration. Never grants native project or source access."""

import secrets
import time
from typing import Literal

from fastapi import APIRouter
from pydantic import Field, SecretStr

from . import auth, organizations
from .projects import Key, Model, find, require, uid
from .storage import Owner, database, project

router = APIRouter()
CODE_PREFIX = "bis_invite_"
CODE_TTL = 24 * 60 * 60
INVITE_TTL = 7 * 24 * 60 * 60
CAPABILITY = "viewer_summary"


class Invite(Model):
    code: SecretStr = Field(min_length=1, max_length=128)
    block: Key
    version: int = Field(ge=0)
    capability: Literal["viewer_summary"] = "viewer_summary"


def clock():
    return int(time.time())


def require_account(con, owner):
    auth.require_mode()
    require(
        con.execute(
            "SELECT 1 FROM accounts WHERE id=? AND disabled=0", (owner,)
        ).fetchone(),
        "Войдите в аккаунт",
        401,
    )


def expire(con, owner, pid, stamp):
    con.execute(
        "UPDATE project_collaboration SET state='expired',closed=? WHERE owner=? AND project=? AND state='pending' AND expires<=?",
        (stamp, owner, pid, stamp),
    )


def revoke_for_unbind(con, owner, pid, block):
    # Permanent revocation, even if exactly the same card/organization is re-bound later.
    con.execute(
        "UPDATE project_collaboration SET state='revoked',closed=? WHERE owner=? AND project=? AND block=? AND state IN ('pending','accepted')",
        (clock(), owner, pid, block),
    )


@router.post("/api/collaboration/code")
def create_code(owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require_account(con, owner)
        stamp = clock()
        con.execute(
            "DELETE FROM collaboration_codes WHERE owner=? AND expires<?",
            (owner, stamp - 7 * CODE_TTL),
        )
        require(
            con.execute(
                "SELECT count(*) FROM collaboration_codes WHERE owner=? AND created>?",
                (owner, stamp - CODE_TTL),
            ).fetchone()[0]
            < 20,
            "Слишком много кодов. Повторите позже.",
            429,
        )
        con.execute(
            "UPDATE collaboration_codes SET consumed=? WHERE owner=? AND consumed IS NULL",
            (stamp, owner),
        )
        code = CODE_PREFIX + secrets.token_urlsafe(24)
        con.execute(
            "INSERT INTO collaboration_codes(digest,owner,created,expires) VALUES (?,?,?,?)",
            (auth.digest(code), owner, stamp, stamp + CODE_TTL),
        )
        return {"code": code, "expires": stamp + CODE_TTL}


def owner_row(con, owner, pid, key):
    row = con.execute(
        """SELECT m.id,m.project,m.block,m.organization,m.construction_role,m.capability,m.state,m.created,m.expires,m.accepted,m.closed,a.username AS recipient,o.name AS organizationName FROM project_collaboration m
    JOIN accounts a ON a.id=m.member JOIN organizations o ON o.id=m.organization AND o.owner=m.owner
    WHERE m.owner=? AND m.project=? AND m.id=?""",
        (owner, pid, key),
    ).fetchone()
    require(row, "Приглашение не найдено", 404)
    d = dict(row)
    if d["state"] == "pending" and d["expires"] <= clock():
        d["state"] = "expired"
    return d


@router.get("/api/p/{pid}/collaboration")
def owner_list(pid: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        require_account(con, owner)
        project(con, owner, pid)
        return [
            owner_row(con, owner, pid, r["id"])
            for r in con.execute(
                "SELECT id FROM project_collaboration WHERE owner=? AND project=? ORDER BY created DESC,id",
                (owner, pid),
            )
        ]


@router.post("/api/p/{pid}/collaboration")
def owner_invite(pid: str, data: Invite, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require_account(con, owner)
        p = project(con, owner, pid)
        organizations.expect_version(p, data.version)
        card = find(p["blocks"], data.block)
        binding = organizations.current(con, owner, pid, data.block)
        require(
            card["type"] == "organization"
            and card["kind"] in organizations.CARD_ROLES
            and binding
            and binding["role"] == card["kind"],
            "Выберите явно связанную карточку организации",
            409,
        )
        code = data.code.get_secret_value()
        stamp = clock()
        require(code.startswith(CODE_PREFIX), "Код недействителен или просрочен", 404)
        row = con.execute(
            """SELECT c.owner FROM collaboration_codes c JOIN accounts a ON a.id=c.owner WHERE c.digest=? AND c.consumed IS NULL AND c.expires>? AND a.disabled=0""",
            (auth.digest(code), stamp),
        ).fetchone()
        require(row and row["owner"] != owner, "Код недействителен или просрочен", 404)
        member = row["owner"]
        expire(con, owner, pid, stamp)
        require(
            not con.execute(
                "SELECT 1 FROM project_collaboration WHERE project=? AND member=? AND state IN ('pending','accepted')",
                (pid, member),
            ).fetchone(),
            "Для этого участника уже есть действующее приглашение",
            409,
        )
        require(
            con.execute(
                "SELECT count(*) FROM project_collaboration WHERE owner=? AND project=? AND state IN ('pending','accepted')",
                (owner, pid),
            ).fetchone()[0]
            < 50,
            "Лимит участников проекта — 50",
            409,
        )
        require(
            con.execute(
                "SELECT count(*) FROM project_collaboration WHERE owner=? AND project=?",
                (owner, pid),
            ).fetchone()[0]
            < 500,
            "Лимит истории приглашений проекта",
            409,
        )
        key = uid()
        con.execute(
            """INSERT INTO project_collaboration(id,project,owner,member,organization,block,construction_role,capability,state,created,expires) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                pid,
                owner,
                member,
                binding["organization"],
                data.block,
                card["kind"],
                CAPABILITY,
                "pending",
                stamp,
                stamp + INVITE_TTL,
            ),
        )
        con.execute(
            "UPDATE collaboration_codes SET consumed=? WHERE digest=?",
            (stamp, auth.digest(code)),
        )
        return owner_row(con, owner, pid, key)


@router.delete("/api/p/{pid}/collaboration/{key}")
def owner_revoke(pid: str, key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require_account(con, owner)
        project(con, owner, pid)
        cur = con.execute(
            "UPDATE project_collaboration SET state='revoked',closed=? WHERE id=? AND owner=? AND project=? AND state IN ('pending','accepted')",
            (clock(), key, owner, pid),
        )
        require(cur.rowcount == 1, "Приглашение не найдено", 404)
        return {"revoked": True}


# All member metadata reads use this single query. It deliberately does NOT
# return projects.state/docs, raw grants, account IDs, role privileges or files.
MEMBER_QUERY = """SELECT m.id,m.project,p.name AS projectName,o.name AS organizationName,
 m.construction_role AS constructionRole,m.capability,m.state,m.expires,m.accepted
 FROM project_collaboration m
 JOIN projects p ON p.id=m.project AND p.owner=m.owner
 JOIN accounts a ON a.id=m.owner AND a.disabled=0
 JOIN accounts guest ON guest.id=m.member AND guest.disabled=0
 JOIN organizations o ON o.id=m.organization AND o.owner=m.owner
 JOIN project_organization_bindings b ON b.project=m.project AND b.owner=m.owner AND b.block=m.block
      AND b.organization=m.organization AND b.role=m.construction_role
 WHERE m.member=? AND m.capability='viewer_summary' """


def pending(con, member, key):
    return con.execute(
        MEMBER_QUERY + " AND m.id=? AND m.state='pending' AND m.expires>?",
        (member, key, clock()),
    ).fetchone()


@router.get("/api/collaboration/invitations")
def invitee_list(owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        require_account(con, owner)
        return [
            dict(r)
            for r in con.execute(
                MEMBER_QUERY
                + " AND m.state='pending' AND m.expires>? ORDER BY m.created DESC",
                (owner, clock()),
            )
        ]


@router.post("/api/collaboration/invitations/{key}/accept")
def accept(key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require_account(con, owner)
        row = pending(con, owner, key)
        require(row, "Приглашение недоступно", 404)
        con.execute(
            "UPDATE project_collaboration SET state='accepted',accepted=? WHERE id=? AND member=? AND state='pending'",
            (clock(), key, owner),
        )
        return dict(
            con.execute(
                MEMBER_QUERY + " AND m.id=? AND m.state='accepted'", (owner, key)
            ).fetchone()
        )


@router.post("/api/collaboration/invitations/{key}/decline")
def decline(key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require_account(con, owner)
        require(pending(con, owner, key), "Приглашение недоступно", 404)
        con.execute(
            "UPDATE project_collaboration SET state='declined',closed=? WHERE id=? AND member=? AND state='pending'",
            (clock(), key, owner),
        )
        return {"declined": True}


@router.delete("/api/collaboration/memberships/{key}")
def leave(key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require_account(con, owner)
        cur = con.execute(
            "UPDATE project_collaboration SET state='revoked',closed=? WHERE id=? AND member=? AND state='accepted'",
            (clock(), key, owner),
        )
        require(cur.rowcount == 1, "Участие не найдено", 404)
        return {"revoked": True}


@router.get("/api/collaboration/projects")
def member_projects(owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        require_account(con, owner)
        return [
            dict(r)
            for r in con.execute(
                MEMBER_QUERY + " AND m.state='accepted' ORDER BY m.accepted DESC",
                (owner,),
            )
        ]


@router.get("/api/collaboration/projects/{pid}")
def member_summary(pid: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        require_account(con, owner)
        row = con.execute(
            MEMBER_QUERY + " AND m.state='accepted' AND m.project=?", (owner, pid)
        ).fetchone()
        require(row, "Проект недоступен", 404)
        return dict(row)
