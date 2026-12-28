"""Safe layout-only derivation from completed tabular native DOCX specimens.

No previous cell values, names, signatures, comments or pictures survive. A
fresh package retains structural grid, cells and merges, page geometry and
safe formatting. Recognised schema labels/explicit slots are carried as empty
editable fields; unknown contents are removed, never treated as evidence.
"""
import io
import json
import re
import zipfile
from copy import deepcopy
from hashlib import sha256

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu
from fastapi import HTTPException

from . import correspondence, forms, matching
from .evidence import current_document, mentioned, norm, ref
from .extraction import ALIASES

W=forms.W
TITLE=re.compile(r"^(?:аоср|акт|протокол|лист|карточка|ведомость|журнал|отч[её]т|форма|наряд|справка|записка|реестр|чек-лист|опись|таблица|заключение|план|график|заявка|приложение)\b",re.I)
SCHEMA_WORD=re.compile(r"\b(?:представител|наименование|номер|дата|сведени|документ|основани|перечен|подпис|результат|характеристик|вид|место|примечани|объект|организаци|лицо)\w*",re.I)
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MAX_CELLS=4000
MAX_ROWS=250


def _title(raw):
    text=" ".join(raw.split())
    text=re.split(r"\s*(?:№|N[°o]\.?|от\s+\d)\s*",text,maxsplit=1,flags=re.I)[0].strip(" :;.-")
    if not TITLE.match(text) or not 3<=len(text)<=120 or re.search(r"\d|[«»@]|\b(?:ООО|АО|ИП|ТОО)\b",text):
        return ""
    return text


def _title_matches(title,query):
    if not title:
        return False
    q=norm(query)
    if re.search(r"\bаоср\b",q) and re.search(r"\bаоср\b|акт\s+освидетельствовани\w*\s+скрыт\w*\s+работ",norm(title)):
        return True
    return bool(matching.title_score({"layout":[{"ref":"Абзац 1","text":title}]},query))


def _generic(query,title):
    match=matching.CREATE.search(norm(query))
    if not match:
        return False
    tail=norm(query)[match.end():].strip()
    tail=re.split(r"\s+по (?:образцу|форме|бланку)\s+",tail,maxsplit=1)[0].strip()
    return bool(re.fullmatch(r"(?:мне\s+)?(?:акт|лист|форму|ведомость|протокол)(?:\s+с пропусками)?",tail)
                and matching.terms(tail.split()[0]) & matching.terms(title.split()[0]))


def _source_candidates(graph):
    if graph.blocked or not matching.creation(graph.query):
        return []
    root=graph.p["blocks"][0]["id"]
    replaced={d.get("replaces") for d in graph.p["docs"]}
    result=[]
    # A filled specimen intentionally may come from an old object. It is not
    # admitted to Evidence and contributes zero facts; use only the authorized
    # native form base, not the graph's fact-filtered document list.
    for d in graph.p["docs"]:
        if d.get("shared") or d["id"] in replaced or d["status"] not in {"review","confirmed"} or not d["name"].lower().endswith(".docx"):
            continue
        own=correspondence.own_scope_document(graph,d)
        knowledge=(d["scope"]=="knowledge" and
                   (d.get("scopeExplicit",True) or any(b["type"]=="knowledge" and b["id"] in d["blocks"] for b in graph.blocks.values()))
                   and all(b["type"] in {"knowledge","project"} for b in graph.blocks.values() if b["id"] in d["blocks"]))
        if not (own or knowledge):
            continue
        # No need to scan unrelated sources without a plausible table-form
        # title in name or extracted first lines. Explicit filename is allowed.
        texts=[re.sub(r"^\s*\d+[.)-]\s*","",d["name"].rsplit(".",1)[0])]+[l["text"] for l in (d.get("layout",[]) or d.get("lines",[]))[:200]]
        direct=any(_title_matches(_title(t),graph.query) or _generic(graph.query,_title(t) or "") for t in texts if _title(t))
        # A table extractor may join the title with neighbouring cells.
        possible=any(TITLE.match(" ".join(t.split())) for t in texts)
        if direct or possible or mentioned(d["name"],graph.query):
            result.append(d)
    return result


def _properties(parent, source, names):
    if source is None:
        return
    keep=OxmlElement("w:"+ET_LOCAL(source.tag))
    for node in source:
        if ET_LOCAL(node.tag) not in names:
            continue
        if any((n.text or "").strip() or any(a.startswith(R) for a in n.attrib) for n in node.iter()):
            continue
        keep.append(deepcopy(node))
    if len(keep):
        parent.append(keep)


def ET_LOCAL(tag):
    return tag.rsplit("}",1)[-1]


def _paragraph(target, old, text):
    p=OxmlElement("w:p")
    if old is not None:
        _properties(p,old.find(W+"pPr"),{"jc","spacing","ind","keepNext","keepLines","pageBreakBefore","widowControl","tabs","pBdr","shd","textAlignment"})
    if text:
        run=OxmlElement("w:r")
        if old is not None:
            old_run=next((r for r in old.iter(W+"r") if any((n.text or "").strip() for n in r.iter(W+"t"))),None)
            if old_run is not None:
                _properties(run,old_run.find(W+"rPr"),{"rFonts","b","i","sz","szCs","u","color","highlight","vertAlign","spacing","position"})
        t=OxmlElement("w:t")
        t.set("{http://www.w3.org/XML/1998/namespace}space","preserve")
        t.text=text
        run.append(t);p.append(run)
    target.append(p)


def _cell_text(tc):
    return "\n".join(forms.content(p) for p in tc if p.tag==W+"p").strip()


def _schema(text):
    value=" ".join(text.split()).strip()
    if not value:
        return ("","",False)
    explicit=[]
    for mark in forms.SLOT.finditer(value):
        key=ALIASES.get((mark[1] or mark[2] or "").strip().casefold())
        if key:
            explicit.append(key)
    if explicit:
        return (" ".join("{{"+k+"}}" for k in dict.fromkeys(explicit)),"",True)
    key=ALIASES.get(value.strip(" :.").casefold())
    if key:
        return (value.strip(),key,False)
    if ":" in value:
        label,rest=value.split(":",1)
        key=ALIASES.get(label.strip(" .").casefold())
        if key:
            return (label.strip()+": {{"+key+"}}" if rest.strip() else label.strip()+":",key if not rest.strip() else "",bool(rest.strip()))
        # Unmapped static schema label only when clearly a label, never its old
        # value, numbers, names, or arbitrary prose. Its value stays manual.
        if 4<=len(label)<=100 and SCHEMA_WORD.search(label) and not re.search(r"\d|[«»@]|\b(?:ООО|АО|ИП|ТОО)\b|[.!?]",label):
            return (label.strip()+": ⟦Уточнить значение⟧" if rest.strip() else label.strip()+":","",True)
    return ("","",False)


def inspect(raw,query,named=False):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        forms.verify_passive(z)
    doc=Document(io.BytesIO(raw))
    if len(doc.sections)!=1 or not 1<=len(doc.tables)<=8:
        return None
    nrows=sum(len(t._tbl.findall(W+"tr")) for t in doc.tables)
    ncells=sum(len(t._tbl.findall(".//"+W+"tc")) for t in doc.tables)
    if nrows>MAX_ROWS or ncells>MAX_CELLS or any(t._tbl.findall(".//"+W+"tbl") for t in doc.tables):
        return None
    titles=[]
    for p in doc.paragraphs[:8]:
        if (t:=_title(p.text)):
            titles.append(t)
    for table in doc.tables:
        for row in table._tbl.findall(W+"tr"):
            for tc in row.findall(W+"tc"):
                if (t:=_title(_cell_text(tc))):
                    titles.append(t)
    titles=list(dict.fromkeys(titles))
    matches=[t for t in titles if _title_matches(t,query)]
    if named and not matches:
        # A named source must still be a recognisable form and must not
        # contradict a specific requested deliverable.
        matches=[t for t in titles if _generic(query,t)]
        lead=re.split(r"по (?:образцу|форме|бланку)\s+",matching.delivery_tail(query),maxsplit=1)[0].strip()
        if not matches and lead in {"","документ","форму","бланк","черновик"} and len(titles)==1:
            matches=titles
    if not matches:
        matches=[t for t in titles if _generic(query,t)]
    if len(matches)!=1:
        return None
    return doc,matches[0]


def derive(raw,query,named=False):
    inspected=inspect(raw,query,named)
    if inspected is None:
        return None
    old,title=inspected
    out=Document()
    for k in ("page_width","page_height","top_margin","bottom_margin","left_margin","right_margin","header_distance","footer_distance"):
        if getattr(old.sections[0],k) is not None:
            setattr(out.sections[0],k,getattr(old.sections[0],k))
    body=out._element.body
    sect=body.find(W+"sectPr")
    removed=0
    title_written=False
    for child in old._element.body:
        if child.tag==W+"p":
            original=forms.content(child)
            t=_title(original)
            if t and norm(t)==norm(title) and not title_written:
                text=title;title_written=True
            else:
                text,key,_=_schema(original)
                if key:
                    text+=" {{"+key+"}}"
                if original.strip() and not text:
                    removed+=1
            holder=OxmlElement("w:customXml")
            _paragraph(holder,child,text)
            sect.addprevious(holder[0])
        elif child.tag==W+"tbl":
            table=OxmlElement("w:tbl")
            _properties(table,child.find(W+"tblPr"),{"tblW","jc","tblInd","tblBorders","shd","tblLayout","tblCellMar","tblLook","bidiVisual","tblCellSpacing"})
            grid=child.find(W+"tblGrid")
            if grid is not None:
                _properties(table,grid,{"gridCol"})
            for row in child.findall(W+"tr"):
                tr=OxmlElement("w:tr")
                _properties(tr,row.find(W+"trPr"),{"trHeight","cantSplit","tblHeader","gridBefore","gridAfter","wBefore","wAfter","jc","tblCellSpacing"})
                cells=row.findall(W+"tc")
                rendered=[]
                for cell in cells:
                    original=_cell_text(cell)
                    if _title(original) and norm(_title(original))==norm(title) and not title_written:
                        result=(title,"",True);title_written=True
                    else:
                        result=_schema(original)
                    rendered.append(list(result))
                # Convert a recognized label and its immediate value cell to
                # a named blank, preserving both physical cells and span.
                for i,(text,key,_) in enumerate(rendered):
                    if not key:
                        continue
                    if i+1<len(cells) and not rendered[i+1][0] and _cell_text(cells[i+1]).strip():
                        rendered[i+1][0]="{{"+key+"}}"
                    else:
                        rendered[i][0]=text+" {{"+key+"}}"
                for cell,(text,key,_) in zip(cells,rendered):
                    if _cell_text(cell).strip() and not text:
                        removed+=1
                    tc=OxmlElement("w:tc")
                    _properties(tc,cell.find(W+"tcPr"),{"tcW","gridSpan","vMerge","hMerge","tcBorders","shd","tcMar","vAlign","textDirection","noWrap","fitText","hideMark"})
                    first=cell.find(W+"p")
                    _paragraph(tc,first,text)
                    tr.append(tc)
                table.append(tr)
            sect.addprevious(table)
    if not title_written:
        return None
    out.sections[0].header.paragraphs[0].text="ЧЕРНОВИК · производная разметка формы"
    out.core_properties.author=""
    out.core_properties.title="Производная разметка формы"
    buf=io.BytesIO();out.save(buf);clean=buf.getvalue()
    layout,slots=forms.inspect_word(clean,ALIASES)
    if not slots or not all(s["key"] for s in slots):
        return None
    with zipfile.ZipFile(io.BytesIO(clean)) as z:
        fingerprint=sha256(z.read("word/document.xml")).hexdigest()
    return dict(raw=clean,title=title,layout=layout,slots=slots,
                fingerprint=fingerprint,removed=removed)


def recognize(graph,load_original):
    docs=_source_candidates(graph)
    named=[d for d in docs if mentioned(d["name"],graph.query)]
    if len(named)>1:
        return None
    docs=named or docs
    if not 1<=len(docs)<=12 or sum(d["size"] for d in docs)>48*1024*1024:
        return None
    candidates=[]
    for d in docs:
        try:
            result=derive(load_original(d),graph.query,bool(named))
        except (ValueError,TypeError,KeyError,AttributeError,zipfile.BadZipFile,HTTPException):
            result=None
        if result:
            candidates.append((d,result))
        elif named or any(_title_matches(_title(t),graph.query) or _generic(graph.query,_title(t))
                          for t in [re.sub(r"^\s*\d+[.)-]\s*","",d["name"].rsplit(".",1)[0])]+[l["text"] for l in (d.get("layout",[]) or d.get("lines",[]))[:200]] if _title(t)):
            # A specifically plausible but unsupported specimen is ambiguous,
            # not authority to choose another layout.
            return None
    if len(candidates)!=1:
        return None
    d,result=candidates[0]
    d["tableDerived"]=dict(revision=d["revision"],digest=d["digest"],blocks=sorted(d["blocks"]),
                           scope=d["scope"],query=graph.query,title=result["title"],
                           layout=result["layout"],slots=result["slots"],
                           fingerprint=result["fingerprint"],removed=result["removed"],named=bool(named))
    return d


def derived_layouts(graph,selected=""):
    result=[]
    for d in _source_candidates(graph):
        meta=d.get("tableDerived")
        if not meta or selected and d["id"]!=selected or (
            meta["revision"]!=d["revision"] or meta["digest"]!=d["digest"] or meta["scope"]!=d["scope"]
            or meta["blocks"]!=sorted(d["blocks"]) or norm(meta["query"])!=norm(graph.query)
        ):
            continue
        result.append(dict(d,kind="custom_form",status="review",facts=[],layout=meta["layout"],
                           slots=meta["slots"],formProfile=None,derivedTable=True))
    return result
