"""Evidence-bound organization addressee for a draft letter, never a sender action."""
import re
from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from . import draft_suggestions, extraction, party_names, provisional
from .evidence import current_document, mentioned, norm, ref
from .documents import design_cover
from .projects import require

ROLES=set(party_names.ROLES.values())
CONTRACTS={"contract","subcontract"}
PAGE1=re.compile(r"^Стр\. 1(?: · [1-9]\d*)?$")
CONTRACT_TITLE=re.compile(r"^договор\b(?:\s+|$)",re.I)
REVIEW_LABEL="[НЕ ПРОВЕРЕНО]"
_PROOFS=OrderedDict()
_PROOF_LOCK=Lock()


def page1(doc):
    return [row for row in doc.get("lines",[]) if PAGE1.fullmatch(row.get("ref",""))][:65]


def top_rows(doc):
    return page1(doc) if doc["name"].lower().endswith(".pdf") else doc.get("lines",[])[:65]


def likely_contract(doc):
    return not design_cover(doc) and (
        any(CONTRACT_TITLE.match(row["text"].strip()) for row in top_rows(doc)[:12])
        or re.search(r"(?i)\bдоговор\b",doc["name"])
        or any(f["key"]=="Договор" for f in doc.get("facts",[]))
    )


def scoped(graph,doc):
    if doc.get("shared") or doc["scope"]!="project" or doc["kind"] not in CONTRACTS:
        return False
    if doc["status"] not in {"review","confirmed"} or not current_document(graph.p["id"],doc):
        return False
    # A graph with organization/knowledge cards but no physical site card
    # is still one project. Never read a root-only source in a multi-site
    # graph, nor treat the graph's legal participants as physical sites.
    from .mapped_fields import project_scope
    return project_scope(graph,doc) and (bool(graph.site) or doc.get("scopeExplicit",True))


def own_identity(graph,template):
    own=graph.blocks.get(graph.p.get("own"),{})
    if own.get("type")=="organization":
        return own["name"],own["kind"]
    if len(graph.blocks)==1 and template and template.get("derivedLayout"):
        brand=template.get("letterDerived",{}).get("brandIdentity")
        if brand and party_names.brand_pair(brand["full"]+" "+brand["short"]):
            return brand["short"],""
    return "",""


def company_value(value,role,graph):
    legal=party_names.legal_name(value)
    if legal:
        return legal[0]
    # A reviewed structured source can use a known organization card's
    # exact display name, without a legal-form abbreviation.
    cards=[b for b in graph.blocks.values() if b["type"]=="organization" and b["kind"]==role]
    if len(cards)==1 and norm(cards[0]["name"])==norm(value):
        return value
    # Known own card may have persisted under another project role; its
    # exact name is only eligible as the sender context, never a recipient.
    return ""


def _diagram_target(graph,parties,own_name,asked):
    """Resolve a project role through exact legal names in a bilateral contract.

    Construction role labels can differ from the formal roles in a subcontract.
    Require an explicit own block and a unique distinct requested participant;
    both legal identities must independently match the current contract.
    Never infer a company by role alone or replace the contract's formal role.
    """
    if graph is None or len(parties)!=2:
        return None
    own=graph.blocks.get(graph.p.get("own"),{})
    cards=[b for b in graph.blocks.values() if b["type"]=="organization" and b["kind"]==asked
           and b["id"]!=own.get("id")]
    if own.get("type")!="organization" or len(cards)!=1:
        return None
    a=party_names.card_identity(own["name"])
    b=party_names.card_identity(cards[0]["name"])
    if not a or not b or a==b or a!=party_names.card_identity(own_name):
        return None
    def legal_matches(p,value):
        names=p.get("companyAliases",[p["company"]])
        return any(party_names.exact_identity(n)==value for n in names)
    ours=[p for p in parties if legal_matches(p,a)]
    theirs=[p for p in parties if legal_matches(p,b)]
    if len(ours)!=1 or len(theirs)!=1 or ours[0] is theirs[0]:
        return None
    p=theirs[0]
    relative=asked=="Заказчик" and ours[0]["role"]=="Субподрядчик" and p["role"]=="Подрядчик"
    return p,relative


def target(parties,own_name,own_role,asked,*,strict=False,own_full="",graph=None):
    if strict and len(parties)!=2:
        return None
    own_card=(graph.blocks.get(graph.p.get("own"),{}) if graph is not None else {})
    explicit_card=(party_names.card_identity(own_name) if not strict and own_card.get("type")=="organization"
                   and own_card.get("name")==own_name else None)
    def same(p):
        aliases=p.get("companyAliases",[p["company"]])
        if strict:
            own_short=party_names.exact_identity(own_name)
            # If both forms are present on each independent source, require
            # both exact matches, not just one coincidentally shared alias.
            if own_full and p.get("fullCompany"):
                return bool(own_short and party_names.exact_identity(p["company"])==own_short
                            and party_names.exact_identity(p["fullCompany"])==party_names.exact_identity(own_full))
            return bool(own_short and any(party_names.exact_identity(value)==own_short for value in aliases))
        return any(party_names.equal_identity(value,own_name)
                   or (explicit_card and party_names.exact_identity(value)==explicit_card) for value in aliases)
    own=[p for p in parties if same(p)]
    if len(own)!=1:
        return None
    if own_role and own[0]["role"]!=own_role:
        # Example: project card "general contractor" can be the declared
        # subcontractor in an agreement with the project's customer.
        # Only a legal-name-correlated project mapping can bridge this.
        return _diagram_target(graph,parties,own_name,asked)
    other=[p for p in parties if not same(p)]
    direct=[p for p in other if p["role"]==asked]
    if len(direct)==1:
        return direct[0],False
    # The colloquial upstream "заказчик" in a subcontract is not silently
    # renamed in the source. Only one reciprocal formal contractor qualifies.
    if (not direct and len(parties)==2 and len(other)==1 and asked=="Заказчик"
            and own[0]["role"]=="Субподрядчик" and other[0]["role"]=="Подрядчик"):
        return other[0],True
    return _diagram_target(graph,parties,own_name,asked)


def _unique_parties(pairs,graph,*,strict=False):
    found={}
    for key,value,fact in pairs:
        if key not in ROLES:
            continue
        company=company_value(value,key,graph)
        if not company or strict and not party_names.exact_identity(value):
            # Do not ignore an unrecognized competing legal party.
            return []
        if key in found and not (party_names.exact_identity(found[key]["company"])==party_names.exact_identity(company) if strict else party_names.equal_identity(found[key]["company"],company)):
            return []
        found[key]={"role":key,"company":company,"fact":fact}
    return list(found.values())


def exact_requisites(doc,record,role):
    # Never take a generic INN/address/phone or another participant's
    # requisites. Only one original label that explicitly names this role.
    gen={"Заказчик":"заказчика","Подрядчик":"подрядчика","Генподрядчик":"генподрядчика",
         "Субподрядчик":"субподрядчика","Технический заказчик":"технического заказчика",
         "Застройщик":"застройщика","Проектировщик":"проектировщика","Поставщик":"поставщика"}.get(role)
    if not gen:
        return []
    refs={l["ref"]:l["text"] for l in doc.get("lines",[])}
    found=[]
    for f in record.get("Реквизиты"):
        if not f.get("original") or f.get("confidence")!="text":
            continue
        raw=refs.get(f["ref"],"")
        m=re.fullmatch(r"реквизиты\s+"+gen+r"\s*:\s*(.+)",raw,re.I)
        if (m and m[1]==f["value"] and 1<=len(f["value"])<=180
                and not re.search(r"@|https?://|\b(?:телефон|e-mail|директор|в лице|подписант|банк|бик|р/с|к/с|расч[её]тный сч[её]т|корреспондентский сч[её]т)\b|\d{20,}|\+\d",f["value"],re.I)):
            found.append(f)
    return found if len(found)==1 else []


def confirmed_party(graph,doc,own_name,own_role,asked,*,strict=False):
    if doc["status"]!="confirmed" or doc.get("ocr"):
        return None
    # A current substantive contract record must include a number and
    # the own organization, not merely a contract mentioned on a drawing.
    rows=[r for r in graph.rows(*CONTRACTS) if r.doc["id"]==doc["id"] and r.valid() and r.one("Договор")]
    if len(rows)!=1:
        return None
    row=rows[0]
    pairs=[(k,f["value"],f) for k in ROLES for f in row.get(k)]
    if not pairs or any(not f.get("original") or f.get("confidence")!="text" for _,_,f in pairs):
        return None
    parties=_unique_parties(pairs,graph,strict=strict)
    hit=target(parties,own_name,own_role,asked,strict=strict,graph=graph)
    if not hit:
        return None
    p,relative=hit
    details=exact_requisites(doc,row,p["role"])
    name=p["company"]
    value=name+(" · "+details[0]["value"] if details else "")
    f={**p["fact"],"key":"Адресат","value":value,"formalRole":p["role"],"relative":relative,
       "sourceDigest":doc["digest"]}
    own=[x["fact"] for x in parties if (party_names.exact_identity(x["company"])==party_names.exact_identity(own_name) if strict else party_names.equal_identity(x["company"],own_name))]
    return {"confirmed":f,"evidence":own+details,"number":row.one("Договор"),
            "contract":doc["id"],"company":name,"formalRole":p["role"],"relative":relative,"sourceRoleValue":p["fact"]["value"]}


def native_pending(graph,doc,own_name,own_role,asked,*,strict=False):
    if doc["status"]!="review" or not draft_suggestions.native(doc) or any(doc.get(k) for k in ("warnings","ocr","uncertain")):
        return None
    pairs=list(draft_suggestions.original_pairs(doc))
    nums={f["value"] for f in pairs if f["key"]=="Договор"}
    if len(nums)!=1:
        return None
    parties=_unique_parties([(f["key"],f["value"],f) for f in pairs],graph,strict=strict)
    hit=target(parties,own_name,own_role,asked,strict=strict,graph=graph)
    if not hit:
        return None
    p,relative=hit
    proof=[dict(**ref(doc,f["ref"]),key=f["key"],value=f["value"],sourceDigest=doc["digest"])
           for f in pairs if f["key"] in ROLES|{"Договор"}]
    candidate={**ref(doc,p["fact"]["ref"]),"key":"Адресат","value":p["company"],"formalRole":p["role"],
               "relative":relative,"sourceDigest":doc["digest"],"provisional":True,
               "proofKind":"native-pairs","proof":proof}
    return {"provisional":candidate,"number":next(iter(nums)),"contract":doc["id"],
            "formalRole":p["role"],"relative":relative}


def _declared_alias_matches(value, party):
    identity=party_names.exact_identity(value)
    if identity and tuple(identity) in {tuple(a) for a in party["aliasIdentities"]}:
        return True
    # A reviewed explicit full/short pair can use the differing aliases
    # from this very declaration. Both must match; do not teach a synonym.
    pair=party_names.FULL_PAIR.fullmatch(" ".join(value.split()))
    return bool(pair and party.get("fullCompany")
                and party_names.exact_identity(pair["full"])==party_names.exact_identity(party["fullCompany"])
                and party_names.exact_identity(pair["short"])==party_names.exact_identity(party["company"]))


def _reviewed_parties_consistent(doc, parties):
    """The raw OCR preamble cannot override an explicit human decision.

    Pending untouched extraction remains provisional. Any rejected or
    altered role (including a role renamed to a non-role field, or a manual
    role addition) invalidates the bilateral preliminary proof. Confirmed
    *original* role facts must agree with the exact declared legal aliases.
    Non-party decisions, such as a rejected amount, do not affect the pair.
    """
    from .documents import is_original_fact, original_key
    declared={p["role"]:p for p in parties}
    try:
        for i,f in enumerate(doc.get("facts",[])):
            key=f["key"]
            original=original_key(doc,i,f)
            if key not in ROLES and original not in ROLES:
                continue
            if f.get("state") not in {"pending","confirmed"} or not is_original_fact(doc,i,f):
                return False
            if f["state"]=="confirmed" and (key not in declared or
                    not _declared_alias_matches(f["value"],declared[key])):
                return False
    except (KeyError,TypeError,IndexError,AttributeError):
        return False
    return True


def pdf_preamble_gate(doc):
    """Identify two formal parties on the first physical page, with row hashes."""
    rows=page1(doc)
    coverage=doc.get("pdf_coverage") or {}
    if not rows:
        return None,"no-first-page-rows"
    if not doc.get("ocr"):
        return None,"no-raster-ocr"
    if coverage.get("completed",0)<1 or 1 in coverage.get("incomplete",[]):
        return None,"incomplete-first-page"
    if design_cover(doc):
        return None,"design-cover"
    if not any(CONTRACT_TITLE.match(r["text"].strip()) for r in rows[:12]):
        return None,"no-contract-title"
    # Mixed graphic/native extraction is not an independent raster proof
    # of a contract party. A true scanned first page has simple OCR rows.
    if any(w.startswith("Стр. 1 ·") and "смешанная страница" in w for w in doc.get("warnings",[])):
        return None,"mixed-first-page"
    pos=0; intervals=[]; parts=[]
    for row in rows:
        value=row["text"]
        intervals.append((pos,pos+len(value),row))
        parts.append(value);pos+=len(value)+1
    text=" ".join(parts)
    parties=party_names.declared_parties(text)
    if len(parties)!=2:
        return None,"declaration-count-"+str(len(parties))
    alias_sets=[{tuple(i) for i in p["aliasIdentities"]} for p in parties]
    if len({tuple(p["identity"]) for p in parties})!=2 or alias_sets[0]&alias_sets[1]:
        return None,"same-or-overlapping-legal-party"
    if len({p["role"] for p in parties})!=2:
        return None,"same-formal-role"
    if not _reviewed_parties_consistent(doc,parties):
        return None,"reviewed-party-conflict"
    for party in parties:
        selected=[r for a,b,r in intervals if a<party["end"] and party["start"]<b]
        if not selected:
            return None,"no-exact-source-rows"
        # Low-confidence OCR is never confirmed. We retain the exact
        # source references; the second extraction must reproduce the
        # legal name and role, and the actual draft is marked unchecked.
        party["refs"]=[r["ref"] for r in selected]
        party["rowHashes"]={r["ref"]:sha256(r["text"].encode()).hexdigest() for r in selected}
        party["lowConfidence"]=any(r["ref"] in doc.get("uncertain",[]) for r in selected)
        party.pop("start");party.pop("end")
    heading=next(r for r in rows[:12] if CONTRACT_TITLE.match(r["text"].strip()))
    number=re.search(r"№\s*([\w./-]+)",heading["text"])
    return {"parties":parties,"headingRef":heading["ref"],"headingHash":sha256(heading["text"].encode()).hexdigest(),
            "number":number[1] if number else ""},"ok"



def pdf_preamble(doc):
    return pdf_preamble_gate(doc)[0]


def pdf_candidate(doc,own_name,own_role,asked,*,strict=False,own_full="",graph=None):
    if not doc["name"].lower().endswith(".pdf"):
        return None
    proof=pdf_preamble(doc)
    if not proof:
        return None
    hit=target(proof["parties"],own_name,own_role,asked,strict=strict,own_full=own_full,graph=graph)
    if not hit:
        return None
    p,relative=hit
    candidate={**ref(doc,p["refs"][0]),"key":"Адресат","value":p["displayCompany"],"formalRole":p["role"],
               "relative":relative,"sourceDigest":doc["digest"],"provisional":True,
               "lowConfidence":p["lowConfidence"],"proofKind":"pdf-first-raster",
               "relatedRefs":p["refs"],"proof":proof}
    return {"provisional":candidate,"number":proof["number"],"contract":doc["id"],
            "formalRole":p["role"],"relative":relative}


def resolve(graph,template):
    from .letter_drafting import tail_from
    asked,position,_=party_names.recipient_detail(tail_from(graph.query))
    if not asked:
        return {}
    if graph.blocked or graph.conflicts:
        return {"warning":"Адресат не определён: область поручения или основания неоднозначны."}
    own,role=own_identity(graph,template)
    image=None
    if not own and template and template.get("derivedLayout") and len(graph.blocks)==1:
        image=template.get("letterDerived",{}).get("brandImageProof")
        if image and image.get("sourceDigest")==template["digest"] and image.get("doc")==template["id"]:
            own=image["proof"]["short"]
        else:
            image=None
    if not own:
        return {"warning":"Адресат не определён: нет однозначной текстовой идентификации нашей организации в бланке или карточке.",
                "diagnostic":{"phase":"own-identity","brandImage":(template or {}).get("letterDerived",{}).get("brandImageStatus","not-applicable")}}
    replaced={d.get("replaces") for d in graph.p["docs"]}
    docs=[d for d in graph.docs+graph.pending if d["id"] not in replaced and scoped(graph,d) and likely_contract(d)]
    from . import block_register
    card=block_register.role_block(graph,asked)
    registered=(block_register.fact(graph.p,card,'Наименование','Адресат')
                if card and card['id']!=graph.p.get('own') and graph.p.get('own') else None)

    def registered_recipient(source=None):
        value=dict(registered)
        evidence=[registered]
        if position and norm(position)=='генеральный директор':
            person=block_register.fact(graph.p,card,'Генеральный директор','Адресат')
            if person:
                value['value']+=' · '+position+' · '+person['value']
                evidence.append(person)
        address=block_register.fact(graph.p,card,'Юридический адрес','Адресат')
        if address and len(value['value'])+len(address['value'])<=160:
            value['value']+=' · '+address['value']
            evidence.append(address)
        response={'confirmed':value,'company':registered['value'],'evidence':evidence,'askedRole':asked}
        if source:
            for k in ('formalRole','relative','contract','number'):
                if k in source:response[k]=source[k]
        return response

    if not docs:
        if registered:
            return registered_recipient()
        return {"warning":"Адресат не определён: нет подходящего договора в базе этого проекта."}
    # Multiple candidate agreements require an explicit agreement number.
    if len(docs)>1:
        named=[d for d in docs if any(f["key"]=="Договор" and mentioned(f["value"],graph.query) for f in d.get("facts",[]))]
        if len(named)!=1:
            return {"warning":"Адресат не определён: в проекте несколько договоров; укажите номер."}
        docs=named
    doc=docs[0]
    result=(confirmed_party(graph,doc,own,role,asked,strict=bool(image))
            or native_pending(graph,doc,own,role,asked,strict=bool(image))
            or pdf_candidate(doc,own,role,asked,strict=bool(image),own_full=image["proof"]["full"] if image else "",graph=graph))
    if not result:
        if registered and not image:return registered_recipient()
        return {"warning":"Адресат не определён: договор не связывает однозначно нашу организацию и запрошенную сторону.",
                "diagnostic":{"phase":"contract-or-party","contractProof":pdf_preamble_gate(doc)[1] if doc["name"].lower().endswith(".pdf") else "native-party-not-proved"}}
    if registered and not image:
        identity=result.get('company') or (result.get('provisional') or {}).get('value')
        if identity and not party_names.equal_identity(identity,registered['value']):
            return {**registered_recipient(),'warning':'Использован адресат из утверждённой карточки; договор содержит другое наименование.'}
        if identity:
            return registered_recipient(result)
    result["askedRole"]=asked
    if result["formalRole"]!=asked and not result.get("relative"):
        result["warning"]="Роль участника на схеме отличается от роли в договоре. Адресат определён по точному совпадению юридического наименования; в черновике указана роль из договора."
    if image:
        # Even a reviewed contract cannot prove a sender inferred only
        # from an image. Never upgrade either to a confirmed addressee.
        if result.get("confirmed"):
            value=result.pop("confirmed")
            result["provisional"]={**ref(doc,value["ref"]),"key":"Адресат",
                "value":result["company"],"formalRole":result["formalRole"],"relative":result["relative"],
                "sourceDigest":doc["digest"],"provisional":True,"proofKind":"reviewed-contract","sourceRoleValue":result["sourceRoleValue"],
                "proof":[dict(key=f["key"],ref=f["ref"],value=f["value"]) for f in result.pop("evidence",[])
                           if f["key"] in ROLES]}
        result["provisional"]["ownImageProof"]=image
        result["ownImageProof"]=image
        result["warning"]="Собственная организация определена предварительно по OCR ведущей шапки и точной паре сторон договора; сверьте обе организации с оригиналами."
    if position:
        result["requestedPosition"]=position
        from .letter_signatory import counterparty_person
        person=counterparty_person(graph,result["company"],result["formalRole"],position) if result.get("confirmed") else {}
        if person.get("person"):
            source=person["person"]
            result["confirmed"]["value"]+=" · "+position+" · "+source["value"]
            result["personPosition"]=position
            result["evidence"]+=person["evidence"]+[source]
        else:
            result["warning"]=(result.get("warning","")+" ").lstrip()+"Запрошена должность «"+position+"», но ФИО в текущем источнике этой организации не подтверждено."
    return result


def word_value(candidate):
    """Clean printable identity; provenance and role remain in draft/manifest."""
    return candidate["value"] + (" · " + candidate["wordAddress"] if candidate.get("wordAddress") else "")


def display(candidate):
    # The legal company name is copied, and the formal role is explicitly
    # labelled; no guessed personal addressee or signatory.
    return REVIEW_LABEL+" "+candidate["value"]+" ("+candidate["formalRole"]+" по договору)"+(" · "+candidate["wordAddress"] if candidate.get("wordAddress") else "")


def verify(con,p,candidate):
    from . import shared_library
    doc=next((d for d in p["docs"] if d["id"]==candidate["doc"]),None)
    require(doc and not doc.get("shared") and doc["revision"]==candidate["revision"]
            and doc["digest"]==candidate["sourceDigest"] and doc["status"] in {"review","confirmed"},
            "Основание адресата изменилось. Обновите черновик.",409)
    raw=shared_library.source_bytes(con,p,doc)
    if candidate.get("ownImageProof"):
        from . import letter_image_brand
        letter_image_brand.verify(con,p,candidate["ownImageProof"])
    if candidate["proofKind"]=="reviewed-contract":
        require(doc["status"]=="confirmed" and not doc.get("ocr")
                and candidate.get("ownImageProof") and candidate.get("proof"),
                "Подтверждённый источник сторон больше не применим",409)
        from .documents import is_original_fact
        expected=[*candidate["proof"],{"key":candidate["formalRole"],"ref":candidate["ref"],"value":candidate["sourceRoleValue"]}]
        require(all(any(f["key"]==x["key"] and f["ref"]==x["ref"] and f["value"]==x["value"]
                        and f["state"]=="confirmed" and is_original_fact(doc,i,f)
                        for i,f in enumerate(doc["facts"])) for x in expected),
                "Сведения сторон договора изменились.",409)
        return
    if candidate["proofKind"]=="native-pairs":
        draft_suggestions.verify_originals(con,p,{"provisionalSuggestions":{str(i):f for i,f in enumerate(candidate["proof"])}})
        return
    require(candidate["proofKind"]=="pdf-first-raster","Неизвестное основание адресата",409)
    # A cached byte+OCR proof must not bypass current review decisions.
    require(pdf_preamble(doc)==candidate["proof"],
            "Распознанные стороны договора не соответствуют текущей проверке. Обновите черновик.",409)
    import json
    key=(doc["digest"],sha256(json.dumps(candidate["proof"],sort_keys=True,ensure_ascii=False).encode()).hexdigest())
    with _PROOF_LOCK:
        if key in _PROOFS:
            _PROOFS.move_to_end(key)
            return
    try:
        parsed=extraction.parse_worker("pdf",raw,1,1,timeout=60)
        proof=pdf_preamble({**parsed,"name":doc["name"]})
    except (ValueError,TypeError,KeyError):
        proof=None
    require(proof==candidate["proof"],"Адресат из OCR первой страницы не перепроверен. Повторно прочитайте документ.",409)
    with _PROOF_LOCK:
        _PROOFS[key]=True
        while len(_PROOFS)>12:
            _PROOFS.popitem(last=False)
