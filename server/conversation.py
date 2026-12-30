"""Read-only, revision-bound references to previously returned native sources.

Never rewrite or concatenate the user's instructions with previous chat text.
Only a server-minted receipt can identify the source of a contextual question.
"""
import re
import secrets
import hashlib
import json
from fastapi import HTTPException
from . import context_tax, contract_clause, contract_terms, matching, knowledge, organizations, shared_library, workflow
from .documents import FORMS, MANUAL_REFERENCE
from .evidence import Evidence, current_document, indexed_records, norm, referenced_scope, ref

METHOD = "Уточнение по ранее указанному источнику"
MAX_RECEIPTS = 24
MAX_TXT = 2 * 1024 * 1024
ORDINAL = r"(перв(?:ый|ому|ом|ого)|втор(?:ой|ому|ом|ого)|трет(?:ий|ьему|ьем|ьего)|четверт(?:ый|ому|ом|ого)|пят(?:ый|ому|ом|ого)|[1-9](?:-му|-м|-й)?)"
ORDINAL_REF = re.compile(rf"\b{ORDINAL}\s+источник\w*\b")
DEICTIC = re.compile(r"\b(?:эт(?:от|ому|ом|ого|им|ой)|т(?:от|ому|ом|ого|им)|вышеуказанн\w*)\s+(договор\w*|документ\w*|источник\w*)\b")
PRONOUN = re.compile(r"\b(?:по нему|в нем|из него|о нем)\b")
ACTION = re.compile(r"\b(?:состав\w*|созда\w*|отправ\w*|подпиш\w*|удал\w*|подготов\w*|измен\w*|скача\w*|выгруз\w*|прикреп\w*|подтвер\w*|выполн\w*)\b")


# Standalone continuations only: never concatenate arbitrary prior instructions.
_REPEAT = re.compile(r"^(?:ну\s+)?(?:ч[её]\s+там|что\s+там|ч[её]|что\s+в\s+итоге|итог|повтори(?:те)?(?:\s+ответ)?|и\s+что|ну\s+и|так\s+что|ответь(?:те)?(?:\s+на\s+вопрос)?|как\s+там)[?.!, ]*$", re.I)
_DETAILS = re.compile(r"^(?:а\s+)?(?:подробнее|подробней|поясни(?:те)?|уточни(?:те)?|источники|покажи(?:те)?\s+источники|откуда\s+это|обоснуй(?:те)?|покажи(?:те)?\s+подробности|дай(?:те)?\s+подробности)[?.!, ]*$", re.I)


def continuation(query):
    text = re.sub(r"[,!?]+", " ", norm(query)).strip()
    if _DETAILS.fullmatch(text):
        return "details"
    if _REPEAT.fullmatch(text):
        return "repeat"
    return ""


def requested(query):
    text = norm(query)
    return bool(continuation(text) or context_tax.requested(text) or contract_terms.followup_request(query) or contract_terms.fragment_request(query) or ORDINAL_REF.search(text) or DEICTIC.search(text) or PRONOUN.search(text))


def present(result):
    """Keep the complete answer; expose a short first read as presentation only."""
    answer = result.answer.strip()
    # A completeness audit is itself a requested checklist, not a single
    # fact. Cutting the first lines can hide missing mandatory positions.
    if result.intent == "checklist" or result.summary:
        return
    if result.kind not in {"answer", "clarify"} or (len(answer)<=280 and not answer.startswith("В договоре указана цена:")):
        return
    # Contract totals are followed by literal source rows; convey the tax
    # condition without reproducing those rows or calculating an unstated sum.
    first = answer.split("\n", 1)[0]
    if first.startswith("В договоре указана цена:"):
        text = " ".join(str(s.get("text", "")) for s in result.sources)
        tax = re.search(r"(?i)\b(?:без\s+(?:уч[её]та\s+)?ндс|(?:включая|с\s+уч[её]том|в\s+том\s+числе)\s+ндс|ндс\s+(?:начисляется|исчисляется|уплачивается|входит|не\s+включ[её]н))\b", text)
        summary = first.replace(" Условие о НДС приведено в цитате; итог с НДС отдельно не рассчитан.", "").replace(" По распознанному тексту; обязательно сверьте оригинал.", "")
        if tax:
            summary = summary + " " + tax.group(0) + "."
        elif "НДС" in first:
            summary = first
    elif answer.startswith("Стороны прямо указаны"):
        summary = "\n".join(answer.splitlines()[:3])
        if any(s.get("partialRead") for s in result.sources):
            summary += "\nДоговор прочитан не полностью; это стороны из видимой преамбулы."
    else:
        # Generic long readouts: show the leading readable passage and a
        # clearly expandable complete answer, never an invented paraphrase.
        head = answer.split("\n\n", 1)[0]
        if len(head) > 270:
            cut = head.rfind(" ", 180, 270)
            if cut < 0:
                cut = 270
            head = head[:cut].rstrip(" ,;:") + "…"
        summary = head
    if any(s.get("provisional") for s in result.sources) and not re.search(r"(?i)распознан|не проверен|сверьте", summary):
        summary += "\nПо распознанному тексту."
    if "Внимание:" in answer and "Внимание:" not in summary and not any(s.get("provisional") for s in result.sources):
        summary += "\nЕсть предупреждения к источникам."
    if summary != answer:
        result.summary = summary


def repeat_signature(con, owner, p, view):
    # Any change in the accessible source set, graph or bindings requires a
    # fresh question. Versions of the chat itself are intentionally excluded.
    metadata = {
        "blocks": view["blocks"], "links": view["links"], "own": p.get("own"),
        "bindings": organizations.bindings(con, owner, p["id"]),
        "docs": [{k: d.get(k) for k in ("id", "revision", "version", "digest", "status", "blocks", "scope", "kind", "shared")}
                 for d in view["docs"]],
    }
    if view.get("blockRegister"):
        metadata["blockRegisters"] = {k:v.get("revision") for k,v in view["blockRegister"].items()}
    return hashlib.sha256(json.dumps(metadata, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def repeat_receipt(con, owner, p, graph, result):
    docs = {d["id"]:d for d in graph.p["docs"]}
    if any(d.get("shared") for d in docs.values()):
        return None
    seen = set()
    for source in result.sources:
        d = docs.get(source.get("doc"))
        status = source.get("sourceStatus", "review" if source.get("provisional") else "confirmed")
        if (not d or d.get("status") != status or d["status"] not in ("review", "confirmed")
                or source.get("revision") != d["revision"] or source.get("version") != d["version"]
                or not current_document(p["id"], d)):
            return None
        if d["id"] not in seen:
            try:
                shared_library.source_bytes(con, graph.p, d)
            except HTTPException:
                return None
            seen.add(d["id"])
    # No historical draft/suggestion/action is stored for replay.
    return dict(signature=repeat_signature(con,owner,p,graph.p),site=graph.site,company=graph.company,
                result=dict(kind=result.kind,intent=result.intent,answer=result.answer,
                            summary=result.summary,sources=result.sources,method=result.method))


def replay(con, owner, p, view, cmd):
    receipt = cmd.context or p.get("lastCommand", {}).get("context")
    saved = p.get("chatReceipts", {}).get(receipt or "", {}).get("repeat")
    if not saved:
        return clarify("Какой вопрос повторить? Уточните его, пожалуйста."), None
    if saved["signature"] != repeat_signature(con,owner,p,view):
        return clarify("Источники или проект изменились. Повторите исходный вопрос."), None
    result = workflow.Result(**saved["result"])
    # Original content and source status are rechecked, including pending OCR.
    graph=Evidence(view,"",saved.get("site"),saved.get("company"))
    if graph.blocked or not repeat_receipt(con,owner,p,graph,result):
        return clarify("Прежний источник изменился или недоступен. Повторите исходный вопрос."), None
    result.context = receipt
    result.expanded = continuation(cmd.query) == "details"
    return result, None


def clarify(answer):
    return workflow.Result(kind="clarify", intent="search", answer=answer, method=METHOD)


def eligible(graph, doc):
    return (not doc.get("shared") and doc["status"] == "confirmed"
            and doc["kind"] not in FORMS | {"archive"}
            and current_document(graph.p["id"], doc))


def scope_signature(con, owner, p, site, company):
    """Detect changed association, role, identity and stable organization binding."""
    blocks = {b["id"]: b for b in p["blocks"]}
    if not site or not company or site not in blocks or company not in blocks:
        return None
    cards = [{k: blocks[i].get(k) for k in ("id", "name", "type", "kind")} for i in (site, company)]
    edges = sorted((e["from"],e["to"],e["relation"]) for e in p["links"]
                   if {e["from"],e["to"]} & {site, company})
    bound = organizations.bindings(con, owner, p["id"])
    return dict(cards=cards, edges=[list(e) for e in edges],
                bindings=[b for b in bound if b["block"] == company])


def mint(con, owner, p, graph, result):
    # Repeat is a read-only rendering of the last answer at exact source revisions.
    # The older document-level reference path remains confirmed-only.
    if result.kind not in {"answer", "clarify"} or not result.sources or len(result.sources)>40 or graph.blocked:
        return
    repeat = repeat_receipt(con,owner,p,graph,result)
    signature = scope_signature(con, owner, p, graph.site, graph.company)
    docs = {d["id"]:d for d in graph.docs if eligible(graph,d)}
    refs, seen = [], set()
    for source in result.sources:
        key=(source.get("doc"),source.get("ref"))
        if key in seen:
            continue
        d=docs.get(key[0])
        if not signature or not d or source.get("provisional") or source.get("revision")!=d["revision"] or source.get("version")!=d["version"] or not isinstance(key[1],str):
            refs=[]
            break
        seen.add(key)
        refs.append(dict(doc=d["id"],ref=key[1],revision=d["revision"],version=d["version"],
                         digest=d["digest"],blocks=sorted(d["blocks"])))
    if not refs and not repeat:
        return
    # A tax question may chain from a verified prior price clarification.
    # The original, narrow query and exact source rows are server-only state.
    anchor = getattr(graph, "tax_anchor", None)
    if (not anchor and repeat and contract_clause.total_requested(graph.query)
            and result.answer.startswith(("В договоре указана цена:","В прочитанном положении договора указана цена:"))):
        selected=getattr(graph,"selected_contract",None)
        fresh = contract_clause.total_readout(graph,selected_doc=selected) or contract_clause.partial_total_readout(graph,selected_doc=selected)
        if fresh and fresh[1] == result.sources:
            anchor = dict(query=graph.query, sources=fresh[1],selectedDoc=selected)
    receipt=secrets.token_hex(16)
    history=p.setdefault("chatReceipts",{})
    typed_term=contract_terms.request(graph.query)
    term_topic=(typed_term or {}).get("topic")
    is_time=term_topic in {"start","end","duration","execution","general","payment","validity","notice","guarantee","guarantee_validity","warranty","obligation_deadline"}
    history[receipt]=dict(site=graph.site,company=graph.company,signature=signature,refs=refs,repeat=repeat,query=graph.query,
                          **({"taxAnchor": anchor} if anchor else {}),
                          termAnchor=bool(repeat and (getattr(graph,"term_request",False) or is_time)),
                          contractAnchor=bool(repeat and len({s.get("doc") for s in result.sources})==1 and all(s.get("kind") in contract_clause.KINDS for s in result.sources)))
    for old in list(history)[:-MAX_RECEIPTS]:
        del history[old]
    result.context=receipt


def source_index(token):
    if token[0].isdigit():
        return int(token[0])-1
    return next((i for i,s in enumerate(("перв","втор","трет","четверт","пят")) if token.startswith(s)), -1)


def topic_roots(text):
    text = PRONOUN.sub(" ", ORDINAL_REF.sub(" ", DEICTIC.sub(" ", text)))
    stop = {"а","и","в","на","по","из","у","о","про","для","какой","какая","какие","какое","каков",
            "что","где","когда","уточни","покажи","расскажи","найди","скажи","еще","именно",
            "пожалуйста","подробнее","подробней","ли","там","есть"}
    return {w[:5] for w in re.findall(r"[а-яa-z0-9-]+", text) if len(w)>=3 and w not in stop}


def raw_candidates(con, p, d, roots, location):
    # Only raw TXT in this first slice. No OCR guess, normalized PDF text,
    # hidden Word run or manually edited value can be called a quotation.
    if not d["name"].lower().endswith(".txt") or d["size"] > MAX_TXT or d.get("warnings"):
        return []
    raw = shared_library.source_bytes(con,p,d)
    try:
        original = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            original = raw.decode("cp1251")
        except UnicodeDecodeError:
            return []
    output=[]
    for line in d["lines"]:
        value, loc = line["text"],line["ref"]
        if (not 3 <= len(value) <= 500 or value not in original
                or knowledge.mask(value) != value or loc in d.get("uncertain",[])
                or loc.endswith(MANUAL_REFERENCE)):
            continue
        if roots and all(r in norm(value) for r in roots) or not roots and loc == location:
            output.append(dict(ref(d,loc),text=value))
        if len(output)>5:
            break
    return output


def resolve_tax(con, owner, p, view, cmd, mode):
    receipt = cmd.context or p.get("lastCommand", {}).get("context")
    saved = p.get("chatReceipts", {}).get(receipt or "", {})
    anchor, repeat = saved.get("taxAnchor"), saved.get("repeat")
    if not repeat or not (anchor or saved.get("contractAnchor")):
        return clarify("В предыдущем ответе нет однозначного положения о цене для проверки НДС. Уточните нужный договор."), None
    if repeat["signature"] != repeat_signature(con, owner, p, view):
        return clarify("Источники или проект изменились. Повторите исходный вопрос о цене договора."), None
    query=anchor["query"] if anchor else "Какая общая цена по договору?"
    graph = Evidence(view, query, saved["site"], saved["company"])
    previous = workflow.Result(**repeat["result"])
    if graph.blocked or not repeat_receipt(con, owner, p, graph, previous):
        return clarify("Прежний источник изменился или недоступен. Повторите исходный вопрос."), None
    # Short tax follow-ups can also switch from any exact, revision-bound
    # contract fact (e.g. deadline or parties), not only the price answer.
    selected=anchor.get("selectedDoc") if anchor else None
    if not anchor:
        docs={d["id"] for d in graph.docs+graph.pending if d["kind"] in contract_clause.KINDS}
        used={r.get("doc") for r in previous.sources}
        if len(used)!=1 or not used<=docs:
            return clarify("Уточните нужный договор."),None
        selected=next(iter(used))
    fresh = contract_clause.total_readout(graph,selected_doc=selected) or contract_clause.partial_total_readout(graph,selected_doc=selected)
    if (not fresh or (anchor and fresh[1] != anchor["sources"])
            or (not anchor and {r.get("doc") for r in fresh[1]}!={selected})
            or not fresh[0].startswith(("В договоре указана цена:","В прочитанном положении договора указана цена:"))):
        return clarify("Прежнее положение о цене больше не подтверждается. Повторите исходный вопрос."), None
    if not anchor:
        anchor=dict(query=query,sources=fresh[1],selectedDoc=selected)
    partial=any(s.get("unresolvedPrice") for s in fresh[1])
    answer = ("Договор прочитан не полностью; итоговую сумму и НДС нельзя вычислять по неполной редакции."
              if partial and mode not in {"included","rate"} else context_tax.clarify(mode, fresh))
    if partial:
        answer+=" Это условие прочитанного пункта, не подтверждение актуальной цены."
    if any(s.get("provisional") for s in fresh[1]):
        answer += " По распознанному тексту; сверьте оригинал."
    graph.tax_anchor = anchor
    graph.term_request=False
    return workflow.Result(kind="clarify" if partial else "answer", intent="search", answer=answer, sources=fresh[1],
                           method=METHOD), graph


def contract_fact_subject(query):
    """Short context switches between factual fields, not arbitrary text."""
    if len(query)>100 or any(c in query for c in ";\n\r:«»"):
        return ""
    if contract_clause.signing_date_requested(query, implicit=True):
        return "Дата договора"
    if contract_terms.advance_amount_requested(query):
        return "Размер аванса по договору"
    text=norm(query).strip(" ?.! ,")
    text=re.sub(r"^(?:(?:а|ну|и|тогда|теперь|а потом)\b[, ]+){1,3}","",text)
    rules=(
        (r"(?:(?:какая|какова|какую)\s+)?(?:(?:общая|итоговая)\s+)?(?:цена|сумма|стоимость)(?:\s+какая)?|сколько\s+(?:он\s+)?стоит","Какая общая цена по договору?"),
        (r"(?:(?:какой|каков)\s+)?(?:его\s+)?номер(?:\s+какой)?","Номер договора"),
        (r"(?:(?:какая|какова)\s+)?(?:его\s+)?дата(?:\s+подписания)?(?:\s+какая)?","Дата договора"),
        (r"(?:кто\s+)?(?:стороны|участники|заказчик|подрядчик|субподрядчик|генподрядчик)(?:\s+кто)?","Стороны договора"),
        (r"(?:(?:какие|где)\s+)?реквизиты(?:\s+сторон)?","Реквизиты сторон договора"),
    )
    return next((canonical for pattern,canonical in rules if re.fullmatch(pattern,text)), "")


def contract_fact_context(p,cmd):
    if not contract_fact_subject(cmd.query) or cmd.task or cmd.proposal or cmd.formChoice:
        return False
    # A complete explicit contract question with no supplied context is a
    # fresh lookup. Do not silently bind it to a stale previous receipt
    # after uploading, deleting or editing a participant/source.
    if not cmd.context and (contract_terms.advance_amount_requested(cmd.query) or re.search(r"\b(?:договор\w*|контракт\w*)\b",norm(cmd.query))):
        return False
    receipt=cmd.context or p.get("lastCommand",{}).get("context")
    if not receipt:return False
    saved=p.get("chatReceipts",{}).get(receipt)
    if not saved:return bool(cmd.context)
    prior=saved.get("repeat") or {}
    used={r.get("doc") for r in prior.get("result",{}).get("sources",[])}
    contract_ids={d["id"] for d in p["docs"] if d["kind"] in contract_clause.KINDS}
    return bool(len(used)==1 and (used<=contract_ids or saved.get("contractAnchor")))


def resolve_contract_fact(con,owner,p,view,cmd):
    canonical=contract_fact_subject(cmd.query)
    receipt=cmd.context or p.get("lastCommand",{}).get("context")
    saved=p.get("chatReceipts",{}).get(receipt or "",{})
    repeat=saved.get("repeat")
    if not canonical or not repeat:
        return clarify("Прежний источник недоступен. Уточните документ."),None
    if repeat["signature"]!=repeat_signature(con,owner,p,view):
        return clarify("Источники или проект изменились. Повторите исходный вопрос."),None
    graph=Evidence(view,canonical,repeat.get("site"),repeat.get("company"))
    previous=workflow.Result(**repeat["result"])
    if graph.blocked or not repeat_receipt(con,owner,p,graph,previous):
        return clarify("Прежний источник изменился или недоступен. Уточните договор."),None
    docs={d["id"]:d for d in graph.docs+graph.pending if d["kind"] in contract_clause.KINDS}
    used={s.get("doc") for s in previous.sources}
    if len(used)!=1 or not used<=docs.keys():
        return clarify("Не удалось определить единственный договор. Уточните источник."),None
    selected=next(iter(used))
    graph.selected_contract=selected
    # The source identity persists, but the last topic never dictates the
    # next one. A price/amount/identity question is not a deadline question.
    graph.term_request=False
    if contract_terms.advance_amount_requested(canonical):
        req=contract_terms.request(canonical)
        found=contract_terms.readout(graph,request_data=req,selected_doc=selected)
        if not found:return clarify("Размер аванса в выбранном договоре не найден."),None
        return workflow.Result(intent="search",method=METHOD,**found),graph
    if contract_clause.total_requested(canonical):
        found=contract_clause.total_readout(graph,selected_doc=selected) or contract_clause.partial_total_readout(graph,selected_doc=selected)
        if not found and len(docs)==1:
            # Existing confirmed-record reader is safe only with a unique
            # contract and if every returned source is that exact contract.
            fallback=workflow.search_result(con,graph,principal=None)
            if fallback.sources and {s.get("doc") for s in fallback.sources}=={selected}:
                return fallback,graph
    else:
        found=contract_clause.information_readout(graph,con,selected_doc=selected)
    if not found:
        # Keep the validated contract identity after a missing field,
        # without implying that its header proves the missing value.
        doc=docs[selected]
        from . import letter_addressee
        rows=[r for r in letter_addressee.top_rows(doc)[:10] if letter_addressee.CONTRACT_TITLE.match(r["text"].strip())][:1]
        sources=contract_terms._sources(doc,rows,unsafe=not contract_terms._complete(doc))
        return workflow.Result(kind="clarify",intent="search",method=METHOD,
            answer="Не удалось подтвердить это поле в выбранном договоре.",sources=sources),graph
    answer,sources=found
    if not sources or {s.get("doc") for s in sources}!={selected}:
        return clarify("Не удалось однозначно связать ответ с ранее выбранным договором."),None
    return workflow.Result(kind="clarify" if any(s.get("unresolvedPrice") or s.get("partialRead") for s in sources) else "answer",
                           intent="search",method=METHOD,answer=answer,sources=sources),graph


def resolve_contract_followup(con, owner, p, view, cmd, req, fragment=False):
    """Use the prior authorized contract, not the last free-text answer."""
    receipt = cmd.context or p.get("lastCommand", {}).get("context")
    if not receipt:
        if fragment:
            return clarify("Уточните, что именно нужно узнать об указанном предмете."),None
        graph=Evidence(view,cmd.query)
        found=contract_terms.readout(graph,request_data=req)
    else:
        saved=p.get("chatReceipts", {}).get(receipt, {})
        repeat=saved.get("repeat")
        if fragment and not saved.get("termAnchor"):
            return clarify("Уточните, что именно нужно узнать: срок, объём, стоимость или другое условие."),None
        if not repeat:
            return clarify("Не удалось определить прежний договор. Уточните его номер или название."),None
        if repeat["signature"] != repeat_signature(con,owner,p,view):
            return clarify("Источники или проект изменились. Повторите исходный вопрос."),None
        graph=Evidence(view,cmd.query,repeat.get("site"),repeat.get("company"))
        previous=workflow.Result(**repeat["result"])
        if graph.blocked or not repeat_receipt(con,owner,p,graph,previous):
            return clarify("Прежний источник изменился или недоступен. Уточните договор."),None
        docs={d["id"]:d for d in graph.docs+graph.pending if d["kind"] in contract_clause.KINDS}
        used={s.get("doc") for s in previous.sources}
        if len(used)!=1 or not used <= docs.keys():
            return clarify("В предыдущем ответе нет единственного договора. Уточните источник: договор или график."),None
        found=contract_terms.readout(graph,request_data=req,selected_doc=next(iter(used)))
    if not found:
        return clarify("Однозначное договорное условие не найдено. Уточните источник."),None
    graph.term_request=True
    return workflow.Result(intent="search",method=METHOD,**found),graph


def resolve(con, owner, p, view, cmd):
    text = norm(cmd.query)
    # The noun 'выполнения' is not an instruction to execute an action.
    # Only the strict, read-only term grammar can enter this special path.
    if (contract_fact_context(p,cmd) and workflow.classify(text)!="restricted"
            and not matching.creation(text) and not ACTION.search(text)):
        return resolve_contract_fact(con,owner,p,view,cmd)
    term = contract_terms.followup_request(cmd.query)
    fragment = contract_terms.fragment_request(cmd.query) if not term else None
    if (term or fragment) and workflow.classify(text) != "restricted" and not (cmd.task or cmd.proposal or cmd.formChoice):
        return resolve_contract_followup(con,owner,p,view,cmd,term or fragment,fragment=bool(fragment))
    if workflow.classify(text) == "restricted" or ACTION.search(text) or matching.creation(text) or cmd.task or cmd.proposal or cmd.formChoice:
        return clarify("Уточнение ссылки на источник доступно только для чтения. Для нового поручения укажите источник и действие явно."), None
    if contract_fact_context(p,cmd):
        return resolve_contract_fact(con,owner,p,view,cmd)
    if continuation(text):
        return replay(con,owner,p,view,cmd)
    if mode := context_tax.requested(text):
        return resolve_tax(con, owner, p, view, cmd, mode)
    saved = p.get("chatReceipts", {}).get(cmd.context or "")
    if not saved or not saved.get("refs"):
        return clarify("Не удалось определить прежний источник. Повторите исходный вопрос или уточните точное имя документа."), None
    site, company = saved["site"], saved["company"]
    if not referenced_scope(view["blocks"],text).matches({"block":site,"organization":company}):
        return clarify("В вопросе указан иной объект или организация. Уточните новый источник явно."), None
    if saved["signature"] != scope_signature(con,owner,p,site,company):
        return clarify("Связи объекта или организации прежнего источника изменились. Повторите исходный вопрос."), None
    graph=Evidence(view,"",site,company)
    if graph.blocked:
        return clarify("Связи объекта и организации прежнего источника изменились. Повторите исходный вопрос."), None
    docs={d["id"]:d for d in graph.docs if eligible(graph,d)}
    for item in saved["refs"]:
        doc=docs.get(item["doc"])
        if (not doc or doc["revision"]!=item["revision"] or doc["version"]!=item["version"]
                or doc["digest"]!=item["digest"] or sorted(doc["blocks"])!=item["blocks"]):
            return clarify("Прежний источник изменился или больше недоступен. Повторите исходный вопрос для актуальной редакции."), None
    ordinals,deictics,pronouns=list(ORDINAL_REF.finditer(text)),list(DEICTIC.finditer(text)),list(PRONOUN.finditer(text))
    if len(ordinals)+len(deictics)+len(pronouns)!=1:
        return clarify("Укажите один источник из предыдущего ответа."),None
    if ordinals:
        index=source_index(ordinals[0].group(1))
        if not 0<=index<len(saved["refs"]):
            return clarify("В предыдущем ответе нет источника с таким номером."),None
        selected=saved["refs"][index]
    else:
        candidates=saved["refs"]
        if deictics and deictics[0].group(1).startswith("договор"):
            candidates=[s for s in candidates if docs[s["doc"]]["kind"] in {"contract","subcontract","amendment"}]
        if len({s["doc"] for s in candidates})!=1:
            return clarify("В предыдущем ответе нет единственного подходящего документа. Укажите номер источника или точное имя файла."),None
        selected=candidates[0]
    doc=docs[selected["doc"]]
    if any(other["id"]!=doc["id"] and norm(other["name"]) in text for other in graph.docs):
        return clarify("В вопросе назван другой документ. Задайте новый вопрос с точным именем файла."),None
    roots=topic_roots(text)
    # A typed fact is returned only when it has confirmed original evidence.
    facts={}
    for record in indexed_records(view["id"],doc):
        if not record.valid():
            continue
        for values in record.facts.values():
            for fact in values:
                if not fact.get("original"):
                    continue
                if roots and all(r in norm(fact["key"]+" "+fact["value"]) for r in roots) or not roots and fact["ref"]==selected["ref"]:
                    facts[fact["id"]]=fact
    sources=list(facts.values()) or raw_candidates(con,view,doc,roots,selected["ref"])
    if not sources or len(sources)>5:
        return clarify(f"В выбранном документе «{doc['name']}» не удалось однозначно подтвердить ответ. Уточните вопрос или откройте исходный фрагмент."),None
    lines=[f"{s['key']}: {s['value']}" if "key" in s else f"«{s['text']}»" for s in sources]
    answer=(f"В выбранном источнике «{doc['name']}» (текущая редакция):\n"
            +"\n".join(lines)+"\nЭто только сведения найденного источника. Применимость и полноту условий нужно сверить с оригиналом и другими редакциями.")
    result=workflow.Result(kind="clarify" if len(sources)>1 or not facts else "answer",
          intent="search",method=METHOD,answer=answer,sources=sources)
    return result,graph
