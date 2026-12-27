"""SQLite storage and browser authentication shared by the API and MCP."""

import json
import os
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header

from .documents import describe_source
from .projects import require

ROOT = Path(__file__).resolve().parents[1]
LAB = os.environ.get("BIS_LAB") == "1"
DB = Path(
    os.environ.get(
        "STROYSVOD_DB",
        ROOT / ".data" / ("bis2-lab.sqlite3" if LAB else "state.sqlite3"),
    )
)
if LAB and DB.resolve() == (ROOT / ".data" / "state.sqlite3").resolve():
    raise RuntimeError("Укажите отдельную базу для учебного стенда")


@contextmanager
def database():
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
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
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,owner TEXT,name TEXT,state TEXT);
        CREATE INDEX IF NOT EXISTS project_owners ON projects(owner);
        CREATE TABLE IF NOT EXISTS files(project TEXT,doc TEXT,data BLOB, PRIMARY KEY(project,doc));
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
    token = authorization.removeprefix("Bearer ")
    owner = sha256(token.encode()).hexdigest()
    with database() as con:
        require(
            con.execute("SELECT 1 FROM owners WHERE id=?", (owner,)).fetchone(),
            "Откройте новую сессию",
            401,
        )
    return owner


Owner = Annotated[str, Depends(identity)]


def project(con, owner, pid):
    row = con.execute(
        "SELECT state FROM projects WHERE id=? AND owner=?", (pid, owner)
    ).fetchone()
    require(row, "Проект не найден", 404)
    p = json.loads(row[0])
    for doc in p["docs"]:
        describe_source(p, doc)
    return p
