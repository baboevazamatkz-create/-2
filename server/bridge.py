"""A project-scoped MCP server. Agent credentials never grant browser access."""

import json
import time
from hashlib import sha256
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse
from mcp.server.fastmcp import Context, FastMCP

from . import knowledge
from .documents import MANUAL_REFERENCE
from .projects import now, uid
from .storage import database, project

mcp = FastMCP(
    "СтройСвод",
    host="0.0.0.0",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
    log_level="ERROR",
    max_request_body_size=65536,
)
endpoint = mcp.streamable_http_app()


def digest(token):
    return sha256(token.encode()).hexdigest()


def credentials(con, request):
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer sv_mcp_"):
        return None
    return con.execute(
        "SELECT * FROM agents WHERE digest=? AND expires>?",
        (digest(auth[7:]), int(time.time())),
    ).fetchone()


def authorize_mcp(request):
    origin = request.headers.get("origin")
    if origin:
        try:
            valid = urlsplit(origin).netloc == request.headers.get("host")
        except ValueError:
            valid = False
        if not valid:
            return JSONResponse({"detail": "Недопустимый источник"}, 403)
    with database() as con:
        if not credentials(con, request):
            return JSONResponse(
                {"detail": "Требуется ключ MCP"},
                401,
                headers={"WWW-Authenticate": "Bearer"},
            )
    return None


def access(con, ctx, scope):
    agent = credentials(con, ctx.request_context.request)
    if not agent or scope not in json.loads(agent["scopes"]):
        raise ValueError("Ключу не выдано это разрешение")
    return agent


def add_message(
    con, pid, channel, label, direction, question, answer=None, sources=None
):
    key = uid()
    con.execute(
        "INSERT INTO exchanges VALUES(?,?,?,?,?,?,?,?,?)",
        (
            key,
            pid,
            channel,
            label,
            direction,
            question,
            answer,
            json.dumps(sources or [], ensure_ascii=False),
            now(),
        ),
    )
    return key


def check_text(value, max_length):
    if not value.strip() or len(value) > max_length:
        raise ValueError(f"Допустимо от 1 до {max_length} символов")
    return value.strip()


def masked_fragments(p, query):
    fragments = []
    for item in knowledge.retrieve(p, query)[:5]:
        k, _, _ = item["text"].partition(":")
        text = (
            k + ": [скрыто]"
            if k in knowledge.PRIVATE_FIELDS
            else knowledge.mask(item["text"])
        )
        if item["ref"].endswith(MANUAL_REFERENCE):
            text = "Ручное уточнение (не цитата из оригинала): " + text
        fragments.append({**item, "text": text})
    return fragments


@mcp.tool()
def submit_task(question: str, ctx: Context) -> dict:
    """Создать входящее поручение для владельца проекта. Требуется submit."""
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        agent = access(con, ctx, "submit")
        key = add_message(
            con,
            agent["project"],
            agent["id"],
            agent["label"],
            "incoming",
            check_text(question, 2000),
        )
        return {"id": key, "status": "pending"}


@mcp.tool()
def list_tasks(ctx: Context, pending_only: bool = True, offset: int = 0) -> list[dict]:
    """Получить только собственные поручения и ответы. incoming создано клиентом, outgoing поручено клиенту."""
    with database() as con:
        agent = credentials(con, ctx.request_context.request)
        if not agent:
            raise ValueError("Доступ закрыт")
        scopes = json.loads(agent["scopes"])
        rows = con.execute(
            """SELECT id,question,answer,direction,created FROM exchanges
            WHERE project=? AND channel=? AND (answer IS NULL OR ?)
            AND ((direction='incoming' AND ?) OR (direction='outgoing' AND ?))
            ORDER BY rowid DESC LIMIT 50 OFFSET ?""",
            (
                agent["project"],
                agent["id"],
                not pending_only,
                "submit" in scopes,
                "answer" in scopes,
                max(0, min(100000, offset)),
            ),
        )
        return [dict(r) for r in rows]


@mcp.tool()
def reply_task(task_id: str, answer: str, ctx: Context) -> dict:
    """Один раз ответить на поручение владельца, адресованное этому ключу. Требуется answer."""
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        agent = access(con, ctx, "answer")
        cur = con.execute(
            """UPDATE exchanges SET answer=? WHERE project=? AND channel=?
            AND id=? AND direction='outgoing' AND answer IS NULL""",
            (check_text(answer, 16000), agent["project"], agent["id"], task_id),
        )
        if cur.rowcount != 1:
            raise ValueError("Нет такого открытого поручения")
        return {"id": task_id, "status": "answered"}


@mcp.tool()
def search_project(query: str, ctx: Context) -> list[dict]:
    """Найти до пяти проверенных выдержек из проекта. Требуется search. Оригиналы не передаются."""
    with database() as con:
        agent = access(con, ctx, "search")
        owner = con.execute(
            "SELECT owner FROM projects WHERE id=?", (agent["project"],)
        ).fetchone()[0]
        p = project(con, owner, agent["project"])
        from .shared_library import has_grants

        if has_grants(con, owner, p["id"]):
            raise ValueError("Поиск MCP с общими источниками пока отключён")
    return [
        {"text": i["text"], "source": knowledge.mask(i["ref"]), "version": i["version"]}
        for i in masked_fragments(p, check_text(query, 300))
    ]
