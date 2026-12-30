"""SQLite storage and browser authentication shared by the API and MCP."""

import json
import os
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header

from . import auth
from .documents import describe_source
from .projects import require

ROOT = Path(__file__).resolve().parents[1]
LAB = os.environ.get("BIS_LAB") == "1"
DB = Path(
    os.environ.get(
        "STROYSVOD_DB",
        ROOT
        / ".data"
        / (
            "bis2-lab.sqlite3"
            if LAB
            else "bis2-acceptance.sqlite3"
            if auth.ACCEPTANCE
            else "state.sqlite3"
        ),
    )
)
if (LAB or auth.ACCEPTANCE) and DB.resolve() == (
    ROOT / ".data" / "state.sqlite3"
).resolve():
    raise RuntimeError("Укажите отдельную базу для учебного стенда")
if auth.MODE == "account":
    forbidden = {
        (ROOT / ".data" / name).resolve()
        for name in (
            "state.sqlite3",
            "bis2-lab.sqlite3",
            "bis2-acceptance.sqlite3",
            "acceptance-v1.sqlite3",
        )
    }
    if not os.environ.get("STROYSVOD_DB") or DB.resolve() in forbidden:
        raise RuntimeError(
            "Режиму аккаунтов нужна явно указанная отдельная база STROYSVOD_DB"
        )
    if os.name != "nt" and DB.exists() and DB.stat().st_mode & 0o077:
        raise RuntimeError("Закройте права других пользователей на файл базы аккаунтов")


@contextmanager
def database():
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


with database() as db:
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS local_index(
            project TEXT, doc TEXT, revision TEXT NOT NULL, model TEXT NOT NULL,n INTEGER,
            PRIMARY KEY(project,doc));
        CREATE TABLE IF NOT EXISTS local_vectors(
            project TEXT, doc TEXT, idx INTEGER, vector BLOB NOT NULL,
            PRIMARY KEY(project,doc,idx));
        CREATE TABLE IF NOT EXISTS artifacts(
            project TEXT,task TEXT,basis TEXT,sha256 TEXT NOT NULL,data BLOB NOT NULL,
            PRIMARY KEY(project,task,basis));
        CREATE TABLE IF NOT EXISTS owners(id TEXT PRIMARY KEY,role TEXT,active TEXT);
        CREATE TABLE IF NOT EXISTS accounts(
            id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt BLOB NOT NULL,
            password_hash BLOB NOT NULL, kdf TEXT NOT NULL, created TEXT NOT NULL,
            disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0,1)),
            FOREIGN KEY(id) REFERENCES owners(id));
        CREATE TABLE IF NOT EXISTS account_sessions(
            digest TEXT PRIMARY KEY, owner TEXT NOT NULL, created INTEGER NOT NULL,
            expires INTEGER NOT NULL CHECK(expires>created), revoked INTEGER,
            FOREIGN KEY(owner) REFERENCES accounts(id));
        CREATE INDEX IF NOT EXISTS account_owner_sessions ON account_sessions(owner,expires);
        CREATE TABLE IF NOT EXISTS login_limits(
            window INTEGER NOT NULL,bucket TEXT NOT NULL,attempts INTEGER NOT NULL,
            PRIMARY KEY(window,bucket));
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,owner TEXT,name TEXT,state TEXT);
        CREATE INDEX IF NOT EXISTS project_owners ON projects(owner);
        CREATE UNIQUE INDEX IF NOT EXISTS project_owner_identity ON projects(owner,id);
        CREATE TABLE IF NOT EXISTS collaboration_codes(
            digest TEXT PRIMARY KEY, owner TEXT NOT NULL,
            created INTEGER NOT NULL, expires INTEGER NOT NULL CHECK(expires>created), consumed INTEGER,
            FOREIGN KEY(owner) REFERENCES accounts(id));
        CREATE INDEX IF NOT EXISTS collaboration_code_owner ON collaboration_codes(owner,created);
        CREATE TABLE IF NOT EXISTS project_collaboration(
            id TEXT PRIMARY KEY, project TEXT NOT NULL, owner TEXT NOT NULL,
            member TEXT NOT NULL, organization TEXT NOT NULL, block TEXT NOT NULL,
            construction_role TEXT NOT NULL,
            capability TEXT NOT NULL CHECK(capability='viewer_summary'),
            state TEXT NOT NULL CHECK(state IN ('pending','accepted','declined','revoked','expired')),
            created INTEGER NOT NULL, expires INTEGER NOT NULL CHECK(expires>created),
            accepted INTEGER, closed INTEGER, CHECK(owner != member),
            FOREIGN KEY(owner) REFERENCES accounts(id), FOREIGN KEY(member) REFERENCES accounts(id),
            FOREIGN KEY(owner,project) REFERENCES projects(owner,id),
            FOREIGN KEY(owner,organization) REFERENCES organizations(owner,id));
        CREATE UNIQUE INDEX IF NOT EXISTS collaboration_one_live
            ON project_collaboration(project,member) WHERE state IN ('pending','accepted');
        CREATE INDEX IF NOT EXISTS collaboration_member ON project_collaboration(member,state);
        CREATE TABLE IF NOT EXISTS collaboration_sources(
            id TEXT PRIMARY KEY, membership TEXT NOT NULL, owner TEXT NOT NULL,
            project TEXT NOT NULL, doc TEXT NOT NULL, revision TEXT NOT NULL,
            digest TEXT NOT NULL, selection TEXT NOT NULL, pin TEXT NOT NULL,
            allow_original INTEGER NOT NULL DEFAULT 0 CHECK(allow_original IN (0,1)),
            created INTEGER NOT NULL, revoked INTEGER,
            FOREIGN KEY(membership) REFERENCES project_collaboration(id),
            FOREIGN KEY(owner,project) REFERENCES projects(owner,id));
        CREATE UNIQUE INDEX IF NOT EXISTS collaboration_source_live
            ON collaboration_sources(membership,doc) WHERE revoked IS NULL;
        CREATE INDEX IF NOT EXISTS collaboration_source_project
            ON collaboration_sources(owner,project,doc);
        CREATE TABLE IF NOT EXISTS organizations(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
            version INTEGER NOT NULL CHECK(version>=1), created TEXT NOT NULL,
            UNIQUE(owner,id), FOREIGN KEY(owner) REFERENCES owners(id));
        CREATE TABLE IF NOT EXISTS project_organization_bindings(
            project TEXT NOT NULL, block TEXT NOT NULL, owner TEXT NOT NULL,
            organization TEXT NOT NULL, role TEXT NOT NULL,
            PRIMARY KEY(project,block),
            FOREIGN KEY(owner,project) REFERENCES projects(owner,id),
            FOREIGN KEY(owner,organization) REFERENCES organizations(owner,id));
        CREATE TABLE IF NOT EXISTS files(project TEXT,doc TEXT,data BLOB, PRIMARY KEY(project,doc));
        CREATE TABLE IF NOT EXISTS reread_jobs(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL,
            doc TEXT NOT NULL, revision TEXT NOT NULL, fingerprint TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('queued','running','completed','failed','cancelled')),
            processed INTEGER NOT NULL DEFAULT 0, total INTEGER,
            created TEXT NOT NULL, updated TEXT NOT NULL,
            error TEXT, result_revision TEXT,
            FOREIGN KEY(owner,project) REFERENCES projects(owner,id));
        CREATE UNIQUE INDEX IF NOT EXISTS reread_one_active
            ON reread_jobs(project,doc) WHERE state IN ('queued','running');
        CREATE INDEX IF NOT EXISTS reread_owner_project ON reread_jobs(owner,project,doc,created);
        CREATE TABLE IF NOT EXISTS reading_history(
            owner TEXT NOT NULL, project TEXT NOT NULL, doc TEXT NOT NULL,
            revision TEXT NOT NULL, archived TEXT NOT NULL, record TEXT NOT NULL,
            PRIMARY KEY(project,doc,revision),
            FOREIGN KEY(owner,project) REFERENCES projects(owner,id));
        CREATE TABLE IF NOT EXISTS shared_libraries(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, scope TEXT NOT NULL,
            organization TEXT, UNIQUE(owner,id),
            CHECK((scope='knowledge' AND organization IS NULL)
               OR (scope='organization' AND organization IS NOT NULL)),
            FOREIGN KEY(owner) REFERENCES owners(id),
            FOREIGN KEY(owner,organization) REFERENCES organizations(owner,id));
        CREATE UNIQUE INDEX IF NOT EXISTS shared_knowledge_owner ON shared_libraries(owner) WHERE scope='knowledge';
        CREATE UNIQUE INDEX IF NOT EXISTS shared_organization_owner ON shared_libraries(owner,organization) WHERE scope='organization';
        CREATE TABLE IF NOT EXISTS shared_blobs(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, digest TEXT NOT NULL, data BLOB NOT NULL,
            UNIQUE(owner,id), UNIQUE(owner,digest), FOREIGN KEY(owner) REFERENCES owners(id));
        CREATE TABLE IF NOT EXISTS shared_revisions(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, library TEXT NOT NULL, blob TEXT NOT NULL,
            source_project TEXT NOT NULL, source_doc TEXT NOT NULL, source_revision TEXT NOT NULL,
            source_block TEXT NOT NULL, metadata TEXT NOT NULL, created TEXT NOT NULL, revoked TEXT,
            UNIQUE(owner,id), UNIQUE(owner,library,source_project,source_doc,source_revision,source_block),
            FOREIGN KEY(owner,library) REFERENCES shared_libraries(owner,id),
            FOREIGN KEY(owner,blob) REFERENCES shared_blobs(owner,id),
            FOREIGN KEY(owner,source_project) REFERENCES projects(owner,id),
            FOREIGN KEY(source_project,source_doc) REFERENCES files(project,doc));
        CREATE TABLE IF NOT EXISTS shared_grants(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL, revision TEXT NOT NULL,
            block TEXT NOT NULL, created TEXT NOT NULL, revoked TEXT,
            FOREIGN KEY(owner,project) REFERENCES projects(owner,id),
            FOREIGN KEY(owner,revision) REFERENCES shared_revisions(owner,id));
        CREATE UNIQUE INDEX IF NOT EXISTS shared_active_grant ON shared_grants(project,revision) WHERE revoked IS NULL;
        CREATE TABLE IF NOT EXISTS shared_index(
            owner TEXT NOT NULL, revision TEXT NOT NULL, model TEXT NOT NULL,
            n INTEGER NOT NULL CHECK(n>=0), fragment_hash TEXT NOT NULL,
            PRIMARY KEY(owner,revision,model),
            FOREIGN KEY(owner,revision) REFERENCES shared_revisions(owner,id));
        CREATE TABLE IF NOT EXISTS shared_vectors(
            owner TEXT NOT NULL, revision TEXT NOT NULL, model TEXT NOT NULL,
            idx INTEGER NOT NULL CHECK(idx>=0), vector BLOB NOT NULL,
            PRIMARY KEY(owner,revision,model,idx),
            FOREIGN KEY(owner,revision,model) REFERENCES shared_index(owner,revision,model) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS artifact_shared_dependencies(
            project TEXT NOT NULL, task TEXT NOT NULL, basis TEXT NOT NULL,
            grant_id TEXT NOT NULL, revision TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(project,task,basis,grant_id),
            FOREIGN KEY(project,task,basis) REFERENCES artifacts(project,task,basis) ON DELETE CASCADE,
            FOREIGN KEY(grant_id) REFERENCES shared_grants(id),
            FOREIGN KEY(revision) REFERENCES shared_revisions(id));
        CREATE TABLE IF NOT EXISTS connectors(
            project TEXT, id TEXT, label TEXT, protocol TEXT, url TEXT,
            model TEXT, sealed BLOB, PRIMARY KEY(project,id));
        CREATE TABLE IF NOT EXISTS model_limits(
            project TEXT, connector TEXT, calls INTEGER, input_rate REAL, output_rate REAL,
            PRIMARY KEY(project,connector));
        CREATE TABLE IF NOT EXISTS model_calls(
            id TEXT PRIMARY KEY, project TEXT, connector TEXT, operation TEXT, day TEXT,
            state TEXT, ms INTEGER, in_count INTEGER, out_count INTEGER, usd REAL, structured INTEGER);
        CREATE INDEX IF NOT EXISTS daily_usage ON model_calls(project,connector,day);
        CREATE TABLE IF NOT EXISTS agents(
            digest TEXT PRIMARY KEY, id TEXT UNIQUE, project TEXT, label TEXT,
            scopes TEXT, expires INTEGER);
        CREATE INDEX IF NOT EXISTS agents_project ON agents(project);
        CREATE TABLE IF NOT EXISTS exchanges(
            id TEXT PRIMARY KEY, project TEXT, channel TEXT, label TEXT, direction TEXT,
            question TEXT, answer TEXT, sources TEXT, created TEXT);
        CREATE INDEX IF NOT EXISTS exchanges_project ON exchanges(project,channel);
    """)


def identity(authorization: Annotated[str, Header()] = ""):
    require(
        authorization.startswith("Bearer "), "Войдите или откройте учебную сессию", 401
    )
    token = authorization[7:]
    if auth.MODE == "account":
        return auth.session_identity(token)
    require(not token.startswith(auth.SESSION_PREFIX), "Откройте учебную сессию", 401)
    owner = sha256(token.encode()).hexdigest()
    with database() as con:
        require(
            con.execute("SELECT 1 FROM owners WHERE id=?", (owner,)).fetchone(),
            "Откройте новую сессию",
            401,
        )
    return owner


Owner = Annotated[str, Depends(identity)]


def local_ai_managed():
    return os.environ.get('BIS_AUTO_LOCAL_AI') == '1' and auth.MODE != 'account'


def apply_local_ai_policy(p):
    if local_ai_managed():
        p['localPlanner'] = True
        p['localExcerpt'] = True
    return p


def project(con, owner, pid):
    row = con.execute(
        "SELECT state FROM projects WHERE id=? AND owner=?", (pid, owner)
    ).fetchone()
    require(row, "Проект не найден", 404)
    p = apply_local_ai_policy(json.loads(row[0]))
    for doc in p["docs"]:
        describe_source(p, doc)
    from . import source_scope
    source_scope.ensure_all(p)
    return p
