"""Printed executive label from explicitly identified current organization sources.

An appointment or card can prove the printed name, never signing power.
Never substitute the signer of an old letter, contract or other appointment.
"""
import re

from . import correspondence, draft_visible_word, letter_addressee, letter_pending_executive, party_names
from .evidence import current_document, norm, ref

CARD_TITLE = re.compile(r"\bкарточка\s+(?:(?:своей|собственной)\s+)?(?:организации|предприятия|компании|юридического лица|заказчика|генподрядчика|подрядчика|субподрядчика|поставщика|застройщика|проектировщика|технического заказчика)\b", re.I)


def _original(f):
    return f.get("original") and f.get("confidence") == "text"


def _visible(doc, line):
    return (not doc["name"].casefold().endswith(".docx")
            or doc.get("provisional_visibility", {}).get("lines", {}).get(line["ref"])
            == draft_visible_word.proof_digest(line["text"]))


def _named_company(doc, identity):
    """Explicit generic identity rows in a native reviewed card.

    These are supporting source quotations, not manufactured confirmed facts.
    A conflicting/obscured identity row vetoes the candidate.
    """
    result = []
    for line in doc.get("lines", []):
        pair = draft_visible_word.card_pair(line["text"])
        if not pair or not draft_visible_word.card_identity_label(pair[1]):
            continue
        value = pair[2].strip()
        if (not party_names.exact_identity(value) or not party_names.equal_identity(value, identity)
                or not _visible(doc, line)):
            return None
        result.append(dict(**ref(doc, line["ref"]), key=pair[1], value=value,
                           sourceDigest=doc["digest"], original=True, confidence="text"))
    return result


def _card_source(doc):
    lines = doc.get("lines", [])
    return bool((CARD_TITLE.search(doc["name"])
                 or any(CARD_TITLE.fullmatch(l["text"].strip(" :.")) for l in lines))
                and not any(letter_pending_executive.BAD_SOURCE.search(l["text"]) for l in lines))


def _appointment(doc, row, position):
    """Only an explicit current appointment of this person into this role.

    A signer of an order about another employee is not the appointee.
    """
    if (not row.one("Приказ") or not row.valid(explicit=True)
            or norm(row.one("Статус")) not in {"действует","действующий","действующая","в силе","вступило в силу"}
            or not row.get("ФИО") or not row.get("Должность")
            or any(not _original(f) for k in ("Приказ", "Статус", "Действует с", "Действует до")
                   for f in row.get(k))):
        return False
    # A heading explicitly describes appointment to the requested position.
    # Do not parse freely phrased signatures or infer an appointment from a number.
    words = norm(position).split()
    if not words:
        return False
    stemmed = r"\s+".join(re.escape(w[:-2] if len(w) > 5 else w)+r"\w*" for w in words)
    heading = re.compile(r"^(?:приказ|решение)\s+(?:о\s+)?назначени\w*\s+(?:на\s+должность\s+)?" + stemmed + r"\b", re.I)
    return any(heading.match(norm(line["text"])) for line in doc["lines"][:12])


def _people(graph,identity,position,scope):
    options=[]
    for row in graph.rows("card","authority"):
        doc=row.doc
        if (doc.get("shared") or doc.get("ocr") or doc["status"]!="confirmed"
                or not scope(doc)
                or not current_document(graph.p["id"],doc) or not row.valid()):
            continue
        is_card = doc["kind"]=="card"
        if is_card and not _card_source(doc):
            continue
        if not is_card and not _appointment(doc,row,position):
            continue
        org=[f for k in sorted(letter_addressee.ROLES) for f in row.get(k)]
        if org and any(not _original(f) or not party_names.equal_identity(f["value"],identity) for f in org):
            continue
        named = _named_company(doc, identity)
        if named is None or not (org or named):
            # An arbitrary company-block attachment does not prove that the
            # named director belongs to the organization, even for reviewed cards.
            continue
        people=row.get("ФИО") + (row.get("Подписант") if is_card else [])
        if not people or any(not _original(f)
                             or not letter_pending_executive._person(f["value"]) for f in people):
            continue
        if len({norm(f["value"]) for f in people})!=1:
            continue
        roles=row.get("Должность")
        refs={l["ref"]:l for l in doc.get("lines",[])}
        explicit_role=[f for f in people if re.fullmatch(
            re.escape(position)+r"\s*[:=|]\s*"+re.escape(f["value"]),
            refs.get(f["ref"],{}).get("text",""),re.I)]
        if (roles and len({norm(f["value"]) for f in roles})==1
                and norm(roles[0]["value"])==norm(position)
                and all(_original(f) for f in roles)):
            role_evidence=roles
        elif is_card and not roles and explicit_role:
            role_evidence=explicit_role
        else:
            continue
        person=people[0]
        # Preserve current literal source and declared position. The source
        # row's validity evidence is included in the package.
        validity=[f for k in ("Приказ","Статус","Действует с","Действует до") for f in row.get(k)]
        options.append((dict(person,sourceDigest=doc["digest"]),org+named+role_evidence+validity))
    if not options:
        return {}
    if len({norm(v["value"]) for v,_ in options})!=1:
        return {"ambiguous":True}
    person,evidence=options[0]
    return {"person":person,"evidence":evidence}


def _unreviewed_competitor(graph,template,person):
    identity=letter_pending_executive.identity_context(graph,template)
    if not identity:
        return False
    for doc in graph.pending:
        if (doc["kind"]!="card" or not correspondence.own_scope_document(graph,doc)
                or not current_document(graph.p["id"],doc) or doc.get("shared")
                or doc.get("ocr") or not _card_source(doc)):
            continue
        proof=letter_pending_executive.card_proof(doc,doc["lines"],identity,
            visibility=doc.get("provisional_visibility",{}).get("lines",{}) if doc["name"].casefold().endswith(".docx") else None)
        if proof and norm(proof["person"])!=norm(person):
            return True
    return False


def executive(graph,template,*,allow_pending=True):
    own,_=letter_addressee.own_identity(graph,template)
    if graph.blocked or graph.conflicts:
        return {}
    result=_people(graph,own,"Генеральный директор",lambda doc: correspondence.own_scope_document(graph,doc)) if own else {}
    from .block_register import fact
    block=graph.blocks.get(graph.p.get('own'))
    registered=fact(graph.p,block,'Генеральный директор','Подписант') if block and own and party_names.equal_identity(block['name'],own) else None
    if registered:
        value={**registered,'value':'Генеральный директор · '+registered['value']}
        warning=("Имя руководителя взято из утверждённой карточки; другое значение имеется в документе."
                 if result.get('ambiguous') or (result and norm(result['person']['value'])!=norm(registered['value']))
                 or _unreviewed_competitor(graph,template,registered['value']) else '')
        return {'confirmed':value,'evidence':[registered],'warning':warning}
    if result.get("ambiguous"):
        return {"warning":"Руководитель не определён: текущие сведения о генеральном директоре расходятся."}
    if not result:
        pending=letter_pending_executive.resolve(graph,template) if allow_pending else {}
        return pending or {"warning":"Генеральный директор не определён. Добавьте и подтвердите актуальную карточку своей организации либо действующее решение/приказ о его назначении с ФИО и должностью. Старый подписант не перенесён."}
    person=result["person"]
    if _unreviewed_competitor(graph,template,person["value"]):
        return {"warning":"Руководитель не определён: новая непроверенная карточка содержит другое ФИО. Сверьте актуальную карточку."}
    value={**person,"key":"Подписант","value":"Генеральный директор · "+person["value"]}
    return {"confirmed":value,"evidence":result["evidence"],
            "warning":"Должность и имя генерального директора перенесены из текущего источника нашей организации. Подпись и полномочия подписания не подтверждены."}


def counterparty_person(graph,company,role,position):
    """An explicitly requested position, in an exact participant-bound card."""
    cards=[b["id"] for b in graph.blocks.values() if b["type"]=="organization"
           and b["kind"]==role and b["id"]!=graph.p.get("own") and party_names.equal_identity(company,b["name"])]
    if len(cards)!=1:
        return {}
    def scope(doc):
        attached={b for b in doc["blocks"] if graph.blocks.get(b,{}).get("type")=="organization"}
        return doc["scope"]=="organization" and attached==set(cards)
    return _people(graph,company,position,scope)
