"""Optional local-model hint for a server-minted ambiguous field map.

The model receives a sanitised printed label and a bounded list of candidate
meanings, never original form values. A returned option is read-only, not a
mapping approval, source grant, identity, or authority to insert a fact.
"""
import json
from hashlib import sha256

from fastapi import APIRouter, Request
from pydantic import Field

from . import local_intent, orchestrator, shared_library
from .projects import Model, find, require
from .storage import Owner, database, identity, project

router=APIRouter()
METHOD="Локальная Qwen · подсказка смысла поля, без подтверждения"


class HintRequest(Model):
    version:int=Field(ge=0)
    field:str=Field(min_length=1,max_length=100)


def validate(hint, raw):
    if not isinstance(raw,str) or len(raw.encode("utf-8"))>4096:
        return None
    def unique(pairs):
        result={}
        for k,v in pairs:
            if k in result:
                raise ValueError("duplicate key")
            result[k]=v
        return result
    try:
        data=json.loads(raw.strip().removesuffix("[end of text]").strip(),object_pairs_hook=unique)
    except (ValueError,RecursionError):
        return None
    if not isinstance(data,dict) or set(data)!={"choice"} or not isinstance(data["choice"],str):
        return None
    return next((c for c in hint["choices"] if c["id"]==data["choice"]),None)


def propose(hint):
    choices=hint["choices"]
    if not 2<=len(choices)<=15:
        return None
    ids=[c["id"] for c in choices]
    schema={"type":"object","properties":{"choice":{"type":"string","enum":["",*ids]}},
            "required":["choice"],"additionalProperties":False}
    payload=json.dumps({"label":hint["label"],"choices":choices},ensure_ascii=False)
    raw=local_intent.complete(payload,schema,mode="field_hints")
    return validate(hint,raw)


def snapshot(con,owner,pid,key,data):
    p=project(con,owner,pid)
    require(p["version"]==data.version,"Проект изменился. Откройте поручение заново.",409)
    require(p.get("localPlanner") and local_intent.available(),
            "Для подсказки включите установленную локальную модель в этом проекте.",409)
    view=shared_library.project_view(con,owner,p)
    order=find(view["drafts"],key)
    draft=orchestrator.assemble(view,order)
    require(draft.get("layoutOnly") and not draft["blocked"] and not order.get("paused"),
            "Подсказка доступна только в действующем черновике производной формы.",409)
    hint=next((h for h in draft.get("formFieldMap",[]) if h["field"]==data.field),None)
    require(hint and 2<=len(hint["choices"])<=15 and hint["confidence"]=="manual",
            "Нет неоднозначного поля с проверяемыми вариантами.",409)
    source=find(view["docs"],draft["activeTemplate"])
    # Compare the exact authorised form/draft context again after inference.
    fingerprint=sha256(json.dumps([p["version"],order,source["id"],source["revision"],
                                  source["digest"],view.get("sharedContext",[]),hint],
                                ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return hint,fingerprint


@router.post("/api/p/{pid}/orders/{key}/form-field-suggestion")
def suggestion(pid:str,key:str,data:HintRequest,owner:Owner,request:Request):
    authorization=request.headers.get("authorization","")
    require(identity(authorization)==owner,"Войдите в аккаунт",401)
    with database() as con:
        con.execute("BEGIN")
        hint,before=snapshot(con,owner,pid,key,data)
    selected=propose(hint)
    require(identity(authorization)==owner,"Войдите в аккаунт",401)
    with database() as con:
        con.execute("BEGIN")
        current,after=snapshot(con,owner,pid,key,data)
        require(current==hint and before==after,
                "Форма или основания изменились. Запросите подсказку заново.",409)
    require(identity(authorization)==owner,"Войдите в аккаунт",401)
    return {"field":data.field,"suggestion":selected,"method":METHOD,"version":data.version,
            "applied":False}
