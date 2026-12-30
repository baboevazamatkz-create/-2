"""Small single-host workspace API. One isolated database namespace per browser."""

import json
import os
import secrets
import shutil
import importlib.util
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import (
    BackgroundTasks,
    FastAPI,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import (
    artifacts,
    auth,
    collaboration,
    collaboration_sources,
    correspondence,
    conversation,
    correspondence_suggestion,
    decisions,
    dossier,
    document_context,
    grounded_answer,
    excerpt_intent,
    form_intent,
    form_field_suggestion,
    form_profiles,
    knowledge,
    letter_drafting,
    local_intent,
    matching,
    mapped_participants,
    organizations,
    pdf_tables,
    pdf_numeric,
    pdf_notes,
    preview,
    projections,
    project_identity,
    provisional,
    rag,
    reread,
    semantic_lookup,
    shared_library,
    table_sample,
    order_sample,
    technical_pages,
    voice,
    upload_progress,
    workflow,
)
from . import orchestrator as tasks
from . import projects as graph
from . import block_register
from .bridge import authorize_mcp, endpoint, mcp
from .demo import demo, field_lab
from .documents import (
    FORMS,
    KINDS,
    SCOPES,
    Placement,
    Review,
    add_document,
    attach,
    review,
)
from .extraction import KEYS, MAX_BYTES, MAX_FILE_MESSAGE, extract, render_scan, DATA as OCR_DATA
from .integrations import router as integrations
from .projects import find, require
from .storage import LAB, Owner, database, project, local_ai_managed, apply_local_ai_policy
from .terminal import terminal

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def lifespan(application):
    reread.recover_interrupted()
    if auth.MODE == "account":
        auth.require_ready()
        yield
        return
    async with mcp.session_manager.run():
        yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
ACCEPTANCE = os.environ.get("BIS_ACCEPTANCE") == "1"
app.include_router(correspondence_suggestion.router)
app.include_router(form_field_suggestion.router)
if auth.MODE == "account":
    app.include_router(collaboration.router)
    app.include_router(collaboration_sources.router)
if not ACCEPTANCE and auth.MODE != "account":
    app.include_router(integrations)
    app.mount("/mcp", endpoint)
workers = BoundedSemaphore(2)


@app.middleware("http")
async def headers(request: Request, call_next):
    path = request.url.path
    peer = request.client.host if request.client else ""
    if auth.MODE in ("local", "account") and not auth.localhost(peer):
        return JSONResponse(
            {"detail": "Этот режим доступен только локально"},
            403,
            headers={"Cache-Control": "no-store"},
        )
    # Only the explicitly isolated demo profile can be exposed behind the Cloud gate.
    # Account sessions are also checked at the edge, before any protected route.
    account_token = None
    if (
        auth.MODE == "account"
        and path.startswith("/api/")
        and path not in {"/api/auth/login", "/api/session", "/api/auth/mode"}
    ):
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            return JSONResponse(
                {"detail": "Войдите в аккаунт"},
                401,
                headers={"Cache-Control": "no-store"},
            )
        account_token = authorization[7:]
        try:
            auth.session_identity(account_token)
        except HTTPException as exc:
            return JSONResponse(
                {"detail": exc.detail},
                exc.status_code,
                headers={"Cache-Control": "no-store"},
            )
    if path == "/mcp" or path.startswith("/mcp/"):
        if ACCEPTANCE or auth.MODE == "account":
            return JSONResponse({"detail": "На стенде MCP отключён"}, 403)
        blocked = authorize_mcp(request)
        if blocked is not None:
            return blocked
    # A link opened via a form POST must not replay its payload on navigation.
    if request.method == "POST" and request.url.path in {
        "/",
        "/index.html",
        "/inspection",
        "/inspection/",
        "/inspection/rag/",
        "/inspection/rag",
    }:
        target = (
            request.url.path.rstrip("/") + "/"
            if request.url.path.startswith("/inspection")
            else "/"
        )
        return RedirectResponse(
            target, status_code=303, headers={"Cache-Control": "no-store"}
        )
    if request.method not in ("GET", "HEAD"):
        size = request.headers.get(
            "content-length", "0" if request.method == "DELETE" else ""
        )
        upload_request = (
            request.method == "POST"
            and path.startswith("/api/p/")
            and path.count("/") == 4
            and path.endswith("/upload")
        )
        max_request = MAX_BYTES if upload_request else 12 * 1024 * 1024
        if not size.isdecimal() or int(size) > max_request + 65536:
            return JSONResponse(
                {"detail": MAX_FILE_MESSAGE if upload_request else "Слишком большой запрос"}, 413
            )
    response = await call_next(request)
    # Do not return a protected read after a session was revoked during processing.
    # In-flight writes already authorized can finish; this is not cancellation.
    if (
        account_token
        and response.status_code < 400
        and path not in {"/api/auth/logout", "/api/auth/logout-all"}
    ):
        try:
            auth.session_identity(account_token)
        except HTTPException as exc:
            return JSONResponse(
                {"detail": exc.detail},
                exc.status_code,
                headers={"Cache-Control": "no-store"},
            )
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    if request.url.path.startswith(("/api/", "/mcp")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    path = " → ".join(str(k) for k in exc.errors()[0]["loc"][1:])
    return JSONResponse(
        {"detail": "Проверьте формат данных" + (f" ({path})" if path else "")}, 422
    )


def store(con, owner, p):
    from . import source_scope
    source_scope.ensure_all(p)
    source_scope.restore_drafts(p)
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
    if not con.in_transaction:
        con.execute("BEGIN")
    role, active = con.execute(
        "SELECT role,active FROM owners WHERE id=?", (owner,)
    ).fetchone()
    if p is None:
        p = project(con, owner, active)
    p = apply_local_ai_policy(p)
    projects = [
        dict(id=k, name=n)
        for k, n in con.execute(
            "SELECT id,name FROM projects WHERE owner=? ORDER BY rowid DESC", (owner,)
        )
    ]
    # Keep the original document text on the server except during review.
    view = shared_library.project_view(con, owner, p, strict=False)
    ready = rag.indexed(con, view)
    compact = {
        **{k: v for k, v in p.items() if k not in {"lastCommand", "chatReceipts"}},
        "vectors": ready,
        "docs": [
            {
                k: v
                for k, v in d.items()
                if k
                not in (
                    "lines",
                    "facts",
                    "items",
                    "digest",
                    "uncertain",
                    "slots",
                    "layout",
                    "history",
                )
            }
            for d in p["docs"]
        ],
        "drafts": projections.views(con, view),
        "spec": tasks.specification(p),
    }
    return dict(
        project=compact,
        projects=projects,
        organizationBindings=organizations.bindings(con, owner, p["id"]),
        sharedSources=[
            {
                **d,
                "vectors": ready.get(d["id"], 0),
                "indexMode": "hybrid"
                if knowledge.semantic_enabled() and ready.get(d["id"], 0) > 0
                else "lexical",
            }
            for d in shared_library.listed_grants(con, owner, p)
        ],
        sharedReadOnly=view["sharedIncomplete"],
        sharedArtifacts=bool(view["sharedContext"]) and not view["sharedIncomplete"],
        sharedIndex=not view["sharedIncomplete"],
        role=next((b["kind"] for b in p["blocks"] if b["id"] == p.get("own")), role),
        roles=graph.ROLES,
        keys=list(KEYS),
        kinds=KINDS,
        scopes=SCOPES,
        semantic=knowledge.semantic_enabled(),
        localPlannerAvailable=local_intent.available(),
        localChatModel=local_intent.chat_model_name(),
        localPlannerEnabled=bool(p.get("localPlanner", False)),
        localExcerptEnabled=bool(p.get("localExcerpt", False)),
        localAIManaged=local_ai_managed(),
        voiceAvailable=bool((voice.PATH / "am/final.mdl").is_file() and importlib.util.find_spec("vosk")),
        ocrAvailable=bool(shutil.which("tesseract") and (OCR_DATA / "rus.traineddata").is_file()),
        canPreview=bool(preview.office),
        connected=bool(
            con.execute(
                "SELECT 1 FROM connectors WHERE project=? LIMIT 1", (p["id"],)
            ).fetchone()
        ),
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
    require(auth.MODE != "account", "В режиме аккаунтов требуется вход", 403)
    token = secrets.token_urlsafe(32)
    owner = sha256(token.encode()).hexdigest()
    if ACCEPTANCE:
        pair = (
            graph.new_project(graph.Import(project=graph.Project(name="Приёмка"))),
            [],
        )
    else:
        pair = field_lab() if LAB else demo()
    with database() as con:
        con.execute("INSERT INTO owners VALUES (?,?,?)", (owner, graph.ROLES[0], ""))
        create(con, owner, pair)
        return dict(token=token, **snapshot(con, owner))


@app.get("/api/auth/mode")
def auth_mode():
    return {"mode": auth.MODE}


@app.post("/api/auth/login")
def account_login(data: auth.Login, request: Request):
    peer = request.client.host if request.client else ""
    token, owner, expires = auth.login(
        data.username, data.password.get_secret_value(), peer
    )
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require(auth.session_identity(token) == owner, "Войдите в аккаунт", 401)
        row = con.execute("SELECT active FROM owners WHERE id=?", (owner,)).fetchone()
        if not row["active"]:
            prior = con.execute(
                "SELECT id FROM projects WHERE owner=? ORDER BY rowid DESC LIMIT 1",
                (owner,),
            ).fetchone()
            if prior:
                con.execute(
                    "UPDATE owners SET active=? WHERE id=?", (prior["id"], owner)
                )
            else:
                create(
                    con,
                    owner,
                    (
                        graph.new_project(
                            graph.Import(project=graph.Project(name="Новый проект"))
                        ),
                        [],
                    ),
                )
        return dict(token=token, expires=expires, **snapshot(con, owner))


@app.post("/api/auth/logout")
def account_logout(request: Request, owner: Owner):
    auth.revoke(request.headers["authorization"][7:], owner)
    return {"ok": True}


@app.post("/api/auth/logout-all")
def account_logout_all(request: Request, owner: Owner):
    auth.revoke(request.headers["authorization"][7:], owner, all_sessions=True)
    return {"ok": True}


@app.get("/api/workspace")
def workspace(owner: Owner):
    with database() as con:
        return snapshot(con, owner)


@app.post("/api/projects")
def add_project(data: graph.Import, owner: Owner, own: str = ""):
    p = graph.new_project(data)
    if own:
        block = find(p["blocks"], own)
        require(
            block["type"] == "organization" and block["kind"] in graph.ROLES,
            "Укажите организацию",
        )
        p["own"] = own
    with database() as con:
        if own:
            con.execute("UPDATE owners SET role=? WHERE id=?", (block["kind"], owner))
        create(con, owner, (p, []))
        return snapshot(con, owner)


@app.post("/api/terminal")
def example_project(owner: Owner, background: BackgroundTasks):
    pair = terminal()
    with database() as con:
        create(con, owner, pair)
        result = snapshot(con, owner)
    background.add_task(rag.sync, owner, pair[0]["id"])
    return result


@app.post("/api/lab")
def lab(owner: Owner):
    pair = field_lab()
    with database() as con:
        create(con, owner, pair)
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
        con.execute("BEGIN IMMEDIATE")
        con.execute("UPDATE owners SET role=? WHERE id=?", (role, owner))
        active = con.execute("SELECT active FROM owners WHERE id=?", (owner,)).fetchone()[0]
        if active:
            p = project(con, owner, active)
            key = project_identity.candidate(p, role, explicit=True)
            if key:
                bind_own_organization(con, owner, p, key)
                store(con, owner, p)
        return snapshot(con, owner)


@app.get("/api/organizations")
def organization_list(owner: Owner):
    with database() as con:
        return organizations.listed(con, owner)


@app.post("/api/organizations")
def organization_create(data: organizations.Create, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        return organizations.create(con, owner, data)


@app.get("/api/organizations/{key}")
def organization_get(key: str, owner: Owner):
    with database() as con:
        return organizations.get(con, owner, key)


@app.patch("/api/organizations/{key}")
def organization_rename(key: str, data: organizations.Rename, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        return organizations.rename(con, owner, key, data)


BASE = "/api/p/{pid}"


@app.get(BASE + "/organization-bindings")
def organization_bindings(pid: str, owner: Owner):
    with database() as con:
        project(con, owner, pid)
        return organizations.bindings(con, owner, pid)


@app.post(BASE + "/organization-bindings/{key}")
def organization_bind(pid: str, key: str, data: organizations.Binding, owner: Owner):
    with edit(owner, pid) as (con, p):
        organizations.bind(con, owner, p, key, data)
    return snapshot_for(owner, p)


@app.delete(BASE + "/organization-bindings/{key}")
def organization_unbind(pid: str, key: str, version: int, owner: Owner):
    with edit(owner, pid) as (con, p):
        organizations.unbind(con, owner, p, key, version)
        shared_library.revoke_for_unbind(con, owner, pid, key)
        collaboration.revoke_for_unbind(con, owner, pid, key)
        collaboration_sources.revoke_block(con, owner, p, key)
    return snapshot_for(owner, p)


@app.get("/api/shared-library")
def shared_library_list(owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        return shared_library.listed(con, owner)


@app.delete("/api/shared-library/{key}")
def shared_library_revoke(key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        return shared_library.revoke_revision(con, owner, key)


@app.post(BASE + "/docs/{key}/promote")
def shared_promote(pid: str, key: str, data: shared_library.Promotion, owner: Owner):
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        return shared_library.promote(con, owner, project(con, owner, pid), key, data)


@app.get(BASE + "/shared-sources")
def shared_list(pid: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        return shared_library.listed_grants(con, owner, project(con, owner, pid))


@app.post(BASE + "/shared-sources")
def shared_grant(
    pid: str, data: shared_library.Grant, owner: Owner, background: BackgroundTasks
):
    with edit(owner, pid) as (con, p):
        key = shared_library.grant(con, owner, p, data)
    background.add_task(rag.sync_shared, owner, pid)
    return dict(**snapshot_for(owner, p), granted=key)


@app.delete(BASE + "/shared-sources/{key}")
def shared_revoke(pid: str, key: str, version: int, owner: Owner):
    with edit(owner, pid) as (con, p):
        shared_library.revoke_grant(con, owner, p, key, version)
    return snapshot_for(owner, p)


@app.post(BASE + "/activate")
def activate(pid: str, owner: Owner):
    with database() as con:
        project(con, owner, pid)
        con.execute("UPDATE owners SET active=? WHERE id=?", (pid, owner))
        return snapshot(con, owner)


@app.post(BASE + "/blocks")
def block(pid: str, b: graph.Block, owner: Owner):
    with edit(owner, pid) as (con, p):
        organizations.before_card_update(con, owner, p, b)
        graph.save_block(p, b)
    return snapshot_for(owner, p)


@app.get(BASE + "/blocks/{key}/register")
def read_block_register(pid: str, key: str, owner: Owner):
    with database() as con:
        p = project(con, owner, pid)
        b = find(p["blocks"], key)
        result = block_register.read(p, b, con)
        view = shared_library.project_view(con, owner, p)
        result['archive'] = [{'id': d['id'], 'title': assembled['title'], 'sha': d['artifact']['sha256']}
                             for d in block_register.archive(p,b)
                             if (assembled := tasks.assemble(view,d))['artifact'].get('basis')==assembled.get('basis') and not assembled['blocked']]
        return result


@app.post(BASE + "/blocks/{key}/register")
def confirm_block_register(pid: str, key: str, body: block_register.Confirmation, owner: Owner):
    with edit(owner, pid) as (con, p):
        b = find(p["blocks"], key)
        organizations.before_card_update(con, owner, p, graph.Block(**b))
        block_register.confirm(p, b, body)
    return snapshot_for(owner, p)


def snapshot_for(owner, p):
    with database() as con:
        return snapshot(con, owner, p)


def bind_own_organization(con, owner, p, key):
    from . import source_scope
    block = find(p["blocks"], key)
    require(block["type"] == "organization" and block["kind"] in graph.ROLES,
            "Выберите организацию проекта")
    require(not p.get("own") or p["own"] == key,
            "Своя организация уже указана. Не переносите чужие документы автоматически.", 409)
    p["own"] = key
    root = p["blocks"][0]["id"]
    for doc in p["docs"]:
        # Only root-only files explicitly uploaded into the own-organization
        # base. Never transfer a participant's file, a shared source, or demo material.
        if (doc["scope"] == "organization" and doc.get("scopeExplicit")
                and not doc.get("demoSource") and not doc.get("shared")
                and set(doc["blocks"]) == {root}
                and not source_scope.unresolved(p,doc)):
            attach(p, doc, [root, key])
            shared_library.revoke_source_doc(con, owner, p["id"], doc["id"])
            collaboration_sources.revoke_doc(con, owner, p["id"], doc["id"])
    collaboration_sources.revoke_inactive(con, owner, p)


@app.post(BASE + "/own-organization/{key}")
def choose_own_organization(pid: str, key: graph.Key, owner: Owner, background: BackgroundTasks):
    """Bind an existing project once; existing explicit organization-base files stay local."""
    with edit(owner, pid) as (con, p):
        bind_own_organization(con, owner, p, key)
    background.add_task(rag.sync, owner, pid)
    return snapshot_for(owner, p)


@app.delete(BASE + "/blocks/{key}")
def remove(pid: str, key: str, owner: Owner):
    with edit(owner, pid) as (con, p):
        require(key != p.get("own"), "Нельзя удалить свою организацию", 409)
        require(find(p["blocks"],key)["type"] != "project", "Нельзя удалить проект с холста")
        # Explicit deletion of a non-own diagram card also removes its
        # registry binding and revokes card-dependent grants, never the
        # registered identity or local source bytes.
        if organizations.current(con, owner, pid, key):
            source_scope.revoke_identity(p,key)
            organizations.unbind(con, owner, p, key, p["version"])
        collaboration_sources.revoke_block(con, owner, p, key)
        graph.remove_block(p, key)
        shared_library.revoke_for_unbind(con, owner, pid, key)
        collaboration.revoke_for_unbind(con, owner, pid, key)
        collaboration_sources.revoke_inactive(con,owner,p)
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
        new = [l.model_dump(by_alias=True, exclude_none=True) for l in links]
        graph.check_links(p["blocks"], new)
        p["links"] = new
    return snapshot_for(owner, p)


@app.post(BASE + "/upload")
def upload(pid: str, file: UploadFile, owner: Owner, background: BackgroundTasks, block: str = "", scope: str = "", job: str = ""):
    require(not job or upload_progress.valid(job), "Некорректный идентификатор загрузки")
    require(not scope or scope in SCOPES, "Неизвестная база")
    with database() as con:
        project(con, owner, pid)
    name = Path((file.filename or "").replace("\\", "/")).name.strip()
    require(0 < len(name) <= 180 and name.isprintable(), "Проверьте имя файла")
    data = file.file.read(MAX_BYTES + 1)
    require(bool(data), "Файл пуст")
    require(len(data) <= MAX_BYTES, MAX_FILE_MESSAGE, 413)
    digest = sha256(data).hexdigest()
    with database() as con:
        p = project(con, owner, pid)
        require(
            not any(
                d["digest"] == digest for d in shared_library.active(con, owner, p)
            ),
            "Этот оригинал уже подключён из библиотеки. Откройте источник вместо повторной загрузки.",
            409,
        )
        existing = next((d for d in p["docs"] if d["digest"] == digest), None)
    if existing:
        # Duplicate bytes do not automatically authorise an additional site.
        return dict(**snapshot_for(owner, p), uploaded=existing["id"], duplicate=True)
    # Reject an already impossible upload before spending minutes on OCR.
    # add_document still rechecks quota and graph placement transactionally.
    require(not block or any(b["id"] == block for b in p["blocks"]), "Выберите существующий блок")
    from . import source_scope
    requested_context=source_scope.descriptor(next(b for b in p["blocks"] if b["id"]==block),p["blocks"]) if block and block!=p["blocks"][0]["id"] else None
    original_blocks=p["blocks"]
    require(len(p["docs"]) < 100 and sum(d["size"] for d in p["docs"]) + len(data) <= 150 * 1024 * 1024,
            "Лимит тестового проекта — 100 файлов и 150 МБ")
    with workers:
        parsed = extract(name, data, progress=lambda done,total: upload_progress.publish(owner,pid,job,done,total)) if job else extract(name, data)
    with edit(owner, pid) as (con, p):
        require(
            not any(
                d["digest"] == digest for d in shared_library.active(con, owner, p)
            ),
            "Этот оригинал уже подключён из библиотеки",
            409,
        )
        from . import source_scope
        parsed["readerVersion"] = reread.READER_VERSION
        parsed["scopeExplicit"] = bool(scope)
        if scope:
            parsed["scope"] = scope
        # Explicit legacy block requests express semantic context. Actual
        # three-base uploads are independent from participant/department cards.
        if block and any(b["id"] == block for b in p["blocks"]):
            blocks=[block]
        elif block:
            blocks=[p["blocks"][0]["id"]]
        elif scope:
            # If a unique site disappeared during long OCR, retain its
            # semantic identity as a detached source rather than silently
            # assigning the original to a different newly created site.
            initial=p.copy()
            initial["blocks"]=original_blocks
            chosen=source_scope.base_targets(initial,scope,parsed)
            old_targets=[source_scope.descriptor(b,original_blocks) for b in original_blocks
                         if b["id"] in chosen and b["type"]!="project"]
            blocks=[p["blocks"][0]["id"]]+[match["id"] for target in old_targets if (match:=source_scope._match(target,p["blocks"]))]

        else:
            # The chat attachment path still infers the destination base,
            # but old diagram suggestions are classification only, not links.
            inferred=dict(parsed,name=name,blocks=graph.suggest(p,name,"\n".join(l["text"] for l in parsed["lines"])))
            from .documents import describe_source
            describe_source(p,inferred)
            parsed["scope"],parsed["kind"]=inferred["scope"],inferred["kind"]
            blocks=source_scope.base_targets(p,parsed["scope"],parsed)
        doc, created = add_document(p, name, data, parsed, blocks)
        if created:
            if not block and scope and old_targets:
                doc["sourceContext"]={"schema":1,"base":doc["scope"],"root":True,"targets":old_targets}
                source_scope.refresh(p,doc)
            if requested_context and not any(b["id"]==block and source_scope.identity(b)==source_scope._target_key(requested_context) for b in p["blocks"]):
                doc["sourceContext"]={"schema":1,"base":doc["scope"],"root":False,"targets":[requested_context]}
                source_scope.refresh(p,doc)
            con.execute("INSERT INTO files VALUES (?,?,?)", (pid, doc["id"], data))
    if created:
        background.add_task(provisional.prewarm, owner, pid, doc["id"], doc["revision"])
    return dict(**snapshot_for(owner, p), uploaded=doc["id"], duplicate=not created)


@app.get(BASE + "/uploads/{job}/progress")
def upload_status(pid: str, job: str, owner: Owner):
    require(upload_progress.valid(job), "Некорректный идентификатор загрузки")
    with database() as con:
        project(con, owner, pid)
    return upload_progress.read(owner, pid, job)


@app.get(BASE + "/docs/{key}")
def document(pid: str, key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        p = project(con, owner, pid)
        native = next((d for d in p["docs"] if d["id"] == key), None)
        return (
            native
            if native is not None
            else shared_library.document(con, owner, p, key)
        )


@app.post(BASE + "/docs/{key}/reread", status_code=202)
def start_reread(pid: str, key: str, data: reread.Start, owner: Owner, background: BackgroundTasks):
    receipt, created = reread.enqueue(owner,pid,key,data.revision)
    if created:
        background.add_task(reread.run,owner,pid,key,receipt["id"],workers,edit)
    return receipt


@app.get(BASE + "/docs/{key}/reread")
def latest_reread(pid: str, key: str, owner: Owner):
    return reread.latest(owner,pid,key)


@app.get(BASE + "/docs/{key}/reread/{job}")
def reread_status(pid: str, key: str, job: str, owner: Owner):
    return reread.status(owner,pid,key,job)


@app.delete(BASE + "/docs/{key}/reread/{job}")
def cancel_reread(pid: str, key: str, job: str, owner: Owner):
    return reread.cancel(owner,pid,key,job)


@app.get(BASE + "/docs/{key}/reading-history")
def reading_history(pid: str,key: str,owner: Owner):
    return reread.history(owner,pid,key)


@app.get(BASE + "/docs/{key}/reading-history/{revision}")
def old_reading(pid: str,key: str,revision: str,owner: Owner):
    return reread.historical(owner,pid,key,revision)


@app.get(BASE + "/docs/{key}/hints")
def field_hints(pid: str, key: str, revision: str, owner: Owner):
    with database() as con:
        doc = find(project(con, owner, pid)["docs"], key)
        require(doc["revision"] == revision, "Откройте новую версию формы", 409)
    if doc["status"] != "review":
        return {}
    with workers:
        return knowledge.slot_hints(doc.get("slots", []))


def download(data):
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment"},
    )


@app.get(BASE + "/docs/{key}/file")
def original(pid: str, key: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        p = project(con, owner, pid)
        native = next((d for d in p["docs"] if d["id"] == key), None)
        if native is not None:
            return download(shared_library.source_bytes(con, p, native))
        _, revision = shared_library.resolve(con, owner, p, key)
        return download(shared_library.blob(con, owner, revision))


@app.get(BASE + "/docs/{key}/scan/{page}")
def scan(pid: str, key: str, page: int, owner: Owner):
    with database() as con:
        p = project(con, owner, pid)
        doc = find(p["docs"], key)
        data = shared_library.source_bytes(con, p, doc)
    with workers:
        return Response(
            render_scan(data, doc["name"].rsplit(".", 1)[-1].lower(), page),
            media_type="image/png",
        )


@app.get(BASE + "/docs/{key}/visual-tables/{page}")
def visual_tables(pid: str, key: str, page: int, revision: str, owner: Owner):
    # Inspection is read-only and explicitly tied to an existing source's
    # physical page/revision. No OCR result is fed to facts, items or RAG.
    with database() as con:
        con.execute("BEGIN")
        p = project(con, owner, pid)
        doc = find(p["docs"], key)
        require(doc["revision"] == revision, "Откройте новую редакцию источника", 409)
        require(doc["name"].lower().endswith(".pdf"), "Нужен источник PDF", 422)
        data = shared_library.source_bytes(con, p, doc)
    with workers:
        result = pdf_numeric.enhance(data,pdf_tables.inspect(data, page))
    with database() as con:
        con.execute("BEGIN")
        current = find(project(con, owner, pid)["docs"], key)
        require(current["revision"] == revision and current["digest"] == result["source_sha256"],
                "Источник изменился; откройте новую редакцию", 409)
    return {**result, "revision": revision}


@app.post(BASE + "/docs/{key}/blocks")
def place(pid: str, key: str, data: Placement, owner: Owner):
    with edit(owner, pid) as (con, p):
        d = find(p["docs"], key)
        old = set(d["blocks"])
        attach(p, d, data.blocks)
        if old != set(d["blocks"]):
            shared_library.revoke_source_doc(con, owner, pid, key)
            collaboration_sources.revoke_doc(con, owner, pid, key)
    return snapshot_for(owner, p)


@app.post(BASE + "/docs/{key}/form-profile")
def approve_form_profile(
    pid: str, key: str, data: form_profiles.Approval, owner: Owner
):
    with edit(owner, pid) as (con, p):
        doc = find(p["docs"], key)
        raw = shared_library.source_bytes(con, p, doc)
        form_profiles.approve(p, key, data, raw)
        # A new semantic edition invalidates any earlier shared publication.
        shared_library.revoke_source_doc(con, owner, pid, key)
        collaboration_sources.revoke_doc(con, owner, pid, key)
    return snapshot_for(owner, p)


@app.post(BASE + "/docs/{key}/review")
def decide(pid: str, key: str, data: Review, owner: Owner, background: BackgroundTasks):
    with edit(owner, pid) as (con, p):
        role = con.execute("SELECT role FROM owners WHERE id=?", (owner,)).fetchone()[0]
        if p.get("own"):
            role = find(p["blocks"], p["own"])["kind"]
        review(p, key, data, role)
        shared_library.revoke_source_doc(con, owner, pid, key)
        if data.replaces:
            shared_library.revoke_source_doc(con, owner, pid, data.replaces)
        collaboration_sources.revoke_doc(con, owner, pid, key)
        collaboration_sources.revoke_inactive(con, owner, p)
        if data.build_graph and data.status == "confirmed":
            approved = find(p["docs"], key)
            if approved["kind"] not in FORMS | {"archive"}:
                graph.from_document(p, approved)
        # Refresh the active draft eagerly. Inactive drafts are rechecked when resumed.
        active = next((d for d in p["drafts"] if d["id"] == p.get("activeTask")), None)
        if active:
            view = shared_library.project_view(con, owner, p, strict=False)
            artifacts.ensure(con, view, find(view["drafts"], active["id"]))
            shared_library.save_view(p, view)
    background.add_task(rag.sync, owner, pid)
    return snapshot_for(owner, p)


@app.get(BASE + "/index")
def index_status(pid: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        return rag.indexed(
            con, shared_library.project_view(con, owner, project(con, owner, pid))
        )


@app.post(BASE + "/index")
def build_index(pid: str, owner: Owner):
    with database() as con:
        shared_library.project_view(con, owner, project(con, owner, pid))
    rag.sync(owner, pid)
    rag.sync_shared(owner, pid)
    return index_status(pid, owner)


@app.post(BASE + "/voice")
def dictate(pid: str, file: UploadFile, owner: Owner):
    with database() as con:
        project(con, owner, pid)
    return dict(text=voice.transcribe(file.file.read(1440001)))


class LocalPlannerSetting(graph.Model):
    enabled: bool
    version: int = Field(ge=0)


@app.post(BASE + "/local-planner")
def local_planner_setting(
    pid: str, data: LocalPlannerSetting, owner: Owner, request: Request
):
    return set_local_setting(pid, data, owner, request, "localPlanner")


@app.post(BASE + "/local-excerpts")
def local_excerpt_setting(
    pid: str, data: LocalPlannerSetting, owner: Owner, request: Request
):
    return set_local_setting(pid, data, owner, request, "localExcerpt")


def set_local_setting(pid, data, owner, request, key):
    require(not local_ai_managed() or data.enabled, "Локальные компоненты управляются автоматически", 409)
    with database() as con:
        p = project(con, owner, pid)
        organizations.expect_version(p, data.version)
    # Hash the pinned runtime outside the SQLite write transaction.
    require(
        not data.enabled or local_intent.verify_installation(),
        "Локальная модель не установлена или не прошла проверку",
        409,
    )
    with edit(owner, pid) as (_, p):
        organizations.expect_version(p, data.version)
        if auth.MODE == "account":
            token = request.headers.get("authorization", "")
            require(
                token.startswith("Bearer ")
                and auth.session_identity(token[7:]) == owner,
                "Войдите в аккаунт",
                401,
            )
        p[key] = data.enabled
    return snapshot_for(owner, p)


def visual_technical_command(pid, data, owner, request, intent):
    """Read one automatically targeted PDF page without a DB writer lock.

    Existing questions/drafts retain the normal workflow; only an explicit
    technical search with deterministic source/page evidence reaches OCR.
    """
    if (intent != "search" or not data.automatic or data.task or data.proposal or data.formChoice
            or not technical_pages.may_request(data.query)):
        return None
    query=data.query.strip()
    from . import execution_grid
    if execution_grid.periodic_code(query):
        # A rate code and reporting month identify a native execution
        # journal question; a similarly shaped PDF drawing mark is not it.
        return None
    with database() as con:
        con.execute("BEGIN")
        p=project(con,owner,pid)
        require(data.version is None or p["version"]==data.version,"Проект изменился. Обновите страницу.",409)
        view=shared_library.project_view(con,owner,p)
        selection=technical_pages.select(workflow.search_graph(view,query))
        if selection is None:return None
        basis_version=p["version"]
        chosen=selection.targets[0] if selection.state=="selected" else None
        raw=shared_library.source_bytes(con,p,find(p["docs"],chosen.doc)) if chosen else None
    if chosen:
        wanted=technical_pages.wanted_terms(query,selection)
        note=technical_pages.note_requested(selection,query,wanted)
        try:
            with workers:
                if note:
                    # Explicit drawing-note questions need a localized line,
                    # not an unrelated specification or page-wide quantity.
                    inspection=pdf_notes.inspect(raw,chosen.page,technical_pages.note_terms(wanted))
                else:
                    inspection=pdf_tables.inspect(raw,chosen.page)
                    inspection=pdf_numeric.enhance(raw,inspection,wanted or None,suspicious_only=not bool(wanted))
        except HTTPException as exc:
            if exc.status_code not in (422,503):raise
            inspection={"page":chosen.page,"source_sha256":chosen.digest,"status":"unverified","tables":[],"notes":[],"warnings":[str(exc.detail)]}
        if note:inspection["note_requested"]=True
        require(inspection.get("page")==chosen.page and inspection.get("source_sha256")==chosen.digest
                and inspection.get("status")=="unverified","Некорректный результат визуального чтения",409)
        answer,sources=technical_pages.render(selection,query,inspection)
    else:answer,sources=technical_pages.describe_failure(selection)
    result=workflow.Result(kind="clarify",intent="search",answer=answer,sources=sources,method=technical_pages.METHOD)
    with edit(owner,pid) as (con,p):
        require(p["version"]==basis_version,"Проект изменился. Повторите поручение.",409)
        if auth.MODE=="account":
            token=request.headers.get("authorization","")
            require(token.startswith("Bearer ") and auth.session_identity(token[7:])==owner,"Войдите в аккаунт",401)
        live=shared_library.project_view(con,owner,p)
        require(technical_pages.select(workflow.search_graph(live,query))==selection,
                "Источники или привязки изменились. Повторите поручение.",409)
        if chosen:
            # Verify the exact live original again, not just document metadata.
            shared_library.source_bytes(con,p,find(p["docs"],chosen.doc))
        # OCR is not a confirmed fact or a contextual answer receipt, even
        # when the source itself is already reviewed. No draft is changed.
        p["lastCommand"]={"kind":"clarify","draft":None,"awaitingPartial":False,"version":p["version"]+1}
        remember_command_result(p,data,result,live)
    return dict(**snapshot_for(owner,p),result=result.model_dump())


def remember_command_result(p, data, result, view):
    from . import chat_ai
    chat_ai.mark(result)
    if not data.requestId:
        return
    last=p["lastCommand"]
    last["requestId"]=data.requestId
    # Never persist recoverable answer content for shared sources.
    if view.get("sharedContext") or any(d.get("shared") for d in view["docs"]):
        return
    value=result.model_dump()
    if len(json.dumps(value,ensure_ascii=False).encode("utf-8")) <= 128*1024:
        last["response"]=value


@app.get(BASE + "/command-result/{request_id}")
def command_result(pid: str, request_id: str, owner: Owner):
    # A receipt is private to the exact owner/project/revision/request ID.
    # This read deliberately avoids reconstructing the large workspace.
    with database() as con:
        row=con.execute("SELECT state FROM projects WHERE id=? AND owner=?",(pid,owner)).fetchone()
        require(row,"Проект не найден",404)
        p=json.loads(row[0])
        last=p.get("lastCommand") or {}
        if last.get("requestId") != request_id:
            value={"state":"pending"}
        elif p["version"] != last.get("version") or not last.get("response"):
            value={"state":"unavailable"}
        else:
            value={"state":"done","result":last["response"],"version":p["version"]}
    return JSONResponse(value,headers={"Cache-Control":"no-store"})


@app.post(BASE + "/command")
def command(pid: str, data: workflow.Command, owner: Owner, request: Request):
    from . import chat_ai
    with local_intent.interactive_budget(data.requestId is not None,seconds=80 if workflow.classify(data.query)=="search" else 55):
        with database() as con:
            p = project(con, owner, pid)
            require(data.version is None or p["version"] == data.version,
                    "Проект изменился. Обновите страницу.", 409)
        # A draft completion is an explicit, local user assertion, not a
        # free-language query to be rewritten by a model. Exact spelling/word
        # order normalization is also cheap and precedes the optional model.
        from . import draft_chat
        if draft_chat.prepare(p,data,data.query) is not None:
            plan=chat_ai.Plan(data.query,data.context)
        elif not (data.task or data.proposal or data.formChoice):
            from .query_language import normalized_query
            entities=tuple(b.get("name","") for b in p["blocks"])+tuple(d.get("name","") for d in p["docs"])
            normalized=normalized_query(data.query,entities)
            plan=chat_ai.plan(p,data.model_copy(update={"query":normalized}),general_grounded=True)
        else:
            plan=chat_ai.plan(p,data)
        if plan.query != data.query:
            # Bind AI interpretation to exactly the snapshot used for context.
            data = data.model_copy(update={"query": plan.query, "context": plan.context,
                                           "version": p["version"]})
        with chat_ai.route(plan.route,plan.model):
            result = _command(pid, data, owner, request,
                              language_mentions=plan.mentions, language_attempted=plan.attempted)
        return chat_ai.present(result, plan)


def grounded_scope(con,owner,p,view,data,query):
    """Revalidate the prior answer and use its source, never its old topic.

    A genuinely ambiguous project/contract may be narrowed by an explicit
    conversation receipt, not a guessed file name or the last active draft.
    Independently named objects, other documents and source classes are not
    silently replaced by a previous source.
    """
    from . import contract_clause,source_lookup
    from .evidence import referenced_scope,norm,mentioned
    graph=workflow.search_graph(view,query)
    saved=p.get("chatReceipts",{}).get(data.context or "",{})
    repeat=saved.get("repeat")
    if not repeat or repeat.get("signature")!=conversation.repeat_signature(con,owner,p,view):
        return graph,[],"",None
    old=workflow.Result(**repeat["result"])
    if not conversation.repeat_receipt(con,owner,p,graph,old):
        return graph,[],"",None
    used={src.get("doc") for src in old.sources}
    context=(saved.get("query","")+"\n"+(old.summary or old.answer))[:400]
    docs={d["id"]:d for d in view["docs"]}
    named_other=any(d["id"] not in used and len(d["name"])>4 and norm(d["name"]) in norm(query) for d in view["docs"])
    scope=referenced_scope(view["blocks"],query)
    if named_other or not scope.matches({"block":repeat.get("site",""),"organization":repeat.get("company","")}):
        return graph,[],"",None
    selected=next(iter(used)) if len(used)==1 else None
    if selected not in docs:
        return graph,[],context,None
    doc=docs[selected]
    types=source_lookup.parse(query).kinds
    if types and doc["kind"] not in types:
        return graph,[],"",None
    # Preserve exact explicit new contract numbers; only unspecified/implicit
    # source requests can use the prior receipt to narrow ambiguity.
    from .contract_terms import request as term_request
    req=term_request(query) or {}
    if req.get("numbers") and not req["numbers"] <= contract_clause.contract_numbers(doc):
        return graph,[],"",None
    if doc["kind"] in contract_clause.KINDS:
        if any(d["id"]!=selected and d["kind"] in contract_clause.KINDS and any(mentioned(n,query) for n in contract_clause.contract_numbers(d)-contract_clause.contract_numbers(doc)) for d in graph.docs+graph.pending):
            return graph,[],"",None
        if len(graph.contract_ids)==1 and not set(graph.contract_ids) & contract_clause.contract_numbers(doc):
            return graph,[],"",None
    if graph.blocked or graph.conflicts:
        narrowed=workflow.Evidence(view,query,repeat.get("site",""),repeat.get("company",""))
        if narrowed.blocked or selected not in {d["id"] for d in narrowed.docs+narrowed.pending}:
            return graph,[],"",None
        if narrowed.conflicts==["Несколько договоров. Уточните номер в поручении."] and doc["kind"] in contract_clause.KINDS:
            narrowed.conflicts=[]
        if narrowed.conflicts:
            return graph,[],"",None
        allowed={selected}
        if doc["kind"] in contract_clause.KINDS:
            allowed.update(a["id"] for a in contract_clause.relevant_amendments(narrowed,contract_clause.contract_numbers(doc)))
        return narrowed,old.sources,context,allowed
    if doc["kind"] in contract_clause.KINDS and any(d["id"]!=selected and d["kind"] in contract_clause.KINDS for d in graph.docs+graph.pending):
        # The previous answer names one authorized contract. Other documents
        # may answer a new topic, but a competing contract is not evidence of
        # the selected agreement unless the user explicitly names/switches it.
        allowed={selected}
        allowed.update(d["id"] for d in graph.docs+graph.pending if d["kind"] not in contract_clause.KINDS|{"amendment"})
        allowed.update(a["id"] for a in contract_clause.relevant_amendments(graph,contract_clause.contract_numbers(doc)))
        return graph,old.sources,context,allowed
    prior=old.sources if query.strip().casefold().startswith(("а ","и ","а,", "ещё ","еще ")) or len(query.split())<=3 else []
    return graph,prior,context,None


def _command(pid, data, owner, request, *, external_mentions=(), external_letter=None,
             allow_local_llm=True, language_mentions=(), language_attempted=False):
    query = data.query.strip()
    # When the project predates own-organization binding, recover it from the
    # unique selected role and redundant evidence instead of rejecting every task.
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        identity_project = project(con, owner, pid)
        require(data.version is None or identity_project["version"] == data.version,
                "Проект изменился. Обновите страницу.", 409)
        role = con.execute("SELECT role FROM owners WHERE id=?", (owner,)).fetchone()[0]
        key = project_identity.candidate(identity_project, role)
        if key:
            bind_own_organization(con, owner, identity_project, key)
            store(con, owner, identity_project)
            data = data.model_copy(update={"version": identity_project["version"]})
        from . import draft_chat
        draft_plan=draft_chat.prepare(identity_project,data,query)
        # Interpret user language centrally. Explicit approvals, actions and
        # form choices keep their original query and bound source handles.
        if draft_plan is None and not (data.task or data.proposal or data.formChoice):
            from .query_language import normalized_query
            entities=tuple(b.get("name","") for b in identity_project["blocks"])+tuple(d.get("name","") for d in identity_project["docs"])
            interpreted=normalized_query(query,entities)
            if interpreted!=query:
                language_mentions=()
                language_attempted=False
                query=interpreted
                data=data.model_copy(update={"query":query})
    if draft_plan is not None:
        with edit(owner,pid) as (con,p):
            require(data.version is None or p["version"]==data.version,"Проект изменился. Обновите страницу.",409)
            view=shared_library.project_view(con,owner,p)
            result=draft_chat.reply(con,p,view,data,draft_plan)
            shared_library.save_view(p,view)
            p["lastCommand"]={"kind":result.kind,"draft":result.draft,"context":None,
                              "awaitingPartial":False,"version":p["version"]+1}
            draft_chat.attach(p,view,result,data.chatOutput)
            remember_command_result(p,data,result,view)
        return dict(**snapshot_for(owner,p),result=result.model_dump())
    if conversation.requested(query) or conversation.contract_fact_context(identity_project,data):
        # Explicit contextual references cannot fall through to a broad search,
        # draft action or model. Revalidate the exact owner-local source receipt.
        with edit(owner, pid) as (con, p):
            require(data.version is None or p["version"] == data.version,
                    "Проект изменился. Обновите страницу.", 409)
            view = shared_library.project_view(con, owner, p)
            result, graph = conversation.resolve(con, owner, p, view, data)
            if graph is not None:
                used = {source.get("doc") for source in result.sources}
                if any(d["id"] in used and d.get("warnings") for d in view["docs"]):
                    result.answer += "\nВнимание: есть предупреждения чтения. Проверьте оригинал."
            conversation.present(result)
            if graph is not None:
                conversation.mint(con, owner, p, graph, result)
            # A contextual answer is not a request for partial draft approval.
            p["lastCommand"] = {"kind": result.kind, "draft": None,
                                "awaitingPartial": False, "version": p["version"]+1, "context": result.context}
            remember_command_result(p,data,result,view)
        return dict(**snapshot_for(owner, p), result=result.model_dump())
    intent, method = workflow.interpret(data.query, data.proposal)
    visual=visual_technical_command(pid,data,owner,request,intent)
    if visual is not None:return visual
    with database() as con:
        con.execute("BEGIN")
        p = project(con, owner, pid)
        require(
            data.version is None or p["version"] == data.version,
            "Проект изменился. Обновите страницу.",
            409,
        )
        if (intent in {"letter", "delay"} and not data.task and not data.proposal
                and correspondence.prefer_native_stationery(workflow.Evidence(p, query), intent)):
            intent, method = "correspondence", "Подбор собственного бланка письма независимо от темы"
        # Short conversational factual follow-ups are resolved against
        # current sources first. A slow optional model must not stall them.
        short_followup = bool(data.requestId and data.context and intent=="search"
                              and len(query)<=100 and len(query.split())<=9
                              and not matching.creation(query))
        enabled = (
            allow_local_llm
            and not short_followup
            and p.get("localPlanner", False)
            and data.automatic
            and not data.proposal
            and not data.task
            and not data.formChoice
            and not order_sample.wants(query)
            and local_intent.available()
        )
        excerpt_enabled = bool(
            allow_local_llm
            and not short_followup
            and p.get("localExcerpt", False)
            and data.automatic
            and not data.proposal
            and not data.task
            and not data.formChoice
            and intent == "search"
            and not order_sample.wants(query)
            and semantic_lookup.wants_model(query)
            and local_intent.available()
        )
        # General local analysis is independent of the fixed legacy topic list.
        # It is optional only when the model is unavailable or the action is not read-only.
        grounded_enabled=bool(allow_local_llm and p.get("localPlanner") and data.automatic
            and not (data.task or data.proposal or data.formChoice) and intent=="search"
            and grounded_answer.eligible(query) and local_intent.available())
        initial_view = (
            shared_library.project_view(con, owner, p)
            if enabled or excerpt_enabled or grounded_enabled
            else None
        )
        form_candidates = (
            form_intent.wants(initial_view, query, intent) if enabled else []
        )
        use_model = bool(
            enabled
            and (
                form_candidates
                or (intent == "search" and not grounded_enabled and semantic_lookup.wants_model(query))
            )
        )
        nominal=letter_drafting.neutral_plan(query) if intent=="correspondence" else None
        letter_enabled = bool(enabled and intent == "correspondence"
                              and letter_drafting.tail_from(query)
                              and (not nominal or letter_drafting.BASIS.search(query)))
        letter_items = []
        if letter_enabled:
            active = next((d for d in p["drafts"] if d["id"] == p.get("activeTask")), None)
            # A repeated command must not overwrite existing text or wording
            # already edited by the user.
            if (active and active["type"] == "correspondence" and active["query"].strip() == query
                    and active.get("correspondenceText")):
                letter_enabled = False
            else:
                letter_graph = workflow.Evidence(initial_view, query)
                plausible = bool(
                    any(correspondence.eligible(letter_graph, d) for d in letter_graph.docs)
                    or correspondence._native_candidates(letter_graph)
                    or correspondence.sample_options(letter_graph)
                )
                letter_enabled = plausible and not letter_graph.blocked and not letter_graph.conflicts
                if letter_enabled:
                    letter_items = letter_drafting.source_candidates(con, letter_graph)
        basis_version = p["version"]
        before_context = (
            initial_view["sharedContext"] if use_model or excerpt_enabled or letter_enabled or grounded_enabled else []
        )
    # The model receives only query and bounded form-title metadata; never facts,
    # storage records, document bodies, credentials or a database transaction.
    form_suggestion = (
        form_intent.propose(query, form_candidates) if form_candidates else None
    )
    proposal = (external_mentions or language_mentions or
                (local_intent.propose(query) if use_model and not form_candidates and not language_attempted else []))
    letter_fallback = (letter_drafting.neutral_plan(query) or letter_drafting.literal_plan(query)
                       if not letter_enabled and intent == "correspondence" and data.automatic
                       and not data.task and not data.proposal and not data.formChoice else None)
    letter_plan = (external_letter if external_letter and not letter_items else
                   (letter_drafting.propose(query, letter_items) if letter_enabled else letter_fallback))
    excerpt_candidates = []
    grounded_candidates=()
    grounded_context=""
    grounded_prior=[]
    grounded_allowed=None
    if (excerpt_enabled or grounded_enabled) and not form_candidates:
        # Preserve all established typed, conflicting and legacy answers.
        # This second read snapshot is closed before the excerpt model starts.
        with database() as con:
            con.execute("BEGIN")
            current = project(con, owner, pid)
            require(
                current["version"] == basis_version
                and (not excerpt_enabled or current.get("localExcerpt"))
                and (not (use_model or grounded_enabled) or current.get("localPlanner")),
                "Проект или настройка изменились. Повторите поручение.",
                409,
            )
            if auth.MODE == "account":
                token = request.headers.get("authorization", "")
                require(
                    token.startswith("Bearer ")
                    and auth.session_identity(token[7:]) == owner,
                    "Войдите в аккаунт",
                    401,
                )
            current_view = shared_library.project_view(con, owner, current)
            require(
                current_view["sharedContext"] == before_context,
                "Общие основания изменились. Повторите поручение.",
                409,
            )
            search_graph = workflow.search_graph(current_view, query)
            baseline = workflow.search_result(con, search_graph, owner, proposal)
            # Keep authoritative typed readers and conflict/ACL refusals intact.
            # The general LLM handles otherwise unresolved or raw-fragment questions.
            if grounded_enabled and (baseline.method in {"Локально · три базы",document_context.METHOD,provisional.METHOD} or (data.context and (search_graph.blocked or search_graph.conflicts))):
                scoped,grounded_prior,grounded_context,grounded_allowed=grounded_scope(con,owner,current,current_view,data,query)
                grounded_candidates=grounded_answer.prepare(document_context.candidates(con,scoped,allowed_docs=grounded_allowed,prior_sources=grounded_prior,prior_question=grounded_context.split("\n",1)[0]))
            if excerpt_enabled and not grounded_candidates and baseline.answer == rag.UNKNOWN and not baseline.sources:
                excerpt_candidates = excerpt_intent.candidates(con, search_graph)
    selected_grounded=grounded_answer.propose(query,grounded_candidates,grounded_context) if grounded_candidates else None
    selected_excerpt = (
        excerpt_intent.propose(query, excerpt_candidates)
        if excerpt_candidates
        else None
    )
    with edit(owner, pid) as (con, p):
        if use_model or excerpt_enabled or letter_enabled or grounded_enabled:
            require(
                p["version"] == basis_version
                and (not (use_model or letter_enabled or grounded_enabled) or p.get("localPlanner"))
                and (not excerpt_enabled or p.get("localExcerpt")),
                "Проект или настройка изменились. Повторите поручение.",
                409,
            )
            if auth.MODE == "account":
                token = request.headers.get("authorization", "")
                require(
                    token.startswith("Bearer ")
                    and auth.session_identity(token[7:]) == owner,
                    "Войдите в аккаунт",
                    401,
                )
        if intent == "spec":
            shared_library.reject_output(con, owner, p)
        view = shared_library.project_view(con, owner, p)
        if use_model or excerpt_enabled or letter_enabled or grounded_enabled:
            require(
                view["sharedContext"] == before_context,
                "Общие основания изменились. Повторите поручение.",
                409,
            )
        if letter_enabled and letter_items:
            require(
                letter_drafting.source_candidates(con, workflow.Evidence(view, query)) == letter_items,
                "Источники для черновика изменились. Повторите поручение.",
                409,
            )
        confirmed_form = ""
        correspondence_template = ""
        table_template = ""
        table_report = {}
        if data.formChoice:
            require(
                not data.task and not data.proposal and intent not in {"restricted", "package", "download"},
                "Подтверждение формы применяется только к новому черновику",
                409,
            )
            confirmed_form = form_intent.confirmed(view, query, data.formChoice)
        elif intent == "correspondence" and not data.task and not data.proposal:
            initial_graph = workflow.Evidence(view, query)
            specific = correspondence.requested_sample(initial_graph)
            recognized = None if specific else correspondence.recognize_layout(initial_graph)
            if recognized:
                native = find(p["docs"], recognized["id"])
                native.update({k: recognized[k] for k in ("slots", "revision", "letterLayout")})
                method = "Автоматически распознано место текста на бланке собственной организации"
            else:
                sample = correspondence.recognize_sample(
                    workflow.Evidence(view, query),
                    lambda doc: shared_library.source_bytes(con, p, doc),
                )
                if sample:
                    find(p["docs"], sample["id"])["letterDerived"] = sample["letterDerived"]
                    method = "Автоматическая производная разметка из письма собственной организации"
                correspondence_template = correspondence.named_derived(workflow.Evidence(view, query))
        elif (not data.task and not data.proposal
              and intent not in {"restricted","correspondence","offer","spec","package","download"}
              and (matching.creation(query) or order_sample.wants(query))):
            specimen_graph=workflow.Evidence(view,query)
            direct=any(
                (d.get("formProfile") or (d.get("slots") and not d.get("facts")))
                and (
                    (d["kind"]=="custom_form" and (matching.named_form(d,query) if matching.form_reference(query) else matching.title_score(d,query)))
                    or (intent in {"aosr","act"} and d["kind"]==intent+"_form"
                        and (not matching.form_reference(query) or matching.named_form(d,query)))
                )
                for d in specimen_graph.docs
            ) or matching.pending_layouts(specimen_graph) or correspondence.typed_blank_layouts(specimen_graph,intent)
            if not direct and order_sample.wants(query):
                specimen=order_sample.recognize(specimen_graph,lambda doc: shared_library.source_bytes(con,p,doc),table_report)
                if specimen:
                    find(p["docs"],specimen["id"])["orderDerived"]=specimen["orderDerived"]
                    table_template=specimen["id"]
            elif not direct:
                specimen=table_sample.recognize(specimen_graph,lambda doc: shared_library.source_bytes(con,p,doc),table_report)
                if specimen:
                    table_sample.remember(find(p["docs"],specimen["id"]),specimen["tableDerived"])
                    table_sample.remember(find(view["docs"],specimen["id"]),specimen["tableDerived"])
                    table_template=specimen["id"]
                # Own-base proof is independent of the old act. Re-use the
                # vetted stationery engine only when a unique mapped AOSR
                # and an explicitly scoped own base lack current identity.
                mapped_forms=table_sample.derived_layouts(specimen_graph,table_template)
                if (table_template and len(mapped_forms)==1 and mapped_participants.aosr_title(mapped_forms[0]["tableDerived"]["title"])
                        and mapped_participants.can_prepare(specimen_graph)):
                    own_sample=correspondence.recognize_sample(
                        specimen_graph, lambda doc: shared_library.source_bytes(con,p,doc),
                        identity_only=True,
                    )
                    if own_sample:
                        find(p["docs"],own_sample["id"])["letterDerived"]=own_sample["letterDerived"]
        if table_report.get("reason") and not table_template:
            answers={
                "order_missing":"Не найден безопасный образец приказа собственной организации. Загрузите подходящий DOCX или укажите точный файл; чужой и учебный бланк не использованы.",
                "ambiguous":"Найдены разные подходящие образцы формы. Их физические поля или назначение не совпадают; уточните один образец. Учебный бланк не использован.",
                "unsupported":"Найден похожий образец, но его разметку нельзя безопасно отделить от прежних данных. Выберите другой реальный бланк. Учебный образец не использован.",
                "limit":"В базе слишком много возможных образцов для безопасного автоматического сравнения. Уточните вид или файл формы. Учебный образец не использован.",
            }
            result=workflow.Result(kind="clarify",intent="custom",
                                   answer=answers[table_report["reason"]],
                                   sources=table_report.get("options",[]),
                                   method="Проверка физической формы")
        elif form_candidates and not table_template:
            require(
                form_intent.wants(view, query, intent) == form_candidates,
                "Список подтверждённых форм изменился. Повторите поручение.",
                409,
            )
            result = workflow.Result(
                kind="clarify",
                intent="custom",
                method=form_intent.METHOD
                if form_suggestion
                else "Локальный выбор формы · требуется уточнение",
                answer=(
                    "Предлагаю форму «"
                    + form_suggestion.title
                    + "». Проверьте изменённое поручение и подтвердите создание черновика."
                    if form_suggestion
                    else "Не удалось однозначно выбрать форму. Укажите точный заголовок подтверждённого бланка."
                ),
                formSuggestion=form_suggestion,
            )
        else:
            result = workflow.execute(
                con,
                view,
                data,
                intent,
                method,
                principal=owner,
                model_proposal=proposal,
                confirmed_form=confirmed_form,
                correspondence_template=correspondence_template,
                table_template=table_template,
                letter_plan=letter_plan,
                letter_attempted=letter_enabled or bool(letter_plan),
            )
        if result.intent == "correspondence" and result.kind == "draft" and not result.answer and not letter_enabled:
            active_letter = next((d for d in view["drafts"] if d["id"] == result.draft), None)
            if active_letter and not active_letter.get("correspondenceText"):
                if not allow_local_llm:
                    result.answer = "Не удалось безопасно составить текст без дополнительных оснований. Уточните просьбу или добавьте текст вручную."
                elif not local_intent.available():
                    result.answer = "Локальная модель недоступна. На Windows запустите START-BIS-AI.cmd для установки проверенной бесплатной модели; текст можно ввести вручную."
                elif not p.get("localPlanner"):
                    result.answer = "Для автоматического составления письма включите локальную модель в разделе «Три базы», затем повторите поручение."
        if (letter_enabled and result.intent == "correspondence"
                and letter_drafting.BASIS.search(query) and not p.get("localExcerpt")):
            result.answer += (" Для выдержек из подтверждённых документов отдельно разрешите "
                              "локальной модели читать выдержки в разделе «Три базы».")
        if selected_grounded:
            live_graph,live_prior,live_context,live_allowed=grounded_scope(con,owner,p,view,data,query)
            require(result.intent=="search" and (result.method in {"Локально · три базы",document_context.METHOD,provisional.METHOD} or grounded_allowed is not None)
                and live_allowed==grounded_allowed and live_prior==grounded_prior and live_context==grounded_context
                and grounded_answer.prepare(document_context.candidates(con,live_graph,allowed_docs=live_allowed,prior_sources=live_prior,prior_question=live_context.split("\n",1)[0]))==grounded_candidates,
                "Основания для ответа изменились. Повторите поручение.",409)
            selected_model=selected_grounded.get("model")
            result=workflow.Result(intent="search",kind=selected_grounded["kind"],answer=selected_grounded["answer"],
                sources=selected_grounded["sources"],method=selected_grounded["method"],aiRoute="local-model",aiModel=selected_model)
            if view.get("journey"):
                view["journey"][-1]["method"]=result.method
        elif grounded_candidates and result.intent=="search" and result.method=="Локально · три базы" and result.sources:
            # A resource limit or malformed model answer must not promote a
            # top-ranked but incomplete line to an authoritative answer.
            candidate=grounded_candidates[0]
            result=workflow.Result(intent="search",kind="clarify",method=document_context.METHOD,
                answer="Не удалось однозначно подтвердить ответ. Ближайшая выдержка: "+candidate.text,
                sources=candidate.sources)
        if excerpt_candidates:
            live_graph = workflow.search_graph(view, query)
            require(
                ((result.kind == "answer" and result.answer == rag.UNKNOWN and not result.sources)
                 or (result.method == provisional.METHOD and all(s.get("provisional") for s in result.sources)))
                and excerpt_intent.candidates(con, live_graph) == excerpt_candidates,
                "Основания для поиска изменились. Повторите поручение.",
                409,
            )
            if selected_excerpt:
                require(
                    selected_excerpt in excerpt_candidates, "Недопустимая выдержка", 409
                )
                answer, sources = excerpt_intent.render(live_graph, selected_excerpt)
                result = workflow.Result(
                    kind="clarify",
                    intent="search",
                    answer=answer,
                    sources=sources,
                    method=excerpt_intent.METHOD,
                )
                if view.get("journey"):
                    view["journey"][-1]["method"] = excerpt_intent.METHOD
        if (not allow_local_llm and result.intent == "search" and
                result.answer == rag.UNKNOWN and not result.sources):
            result.kind = "clarify"
            result.answer += (" Уточните номер или раздел документа, работу либо конкретное условие. "
                              "Дополнительная локальная модель не запускалась.")
        # A layout example is allowed before manual review. Bind its source
        # status to the exact authorized revision; the chat must show a
        # provisional clarification instead of hiding it as a stale response.
        live_sources={d["id"]:d for d in view["docs"]}
        for source in result.sources:
            doc=live_sources.get(source.get("doc"))
            if (doc and doc["status"]=="review" and source.get("revision")==doc["revision"]
                    and source.get("version")==doc["version"]):
                source.update(provisional=True,sourceStatus="review")
        # Only warn about partial coverage for sources actually used by this result.
        used = {source.get("doc") for source in result.sources}
        coverage_notes = []
        for doc in view["docs"]:
            if doc["id"] not in used:
                continue
            coverage = doc.get("pdf_coverage")
            if coverage and (coverage["completed"] < coverage["total"] or coverage.get("incomplete")):
                coverage_notes.append(f'{doc["name"]}: обработано {coverage["completed"]} из {coverage["total"]} страниц; неполное распознавание: {len(coverage.get("incomplete", []))}.')
            elif doc.get("warnings"):
                # Keep exact details in the document review. Do not reveal
                # unrelated worksheet/row details from a shared source here.
                coverage_notes.append(f'{doc["name"]}: есть предупреждения чтения ({len(doc["warnings"])}).')
            if any(source.get("doc") == doc["id"] and (
                    source.get("confidence") == "low" or
                    source.get("ref", "").split(" · ручное уточнение", 1)[0] in doc.get("uncertain", [])
                    ) for source in result.sources):
                coverage_notes.append(f'{doc["name"]}: использован участок с низкой уверенностью или непроверенным кэшем формулы.')
        if coverage_notes:
            result.answer += "\n\nВнимание: источники требуют проверки полноты и качества чтения. " + " ".join(coverage_notes) + " Проверьте оригиналы."
        shared_library.annotate(
            result.sources, [d for d in view["docs"] if d.get("shared")]
        )
        shared_library.save_view(p, view)
        conversation.present(result)
        if result.kind in ("answer", "clarify") and result.sources:
            conversation.mint(con, owner, p, live_graph if selected_grounded else workflow.search_graph(view, query, data.task), result)
        # Record EVERY completed command outcome, even branches which don't
        # append a journey event. The next bare approval can apply only to the
        # immediately preceding partial-draft proposal in this exact version.
        last_draft = next((d for d in p["drafts"] if d["id"] == result.draft), None)
        p["lastCommand"] = {
            "kind": result.kind, "draft": result.draft, "context": result.context,
            "awaitingPartial": bool(last_draft and last_draft.get("awaiting") == "partial"),
            "version": p["version"] + 1,
        }
        draft_chat.attach(p,view,result,data.chatOutput)
        remember_command_result(p,data,result,view)
    return dict(**snapshot_for(owner, p), result=result.model_dump())


@app.post(BASE + "/orders")
def order(
    pid: str, data: tasks.Order, owner: Owner, key: str = "", version: int | None = None
):
    with edit(owner, pid) as (con, p):
        view = shared_library.project_view(con, owner, p)
        require(
            version is None or version == p["version"],
            "Поручение изменилось. Откройте его заново.",
            409,
        )
        saved = tasks.save_order(view, data, key)
        artifacts.ensure(con, view, saved)
        shared_library.save_view(p, view)
    return snapshot_for(owner, p)


@app.post(BASE + "/orders/{key}/preference")
def remember(pid: str, key: str, action: decisions.Preference, owner: Owner):
    with edit(owner, pid) as (con, p):
        view = shared_library.project_view(con, owner, p)
        require(
            p["version"] == action.version,
            "Поручение изменилось. Откройте его заново.",
            409,
        )
        saved = find(view["drafts"], key)
        draft = tasks.assemble(view, saved)
        if action.enabled:
            artifacts.read(con, view, draft)
        decisions.learn(view, draft, action)
        label = "бланк" if action.target == "template" else "основание подписи"
        artifacts.event(
            saved,
            "Выбор для объекта",
            ("Запомнить · " if action.enabled else "Не применять повторно · ") + label,
        )
        shared_library.save_view(p, view)
    return snapshot_for(owner, p)


@app.delete(BASE + "/orders/{key}")
def delete_order(pid: str, key: str, owner: Owner):
    with edit(owner, pid) as (con, p):
        p["drafts"].remove(find(p["drafts"], key))
        if p.get("activeTask") == key:
            p.pop("activeTask")
        con.execute("DELETE FROM artifacts WHERE project=? AND task=?", (pid, key))
    return snapshot_for(owner, p)


@app.get(BASE + "/orders/{key}/word")
def word(pid: str, key: str, owner: Owner, sha: str | None = None):
    with database() as con:
        con.execute("BEGIN")
        p = shared_library.project_view(con, owner, project(con, owner, pid))
        draft = tasks.assemble(p, find(p["drafts"], key))
        require(not sha or draft["artifact"].get("sha256")==sha,"Редакция документа обновлена. Скачайте новый файл из чата.",409)
        return download(artifacts.read(con, p, draft))


@app.get(BASE + "/orders/{key}/preview/{number}")
def sheet(pid: str, key: str, number: int, owner: Owner, sha: str):
    with database() as con:
        con.execute("BEGIN")
        p = shared_library.project_view(con, owner, project(con, owner, pid))
        draft = tasks.assemble(p, find(p["drafts"], key))
        data = artifacts.read(con, p, draft)
        require(
            draft["artifact"]["sha256"] == sha,
            "Черновик изменился. Откройте его повторно.",
            409,
        )
    with workers:
        result = preview.page(pid, sha, data, number)
    with database() as con:
        # A source could have been revoked during conversion.
        con.execute("BEGIN")
        p = shared_library.project_view(con, owner, project(con, owner, pid))
        live = tasks.assemble(p, find(p["drafts"], key))
        require(
            live["artifact"].get("sha256") == sha,
            "Документ изменился во время проверки.",
            409,
        )
        artifacts.read(con, p, live)
    return result


@app.get(BASE + "/orders/{key}/package")
def package(pid: str, key: str, owner: Owner):
    with workers, database() as con:
        con.execute("BEGIN")
        p = shared_library.project_view(con, owner, project(con, owner, pid))
        draft = tasks.assemble(p, find(p["drafts"], key))
        content = dossier.assemble_zip(con, p, draft)
    # ZIP assembly may outlive the authorization snapshot. Recheck before issue.
    with database() as con:
        con.execute("BEGIN")
        p = shared_library.project_view(con, owner, project(con, owner, pid))
        live = tasks.assemble(p, find(p["drafts"], key))
        require(live["basis"] == draft["basis"], "Основания комплекта изменились.", 409)
        artifacts.read(con, p, live)
    return Response(
        content,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="BIS-review.zip"',
            "X-Content-SHA256": sha256(content).hexdigest(),
        },
    )


@app.get(BASE + "/specification")
def spec(pid: str, owner: Owner):
    with database() as con:
        p = project(con, owner, pid)
        shared_library.reject_output(con, owner, p)
        return download(tasks.spreadsheet(p))


@app.get(BASE + "/search")
def search(pid: str, q: str, owner: Owner):
    with database() as con:
        con.execute("BEGIN")
        p = project(con, owner, pid)
        from .documents import confirmed

        docs = shared_library.readable(con, owner, p)
        view = shared_library.read_view(p, docs)
        return shared_library.annotate(
            rag.retrieve(con, view, q[:300], list(confirmed(view)))
            + provisional.retrieve(workflow.search_graph(view, q[:300])), docs
        )


@app.get("/bis-web.html")
def portable():
    path = ROOT / "dist-web" / "index.html"
    require(path.is_file(), "Соберите BIS Web командой npm run build:web", 404)
    return FileResponse(path, filename="BIS-Web.html", media_type="text/html")


if (ROOT / "dist").exists():

    @app.api_route("/", methods=["GET", "HEAD"])
    @app.api_route("/index.html", methods=["GET", "HEAD"])
    def home():
        html = (ROOT / "dist" / "index.html").read_text("utf-8")
        if ACCEPTANCE:
            html = html.replace(
                "<head>", '<head><meta name="bis-acceptance" content="1">'
            )
        if LAB:
            html = html.replace("<head>", '<head><meta name="bis-lab" content="1">')
        if auth.MODE == "account":
            html = html.replace("<head>", '<head><meta name="bis-account" content="1">')
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    app.mount("/", StaticFiles(directory=ROOT / "dist", html=True), name="web")
