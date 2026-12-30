"""Bounded language mediation for ordinary local chat; the document core stays authoritative.

No chat history, credentials, document contents or names leave this module over
the network. The model can select a read-only intent for an owner-local,
revision-bound receipt, or reuse exact user spans in the existing field planner.
It cannot create actions, set document identities or generate factual values.
"""
import json
import re
from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar

from . import conversation, local_intent, matching, workflow, contract_terms, context_tax, semantic_lookup, contract_clause
from .model_json import loads as load_model_json

# Each value is an existing typed read-only query. Never execute model text.
CONTRACT_TOPICS = {
    "price": "цена", "number": "номер", "date": "дата",
    "parties": "стороны", "requisites": "реквизиты",
    "work_schedule": "срок выполнения работ",
    "work_start": "начало работ", "work_end": "окончание работ",
    "payment": "срок оплаты", "advance_amount":"размер аванса", "advance_deadline":"срок оплаты аванса",
    "vat":"ндс", "penalty":"неустойка", "warranty":"гарантийный срок на работы",
    "guarantee": "срок банковской гарантии", "guarantee_validity":"срок действия банковской гарантии",
}
CONTEXT_TOPICS = {"repeat": "повтори ответ", "details": "подробнее",
                  "same_source": "тот же документ; не изменять слова запроса"}
SCHEMA = {
    "type": "object", "properties": {
        "topic": {"type": "string", "enum": ["", *CONTRACT_TOPICS, *CONTEXT_TOPICS]},
        "mentions": local_intent.SCHEMA["properties"]["mentions"],
    }, "required": ["topic", "mentions"], "additionalProperties": False,
}
_RENDER_SCHEMA = {"type": "object","properties":{"choice":{"type":"string","enum":["concise","complete"]}},
                  "required":["choice"],"additionalProperties":False}
_ROUTE = ContextVar("bis_chat_ai_route", default="core")
_PLAN_MODEL = ContextVar("bis_chat_plan_model", default=None)
_READ_SHAPE = re.compile(r"^[а-яёА-ЯЁ ,?.!–—-]{2,120}$")
_DANGER = re.compile(r"\b(?:не|ни|без|кроме|либо|или|друг\w*|сравн\w*|нов\w*|отправ\w*|удал\w*|подпиш\w*|оплат(?:и|ите)|поменя\w*|исправ\w*|созда\w*|состав\w*|утверд\w*|отмен\w*|утер\w*|добав\w*|выгруз\w*)\b",re.I)
_ENTITY = re.compile(r"\b(?:ооо|ао|пао|ип|зао|инн|огрн|бик|нужно|соглашени\w*|приложени\w*|пункт\w*|раздел\w*|контракт\w*|договор\w*)\b",re.I)


@dataclass(frozen=True)
class Plan:
    query: str
    context: str | None = None
    mentions: tuple = ()
    route: str = "core"
    attempted: bool = False
    model: str | None = None


@contextmanager
def route(name, model=None):
    token = _ROUTE.set(name)
    model_token = _PLAN_MODEL.set(model)
    try:
        yield
    finally:
        _ROUTE.reset(token)
        _PLAN_MODEL.reset(model_token)


def mark(result):
    result.aiRoute = _ROUTE.get()
    if result.aiRoute=="local-intent":
        result.aiModel=_PLAN_MODEL.get()
    # Existing validated model operations remain independent: form selection,
    # text drafting, semantic excerpt selection. Make their origin visible.
    if result.method.startswith("Внешняя модель"):
        result.aiRoute="external-manual"
    elif result.aiRoute=="core" and ("Qwen" in result.method or result.method.startswith("Локальная модель")):
        result.aiRoute="local-model"
    if result.aiRoute=="local-model":
        if result.method==local_intent.METHOD:
            result.aiModel=local_intent.executed_model_name() or None
        elif "Qwen3-4B" in result.method:
            result.aiModel="Qwen3-4B"



def _eligible(data):
    return bool(data.automatic and not (data.task or data.proposal or data.formChoice)
                and not matching.creation(data.query)
                and workflow.classify(data.query) in {"", "search", None}
                and not _DANGER.search(data.query))


def _receipt(project, data):
    key = data.context or project.get("lastCommand", {}).get("context")
    # An explicit unknown receipt must NEVER fall through to broad lookup.
    if not key:
        return None
    saved = project.get("chatReceipts", {}).get(key, {})
    if not saved.get("repeat") and not saved.get("refs"):
        return None
    return key


def _context_candidate(data, project):
    q = data.query.strip()
    if not _READ_SHAPE.fullmatch(q) or _DANGER.search(q) or _ENTITY.search(q):
        return None
    if any(len(str(item.get("name","")))>2 and str(item["name"]).casefold() in q.casefold()
           for item in project.get("blocks",[])+project.get("docs",[]) if item.get("name")):
        return None
    # This is only an interpretation aid; conversation.resolve still checks
    # receipt signature, digest, source status, role and unique contract.
    return _receipt(project, data)


def plan(project, data, *, general_grounded=False):
    baseline = Plan(data.query, data.context)
    if not _eligible(data):
        return baseline
    # Explicit already-understood references, typed contract conditions and
    # known fast paths do not pay a model startup cost on an old CPU.
    if (conversation.requested(data.query) or conversation.contract_fact_context(project, data)
            or contract_terms.request(data.query) or context_tax.requested(data.query)
            or contract_clause.total_requested(data.query) or contract_clause.information_requested(data.query)):
        return baseline
    # The new general search path interprets the user's actual question against
    # retrieved evidence and the verified prior turn. Do not spend the only CPU
    # inference budget forcing a free query into a list of predefined topics.
    if general_grounded and project.get("localPlanner") and local_intent.available():
        return baseline
    prior = _context_candidate(data, project)
    # Restrict first-pass free-language model to genuinely unresolved queries.
    # The existing bounded model stages handle explicit correspondence/forms.
    if not prior and (data.context or not semantic_lookup.wants_model(data.query)):
        return baseline
    if not project.get("localPlanner") or not local_intent.available():
        return Plan(data.query, data.context, route="core-fallback")
    left = local_intent.remaining()
    if left is not None and left < 12:
        return Plan(data.query, data.context, route="core-fallback")
    if not prior:
        try:
            spans=local_intent.propose(data.query)
        except (ValueError,TypeError,TimeoutError,OSError):
            spans=[]
        return Plan(data.query,data.context,tuple(spans), "local-intent" if spans else "core-fallback", True,
                    local_intent.executed_model_name() if spans else None)
    saved=project["chatReceipts"][prior]
    topics={}
    if saved.get("repeat"):
        topics.update({k:v for k,v in CONTEXT_TOPICS.items() if k!="same_source"})
    if saved.get("refs") and len({r.get("doc") for r in saved["refs"]})==1:
        # New question within a prior native source: original query remains
        # intact, and only a fixed reference is added to its existing words.
        topics["same_source"]=CONTEXT_TOPICS["same_source"]
    if saved.get("contractAnchor") and saved.get("repeat"):
        topics.update(CONTRACT_TOPICS)
    if not topics:
        return baseline
    prompt = json.dumps({"query": data.query, "context": "previous answer has a revision-bound source receipt",
                         "topics": topics}, ensure_ascii=False)
    try:
        raw = local_intent.complete(prompt, SCHEMA, "chat_intent")
        value=load_model_json(raw.strip().removesuffix("[end of text]").strip())
    except (ValueError, TypeError, RecursionError, TimeoutError, OSError):
        value=None
    if not isinstance(value,dict) or set(value)!={"topic","mentions"}:
        return Plan(data.query, data.context, route="core-fallback")
    topic=value["topic"]
    if not isinstance(topic,str) or topic not in topics or value["mentions"] != []:
        return Plan(data.query, data.context, route="core-fallback")
    canonical=(data.query.rstrip(" ?.!")+" в этом документе?" if topic=="same_source" else topics[topic])
    if topic in CONTEXT_TOPICS:
        if not conversation.requested(canonical):
            return Plan(data.query,data.context,route="core-fallback")
        return Plan(canonical,prior,route="local-intent",attempted=True,model=local_intent.executed_model_name())
    # Verify the selected topic is *actually* supported by the contextual
    # parser before replacing the wording. No out-of-band action or ID.
    candidate=data.model_copy(update={"query":canonical,"context":prior})
    if not (conversation.contract_fact_context(project,candidate)
            or contract_terms.followup_request(canonical)
            or contract_terms.fragment_request(canonical)
            or context_tax.requested(canonical)):
        return Plan(data.query, data.context, route="core-fallback")
    return Plan(canonical, prior, route="local-intent", attempted=True,model=local_intent.executed_model_name())


def present(response, plan):
    """Language-model choice between intact server-composed answer variants.

    A model is never authorized to edit numbers, conditions, caveats, or source
    identifiers. Full answer and references remain available regardless of its
    choice. Skip a second call when the bounded interactive budget is low.
    """
    result=response.get("result",{})
    if plan.route!="local-intent" or result.get("kind")!="answer":
        return response
    summary=result.get("summary")
    answer=result.get("answer")
    if not summary or not answer or summary==answer or len(answer)>1100 or result.get("expanded"):
        return response
    if local_intent.remaining() is not None and local_intent.remaining()<18:
        return response
    prompt=json.dumps({"query":plan.query,"concise":summary,"complete":answer},ensure_ascii=False)
    try:
        raw=local_intent.complete(prompt,_RENDER_SCHEMA,"chat_presentation")
        parsed=load_model_json(raw.strip().removesuffix("[end of text]").strip())
    except (ValueError,TypeError,RecursionError,TimeoutError,OSError):
        return response
    if isinstance(parsed,dict) and set(parsed)=={"choice"} and parsed["choice"] in ("concise","complete"):
        result["aiRoute"]="local-intent+presentation"
        if parsed["choice"]=="complete":
            result["expanded"]=True
    return response
