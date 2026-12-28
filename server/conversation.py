"""Read-only, revision-bound references to previously returned native sources.

Never rewrite or concatenate the user's instructions with previous chat text.
Only a server-minted receipt can identify the source of a contextual question.
"""
import re
import secrets
from . import matching, knowledge, organizations, shared_library, workflow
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


def requested(query):
    text = norm(query)
    return bool(ORDINAL_REF.search(text) or DEICTIC.search(text) or PRONOUN.search(text))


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
    # Reject mixed/unconfirmed/shared sources as a whole; never re-number
    # the references shown in the original answer.
    if result.kind not in {"answer", "clarify"} or not result.sources or len(result.sources) > 40 or graph.blocked:
        return
    signature = scope_signature(con, owner, p, graph.site, graph.company)
    if not signature:
        return
    docs = {d["id"]:d for d in graph.docs if eligible(graph,d)}
    refs, seen = [], set()
    for source in result.sources:
        key = (source.get("doc"),source.get("ref"))
        if key in seen:
            continue
        d = docs.get(key[0])
        if not d or source.get("provisional") or source.get("revision") != d["revision"] or source.get("version") != d["version"] or not isinstance(key[1],str):
            return
        seen.add(key)
        refs.append(dict(doc=d["id"],ref=key[1],revision=d["revision"],version=d["version"],
                         digest=d["digest"],blocks=sorted(d["blocks"])))
    receipt = secrets.token_hex(16)
    history = p.setdefault("chatReceipts", {})
    history[receipt] = dict(site=graph.site, company=graph.company, signature=signature, refs=refs)
    for old in list(history)[:-MAX_RECEIPTS]:
        del history[old]
    result.context = receipt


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


def resolve(con, owner, p, view, cmd):
    text = norm(cmd.query)
    if workflow.classify(text) == "restricted" or ACTION.search(text) or matching.creation(text) or cmd.task or cmd.proposal or cmd.formChoice:
        return clarify("Уточнение ссылки на источник доступно только для чтения. Для нового поручения укажите источник и действие явно."), None
    saved = p.get("chatReceipts", {}).get(cmd.context or "")
    if not saved:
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
