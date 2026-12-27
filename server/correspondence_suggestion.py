"""Optional local speech-act proposal. Only a validated user topic, no document facts."""

import json
import re
from hashlib import sha256

from fastapi import APIRouter, Request
from pydantic import Field

from . import correspondence, local_intent, orchestrator, shared_library
from .evidence import Evidence
from .projects import Key, Model, find, require
from .storage import Owner, database, identity, project

router = APIRouter()
METHOD = "Локальная Qwen3-4B · предложение нейтральной формулировки"
ACTS = {
    "information": "Просим сообщить, каким образом можно получить необходимые сведения.",
    "documents": "Просим сообщить порядок получения соответствующих материалов.",
    "coordination": "Просим сообщить о возможности согласования.",
    "action": "Просим сообщить о возможном порядке дальнейших действий.",
}
SCHEMA = {
    "type": "object",
    "properties": {
        "act": {"type": "string", "enum": [*ACTS, ""]},
        "phrase": {"type": "string", "maxLength": 160},
    },
    "required": ["act", "phrase"],
    "additionalProperties": False,
}
REQUEST = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:подготов|состав|оформ|сдела|созда|напиш|сформир)\w*\b.*?"
    r"\b(?:письм\w*|уведомлени\w*|запрос\w*)\b(?:\s+\w+){0,3}?\s+"
    r"(?P<topic>об?\s+[^\n]+)$",
    re.IGNORECASE,
)
# Deliberately conservative: no numbers, monetary/date/signature instructions,
# declarative facts, names/initials, punctuation or multiple clauses.
BLOCK = re.compile(
    r"\b(?:том|что|мы|нами|наш\w*|уже|был\w*|буд\w*|выполнен\w*|выполнил\w*|"
    r"произош\w*|возник\w*|нарушен\w*|просрочен\w*|задолжен\w*|"
    r"утверждён\w*|утвержден\w*|подпис\w*|подпиш\w*|"
    r"сумм\w*|рубл\w*|руб|денег|оплат\w*|цен[аыуе]\w*|"
    r"дат[ауые]\w*|январ\w*|феврал\w*|март\w*|апрел\w*|"
    r"ма[йяе]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*|"
    r"один|одн\w*|дв[аеу]\w*|три|трёх|трех|четыр\w*|пят\w*|шест\w*|"
    r"семь|семи|восем\w*|девят\w*|десят\w*|сто|тысяч\w*|миллион\w*|"
    r"отправ\w*|публику\w*|перечисл\w*|опублику\w*)\b",
    re.IGNORECASE,
)


class SuggestionRequest(Model):
    version: int = Field(ge=0)
    template: Key
    revision: str = Field(min_length=1, max_length=64)


def valid_topic(topic):
    return (
        isinstance(topic, str)
        and 0 < len(topic) <= 160
        and bool(re.fullmatch(r"(?:о|об) [а-яё]+(?:[ -][а-яё]+){1,17}", topic))
        and not BLOCK.search(topic)
    )


def topic_from(query):
    if not isinstance(query, str) or len(query) > 600:
        return ""
    match = REQUEST.fullmatch(query.strip().rstrip(".!?"))
    if not match:
        return ""
    topic = match.group("topic")
    # A short exact noun-topic, not a model-generated claim. Proper names and
    # numbered references stay manual. Hyphenated Russian words are permitted.
    if query.count(topic) != 1 or not valid_topic(topic):
        return ""
    return topic


def validate(topic, raw):
    if (
        not valid_topic(topic)
        or not isinstance(raw, str)
        or len(raw.encode("utf-8")) > 16384
    ):
        return None
    raw = raw.strip()
    if raw.endswith("[end of text]"):
        raw = raw[: -len("[end of text]")].strip()

    def unique(pairs):
        result = {}
        for key, val in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = val
        return result

    try:
        result = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(result, dict)
        or set(result) != {"act", "phrase"}
        or not isinstance(result["act"], str)
        or result["act"] not in ACTS
        or result["phrase"] != topic
    ):
        return None
    # There is no arbitrary model wording in the output, only neutral request
    # boilerplate selected by one enum and the exact user's topic.
    value = correspondence.text(
        "Просим рассмотреть обращение по теме: «" + topic + "».\n" + ACTS[result["act"]]
    )
    return {"text": value, "method": METHOD, "topic": topic, "act": result["act"]}


def propose(topic):
    if not topic:
        return None
    return validate(
        topic,
        local_intent.complete(
            json.dumps({"topic": topic}, ensure_ascii=False),
            SCHEMA,
            mode="correspondence",
        ),
    )


def snapshot(con, owner, pid, key, data):
    p = project(con, owner, pid)
    require(p["version"] == data.version, "Проект изменился. Обновите поручение.", 409)
    require(
        p.get("localPlanner") and local_intent.available(),
        "Включите установленную локальную модель для этого проекта.",
        409,
    )
    view = shared_library.project_view(con, owner, p)
    order = find(view["drafts"], key)
    require(
        order["type"] == "correspondence" and not order.get("paused"),
        "Предложение доступно только для действующего письма.",
        409,
    )
    graph = Evidence(
        view, order["query"], order["block"], order.get("organization", "")
    )
    selected, _, error, _ = orchestrator.select_form(graph, order)
    require(
        selected
        and not error
        and selected["id"] == data.template
        and selected["revision"] == data.revision,
        "Форма или редакция изменились. Проверьте бланк.",
        409,
    )
    shared_library.source_bytes(con, view, selected)
    topic = topic_from(order["query"])
    require(
        topic,
        "Уточните короткую тему письма без дат, сумм, имён и утверждений. Остальное введите вручную.",
        409,
    )
    # Entire order and active grant projection are compared after inference,
    # even when another project revokes a shared revision without a local version bump.
    fingerprint = sha256(
        json.dumps(
            [
                p["version"],
                order,
                view.get("sharedContext", []),
                selected["id"],
                selected["revision"],
                selected["digest"],
            ],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return topic, fingerprint


@router.post("/api/p/{pid}/orders/{key}/correspondence-suggestion")
def suggestion(
    pid: str, key: str, data: SuggestionRequest, owner: Owner, request: Request
):
    authorization = request.headers.get("authorization", "")
    require(identity(authorization) == owner, "Войдите в аккаунт", 401)
    with database() as con:
        con.execute("BEGIN")
        topic, before = snapshot(con, owner, pid, key, data)
    # No SQLite transaction or unrestricted documents enter the model runner.
    result = propose(topic)
    require(identity(authorization) == owner, "Войдите в аккаунт", 401)
    with database() as con:
        con.execute("BEGIN")
        current, after = snapshot(con, owner, pid, key, data)
        require(
            current == topic and before == after,
            "Поручение или общие основания изменились. Запросите предложение заново.",
            409,
        )
    require(identity(authorization) == owner, "Войдите в аккаунт", 401)
    return {
        "suggestion": result,
        "version": data.version,
        "template": data.template,
        "revision": data.revision,
    }
