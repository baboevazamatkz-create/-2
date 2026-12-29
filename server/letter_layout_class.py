"""Conservative equivalence of historical stationery specimens.

Byte-identical layout fingerprints remain the primary class. A differing
banner size/raster or cosmetic formatting may be equivalent only after
independent exact own legal identity, matching physical anatomy, and safe
semantic slots. No old recipient/body/signature content is used for ranking.
"""
import json
import time
from collections import Counter,OrderedDict
from hashlib import sha256
from threading import Lock

from . import letter_image_brand, letter_sample, party_names
from .evidence import ref
from .projects import require

POLICY="own-letter-class-v1"
EMU_INCH=914400
_REQUIRED={"Адресат","Дата","Исходящий номер","Тема","Обращение","Текст письма","Подписант"}
_CACHE=OrderedDict()
_LOCK=Lock()


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def own_pair(identity):
    if not identity:
        return None
    a=party_names.exact_identity(identity["full"])
    b=party_names.exact_identity(identity["short"])
    return [list(a),list(b)] if a and b and a==b else None


def known_company(pair,company_name):
    if not company_name:
        return True
    expected=party_names.exact_identity(company_name)
    if expected:
        return list(expected)==pair[1]
    # A card can have a display name without a legal type, or that exact
    # legal type and inner name without quotation marks. These are literal
    # canonical comparisons, not substring, punctuation or phonetic guesses.
    display=" ".join(company_name.casefold().split())
    legal,inner=pair[1]
    return display in {inner, legal.casefold()+" "+inner}


def identity_for(doc,found,ocr_cache,deadline):
    textual=letter_sample.root_brand(found)
    text_pair=own_pair(textual)
    logo=letter_image_brand.banner(found)
    image=None
    if logo:
        # Same image bytes and displayed dimensions are literally identical
        # evidence; different rasterized banners must be read independently.
        k=(logo["digest"],logo["originalDigest"],logo["width"],logo["height"])
        if k not in ocr_cache:
            # Keep the automatic comparison bounded on a small native PC.
            # Additional distinct graphics require an explicit exemplar.
            if len(ocr_cache)>=4 or time.monotonic()>deadline:
                return None
            ocr_cache[k]=letter_image_brand.read_gate(logo)
        proof,reason=ocr_cache[k]
        image_pair=own_pair(proof)
        if not image_pair:
            # A large readable banner is the own letterhead, not an opaque
            # decoration. Do not silently discard a conflicting/unknown
            # raster identity simply because a paragraph appears to match.
            return None
        if text_pair and text_pair!=image_pair:
            return None
        image={**ref(doc,proof["graphicRef"]),"sourceDigest":doc["digest"],"proof":proof,"provisional":True}
        pair=image_pair
    elif text_pair:
        pair=text_pair
    else:
        return None
    return {"exactPair":pair,"textProof":textual if text_pair else None,"imageProof":image}


def anatomy(found,derived):
    if not found or not derived or not found["logo"] or not derived["logoRetained"]:
        return None
    slots=derived.get("slots",[])
    counts=Counter(s["key"] for s in slots)
    if (not _REQUIRED<=set(counts) or set(counts)-letter_sample.LETTER_KEYS
            or any(n!=1 for n in counts.values()) or any(s["part"]!="word/document.xml" for s in slots)):
        return None
    # Each essential field is truly a mapped standalone paragraph. A
    # physical table slot can only be the optional own-requisites caption.
    if any(s["key"] in _REQUIRED and (s.get("cell") or "ячейка" in s.get("ref","")) for s in slots):
        return None
    logo=found["logo"]
    tables=[]
    for table in found["tables"]:
        groups=letter_sample._cell_groups(table)
        widths=[int(c.width or 0) for c in table.columns]
        if groups is None or not all(widths):
            return None
        tables.append({"shape":[len(table.rows),len(table.columns)],"widths":widths,
                       "groups":[list(g) for g in groups],"alignment":str(table.alignment),
                       "rowHeights":[int(r.height or 0) for r in table.rows],
                       "rowRules":[str(r.height_rule) for r in table.rows]})
    return {"metrics":found["metrics"],"logo":{"width":logo["width"],"height":logo["height"],
            "anchored":logo["anchored"],"position":logo.get("position")},
            "tables":tables,"slotKeys":[s["key"] for s in slots]}


def compatible_gate(a,b):
    am,bm=a["metrics"],b["metrics"]
    page_width,page_height=am[:2]
    if any(abs(x-y)>12700 for x,y in zip(am[:2],bm[:2])):
        return False,"page-format"
    # Slight margin adjustments and resized but identical-identity banners
    # are cosmetic; materially different body area or page format is not.
    if any(abs(x-y)>EMU_INCH*.25 for x,y in zip(am[2:],bm[2:])):
        return False,"page-margins"
    la,lb=a["logo"],b["logo"]
    if (la["anchored"]!=lb["anchored"] or abs(la["width"]-lb["width"])>page_width*.18
            or abs(la["height"]-lb["height"])>page_height*.08):
        return False,"banner-placement-or-size"
    pa,pb=la.get("position") or {},lb.get("position") or {}
    if pa.get("alignment") and pb.get("alignment") and pa["alignment"]!=pb["alignment"]:
        return False,"banner-alignment"
    if "offset" in pa and "offset" in pb and abs(pa["offset"]-pb["offset"])>EMU_INCH*.25:
        return False,"banner-offset"
    if a["slotKeys"]!=b["slotKeys"] or len(a["tables"])!=len(b["tables"]):
        return False,"slot-or-table-count"
    for ta,tb in zip(a["tables"],b["tables"]):
        # Same merge map and table anatomy: do not conflate a materially
        # different form merely because its logo and row/column count match.
        if ta["shape"]!=tb["shape"]:
            return False,"table-shape"
        if ta["groups"]!=tb["groups"]:
            return False,"table-merge-map"
        if ta["alignment"]!=tb["alignment"]:
            return False,"table-alignment"
        if ta["rowRules"]!=tb["rowRules"] or any(abs(x-y)>EMU_INCH*.20 for x,y in zip(ta["rowHeights"],tb["rowHeights"])):
            return False,"table-row-geometry"
        wa,wb=ta["widths"],tb["widths"]
        if abs(sum(wa)-sum(wb))>page_width*.08 or any(abs(x-y)>page_width*.045 for x,y in zip(wa,wb)):
            return False,"table-column-geometry"
    return True,"ok"



def compatible(a,b):
    return compatible_gate(a,b)[0]


def representative(members):
    counts=Counter(m["stationery"] for m in members)
    # Prefer the largest exact layout class; server upload time breaks ties,
    # never an old outgoing date, text, recipient, or arbitrary filename.
    return max(members,key=lambda m:(counts[m["stationery"]],m["added"],m["uploadRank"],m["doc"]))


def select_gate(inspected,company_name,upload_order):
    """Return representative and class proof, or None on any ambiguity."""
    if len(inspected)<2:
        return None,"not-multiple-samples"
    members=[];by_doc={};ocr_cache={}
    deadline=time.monotonic()+75
    ranks={doc:-i for i,doc in enumerate(upload_order)}
    for doc,raw,found in inspected:
        identity=identity_for(doc,found,ocr_cache,deadline)
        if not identity:
            return None,"exact-company-proof-missing"
        if not known_company(identity["exactPair"],company_name):
            return None,"company-card-conflict"
        derived=letter_sample.derive(raw,preserve_logo=True,company_name=company_name)
        shape=anatomy(found,derived)
        if not shape:
            return None,"safe-slot-anatomy-missing"
        member={"doc":doc["id"],"revision":doc["revision"],"sourceDigest":doc["digest"],"added":doc.get("added",""),"uploadRank":ranks[doc["id"]],
                "stationery":letter_sample.equivalence(found,company_name),"fingerprint":derived["fingerprint"],
                "identity":identity,"anatomy":shape}
        for m in members:
            if identity["exactPair"]!=m["identity"]["exactPair"]:
                return None,"competing-company"
            compatible_shape,reason=compatible_gate(shape,m["anatomy"])
            if not compatible_shape:
                return None,reason
        # If neither banner has actual OCR proof, only identical graphic
        # bytes may be retained even when textual own names match.
        for m in members:
            if not identity.get("imageProof") or not m["identity"].get("imageProof"):
                prev=by_doc[m["doc"]][2]["logo"]
                if not prev or prev["digest"]!=found["logo"]["digest"]:
                    return None,"different-unproved-graphic"
        members.append(member);by_doc[doc["id"]]=(doc,raw,found,derived)
    target=representative(members)
    proof={"policy":POLICY,"selected":target["doc"],"exactClassSize":sum(m["stationery"]==target["stationery"] for m in members),
           "members":sorted(members,key=lambda m:m["doc"]),"selection":"dominant-exact-then-latest-upload"}
    return (by_doc[target["doc"]],proof),"ok"



def select(inspected,company_name,upload_order):
    return select_gate(inspected,company_name,upload_order)[0]


def verify(con,p,draft):
    """Re-check current original bytes and first-use identity/class proof."""
    from . import shared_library
    proof=draft.get("letterFormSelection")
    if not proof:
        return
    require(proof.get("policy")==POLICY and proof.get("selected")==draft["activeTemplate"]
            and 2<=len(proof.get("members",[]))<=12,"Состав равнозначных писем изменился. Обновите черновик.",409)
    current={d["id"]:d for d in p["docs"]}
    members=proof["members"];originals={}
    ids={m["doc"] for m in members}
    ranks={doc:-i for i,doc in enumerate(d["id"] for d in p["docs"] if d["id"] in ids)}
    selected=current.get(proof["selected"])
    require(selected and selected.get("letterDerived",{}).get("classSelection")==proof,
            "Выбор образца не соответствует проверенной группе.",409)
    for m in members:
        doc=current.get(m["doc"])
        require(doc and not doc.get("shared") and doc["scope"]=="organization" and doc["status"] in {"review","confirmed"}
                and doc["revision"]==m["revision"] and doc["digest"]==m["sourceDigest"] and doc.get("added","")==m["added"]
                and ranks.get(doc["id"])==m["uploadRank"],
                "Один из образцов отозван или изменён. Выберите форму заново.",409)
        originals[m["doc"]]=shared_library.source_bytes(con,p,doc)
    key=digest(proof)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return
    company_name=selected["letterDerived"]["companyName"]
    recomputed=[]
    for m in members:
        raw=originals[m["doc"]]
        found=letter_sample.safe_inspect(raw)
        require(found,"Не подтверждена безопасная структура образца.",409)
        derived=letter_sample.derive(raw,preserve_logo=True,company_name=company_name)
        shape=anatomy(found,derived)
        identity=m["identity"]
        text=letter_sample.root_brand(found)
        require(shape==m["anatomy"] and derived["fingerprint"]==m["fingerprint"]
                and letter_sample.equivalence(found,company_name)==m["stationery"]
                and (text if own_pair(text) else None)==identity.get("textProof"),
                "Структура или шапка образца изменилась.",409)
        if identity.get("imageProof"):
            letter_image_brand.verify(con,p,identity["imageProof"])
            pair=own_pair(identity["imageProof"]["proof"])
        else:
            pair=own_pair(text)
        require(pair and pair==identity["exactPair"] and known_company(pair,company_name)
                and all(pair==x["identity"]["exactPair"] and compatible(shape,x["anatomy"]) for x in recomputed),
                "Не подтверждена единая организация и класс бланков.",409)
        recomputed.append(m)
    chosen=representative(recomputed)
    require(chosen["doc"]==proof["selected"] and sum(m["stationery"]==chosen["stationery"] for m in recomputed)==proof["exactClassSize"],
            "Не подтверждён выбор представителя равнозначных бланков.",409)
    with _LOCK:
        _CACHE[key]=True
        while len(_CACHE)>12:
            _CACHE.popitem(last=False)
