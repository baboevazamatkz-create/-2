"""Bounded reconstruction of organization orders, never a mandate source.

Only native page geometry and safe paragraph formatting cross from a completed
specimen into a new, unsigned document. No old prose, media, recipient, dates,
names, seals, permissions or metadata are reused. User text stays explicitly
attributed to the request; the sole executive label must have separate evidence.
"""
import io
import re
import zipfile
from hashlib import sha256
from datetime import datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Emu, Pt
from fastapi import HTTPException
from lxml.etree import XMLSyntaxError

from . import correspondence, forms, letter_addressee, letter_sample, letter_signatory, matching, party_names
from .evidence import acceptable, current_document, norm, ref, unique
from .extraction import ALIASES

TOPIC="Тема приказа"
BODY="Текст приказа"
COMPANY="Организация приказа"
NUMBER="Номер приказа"
DATE="Дата приказа"
SIGNER="Подписант"
KEYS=(COMPANY,NUMBER,DATE,TOPIC,BODY,SIGNER)
ORDER_TITLE=re.compile(r"^\s*п\s*р\s*и\s*к\s*а\s*з(?=\s|№|$|:|[.-])",re.I)
DIRECTIVE=re.compile(r"^\s*п\s*р\s*и\s*к\s*а\s*з\s*ы\s*в\s*а\s*ю\s*[:.!]?\s*$",re.I)
DATE_LINE=re.compile(r"^\s*(?:от\s+)?\d{1,2}[./-]\d{1,2}[./-]\d{2,4}(?:\s|$)",re.I)
SUBJECT=re.compile(r"^\s*(?:о|об)\s+\S",re.I)
SIGN_LINE=re.compile(r"^\s*(?:генеральный\s+директор|директор|руководитель)\b",re.I)
PREFIX=re.compile(r"^\s*(?:пожалуйста[, ]+)?(?:состав\w*|созда\w*|подготов\w*|оформ\w*|сдела\w*|сформир\w*|сгенерир\w*|напиш\w*)\s+(?:(?:мне|проект|черновик|новый)\s+){0,3}приказ\b",re.I)
FILE_SUFFIX=re.compile(r'\s+(?:по\s+(?:образцу|бланку|форме|шаблону)|на\s+бланке)\s+(?:файл\s+)?[«"]?[^<>\n]{1,240}\.docx[»"]?[.\s]*$',re.I)
PARTIAL_SUFFIX=re.compile(r"\s+с пропусками[.!]?$",re.I)
MAX_SOURCE=12
METRICS=("page_width","page_height","top_margin","bottom_margin","left_margin","right_margin","header_distance","footer_distance")

def wants(query):
    return bool(PREFIX.match(query))

def request_parts(query):
    # Preserve literal case, punctuation and coordinated conditions. Don't
    # turn a mere subject into a factual assertion or an invented directive.
    m=PREFIX.match(query)
    if not m:return "", ""
    tail=FILE_SUFFIX.sub("",query[m.end():].replace("\r\n","\n").replace("\r","\n")).strip()
    tail=PARTIAL_SUFFIX.sub("",tail).strip()
    if not tail or not acceptable(tail) or len(tail)>500 or any(ord(c)<32 and c!="\n" for c in tail):
        return "", ""
    topic=body=""
    explicit=re.fullmatch(r"(?:(?:с|со)\s+(?:текстом|следующим текстом|распоряжением)\s*:\s*|:\s*)(.+)",tail,re.I|re.S)
    if explicit:
        body=explicit.group(1).strip()
    elif SUBJECT.match(tail):
        if ":" in tail:
            topic,body=map(str.strip,tail.split(":",1))
        elif ";" in tail:
            topic,body=map(str.strip,tail.split(";",1))
        else:
            topic=tail
    else:
        # Explicit imperative text supplied after dash, not inferred action.
        if tail.startswith(("—","–","-")):
            body=tail[1:].strip()
    return topic,body

def candidates(graph):
    if graph.blocked or not wants(graph.query):return []
    replaced={d.get("replaces") for d in graph.p["docs"]}
    out=[]
    for d in graph.p["docs"]:
        if (d["id"] in replaced or d.get("shared") or d["status"] not in {"review","confirmed"}
                or not correspondence.own_specimen_document(graph,d) or not d["name"].lower().endswith(".docx")):
            continue
        rows=[r["text"] for r in (d.get("layout") or d.get("lines",[]))[:220]]
        plausible=any(ORDER_TITLE.match(t) or DIRECTIVE.fullmatch(t) for t in rows)
        if d.get("kind")=="authority" or plausible or matching.named_form(d,graph.query):
            out.append(d)
    return out

def derive(raw):
    """A precise native title or a standalone directive + date + subject.
    The latter supports orders whose printed heading was an image. Old
    images are deliberately not transferred, even when they contain a logo.
    """
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        forms.verify_letter_reconstruction_source(z)
    old=Document(io.BytesIO(raw))
    if len(old.sections)!=1 or len(old.paragraphs)>300 or len(old.tables)>12:
        return None
    ps=old.paragraphs
    texts=[p.text.strip() for p in ps]
    if any(re.match(r"^\s*(?:доверенность|договор|акт\s+освидетельствования|протокол|коммерческое предложение)\b",t,re.I) for t in texts[:15]):
        return None
    heads=[i for i,t in enumerate(texts[:35]) if ORDER_TITLE.match(t)]
    directives=[i for i,t in enumerate(texts[:80]) if DIRECTIVE.fullmatch(t)]
    dates=[i for i,t in enumerate(texts[:35]) if DATE_LINE.match(t)]
    subjects=[i for i,t in enumerate(texts[:35]) if SUBJECT.match(t)]
    if len(directives)!=1 or len(heads)>1:
        return None
    anchor=directives[0]
    if not heads and not (any(i<anchor for i in dates) and any(i<anchor for i in subjects)):
        return None
    if heads and heads[0]>=anchor:
        return None
    signer=next((i for i,t in enumerate(texts) if i>anchor and SIGN_LINE.match(t)),None)
    body=next((i for i,t in enumerate(texts) if i>anchor and t and (signer is None or i<signer)),None)
    sec=old.sections[0]
    metrics=[int(getattr(sec,key) or 0) for key in METRICS]
    if not all(0<v<50_000_000 for v in metrics[:2]) or any(v<0 or v>20_000_000 for v in metrics[2:]):
        return None
    out=Document()
    out.styles["Normal"].font.size=Pt(12)
    for key,val in zip(METRICS,metrics):setattr(out.sections[0],key,Emu(val))
    def para(text,i=None,align=None):
        p=out.add_paragraph(text)
        if i is not None:
            letter_sample._apply_style(p,ps[i])
        if align is not None:p.alignment=align
        return p
    para("{{"+COMPANY+"}}",align=WD_ALIGN_PARAGRAPH.CENTER)
    title=para("ПРИКАЗ",heads[0] if heads else None,WD_ALIGN_PARAGRAPH.CENTER)
    title.runs[0].bold=True
    para("{{"+DATE+"}}                                      № {{"+NUMBER+"}}",next((i for i in dates if i<anchor),None))
    para("{{"+TOPIC+"}}",next((i for i in subjects if i<anchor),None))
    directive=para("ПРИКАЗЫВАЮ:",anchor);directive.runs[0].bold=True
    para("{{"+BODY+"}}",body)
    para("{{"+SIGNER+"}}                         __________________",signer)
    out.sections[0].header.paragraphs[0].text="ЧЕРНОВИК · приказ не подписан и не издан"
    out.core_properties.title="Черновик приказа"
    out.core_properties.author=""
    buf=io.BytesIO();out.save(buf);clean=buf.getvalue()
    layout,slots=forms.inspect_word(clean,{**ALIASES,**{k.casefold():k for k in KEYS}})
    slots=[s for s in slots if s["raw"].startswith("{{")]
    if len(slots)!=len(KEYS) or set(s["key"] for s in slots)!=set(KEYS):return None
    with zipfile.ZipFile(io.BytesIO(clean)) as z:
        fingerprint=sha256(z.read("word/document.xml")).hexdigest()
    # Margins may vary slightly between filled orders on the same page format.
    return dict(raw=clean,layout=layout,slots=slots,fingerprint=fingerprint,metrics=metrics)

def recognize(graph,load_original,report):
    docs=candidates(graph)
    reference=matching.form_reference(graph.query)
    if reference:
        docs=[d for d in docs if matching.named_form(d,graph.query)]
    if not docs:
        report["reason"]="order_missing";return None
    if len(docs)>MAX_SOURCE or sum(d["size"] for d in docs)>48*1024*1024:
        report["reason"]="limit";return None
    matches=[]
    for d in docs:
        try:r=derive(load_original(d))
        except (HTTPException, ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile, XMLSyntaxError):r=None
        if r:matches.append((d,r))
    if not matches:
        report["reason"]="order_missing";report["options"]=[ref(d,"Образец приказа") for d in docs];return None
    # Page size must match; normal margin adjustments within 1 cm vertically,
    # 0.5 cm horizontally and 0.25 cm header/footer are compatible.
    tolerances=(1000,1000,360045,360045,180000,180000,90000,90000)
    compatible=all(max(r["metrics"][i] for _,r in matches)-min(r["metrics"][i] for _,r in matches)<=limit
                   for i,limit in enumerate(tolerances))
    if not compatible or reference and len(matches)!=1:
        report["reason"]="ambiguous";report["options"]=[ref(d,"Образец приказа") for d,_ in matches];return None
    d,r=max(matches,key=lambda pair:(pair[0].get("added",""),pair[0].get("version",0),pair[0]["id"]))
    d["orderDerived"]=dict(revision=d["revision"],digest=d["digest"],blocks=sorted(d["blocks"]),
                           scope=d["scope"],layout=r["layout"],slots=r["slots"],
                           fingerprint=r["fingerprint"],metrics=r["metrics"])
    return d

def derived_layouts(graph,selected=""):
    result=[]
    for d in candidates(graph):
        m=d.get("orderDerived")
        if (not m or selected and d["id"]!=selected or m["revision"]!=d["revision"]
                or m["digest"]!=d["digest"] or m["scope"]!=d["scope"] or m["blocks"]!=sorted(d["blocks"])):
            continue
        result.append(dict(d,kind="custom_form",status="review",facts=[],layout=m["layout"],lines=m["layout"],
                           slots=m["slots"],formProfile=None,derivedOrder=True))
    return result

def request_value(key,value,label):
    return [dict(id="request-"+key,doc="request",ref=label,kind="request",name="Поручение",version=1,key=key,value=value)] if value else []

def values(graph,template,order,key):
    topic,body=request_parts(order["query"])
    if key==TOPIC:return request_value(key,topic,"Дословная тема приказа из поручения")
    if key==BODY:return request_value(key,body,"Дословные распоряжения пользователя, не факт и не изданный приказ")
    if key==DATE:return request_value(key,order.get("orderDate",""),"Дата создания черновика · местное время")
    if key==SIGNER:
        executive=letter_signatory.executive(graph,template,allow_pending=False)
        return [executive["confirmed"]] if executive.get("confirmed") else []
    if key==COMPANY:
        own,_=letter_addressee.own_identity(graph,template)
        values=[]
        if own:
            for row in graph.rows("card"):
                if (row.valid() and not row.doc.get("shared") and not row.doc.get("ocr")
                        and correspondence.own_scope_document(graph,row.doc)
                        and current_document(graph.p["id"],row.doc)):
                    for k in letter_addressee.ROLES:
                        values.extend(f for f in row.get(k) if f.get("original") and f.get("confidence")=="text"
                                      and party_names.equal_identity(own,f["value"]))
        val=unique(values)
        return [dict(val,key=COMPANY)] if val else []
    return []

def creation_date(order):
    try:return datetime.fromisoformat(order["created"]).astimezone().strftime("%d.%m.%Y")
    except (ValueError,KeyError):return ""
