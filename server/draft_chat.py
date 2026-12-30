"""Draft-only conversational completion. Never turn user input into database facts.

A reply is bound to the last result, project version, exact template/scope and
current artifact basis. A label must identify one physical field; ambiguous
values prompt clarification. Supplied values are assertions in a draft only.
"""
import copy
import re
import secrets
from .evidence import norm, acceptable
from .extraction import ALIASES

_LABELS={
    "Дата": ("дата","дату","дата документа","дату документа"),
    "Дата работ": ("дата работ","дату работ","дата выполнения","дата выполнения работ","дату выполнения работ"),
    "Номер": ("номер","номер документа","номер акта","номер письма","исходящий номер","исх номер"),
    "Исходящий номер": ("исходящий номер","номер письма","номер исходящего","исх номер","исх. номер","исх №","номер"),
    "Реквизиты организации": ("реквизиты организации","наши реквизиты","реквизиты отправителя","реквизиты компании"),
    "Обращение": ("обращение","приветствие","вступительное обращение"),
    "Подписант": ("подписант","подписанта","фио подписанта","генеральный директор","гендиректор","директор"),
    "Сумма": ("сумма","сумму","общая сумма","стоимость","цена"),
    "Объём": ("объем","объем работ","объём","количество"),
    "Единица": ("единица","единицу","единица измерения","ед изм"),
    "Работы": ("работы","вид работ","наименование работ"),
    "Материал": ("материал","материалы","марка материала"),
    "Адресат": ("адресат","адресата","кому"),
    "Тема": ("тема","тему","тема письма"),
    "Текст письма": ("текст письма","текст","содержание письма","текст обращения"),
    "ФИО": ("фио","ф.и.о.","фамилия имя отчество"),
    "Период": ("период","период работ","срок"),
}
_EDIT=re.compile(r"^(?:(?:пожалуйста|тогда|а|и)[, ]+){0,2}(?:добавь(?:те)?|дополни(?:те)?|заполни(?:те)?|впиши(?:те)?|укажи(?:те)?|поставь(?:те)?|замени(?:те)?|исправь(?:те)?|внеси(?:те)?)\s+",re.I)
_QUESTION=re.compile(r"^(?:а\s+|ну\s+)?(?:како[йеяю]|каков\w*|когда|сколько|кто|где|почему|как|что|найди|покажи|проверь)\b",re.I)
_BLOCK=re.compile(r"\b(?:удал\w*|отправ\w*|разошл\w*|подпиш\w*|утверд\w*|опублику\w*|оплати\w*)\b",re.I)
_DATE=re.compile(r"^\d{1,2}[./-]\d{1,2}[./-]\d{2,4}$|^\d{1,2}\s+[а-яё]+\s+\d{4}(?:\s*года?)?$",re.I)
_NUM=re.compile(r"^\s*\d[\d ,.]*\s*(?:[а-яёa-z₽%³²0-9./-]+)?\s*$",re.I)

def binding(order,template_id,revision,site,company):
    return [order["type"],order["query"],template_id,revision or "",site or "",company or ""]

def valid_value(value):
    return isinstance(value,str) and 0<len(value.strip())<=600 and acceptable(value) and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f<>]|⟦|⟧",value)

def field_entries(keys,fields,displayed,hints,manual):
    """Physical fields only; no internal core evidence keys unsupported by the form."""
    by_key={h.get("field"):h for h in hints or []}
    entries=[]
    for k in dict.fromkeys(keys):
        if k not in fields:continue
        h=by_key.get(k,{})
        label=str(h.get("label") or h.get("canonical") or k)
        label=" ".join(label.split())[:180]
        canonical=h.get("canonical") or k
        entries.append(dict(key=k,label=label,canonical=canonical,filled=bool((displayed.get(k) or {}).get("value")),manual=k in manual))
    counts={}
    for e in entries:
        counts[norm(e["label"])]=counts.get(norm(e["label"]),0)+1
    for i,e in enumerate(entries,1):
        e["number"]=i
        if counts[norm(e["label"])]>1:
            e["label"]+=f" (поле {i})"
    return entries

def _aliases(entry):
    key=entry["canonical"]
    values={norm(entry["label"]),norm(key),norm(entry["label"].split(" (поле ")[0])}
    values.update(norm(a) for a in _LABELS.get(key,()))
    values.update(norm(a) for a,k in ALIASES.items() if k==key)
    # The real mapping is the only authority; numbering disambiguates repeats.
    values.update({f"поле {entry['number']}",f"строка {entry['number']}"})
    return {v for v in values if v and len(v)<=180}

def parse(query,entries):
    """None = unrelated question. Otherwise assignments or a clarification."""
    raw=query.strip()
    if not raw:return None
    # A question or another requested document is not a draft edit.
    cue=_EDIT.match(raw)
    if not cue and (_QUESTION.match(raw) or "?" in raw):return None
    if re.match(r"^(?:составь|создай|подготовь|оформи|собери|напиши|сформируй)\b",raw,re.I):
        return None
    if _BLOCK.search(raw):return None
    text=raw[cue.end():] if cue else raw
    text=re.sub(r"^(?:в\s+(?:черновик|письмо|акт|документ)\s+|данные\s*[:—-]\s*)","",text,flags=re.I)
    available=[e for e in entries if not e["filled"] or e.get("manual")]
    if not available:return {"error":"В этом документе нет незаполненных полей. Для другого изменения укажите, что именно заменить."} if cue else None
    lookup={}
    for e in available:
        for alias in _aliases(e):
            lookup.setdefault(alias,[]).append(e)
    alternatives=sorted(lookup,key=len,reverse=True)
    # Values may contain punctuation, including an address. Split only if
    # another recognizable field starts after a separator or conjunction.
    pattern="|".join(re.escape(a).replace(r"\ ",r"\s+") for a in alternatives)
    rx=re.compile(r"(?:^|[;\n,]\s*|\s+и\s+)(?P<label>"+pattern+r")(?=\s|:|=|[—–-])\s*(?::|=|[—–-])?\s*",re.I)
    folded=text.replace("ё","е").replace("Ё","Е")
    matches=list(rx.finditer(folded))
    if not matches or (matches[0].start()!=0 and text[:matches[0].start()].strip()):
        # A bare date or amount is only safe if there is one compatible blank.
        if _DATE.fullmatch(text):
            options=[e for e in available if "дат" in norm(e["canonical"])]
        elif _NUM.fullmatch(text):
            options=[e for e in available if norm(e["canonical"]) in {"сумма","объем","номер","исходящий номер","аванс","цена за единицу"}]
        else:options=[]
        if len(options)==1 and valid_value(text):
            return {"values":{options[0]["key"]:text.strip()}}
        return {"error":"Укажите название поля и значение, например: «"+available[0]["label"]+": …»."} if cue or options else None
    result={}
    for i,m in enumerate(matches):
        alias=norm(m["label"])
        targets=lookup.get(alias,[])
        if len(targets)!=1:
            return {"error":"Уточните поле: "+", ".join(e["label"] for e in targets[:5])+"."}
        value=text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)].strip(" \t\r\n;,")
        if cue and re.search(r"замени|исправь",cue[0],re.I):
            value=re.sub(r"^на\s+","",value,flags=re.I)
        if not valid_value(value):
            return {"error":"Укажите значение для поля «"+targets[0]["label"]+"»."}
        k=targets[0]["key"]
        if k in result:return {"error":"Поле указано дважды: "+targets[0]["label"]+"."}
        result[k]=value
    return {"values":result} if result else None

def prepare(p,cmd,query):
    if not cmd.chatOutput or cmd.task or cmd.proposal or cmd.formChoice:return None
    last=p.get("lastCommand",{})
    anchor=last.get("draftReply")
    if not anchor:
        return None
    if cmd.draftContext and cmd.draftContext!=anchor.get("token"):
        return {"stale":True} if _EDIT.match(query) else None
    plan=parse(query,anchor.get("fields",[]))
    if plan is None:return None
    return {**plan,"anchor":anchor,"lastVersion":last.get("version")}

def attach(p,view,result,enabled):
    """Publish a fresh opaque receipt and precise artifact revision."""
    if not enabled or not result.draft:return
    from .orchestrator import assemble
    saved=next((d for d in view["drafts"] if d["id"]==result.draft),None)
    if not saved:return
    draft=assemble(view,saved)
    result.artifactSha=draft["artifact"].get("sha256") or None
    if draft.get("blocked") and not draft.get("chatFields"):
        return
    token=secrets.token_hex(16)
    result.draftContext=token
    p["lastCommand"]["draftReply"]=dict(token=token,draft=saved["id"],basis=draft["basis"],fields=draft.get("chatFields",[]))

def reply(con,p,view,cmd,plan):
    from . import artifacts, letter_drafting, correspondence
    from .orchestrator import assemble
    from .workflow import Result
    def clarify(message,draft=None):
        return Result(kind="draft" if draft else "clarify",intent="draft_fill",draft=draft,
                      answer=message,method="Черновик · данные пользователя")
    anchor=plan.get("anchor",{})
    current=p.get("lastCommand",{})
    if plan.get("stale") or current.get("draftReply")!=anchor or plan.get("lastVersion")!=p["version"]:
        return clarify("Черновик или проект изменился. Повторите поручение и уточните данные.")
    saved=next((d for d in view["drafts"] if d["id"]==anchor.get("draft")),None)
    if not saved:return clarify("Черновик больше недоступен.")
    before=assemble(view,saved)
    if before["basis"]!=anchor.get("basis") or saved.get("paused"):
        return clarify("Редакция или основания черновика изменились. Повторите исходное поручение.")
    if "error" in plan:return clarify(plan["error"],saved["id"])
    allowed={e["key"]:e for e in before.get("chatFields",[]) if not e["filled"] or e.get("manual")}
    values=plan.get("values",{})
    if not values or not values.keys()<=allowed.keys() or not all(valid_value(v) for v in values.values()):
        return clarify("Уточните незаполненное поле и значение.",saved["id"])
    previous=copy.deepcopy(saved)
    con.execute("SAVEPOINT chat_fill")
    try:
        manual=dict(saved.get("manualFields",{})) if saved.get("manualBinding")==before.get("chatBinding") else {}
        body=values.get("Текст письма") if saved["type"]=="correspondence" else None
        if body is not None:
            saved["correspondenceText"]=correspondence.text(body)
            if saved.get("autoDraft"):
                saved["autoDraft"]=dict(saved["autoDraft"],textDigest=letter_drafting.digest(body),edited=True,omittedTerms=[])
        manual.update({k:v for k,v in values.items() if not (k=="Текст письма" and body is not None)})
        saved["manualBinding"]=before["chatBinding"]
        saved["manualFields"]=manual
        saved["partial"]=True
        artifacts.event(saved,"Данные пользователя","Заполнено полей: "+str(len(values))+". Только в этом черновике; не подтверждение фактов.")
        after=artifacts.ensure(con,view,saved)
        if not after["artifact"] or any(not after["fields"].get(k) or after["fields"][k]["value"]!=v for k,v in values.items()):
            raise ValueError("Draft was not updated")
        view["activeTask"]=saved["id"]
    except Exception:
        con.execute("ROLLBACK TO chat_fill")
        con.execute("RELEASE chat_fill")
        saved.clear();saved.update(previous)
        return clarify("Не удалось вставить данные в выбранные поля. Предыдущая редакция сохранена. Уточните название поля или значение.",saved["id"])
    con.execute("RELEASE chat_fill")
    return clarify("Документ обновлён. Заполнено полей: "+str(len(values))+".",saved["id"])

