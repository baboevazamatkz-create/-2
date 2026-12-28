"""Provisional own identity from the one vetted leading stationery graphic.

This is separate from textual branding and never supplies a confirmed field.
Only the original first direct paragraph's banner may be examined, not
arbitrary drawings, recipient paragraphs or signatures.
"""
import io
import json
from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from PIL import Image

from . import extraction, letter_sample, party_names
from .evidence import ref
from .projects import require

_CACHE=OrderedDict()
_LOCK=Lock()


def banner_gate(found):
    """Non-sensitive diagnostic: source geometry only, never company text."""
    if not found:
        return None,"layout-unrecognized"
    if not found["logo"]:
        return None,"no-vetted-leading-graphic"
    if found["doc"].paragraphs[0].text.strip():
        return None,"first-paragraph-not-graphic-only"
    logo=found["logo"]
    if logo["width"]<2_800_000:
        return None,"display-width"
    if logo["width"]<2*logo["height"]:
        return None,"display-aspect"
    with Image.open(io.BytesIO(logo["blob"])) as image:
        if image.width<600 or image.height<100:
            return None,"pixel-size"
        if image.width<2*image.height:
            return None,"pixel-aspect"
    return logo,"ok"


def banner(found):
    return banner_gate(found)[0]


def read_gate(logo):
    try:
        parsed=extraction.parse_worker("png",logo["blob"],timeout=35)
    except (ValueError,TypeError,OSError):
        return None,"ocr-worker-failed"
    if not parsed.get("ocr"):
        return None,"ocr-not-performed"
    if parsed.get("warnings"):
        return None,"ocr-warnings"
    rows=parsed.get("lines",[])[:32]
    content=[]; intervals=[]; pos=0
    for row in rows:
        value=" ".join(row["text"].split())
        if not value:
            continue
        content.append(value);intervals.append((pos,pos+len(value),row,value));pos+=len(value)+1
    text=" ".join(content)
    pair,reason=party_names.image_brand_pair_gate(text)
    if not pair:
        return None,reason
    selected=[(r,v) for a,b,r,v in intervals if a<pair["end"] and pair["start"]<b]
    if not selected:
        return None,"no-source-rows"
    return {"full":pair["full"],"short":pair["short"],"abbreviationRead":pair["abbreviationRead"],
            "imageDigest":logo["digest"],"originalImageDigest":logo["originalDigest"],
            "width":logo["width"],"height":logo["height"],
            "graphicRef":"Абзац 1 · ведущее изображение",
            "rowHashes":{r["ref"]:sha256(v.encode()).hexdigest() for r,v in selected},
            "lowConfidence":any(r["ref"] in parsed.get("uncertain",[]) for r,_ in selected),
            "method":"leading-raster-full-short-v1"},"ok"


def read(logo):
    return read_gate(logo)[0]


def derive_gate(doc,found):
    logo,reason=banner_gate(found)
    if not logo:
        return None,reason
    proof,reason=read_gate(logo)
    if proof:
        return {**ref(doc,proof["graphicRef"]),"sourceDigest":doc["digest"],"proof":proof,"provisional":True},"ok"
    return None,reason


def derive(doc,found):
    return derive_gate(doc,found)[0]


def verify(con,p,candidate):
    from . import shared_library
    doc=next((d for d in p["docs"] if d["id"]==candidate["doc"]),None)
    require(doc and not doc.get("shared") and doc["scope"]=="organization"
            and doc["status"] in {"review","confirmed"} and doc["revision"]==candidate["revision"]
            and doc["digest"]==candidate["sourceDigest"],
            "Исходное изображение собственной организации изменилось. Обновите черновик.",409)
    raw=shared_library.source_bytes(con,p,doc)
    found=letter_sample.safe_inspect(raw)
    logo=banner(found)
    proof=candidate["proof"]
    require(logo and logo["digest"]==proof["imageDigest"] and logo["originalDigest"]==proof["originalImageDigest"]
            and logo["width"]==proof["width"] and logo["height"]==proof["height"],
            "Ведущая шапка бланка не совпала с исходным изображением.",409)
    # Re-extract on first delivery independently of initial recognition.
    # Later deliveries still recheck original bytes and geometry; cached
    # extraction proof is keyed to both image bytes and complete proof.
    key=(logo["digest"],logo["originalDigest"],sha256(json.dumps(proof,sort_keys=True,ensure_ascii=False).encode()).hexdigest())
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return
    require(read(logo)==proof,"Не удалось перепроверить OCR шапки бланка.",409)
    with _LOCK:
        _CACHE[key]=True
        while len(_CACHE)>12:
            _CACHE.popitem(last=False)
