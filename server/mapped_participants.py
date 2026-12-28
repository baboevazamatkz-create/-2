"""Preliminary legal parties for a new mapped AOSR, not proof of participation.

Use an independently identified own organization and one current, explicitly
scoped contract with distinct formal parties. Never inherit an old specimen's
participant, representative, details or signature. Never use the letter
engine's relative "customer" alias for a legal/formal role in an act.
"""
import re
from collections import OrderedDict
from hashlib import sha256
from threading import Lock
import json

from fastapi import HTTPException

from . import (
    correspondence, draft_suggestions, draft_visible_word, extraction, form_fields,
    letter_addressee, letter_image_brand, letter_sample, mapped_fields,
    mapped_provisional, party_names,
)
from .documents import design_cover, is_original_fact
from .evidence import acceptable, current_document, norm, ref
from .projects import require


ROLES = form_fields.ORG_FIELDS
CONTRACTS = letter_addressee.CONTRACTS
APPENDIX_TITLE = "ПРЕДВАРИТЕЛЬНЫЕ СТОРОНЫ ДОГОВОРА · НЕ ПОДТВЕРЖДЕНИЕ УЧАСТИЯ В РАБОТАХ"
FORBIDDEN_LABEL = re.compile(
    r"\b(?:представител\w*|подпис\w*|должност\w*|фамили\w*|имя|отчеств\w*|фио|"
    r"полномочи\w*|приказ\w*|доверенност\w*|реквизит\w*|инн|кпп|огрн\w*|бин|иин|"
    r"адрес\w*|местонахождени\w*|место\s+нахождени\w*|контакт\w*|телефон\w*|"
    r"сро|контрол\w*|надзор\w*|выполнивш\w*|выполненн\w*|выполнил\w*)\b|"
    r"\bф\s*\.\s*и\s*\.\s*о\b", re.I,
)
MAX_NATIVE_BYTES = 8 * 1024 * 1024
_NATIVE_PROOFS = OrderedDict()
_NATIVE_LOCK = Lock()


def aosr_title(title):
    value = norm(title).strip(" .:—–-")
    return bool(re.match(r"^(?:аоср\b|акт\s+освидетельствования\s+скрытых\s+работ\b)", value))


def display_value(item):
    return "[НЕ ПРОВЕРЕНО] " + item["value"]


def _meta(doc, loc):
    return dict(**ref(doc, loc), sourceDigest=doc["digest"], sourceState=doc["status"],
                blocks=sorted(doc["blocks"]))


def _safe_entity(value):
    return bool(isinstance(value, str) and 0 < len(value) <= 300 and value.isprintable()
                and acceptable(value))


def _native_pairs(doc, keys):
    """Direct visible legal name/contract number pairs, never edited facts."""
    if (not draft_suggestions.native(doc) or any(doc.get(k) for k in ("ocr","warnings","uncertain"))
            or doc.get("status") not in {"review","confirmed"} or doc.get("size",0) > MAX_NATIVE_BYTES):
        return None
    expected = "pending" if doc["status"] == "review" else "confirmed"
    rows = {l["ref"]: l["text"] for l in doc["lines"]}
    proof = []
    for i, f in enumerate(doc["facts"]):
        key = f["key"]
        if key not in keys:
            continue
        line = rows.get(f["ref"], "")
        pair = draft_suggestions.PAIR.fullmatch(line)
        if (not pair or f["state"] != expected or f.get("group") or not is_original_fact(doc, i, f)
                or extraction.ALIASES.get(pair[1].lower().strip(" .:")) != key
                or pair[2] != f["value"] or not _safe_entity(f["value"])):
            return None
        if doc["name"].lower().endswith(".docx") and (
            doc.get("provisional_visibility", {}).get("lines", {}).get(f["ref"])
            != draft_visible_word.proof_digest(line)
        ):
            return None
        if key in ROLES and not party_names.exact_identity(f["value"]):
            return None
        proof.append(dict(key=key, ref=f["ref"], value=f["value"]))
    # Every relevant field must be a unique explicit pair. Duplicate/edited
    # fields and additional unidentified roles cannot silently disappear.
    if len({x["key"] for x in proof}) != len(proof):
        return None
    return proof


def _card_proof(doc):
    formal=_native_pairs(doc,ROLES)
    if formal is None or len(formal)>1:
        return None
    named={}
    for row in doc["lines"]:
        pair=draft_suggestions.PAIR.fullmatch(row["text"])
        label=draft_visible_word.card_identity_label(pair[1]) if pair else None
        if not label:
            continue
        value=pair[2]
        parsed=party_names.LEGAL.fullmatch(value)
        if (label in named or not _safe_entity(value) or not party_names.exact_identity(value)
                or not parsed):
            return None
        if label in {"full","short"} and (
                (party_names.folded(parsed["kind"]) in party_names.FULL) != (label=="full")):
            return None
        if doc["name"].lower().endswith(".docx") and (
                doc.get("provisional_visibility",{}).get("lines",{}).get(row["ref"])
                != draft_visible_word.proof_digest(row["text"])):
            return None
        named[label]=dict(key=pair[1],ref=row["ref"],value=value)
    pair=[named[k]["value"] for k in ("full","short") if k in named]
    # An exact explicitly labelled full/short pair may name the same entity
    # differently, but must have the same legal type. No global alias rule.
    if len(pair)==2 and party_names.exact_identity(pair[0])[0]!=party_names.exact_identity(pair[1])[0]:
        return None
    other=[named["name"]["value"]] if "name" in named else []
    if formal:
        other.append(formal[0]["value"])
    if not pair:
        if not other or len({party_names.exact_identity(v) for v in other})!=1:
            return None
        pair=other[:1]
    elif any(party_names.exact_identity(v) not in {party_names.exact_identity(n) for n in pair}
             for v in other):
        return None
    return dict(short=pair[-1],full=pair[0] if len(pair)==2 else "",
                role=formal[0]["key"] if formal else "",
                pairs=formal+[named[k] for k in ("full","short","name") if k in named])


def _local_sources(graph):
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    return [d for d in graph.docs + graph.pending if d["id"] not in replaced]


def _own_cards(graph):
    return [d for d in _local_sources(graph) if d["kind"] == "card"
            and correspondence.own_scope_document(graph, d)]


def _own_block(graph):
    own = graph.blocks.get(graph.p.get("own"), {})
    return own if own.get("type") == "organization" else {}


def _matches_block(value, block, role=None):
    if not block:
        return True
    if role and role != block["kind"]:
        return False
    configured = party_names.exact_identity(block["name"])
    actual = party_names.exact_identity(value)
    if not actual:
        return False
    # An exact short display name is allowed when the typed block has no
    # legal-form marker. No fuzzy matching or assumption of another role.
    return actual == configured if configured else actual[1] == " ".join(block["name"].casefold().split())


def own_identity(graph):
    """Current independently scoped own-base card or vetted stationery."""
    if graph.blocked or graph.conflicts or not correspondence.own_scope_identity(graph):
        return None
    block = _own_block(graph)
    cards = _own_cards(graph)
    if cards:
        # A competing own card is never ignored in favor of a convenient logo.
        if len(cards) != 1:
            return None
        doc = cards[0]
        if doc.get("shared") or not current_document(graph.p["id"], doc):
            return None
        proof = _card_proof(doc)
        if not proof:
            return None
        if not any(_matches_block(v,block,proof["role"]) for v in (proof["short"],proof["full"]) if v):
            return None
        source = proof["pairs"][0]
        return dict(**_meta(doc,source["ref"]), method="native-card", role=proof["role"] or block.get("kind",""),
                    short=proof["short"], full=proof["full"], proof=proof)

    # Reuse only the current unambiguous own letter-sample proof. A named
    # letter selected earlier among competing stationary sources is not
    # proof of which organization issued an AOSR.
    choices = [d for d in correspondence.derived_layouts(graph)
               if not d["letterDerived"].get("explicit")]
    if len(choices) != 1:
        return None
    doc = choices[0]
    if doc.get("shared") or not correspondence.own_scope_document(graph, doc):
        return None
    meta = doc["letterDerived"]
    image = meta.get("brandImageProof")
    native = meta.get("brandIdentity")
    if image and not native and image.get("doc")==doc["id"] and image.get("revision")==doc["revision"] and image.get("sourceDigest")==doc["digest"]:
        short, full = image["proof"]["short"], image["proof"]["full"]
        method, proof, loc = "raster-stationery", image, image["ref"]
    elif native and not image:
        short, full = native["short"], native["full"]
        method, proof, loc = "native-stationery", native, "Абзац " + str(native["paragraphs"][0]["index"])
    else:
        return None
    if (not party_names.exact_identity(short) or
            party_names.exact_identity(short) != party_names.exact_identity(full)
            or not _matches_block(short, block)):
        return None
    native_doc = next((d for d in _local_sources(graph) if d["id"]==doc["id"]), None)
    if not native_doc:
        return None
    return dict(**_meta(native_doc,loc), method=method, role=block.get("kind",""),
                short=short, full=full, proof=proof)


def can_prepare(graph):
    return bool(not graph.blocked and not graph.conflicts
                and correspondence.own_scope_identity(graph)
                and not _own_cards(graph) and own_identity(graph) is None
                and _contract_proof(graph) is not None)


def _contract_sources(graph):
    # Same exact legal scope as mapped project evidence; include potential
    # unreadable/shared competitors rather than selecting around them.
    return [d for d in _local_sources(graph)
            if mapped_fields.project_scope(graph, d)
            and (graph.site or d.get("scopeExplicit",True))
            and d["kind"] in CONTRACTS | {"amendment"}
            and not design_cover(d)]


def _contract_proof(graph):
    sources = _contract_sources(graph)
    if len(sources) != 1:
        return None
    doc = sources[0]
    if (doc["kind"] not in CONTRACTS or doc.get("shared") or not letter_addressee.likely_contract(doc)
            or not current_document(graph.p["id"], doc)):
        return None
    if doc["name"].lower().endswith(".pdf") and doc["ocr"]:
        proof = letter_addressee.pdf_preamble(doc)
        if proof:
            return doc, "pdf-first-raster", proof, proof["parties"]
        return None
    facts = _native_pairs(doc, ROLES | {"Договор"})
    if not facts:
        return None
    numbers = [f for f in facts if f["key"]=="Договор"]
    if len(numbers) != 1:
        return None
    parties = [dict(role=f["key"], company=f["value"], displayCompany=f["value"],
                    companyAliases=[f["value"]], aliasIdentities=[list(party_names.exact_identity(f["value"]))],
                    refs=[f["ref"]],lowConfidence=False) for f in facts if f["key"] in ROLES]
    if len(parties) != 2 or parties[0]["aliasIdentities"] == parties[1]["aliasIdentities"]:
        return None
    return doc, "native-pairs", facts, parties


def _matches_own(party, own):
    short = party_names.exact_identity(own["short"])
    if not short:
        return False
    # Match the alias gate exactly: if both independent sources have an
    # explicit full+short pair, both must agree; aliases never become global.
    if own["full"] and party.get("fullCompany"):
        return (short == party_names.exact_identity(party["company"]) and
                party_names.exact_identity(own["full"]) == party_names.exact_identity(party["fullCompany"]))
    own_aliases={short}
    if own["full"]:
        own_aliases.add(party_names.exact_identity(own["full"]))
    return any(party_names.exact_identity(v) in own_aliases for v in party["companyAliases"])


def _eligible_hint(hint, role):
    if (hint.get("canonical") != role or hint.get("confidence") not in {"exact", "semantic"}
            or hint.get("participantRoles") != [role] or len(hint.get("choices",[])) != 1
            or hint.get("placement") == "label_cell" or not hint.get("outputSlot")
            or hint.get("sourceRole") != "contract_party" or FORBIDDEN_LABEL.search(hint["label"])):
        return False
    label = norm(hint["label"]).strip(" :.,()")
    # Exact legal title/organization-name labels only. A printed sentence,
    # combined role or generic prose mentioning a participant is not a slot.
    role_pattern = form_fields.ROLE_RULES[role]
    # A generic "лицо, осуществляющее строительство" maps to multiple
    # contractual roles and is deliberately not allowed here.
    if role == "Подрядчик":
        role_pattern = r"\bподрядчик\w*\b"
    if role == "Проектировщик":
        role_pattern = r"\bпроектировщик\w*\b"
    return bool(re.fullmatch(r"(?:(?:полное\s+|сокращенное\s+)?наименование\s+)?"
                              r"(?:организаци[яеи]\s+)?(?:"+role_pattern+r")", label, re.I))


def _specific_spelling(hint, party, item):
    label = norm(hint["label"]).strip(" :.,()")
    if not re.match(r"^(?:полное|сокращенное)\s+наименование\b",label):
        return item
    # Do not reconstruct a full or short legal name by expanding an
    # abbreviation. The declared source must contain that exact spelling.
    full = label.startswith("полное")
    value = party.get("fullCompany") if full else party.get("company")
    if full and not value:
        value = party.get("company")
    parsed = party_names.LEGAL.fullmatch(value or "")
    if not parsed or (party_names.folded(parsed["kind"]) in party_names.FULL) != full:
        return None
    return dict(item,value=value,spelling="full" if full else "short")


def _construction_role(graph, doc, party, parties):
    # A court/maintenance/supply contract can also say "Заказчик". Its
    # formal party is not automatically the construction project's customer.
    # A subcontract's contract customer is not the developer on an AOSR.
    role = party["role"]
    construction = bool(any(re.match(
        r"^договор\s+(?:(?:строительного|генерального)\s+подряда|подряда|субподряда|генподряда)\b",
        norm(l["text"])) for l in letter_addressee.top_rows(doc)[:12]))
    explicit_subcontractor = any(p["role"]=="Субподрядчик" for p in parties)
    subcontract = doc["kind"]=="subcontract" or explicit_subcontractor
    if role in {"Подрядчик","Генподрядчик","Субподрядчик"}:
        return construction or explicit_subcontractor
    if role=="Заказчик" and construction and not subcontract:
        return True
    if role=="Заказчик" and subcontract:
        return False
    # Other roles are mapped only with an independent exact typed project
    # card as context, in addition to the literal formal contract declaration.
    cards=[b for b in graph.blocks.values() if b["type"]=="organization" and b["kind"]==role]
    return bool(construction and len(cards)==1 and
                any(_matches_block(v,cards[0]) for v in party["companyAliases"]))


def _slot(hints, role, fields, earlier, item, metrics, party):
    options = [h for h in hints if _eligible_hint(h, role)]
    if len(options) != 1:
        return None
    h = options[0]
    if fields.get(h["field"]) or h["field"] in earlier:
        return None
    spelling=_specific_spelling(h,party,item)
    if not spelling or not mapped_provisional.fits(h,spelling,metrics.get(h["field"],{})):
        return None
    return h,spelling


def resolve(graph, template, fields, earlier):
    if graph.blocked or graph.conflicts or not template.get("derivedTable") or not aosr_title(template["tableDerived"]["title"]):
        return {}
    own = own_identity(graph)
    if not own:
        return {}
    found = _contract_proof(graph)
    if not found:
        return {}
    doc, method, proof, parties = found
    matches = [p for p in parties if _matches_own(p,own)]
    # Explicit source role must match independent own role where available.
    # Even in root-only mode, two overlapping aliases are ambiguous.
    if len(matches) != 1 or own["role"] and matches[0]["role"] != own["role"]:
        return {}
    # A typed participant card for this project's legal role is a veto if
    # the exact contract declaration and current organization disagree.
    for party in parties:
        cards = [b for b in graph.blocks.values() if b["type"]=="organization" and b["kind"]==party["role"]]
        if cards and (len(cards)!=1 or not any(_matches_block(v,cards[0]) for v in party["companyAliases"])):
            return {}
    hints = template["tableDerived"].get("fieldMap",[])
    metrics = template["tableDerived"].get("fieldFit",{})
    context, slots, appendix = [], {}, []
    for party in parties:
        role = party["role"]
        # Keep manual or independently confirmed values and prior native
        # proposals. No second conflicting suggestion for the same role.
        if any((h.get("canonical")==role or
                h.get("canonical") is None and any(c.get("key")==role for c in h.get("choices",[])))
               and (fields.get(h["field"]) or h["field"] in earlier) for h in hints):
            continue
        value = party["displayCompany"]
        if not _safe_entity(value):
            continue
        item = dict(**_meta(doc,party["refs"][0]), key=role, value=value, formalRole=role,
                    relatedRefs=party["refs"], lowConfidence=party["lowConfidence"], provisional=True,
                    ownParty=party is matches[0])
        context.append(item)
        selected = _slot(hints,role,fields,earlier,item,metrics,party) if _construction_role(graph,doc,party,parties) else None
        if selected:
            h,spelling=selected
            slots[h["field"]] = dict(spelling,valueCoordinate=h["valueCoordinate"],outputSlot=h["outputSlot"],inCell=True)
        else:
            appendix.append(role+" по договору · "+display_value(item)+" · основание: "+
                            (item["name"] if acceptable(item["name"]) else "см. реестр источников")+
                            ", "+item["ref"])
    if not context:
        return {}
    return dict(own=own, contract=dict(**_meta(doc,context[0]["ref"]), method=method,proof=proof),
                context=context,slots=slots,appendix=appendix)


def appendix_lines(value):
    return value.get("appendix",[])


def _source(con,p,metadata):
    from . import shared_library
    doc=next((d for d in p["docs"] if d["id"]==metadata["doc"]),None)
    require(doc and not doc.get("shared") and doc["revision"]==metadata["revision"]
            and doc["digest"]==metadata["sourceDigest"] and doc["status"]==metadata["sourceState"]
            and doc["scope"]==metadata["scope"] and sorted(doc["blocks"])==metadata["blocks"],
            "Основание стороны договора изменилось. Обновите черновик.",409)
    return doc, shared_library.source_bytes(con,p,doc)


def _verify_native(doc,raw,proof,keys,*,card=False):
    # Re-read visible original independently; a previously confirmed manual
    # assertion is not promoted into a native pair. The current review is
    # already checked by resolve, while original parsing always yields pending.
    cache_key = (doc["digest"], doc["name"].rsplit(".",1)[-1].lower(),
                 sha256(json.dumps(proof,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
                 tuple(sorted(keys)),card)
    with _NATIVE_LOCK:
        if cache_key in _NATIVE_PROOFS:
            _NATIVE_PROOFS.move_to_end(cache_key)
            return
    try:
        parsed=extraction.extract(doc["name"],raw)
        replay=dict(doc,**parsed)
        replay.update(status="review",history=[])
        checked=_card_proof(replay) if card else _native_pairs(replay,keys)
    except (ValueError,TypeError,KeyError,HTTPException):
        checked=None
    require(checked==proof,"Не удалось перепроверить видимые стороны в исходнике.",409)
    with _NATIVE_LOCK:
        _NATIVE_PROOFS[cache_key]=True
        while len(_NATIVE_PROOFS)>16:
            _NATIVE_PROOFS.popitem(last=False)


def verify(con,p,draft):
    value=draft.get("mappedParticipants") or {}
    if not value:
        return
    from . import table_sample
    from .evidence import Evidence
    graph=Evidence(p,draft["query"],draft["activeBlock"],draft["activeCompany"])
    selected=next(iter(table_sample.derived_layouts(graph,draft["activeTemplate"])),None)
    require(draft["type"]=="custom" and draft.get("layoutOnly") and selected,
            "Предварительные стороны не связаны с бланком АОСР.",409)
    require(value==resolve(graph,selected,draft["fields"],draft.get("mappedProvisionalSuggestions",{})),
            "Предварительные стороны договора изменились. Обновите черновик.",409)
    own=value["own"]
    doc,raw=_source(con,p,own)
    if own["method"] in {"raster-stationery","native-stationery"}:
        class_selection=doc.get("letterDerived",{}).get("classSelection")
        if class_selection:
            from . import letter_layout_class
            letter_layout_class.verify(con,p,{"activeTemplate":doc["id"],"letterFormSelection":class_selection})
    if own["method"]=="native-card":
        _verify_native(doc,raw,own["proof"],ROLES,card=True)
    elif own["method"]=="raster-stationery":
        letter_image_brand.verify(con,p,own["proof"])
    else:
        require(own["method"]=="native-stationery" and
                letter_sample.root_brand(letter_sample.safe_inspect(raw) or {"logo":None})==own["proof"],
                "Текстовая шапка собственной организации изменилась.",409)
    contract=value["contract"]
    doc,raw=_source(con,p,contract)
    if contract["method"]=="native-pairs":
        _verify_native(doc,raw,contract["proof"],ROLES|{"Договор"})
    else:
        require(contract["method"]=="pdf-first-raster","Неизвестное основание сторон договора.",409)
        # Reuse the bounded byte+row-proof re-extraction and bounded cache.
        # Never call its relative recipient selector for an act.
        letter_addressee.verify(con,p,dict(contract,proofKind="pdf-first-raster"))
