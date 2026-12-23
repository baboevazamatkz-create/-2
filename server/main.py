"""Small single-host workspace API. One isolated database namespace per browser."""

import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import knowledge
from . import orchestrator as tasks
from . import projects as graph
from .demo import demo
from .documents import Placement, Review, add_document, attach, review
from .extraction import KEYS, MAX_BYTES, extract, render_scan
from .projects import find, require
from .word import word_export

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.environ.get("STROYSVOD_DB", ROOT / ".data" / "state.sqlite3"))
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
workers = BoundedSemaphore(2)


@contextmanager
def database():
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB, timeout=15)
    try:
        with con:
            yield con
    finally:
        con.close()


with database() as db:
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS owners(id TEXT PRIMARY KEY,role TEXT,active TEXT);
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,owner TEXT,name TEXT,state TEXT);
        CREATE INDEX IF NOT EXISTS project_owners ON projects(owner);
        CREATE TABLE IF NOT EXISTS files(project TEXT,doc TEXT,data BLOB, PRIMARY KEY(project,doc));
    """)


@app.middleware("http")
async def headers(request: Request, call_next):
    if request.method not in ("GET", "HEAD"):
        size = request.headers.get("content-length", "")
        if not size.isdecimal() or int(size) > MAX_BYTES + 65536:
            return JSONResponse({"detail": "Слишком большой запрос"}, 413)
    response = await call_next(request)
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    path = " → ".join(str(k) for k in exc.errors()[0]["loc"][1:])
    return JSONResponse(
        {"detail": "Проверьте формат данных" + (f" ({path})" if path else "")}, 422
    )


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
    return json.loads(row[0])


def store(con, owner, p):
    p["version"] += 1
    con.execute(
        "UPDATE projects SET state=?,name=? WHERE id=? AND owner=?",
        (json.dumps(p, ensure_ascii=False), p["blocks"][0]["name"], p["id"], owner),
    )


def create(con, owner, pair):
    p, blobs = pair
    require(
        con.execute("SELECT count(*) FROM projects WHERE owner=?", (owner,)).fetchone()[
            0
        ]
        < 50,
        "Лимит — 50 тестовых проектов",
    )
    con.execute("INSERT INTO projects(id,owner) VALUES (?,?)", (p["id"], owner))
    for key, blob in blobs:
        con.execute("INSERT INTO files VALUES (?,?,?)", (p["id"], key, blob))
    store(con, owner, p)
    con.execute("UPDATE owners SET active=? WHERE id=?", (p["id"], owner))


def snapshot(con, owner, p=None):
    role, active = con.execute(
        "SELECT role,active FROM owners WHERE id=?", (owner,)
    ).fetchone()
    if p is None:
        p = project(con, owner, active)
    projects = [
        dict(id=k, name=n)
        for k, n in con.execute(
            "SELECT id,name FROM projects WHERE owner=? ORDER BY rowid DESC", (owner,)
        )
    ]
    # Keep the original document text on the server except during review.
    compact = {
        **p,
        "docs": [
            {
                k: v
                for k, v in d.items()
                if k not in ("lines", "facts", "items", "digest", "uncertain")
            }
            for d in p["docs"]
        ],
        "drafts": [tasks.assemble(p, d) for d in p["drafts"]],
        "spec": tasks.specification(p),
    }
    return dict(
        project=compact,
        projects=projects,
        role=role,
        roles=graph.ROLES,
        keys=list(KEYS),
        semantic=knowledge.semantic_enabled(),
    )


@contextmanager
def edit(owner, pid):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        p = project(con, owner, pid)
        yield con, p
        store(con, owner, p)


@app.post("/api/session")
def session():
    token = secrets.token_urlsafe(32)
    owner = sha256(token.encode()).hexdigest()
    pair = demo()
    with database() as con:
        con.execute("INSERT INTO owners VALUES (?,?,?)", (owner, graph.ROLES[0], ""))
        create(con, owner, pair)
        return dict(token=token, **snapshot(con, owner))


@app.get("/api/workspace")
def workspace(owner: Owner):
    with database() as con:
        return snapshot(con, owner)


@app.post("/api/projects")
def add_project(data: graph.Import, owner: Owner):
    with database() as con:
        create(con, owner, (graph.new_project(data), []))
        return snapshot(con, owner)


@app.post("/api/example")
def add_example(owner: Owner):
    with database() as con:
        create(con, owner, demo())
        return snapshot(con, owner)


@app.post("/api/role/{role}")
def set_role(role: str, owner: Owner):
    require(role in graph.ROLES, "Неизвестная роль")
    with database() as con:
        con.execute("UPDATE owners SET role=? WHERE id=?", (role, owner))
        return snapshot(con, owner)


BASE = "/api/p/{pid}"


@app.post(BASE + "/activate")
def activate(pid: str, owner: Owner):
    with database() as con:
        project(con, owner, pid)
        con.execute("UPDATE owners SET active=? WHERE id=?", (pid, owner))
        return snapshot(con, owner)


@app.post(BASE + "/blocks")
def block(pid: str, b: graph.Block, owner: Owner):
    with edit(owner, pid) as (_, p):
        graph.save_block(p, b)
    return snapshot_for(owner, p)


def snapshot_for(owner, p):
    with database() as con:
        return snapshot(con, owner, p)


@app.delete(BASE + "/blocks/{key}")
def remove(pid: str, key: str, owner: Owner):
    with edit(owner, pid) as (_, p):
        graph.remove_block(p, key)
    return snapshot_for(owner, p)


@app.post(BASE + "/positions")
def move(
    pid: str, points: Annotated[list[graph.Point], Field(max_length=100)], owner: Owner
):
    with edit(owner, pid) as (_, p):
        for point in points:
            find(p["blocks"], point.id).update(x=point.x, y=point.y)
    return snapshot_for(owner, p)


@app.post(BASE + "/links")
def connect(
    pid: str, links: Annotated[list[graph.Link], Field(max_length=300)], owner: Owner
):
    with edit(owner, pid) as (_, p):
        new = [l.model_dump(by_alias=True) for l in links]
        graph.check_links(p["blocks"], new)
        p["links"] = new
    return snapshot_for(owner, p)


@app.post(BASE + "/upload")
def upload(pid: str, file: UploadFile, owner: Owner, block: str = ""):
    with database() as con:
        project(con, owner, pid)
    name = Path((file.filename or "").replace("\\", "/")).name.strip()
    require(0 < len(name) <= 180 and name.isprintable(), "Проверьте имя файла")
    data = file.file.read(MAX_BYTES + 1)
    with workers:
        parsed = extract(name, data)
    with edit(owner, pid) as (con, p):
        blocks = (
            [block]
            if block
            else graph.suggest(p, name, "\n".join(l["text"] for l in parsed["lines"]))
        )
        doc, created = add_document(p, name, data, parsed, blocks)
        if created:
            con.execute("INSERT INTO files VALUES (?,?,?)", (pid, doc["id"], data))
    return dict(**snapshot_for(owner, p), uploaded=doc["id"], duplicate=not created)


@app.get(BASE + "/docs/{key}")
def document(pid: str, key: str, owner: Owner):
    with database() as con:
        return find(project(con, owner, pid)["docs"], key)


def download(data):
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment"},
    )


@app.get(BASE + "/docs/{key}/file")
def original(pid: str, key: str, owner: Owner):
    with database() as con:
        find(project(con, owner, pid)["docs"], key)
        return download(
            con.execute(
                "SELECT data FROM files WHERE project=? AND doc=?", (pid, key)
            ).fetchone()[0]
        )


@app.get(BASE + "/docs/{key}/scan/{page}")
def scan(pid: str, key: str, page: int, owner: Owner):
    with database() as con:
        doc = find(project(con, owner, pid)["docs"], key)
        data = con.execute(
            "SELECT data FROM files WHERE project=? AND doc=?", (pid, key)
        ).fetchone()[0]
    with workers:
        return Response(
            render_scan(data, doc["name"].rsplit(".", 1)[-1].lower(), page),
            media_type="image/png",
        )


@app.post(BASE + "/docs/{key}/blocks")
def place(pid: str, key: str, data: Placement, owner: Owner):
    with edit(owner, pid) as (_, p):
        attach(p, find(p["docs"], key), data.blocks)
    return snapshot_for(owner, p)


@app.post(BASE + "/docs/{key}/review")
def decide(pid: str, key: str, data: Review, owner: Owner):
    with edit(owner, pid) as (con, p):
        role = con.execute("SELECT role FROM owners WHERE id=?", (owner,)).fetchone()[0]
        review(p, key, data, role)
        if data.build_graph and data.status == "confirmed":
            graph.from_document(p, find(p["docs"], key))
    return snapshot_for(owner, p)


@app.post(BASE + "/orders")
def order(pid: str, data: tasks.Order, owner: Owner, key: str = ""):
    with edit(owner, pid) as (_, p):
        tasks.assemble(p, data.model_dump())
        tasks.save_order(p, data, key)
    return snapshot_for(owner, p)


@app.delete(BASE + "/orders/{key}")
def delete_order(pid: str, key: str, owner: Owner):
    with edit(owner, pid) as (_, p):
        p["drafts"].remove(find(p["drafts"], key))
    return snapshot_for(owner, p)


@app.get(BASE + "/orders/{key}/word")
def word(pid: str, key: str, owner: Owner):
    with database() as con:
        p = project(con, owner, pid)
        draft = tasks.assemble(p, find(p["drafts"], key))
        selected = draft["activeTemplate"]
        source = None
        if selected != "builtin" and find(p["docs"], selected)["name"].lower().endswith(
            ".docx"
        ):
            source = con.execute(
                "SELECT data FROM files WHERE project=? AND doc=?", (pid, selected)
            ).fetchone()[0]
        return download(word_export(draft, source))


@app.get(BASE + "/specification")
def spec(pid: str, owner: Owner):
    with database() as con:
        return download(tasks.spreadsheet(project(con, owner, pid)))


@app.get(BASE + "/search")
def search(pid: str, q: str, owner: Owner):
    with database() as con:
        return knowledge.retrieve(project(con, owner, pid), q[:300])


if (ROOT / "dist").exists():
    app.mount("/", StaticFiles(directory=ROOT / "dist", html=True), name="web")
