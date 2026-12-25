"""One reservation per explicit model request. No prompts, documents or keys in metering."""

import time
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

from . import providers
from .projects import Model, require, uid
from .storage import database


class Limits(Model):
    calls: int | None = Field(default=None, ge=0, le=100000)
    inputRate: float | None = Field(default=None, ge=0, le=100000)
    outputRate: float | None = Field(default=None, ge=0, le=100000)


def today():
    return datetime.now(UTC).date().isoformat()


def summary(con, pid, key):
    policy = con.execute(
        "SELECT calls,input_rate,output_rate FROM model_limits WHERE project=? AND connector=?",
        (pid, key),
    ).fetchone()
    calls, in_rate, out_rate = tuple(policy) if policy else (None, None, None)
    row = con.execute(
        """
        SELECT count(*) total, count(ms) finished, count(CASE WHEN state='failure' THEN 1 END) failed,
               sum(in_count) prompt,sum(out_count) response,count(in_count) measured,
               count(usd) priced, sum(usd) estimate,round(avg(ms)) latency
        FROM model_calls WHERE project=? AND connector=? AND day=?""",
        (pid, key, today()),
    ).fetchone()
    last = con.execute(
        "SELECT structured FROM model_calls WHERE project=? AND connector=? AND operation='check' AND state='success' ORDER BY rowid DESC LIMIT 1",
        (pid, key),
    ).fetchone()
    return dict(
        **dict(row),
        calls=calls,
        inputRate=in_rate,
        outputRate=out_rate,
        structured=bool(last[0]) if last else None,
    )


def configure(con, pid, key, limits):
    require(
        con.execute(
            "SELECT 1 FROM connectors WHERE project=? AND id=? AND protocol!='mcp'",
            (pid, key),
        ).fetchone(),
        "Подключение модели не найдено",
        404,
    )
    con.execute(
        "INSERT OR REPLACE INTO model_limits VALUES(?,?,?,?,?)",
        (pid, key, limits.calls, limits.inputRate, limits.outputRate),
    )


async def run(
    config, secret, question, fragments, operation: Literal["check", "interpret", "ask"]
):
    pid, key = config["project"], config["id"]
    call = uid()
    with database() as con:
        con.execute("BEGIN IMMEDIATE")
        require(
            con.execute(
                "SELECT 1 FROM connectors WHERE project=? AND id=?", (pid, key)
            ).fetchone(),
            "Подключение удалено",
            404,
        )
        status = summary(con, pid, key)
        if operation == "interpret":
            require(
                status["structured"] is not False,
                "Формат цели не подтверждён. Используйте локальную строку поручения или повторите проверку API.",
                409,
            )
        require(
            status["calls"] is None or status["total"] < status["calls"],
            "Достигнут дневной лимит модели. Локальные поручения доступны.",
            429,
        )
        con.execute(
            "INSERT INTO model_calls(id,project,connector,operation,day,state) VALUES(?,?,?,?,?,?)",
            (call, pid, key, operation, today(), "started"),
        )
    start = time.monotonic()
    state = "failure"
    inbound = outbound = price = structured = None
    try:
        reply = await providers.ask(config, secret, question, fragments)
        if isinstance(reply, providers.ModelAnswer):
            inbound, outbound = reply.input_tokens, reply.output_tokens
            text = reply.text
        else:
            text = reply
        if (
            inbound is not None
            and outbound is not None
            and status["inputRate"] is not None
            and status["outputRate"] is not None
        ):
            price = (
                inbound * status["inputRate"] + outbound * status["outputRate"]
            ) / 1_000_000
        if operation == "check":
            from .workflow import parse_proposal

            structured = parse_proposal(text) == "search"
        state = "success"
        return text
    finally:
        with database() as con:
            con.execute(
                """UPDATE model_calls SET state=?,ms=?,in_count=?,out_count=?,usd=?,structured=? WHERE id=?""",
                (
                    state,
                    round(1000 * (time.monotonic() - start)),
                    inbound,
                    outbound,
                    price,
                    structured,
                    call,
                ),
            )
