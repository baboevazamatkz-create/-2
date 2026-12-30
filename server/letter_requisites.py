"""Proof-bound recipient-only legal requisites from a scoped two-column scan.

These are provisional draft suggestions, not extracted/confirmed graph facts.
No bank accounts, personal contacts, signatories or unrelated party values
are stored. A complete physical page and both exact party headings are mandatory.
"""
import json
import re
import subprocess
import sys
from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from . import extraction, party_names
from .evidence import ref
from .projects import require

_WORKER_POLICY="separate-party-columns-v2"
_POLICY="separate-party-columns-party-block-v3"
_HEADING=re.compile(r"^\s*(?:\d+(?:\.\d+)*[.,)]?\s+)?(?:адреса и (?:банковские|плат[её]жные) реквизиты(?: сторон)?|юридические адреса и реквизиты(?: сторон)?|адреса и реквизиты сторон|реквизиты и адреса сторон)\s*[:.]?\s*$",re.I)
_PAGE=re.compile(r"^Стр\. ([1-9]\d*)(?: · [1-9]\d*)?$")
_ADDRESS=re.compile(r"^(место нахождения|местонахождение|юридический адрес|почтовый адрес|адрес организации|адрес)(?=\s|[:;–—-]|$)\s*[:;–—-]?\s*(.*)$",re.I)
_ADDRESS_KEYS={"место нахождения":"Место нахождения","местонахождение":"Место нахождения",
               "юридический адрес":"Юридический адрес","почтовый адрес":"Почтовый адрес",
               "адрес организации":"Адрес из реквизитов договора","адрес":"Адрес из реквизитов договора"}
_ADDR_CUE=re.compile(r"(?i)(?:\b(?:г|ул|д|оф|стр|корп|кв|п|пос|р-н|обл|респ|пер|пр-кт)\.|\b(?:город|улица|дом|офис|помещение|корпус|строение|район|область|республика|край|поселок|переулок|проспект|шоссе|территория|квартал)\b)")
_FORBID=re.compile(r"(?i)(?:@|https?://|\b(?:телефон|факс|e-mail|email|контакт|директор|подписант|подпись|в лице|банк|бик|р/с|к/с|расч[её]тный сч[её]т|корреспондентский сч[её]т)\b|\bтел[.]?(?=\s|:|$)|(?:\+?7|8)\s*\(?\d{3}\)?[\s-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}|\+\d|\d{10,})")
# The legal-party block ends at an explicit financial or representative
# subsection. Ordinary phone/contact rows are not a boundary: actual
# stationery may place them between postal addresses and tax IDs.
_SUBSECTION=re.compile(r"^\s*(?:(?:банковские|плат[её]жные) реквизиты(?: стороны| организации)?|реквизиты банка|банк(?: получателя)?|наименование банка|бик|р\s*/\s*с|к\s*/\s*с|р\.\s*/\s*с|к\.\s*/\s*с|расч[её]тный сч[её]т|корреспондентский сч[её]т|подписант|подпись|представитель(?: стороны| организации)?|в лице|генеральный директор|директор|с уважением)(?=\s|[№:–—-]|$)",re.I)
_OCR_OOO=re.compile(r"(?<!\w)[ОO0]{3}\s*(?P<quoted>"+party_names.QUOTED+r")",re.I)
_LEGAL_PREFIX=re.compile(r"^(?:"+party_names.SHORT+r"|[ОO0]{3}|"+party_names.LONG+r")(?=\s|[«\"„]|$)",re.I)
_ID_ONLY=re.compile(r"^(ИНН|КПП|ОГРН)\s*[:№]?\s*(\d{9,15})\s*$",re.I)
_ID_PAIR=re.compile(r"^ИНН\s*[:№]?\s*(\d{10}|\d{12})\s*[/;,]\s*КПП\s*[:№]?\s*(\d{9})\s*$",re.I)
_ID_PAIR_ALT=re.compile(r"^ИНН\s*/\s*КПП\s*[:№]?\s*(\d{10}|\d{12})\s*/\s*(\d{9})\s*$",re.I)
_FIELD_ORDER=("Место нахождения","Юридический адрес","Почтовый адрес","Адрес из реквизитов договора","ОГРН","ИНН","КПП")
_EXTRACT=OrderedDict()
_VERIFIED=OrderedDict()
_LOCK=Lock()


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def compact(value):
    return " ".join(value.split())


def positive_id(key,value):
    if not value.isascii() or not value.isdigit() or len(set(value))<2:
        return False
    digits=list(map(int,value))
    if key=="КПП":
        return len(value)==9
    if key=="ИНН" and len(value)==10:
        return sum(a*b for a,b in zip(digits,[2,4,10,3,5,9,4,6,8]))%11%10==digits[-1]
    if key=="ИНН" and len(value)==12:
        return (sum(a*b for a,b in zip(digits,[7,2,4,10,3,5,9,4,6,8]))%11%10==digits[-2]
                and sum(a*b for a,b in zip(digits,[3,7,2,4,10,3,5,9,4,6,8]))%11%10==digits[-1])
    if key=="ОГРН" and len(value) in {13,15}:
        return int(value[:-1])%(11 if len(value)==13 else 13)%10==digits[-1]
    return False


def section(doc):
    coverage=doc.get("pdf_coverage") or {}
    pages={}
    hits=[]
    for row in doc.get("lines",[]):
        m=_PAGE.fullmatch(row.get("ref",""))
        if not m:
            continue
        page=int(m[1]);rows=pages.setdefault(page,[])
        if _HEADING.fullmatch(compact(row.get("text",""))):
            hits.append((page,len(rows),row))
        rows.append(row)
    if len(hits)!=1:
        return None
    page,index,row=hits[0]
    # A heading at the bottom introduces the following page. Do not scan
    # arbitrary pages or attempt to infer a party from unordered merged rows.
    target=page+1 if index>=max(1,len(pages[page])*0.55) else page
    if (not 1<target<=min(coverage.get("total",0),coverage.get("completed",0))
            or page in coverage.get("incomplete",[]) or target in coverage.get("incomplete",[])
            or not pages.get(target)):
        return None
    return {"page":target,"headingRef":row["ref"],"headingHash":sha256(row["text"].encode()).hexdigest()}


def run_worker(raw,page):
    try:
        proc=subprocess.run([sys.executable,"-m","server.letter_requisites_worker",str(page)],
            input=raw,capture_output=True,timeout=55,check=True,env=extraction.parser_environment())
        if len(proc.stdout)>1_000_000:
            return None
        data=json.loads(proc.stdout)
        if data.get("policy")==_WORKER_POLICY and data.get("page")==page:
            return data
    except (ValueError,TypeError,OSError,subprocess.SubprocessError):
        pass
    return None


def bbox(rows):
    return [min(r["bbox"][0] for r in rows),min(r["bbox"][1] for r in rows),
            max(r["bbox"][2] for r in rows),max(r["bbox"][3] for r in rows)]


def same_area(a,b):
    intersection=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    area=lambda v:max(0,v[2]-v[0])*max(0,v[3]-v[1])
    return min(area(a),area(b))>0 and intersection>=.55*min(area(a),area(b))


def evidence(rows):
    return {"bbox":bbox(rows),"rowHashes":[sha256(compact(r["text"]).encode()).hexdigest() for r in rows],
            "minConfidence":min(r["confidence"] for r in rows)}


def aliases(party):
    return {tuple(i) for i in party.get("aliasIdentities",[party["identity"]])}


def heading(rows,parties):
    rows=sorted(rows,key=lambda r:(r["bbox"][1],r["bbox"][0]))
    if not rows:
        return None
    start=0
    # The first nonheading label must be a legal company; no scanning down
    # through bank details to locate an incidental name later in the column.
    while start<min(2,len(rows)) and _HEADING.fullmatch(compact(rows[start]["text"])):
        start+=1
    if start>=len(rows):
        return None
    matches=[]
    for count in range(1,min(3,len(rows)-start)+1):
        group=rows[start:start+count]
        if any(r["clipped"] for r in group):
            continue
        text=compact(" ".join(r["text"] for r in group)).rstrip(":")
        identity=party_names.exact_identity(text)
        normalization={}
        # Only a three-character ООО confusable prefix can be repaired;
        # the quoted name and the declared alias must still match exactly.
        # prove_gate requires the other independent OCR pass to be exact.
        if not identity and (short:=_OCR_OOO.fullmatch(text)):
            identity=party_names.exact_identity("ООО "+short["quoted"])
            normalization={"normalizedPrefix":True}
        for party in parties:
            if identity and tuple(identity) in aliases(party) or compact(text)==compact(party.get("displayCompany","")):
                matches.append((party["role"],count,{**evidence(group),"matchedName":text,**normalization}))
    if not matches or len({m[0] for m in matches})!=1:
        return None
    role,n,proof=min(matches,key=lambda m:m[1])
    return role,proof,rows[start+n:]


def party_block(a,b,parties,role):
    """Joint physical legal-party block, never another entity's fields.

    Bank/representative subsections often follow the legal IDs. If either
    OCR pass sees an explicit subsection boundary, truncate *both* passes
    at its earliest physical y-coordinate. An ambiguous third legal name
    above that shared boundary invalidates the column, even when only one
    pass recognises it. Explicit full and short aliases of this party may
    repeat; no new alias or entity is assigned by mere proximity.
    """
    declared=[p for p in parties if p["role"]==role]
    if len(declared)!=1:
        return None
    allowed=aliases(declared[0])
    boundaries={}
    for method,rows in (("6",a),("4",b)):
        hit=next((r for r in rows if _SUBSECTION.match(compact(r["text"]))),None)
        if hit:
            boundaries[method]=evidence([hit])
    cut=min(v["bbox"][1] for v in boundaries.values()) if boundaries else None
    blocks=[]
    for rows in (a,b):
        block=[r for r in rows if cut is None or r["bbox"][3]<=cut]
        joined=compact(" ".join(r["text"] for r in block))
        for match in party_names.LEGAL.finditer(joined):
            ident=party_names.exact_identity(match[0])
            if not ident or tuple(ident) not in allowed:
                return None
        # A common OCR confusable in the legal form is also a warning of
        # a possible distinct company heading, never a new matched alias.
        for match in _OCR_OOO.finditer(joined):
            ident=party_names.exact_identity("ООО "+match["quoted"])
            if not ident or tuple(ident) not in allowed:
                return None
        # A standalone legal-form prefix with an unreadable/unquoted name
        # might be a new heading. Do not assume it denotes the same entity.
        # Allow a wrapped known alias only when its exact quoted name is
        # recoverable from the same first three physical rows.
        for i,row in enumerate(block):
            if not _LEGAL_PREFIX.match(compact(row["text"])):
                continue
            part=compact(" ".join(r["text"] for r in block[i:i+3]))
            match=party_names.LEGAL.match(part)
            ident=party_names.exact_identity(match[0]) if match else None
            if not ident:
                ocr_match=_OCR_OOO.match(part)
                ident=party_names.exact_identity("ООО "+ocr_match["quoted"]) if ocr_match else None
            if not ident or tuple(ident) not in allowed:
                return None
        blocks.append(block)
    return blocks[0],blocks[1],{"endY":cut,"boundaryProof":boundaries}


def address_shape(text):
    return (7<=len(text)<=220 and not _FORBID.search(text)
            and bool(re.search(r"(?<!\d)\d{6}(?!\d)",text) or _ADDR_CUE.search(text))
            and bool(re.search(r"\d",text)))


def continuation(text):
    return bool(0<len(text)<=110 and not _FORBID.search(text) and _ADDR_CUE.search(text)
                and not _ADDRESS.match(text) and not _ID_ONLY.match(text) and not _ID_PAIR.match(text))


def field_rows(rows):
    found={};disputed=set();seen=set()
    def mark(k):
        if k in seen:
            disputed.add(k)
        seen.add(k)
    def add(k,v,group,confidence):
        v=compact(v)
        if k in disputed:
            return
        if any(r["clipped"] or r["confidence"]<confidence for r in group):
            return
        found[k]={"value":v,**evidence(group)}
    for i,row in enumerate(rows):
        text=compact(row["text"])
        if _SUBSECTION.match(text):
            break
        pair=_ID_PAIR.fullmatch(text) or _ID_PAIR_ALT.fullmatch(text)
        if pair:
            for key,value in (("ИНН",pair[1]),("КПП",pair[2])):
                mark(key)
                if positive_id(key,value):
                    add(key,value,[row],75)
            continue
        ident=_ID_ONLY.fullmatch(text)
        if ident:
            key=ident[1].upper()
            mark(key)
            if positive_id(key,ident[2]):
                add(key,ident[2],[row],75)
            continue
        address=_ADDRESS.fullmatch(text)
        if not address:
            continue
        key=_ADDRESS_KEYS[compact(address[1].casefold())]
        mark(key)
        value=address[2]
        group=[row]
        for nextrow in rows[i+1:i+3]:
            nxt=compact(nextrow["text"])
            # Require physically close lines and explicit address cues;
            # phone/contact or an unlabeled unrelated paragraph is excluded.
            prev=group[-1]["bbox"]
            height=prev[3]-prev[1]
            if nextrow["bbox"][1]-prev[3]>max(20,1.8*height) or _SUBSECTION.match(nxt) or not continuation(nxt):
                break
            group.append(nextrow);value+=" "+nxt
        if address_shape(compact(value)):
            add(key,value,group,60)
    return {k:v for k,v in found.items() if k not in disputed}


def prove_gate(parsed,parties,role):
    if not parsed:
        return None,"worker-unavailable"
    if len(parties)!=2 or len({p["role"] for p in parties})!=2 or role not in {p["role"] for p in parties}:
        return None,"two-party-role-proof-missing"
    # The worker provides physically disjoint rectangles; reject malformed
    # geometry before considering any role/name or field values.
    try:
        w,h=parsed["pageSize"]
        left,right=(parsed["columns"][s]["region"] for s in ("left","right"))
        if (not all(len(rect)==4 and all(type(v) is int for v in rect)
                    and 0<=rect[0]<rect[2]<=w and 0<=rect[1]<rect[3]<=h
                    for rect in (left,right))
                or left[2]>=right[0] or left[1]!=right[1] or left[3]!=right[3]):
            return None,"overlapping-or-invalid-column-regions"
    except (KeyError,TypeError,ValueError):
        return None,"overlapping-or-invalid-column-regions"
    output={};columns={}
    for side in ("left","right"):
        col=parsed["columns"][side]
        passes=col["passes"]
        a=heading(passes["6"],parties);b=heading(passes["4"],parties)
        if not a:
            return None,side+"-heading-psm6-unproved"
        if not b:
            return None,side+"-heading-psm4-unproved"
        if (a[0]!=b[0] or not same_area(a[1]["bbox"],b[1]["bbox"])
                or a[1].get("normalizedPrefix") and b[1].get("normalizedPrefix")):
            return None,side+"-heading-passes-disagree"
        found_role=a[0]
        if found_role in columns:
            return None,"same-party-in-both-columns"
        block=party_block(a[2],b[2],parties,found_role)
        if not block:
            return None,side+"-foreign-entity-before-boundary"
        ar,br,boundary=block
        columns[found_role]={"side":side,"region":col["region"],"headingProof":{"6":a[1],"4":b[1]},
                             "partyBlock":boundary}
        if found_role!=role:
            continue
        x,y=field_rows(ar),field_rows(br)
        for k in _FIELD_ORDER:
            if k in x and y.get(k) and x[k]["value"]==y[k]["value"] and same_area(x[k]["bbox"],y[k]["bbox"]):
                # All declared legal forms supported here are organizations,
                # not individuals/sole proprietors. Their Russian company
                # INN and OGRN lengths are 10 and 13, respectively.
                if k in {"ИНН","ОГРН"} and len(x[k]["value"])!={"ИНН":10,"ОГРН":13}[k]:
                    continue
                output[k]={"value":x[k]["value"],"bbox":x[k]["bbox"],"side":side,
                           "passes":{"6":{k:v for k,v in x[k].items() if k!="value"},
                                     "4":{k:v for k,v in y[k].items() if k!="value"}},"provisional":True}
    if set(columns)!={p["role"] for p in parties}:
        return None,"column-roles-not-bilateral"
    if not output:
        return None,"no-agreeing-recipient-fields"
    return {"policy":_POLICY,"page":parsed["page"],"pageSize":parsed["pageSize"],"pageDigest":parsed["pageDigest"],
            "headingProofs":columns,"fields":output},"ok"



def prove(parsed,parties,role):
    return prove_gate(parsed,parties,role)[0]


def extract_proof(raw,page,candidate):
    try:
        return prove(run_worker(raw,page),candidate["proof"]["parties"],candidate["formalRole"])
    except (KeyError,ValueError,TypeError,IndexError):
        return None


def candidate_key(candidate):
    if not candidate or candidate.get("proofKind")!="pdf-first-raster":
        return ""
    return digest({"requisitesPolicy":_POLICY,**{k:candidate[k] for k in ("doc","revision","sourceDigest","formalRole","proof")}})


def cached(cache,key,calculate):
    with _LOCK:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    value=calculate()
    if value:
        with _LOCK:
            cache[key]=value
            while len(cache)>12:
                cache.popitem(last=False)
    return value


def prepare(con,p,draft,order):
    """Optional bounded read, before artifact assembly; no graph fact changes."""
    from . import shared_library
    candidate=draft.get("letterAddressee",{}).get("provisional")
    key=candidate_key(candidate)
    if not key:
        order.pop("letterRequisiteAttempt",None)
        order.pop("letterRequisiteProof",None)
        return False
    if order.get("letterRequisiteAttempt")==key:
        return False
    order["letterRequisiteAttempt"]=key
    order.pop("letterRequisiteProof",None)
    doc=next((d for d in p["docs"] if d["id"]==candidate["doc"]),None)
    if not doc or doc.get("shared") or doc["scope"]!="project" or doc["revision"]!=candidate["revision"]:
        return False
    location=section(doc)
    if not location:
        return False
    raw=shared_library.source_bytes(con,p,doc)
    extract_key=(key,location["page"])
    proof=cached(_EXTRACT,extract_key,lambda:extract_proof(raw,location["page"],candidate))
    if not proof:
        return False
    # Optional scanned requisites should never prevent a safe name-only
    # letter. Independently repeat the proof before exposing or attaching
    # any value; a disagreement leaves these optional fields absent.
    verified=verified_proof(raw,location["page"],candidate,key,proof)
    if not verified:
        with _LOCK:
            _EXTRACT.pop(extract_key,None)
        return False
    order["letterRequisiteProof"]={**ref(doc,"Стр. "+str(location["page"])),"sourceDigest":doc["digest"],
                                  "key":key,"location":location,"proof":proof,"provisional":True}
    return True


def attach(recipient,order,template):
    candidate=recipient.get("provisional")
    data=order.get("letterRequisiteProof")
    if not data or not candidate or not candidate_key(candidate) or data.get("key")!=candidate_key(candidate):
        return
    # Addresses in the actual recipient slot only when it is a safe,
    # compact derived standalone paragraph; longer information remains
    # visible in the draft registry/ZIP, never silently truncated.
    fields=data["proof"]["fields"]
    address=next(((k,fields[k]["value"]) for k in ("Почтовый адрес","Юридический адрес","Место нахождения","Адрес из реквизитов договора") if k in fields),None)
    in_word=bool(address and template and template.get("derivedLayout")
                 and len(candidate["value"])+len(address[0])+len(address[1])<=175)
    recipient["requisites"]={**data,"wordAddress":address[0] if in_word else ""}
    if in_word:
        candidate["wordAddress"]=address[0]+": "+address[1]


def verified_proof(raw,page,candidate,key,expected):
    def repeated():
        proof=extract_proof(raw,page,candidate)
        return proof if proof==expected else None
    return cached(_VERIFIED,(key,digest(expected)),repeated)


def verify(con,p,recipient):
    from . import shared_library
    data=recipient.get("requisites")
    if not data:
        return
    candidate=recipient.get("provisional")
    require(candidate and data["key"]==candidate_key(candidate),"Связь реквизитов со стороной договора изменилась.",409)
    doc=next((d for d in p["docs"] if d["id"]==data["doc"]),None)
    require(doc and not doc.get("shared") and doc["scope"]=="project" and doc["revision"]==data["revision"]
            and doc["digest"]==data["sourceDigest"] and doc["status"] in {"review","confirmed"}
            and section(doc)==data["location"],"Страница реквизитов изменилась. Обновите черновик.",409)
    raw=shared_library.source_bytes(con,p,doc)
    proof=verified_proof(raw,data["location"]["page"],candidate,data["key"],data["proof"])
    require(proof==data["proof"],"Реквизиты не прошли повторное OCR. Обновите черновик.",409)
