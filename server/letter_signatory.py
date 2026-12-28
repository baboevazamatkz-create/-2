"""Printed executive label from current own organization sources, not authority to sign."""
import re

from . import correspondence, letter_addressee, letter_pending_executive, party_names
from .evidence import current_document, norm

NAME=re.compile(r"(?i)^[а-яё][а-яё-]{1,45}(?:\s+(?:[а-яё][а-яё-]{1,45}|[а-яё]\.[а-яё]?\.*)){1,3}$")


def _people(graph,identity,position,scope,explicit_org):
    options=[]
    for row in graph.rows("card","authority"):
        doc=row.doc
        if (doc.get("shared") or doc.get("ocr") or doc["status"]!="confirmed"
                or not scope(doc)
                or not current_document(graph.p["id"],doc) or not row.valid()):
            continue
        # Only explicitly current appointments or current reviewed cards.
        if doc["kind"]=="authority" and (not row.one("Приказ") or not row.valid(explicit=True)):
            continue
        org=[f for k in sorted(letter_addressee.ROLES) for f in row.get(k)]
        if org and any(not f.get("original") or f.get("confidence")!="text"
                       or not party_names.equal_identity(f["value"],identity) for f in org):
            continue
        if explicit_org and not org:
            continue
        people=row.get("ФИО")+row.get("Подписант")
        if not people or any(not f.get("original") or f.get("confidence")!="text"
                             or not NAME.fullmatch(f["value"]) for f in people):
            continue
        if len({norm(f["value"]) for f in people})!=1:
            continue
        roles=row.get("Должность")
        refs={l["ref"]:l["text"] for l in doc.get("lines",[])}
        explicit_role=[f for f in people if re.fullmatch(
            re.escape(position)+r"\s*[:=|]\s*"+re.escape(f["value"]),refs.get(f["ref"],""),re.I)]
        if (roles and len({norm(f["value"]) for f in roles})==1
                and norm(roles[0]["value"])==norm(position)
                and all(f.get("original") and f.get("confidence")=="text" for f in roles)):
            role_evidence=roles
        elif not roles and explicit_role:
            role_evidence=explicit_role
        else:
            continue
        person=people[0]
        # Source value remains literal; display has a separately proved title.
        options.append((dict(person,sourceDigest=doc["digest"]),org+role_evidence))
    if not options:
        return {}
    if len({norm(v["value"]) for v,_ in options})!=1:
        return {"ambiguous":True}
    person,evidence=options[0]
    return {"person":person,"evidence":evidence}


def executive(graph,template,*,allow_pending=True):
    own,_=letter_addressee.own_identity(graph,template)
    if graph.blocked or graph.conflicts:
        return {}
    result=_people(graph,own,"Генеральный директор",lambda doc: correspondence.own_scope_document(graph,doc),
                   explicit_org=not graph.p.get("own")) if own else {}
    if result.get("ambiguous"):
        return {"warning":"Руководитель не определён: текущие сведения о генеральном директоре расходятся."}
    if not result:
        return letter_pending_executive.resolve(graph,template) if allow_pending else {}
    person=result["person"]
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
    return _people(graph,company,position,scope,explicit_org=True)
