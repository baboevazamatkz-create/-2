"""Source membership lives in the three bases; diagram cards are context only.

Durable source context uses identity descriptors, never a visual card ID as
an ownership grant. Legacy blocks is a compatibility projection of the
current diagram, so old evidence and ACL code can remain conservative.
Removing a card never removes or moves an original, changes its revision,
or transfers a foreign organization document to the current owner.
"""

SITES = {"object", "section", "part"}
CONTRACTS = {"contract", "subcontract", "amendment"}


def _name(text):
    return " ".join(str(text).casefold().replace("ё", "е").split())


def identity(block):
    return (block["type"], block.get("kind", ""), _name(block["name"]))


def descriptor(block, blocks):
    key=identity(block)
    return {"type":block["type"], "kind":block.get("kind",""),
            "name":block["name"], "originalCard":block["id"],
            "ambiguous":sum(identity(b)==key for b in blocks)>1}


def _target_key(target):
    return (target["type"], target.get("kind",""), _name(target["name"]))


def _match(target, blocks):
    if target.get("type") == "unknown" or target.get("revokedBinding"):
        return None
    key=_target_key(target)
    same=[b for b in blocks if identity(b)==key]
    original=next((b for b in same if b["id"]==target.get("matchedCard",target.get("originalCard"))),None)
    if original:
        return original
    return same[0] if len(same)==1 and not target.get("ambiguous") else None


def _clear_derived(doc):
    for name in ("letterLayout", "letterDerived", "tableDerived", "tableDerivedHistory", "orderDerived"):
        doc.pop(name,None)


def set_targets(p, doc, ids):
    """Only explicit/known source context may change; original remains in its base."""
    blocks=p["blocks"]
    by_id={b["id"]:b for b in blocks}
    root=blocks[0]["id"]
    targets=[descriptor(by_id[key],blocks) if key in by_id else
             {"type":"unknown","kind":"","name":"","originalCard":key,"ambiguous":True}
             for key in dict.fromkeys(ids) if key!=root]
    doc["sourceContext"]={"schema":1,"base":doc.get("scope"),"root":root in ids,"targets":targets}
    refresh(p,doc)


def ensure(p, doc):
    if not doc.get("sourceContext"):
        set_targets(p, doc, doc.get("blocks") or [p["blocks"][0]["id"]])


def refresh(p, doc):
    """Rebuild only extant exact contexts. No migrated dangling block IDs."""
    context=doc["sourceContext"]
    blocks=p["blocks"]
    root=blocks[0]["id"]
    ids=[root] if context["root"] else []
    for target in context["targets"]:
        if sum(identity(b)==_target_key(target) for b in blocks)>1:
            target["ambiguous"]=True
        match=_match(target,blocks)
        if match:
            target["matchedCard"]=match["id"]
            ids.append(match["id"])
    # Root fallback is for storage compatibility only, not an evidence grant.
    ids=list(dict.fromkeys(ids)) or [root]
    if set(ids)!=set(doc.get("blocks",[])):
        _clear_derived(doc)
    doc["blocks"]=ids


def unresolved(p, doc):
    context=doc.get("sourceContext")
    if not context:
        ids={b["id"] for b in p["blocks"]}
        return [{"type":"unknown","kind":"","name":"","originalCard":i,"ambiguous":True}
                for i in doc.get("blocks",[]) if i not in ids]
    return [t for t in context["targets"] if _match(t,p["blocks"]) is None]


def eligible(p, doc):
    """Project contract facts remain searchable without non-GC party cards.

    Deleted sites, GC-bound sources, foreign organization files and authority
    records fail closed until their exact semantic context is restored.
    """
    for target in unresolved(p,doc):
        typ=target["type"]
        if typ not in SITES | {"organization","unknown"}:
            continue
        if (typ=="organization" and target["kind"]!="Генподрядчик"
                and doc.get("scope")=="project" and doc.get("sourceContext",{}).get("base")!="organization"
                and doc.get("kind") in CONTRACTS):
            continue
        return False
    return True


def base_targets(p, scope, parsed=None):
    """Base-only upload: no inferred participant or department attachment."""
    blocks=p["blocks"]
    root=blocks[0]["id"]
    if scope=="organization":
        own=p.get("own")
        return [root,own] if own and any(b["id"]==own for b in blocks) else [root]
    if scope=="knowledge":
        # Compatibility projection for explicit shared-library authorization,
        # not a storage relation or a condition for local reading.
        knowledge=[b["id"] for b in blocks if b["type"]=="knowledge"]
        return [root,*knowledge] if len(knowledge)==1 else [root]
    sites=[b for b in blocks if b["type"] in SITES]
    if len(sites)==1:
        return [root,sites[0]["id"]]
    if len(sites)>1 and parsed and not parsed.get("ocr") and not parsed.get("warnings"):
        values={_name(f["value"]) for f in parsed.get("facts",[])
                if f["key"]=="Объект" and f.get("raw")==f.get("value")}
        selected=[b for b in sites if _name(b["name"]) in values]
        if len(values)==1 and len(selected)==1:
            return [root,selected[0]["id"]]
    return [root]


def ensure_all(p):
    for doc in p["docs"]:
        ensure(p,doc)
        if not doc["sourceContext"].get("base"):
            doc["sourceContext"]["base"]=doc.get("scope")
        refresh(p,doc)


def revoke_identity(p, block_id):
    """Do not transfer a revoked registered identity by display name alone."""
    ensure_all(p)
    for doc in p["docs"]:
        for target in doc["sourceContext"]["targets"]:
            if target.get("matchedCard",target.get("originalCard"))==block_id:
                target["revokedBinding"]=True


def detached_draft(p, block):
    """Retain old orders/artifacts but stop silent context substitution."""
    for draft in p["drafts"]:
        for key in ("block","organization"):
            if draft.get(key)==block["id"]:
                draft.setdefault("detachedScope",{})[key]=descriptor(block,p["blocks"])
                draft[key]=""


def restore_drafts(p):
    for draft in p["drafts"]:
        for key,target in list(draft.get("detachedScope",{}).items()):
            match=_match(target,p["blocks"])
            if match:
                draft[key]=match["id"]
                draft["detachedScope"].pop(key)
        if not draft.get("detachedScope"):
            draft.pop("detachedScope",None)
