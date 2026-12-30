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
from lxml.etree import XMLSyntaxError

from . import correspondence, form_fields, forms, matching
from .evidence import current_document, mentioned, norm, ref
from .extraction import ALIASES

W=forms.W
TITLE=re.compile(r"^(?:акт|протокол|лист|карточка|ведомость|журнал|отч[её]т|форма|наряд|справка|записка|реестр|чек-лист|опись|таблица|заключение|план|график|заявка|приложение)\b",re.I)
SCHEMA_WORD=re.compile(r"\b(?:представител|наименование|номер|дата|сведени|документ|основани|перечен|подпис|результат|характеристик|вид|место|примечани|объект|организаци|лицо)\w*",re.I)
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MAX_CELLS=4000
MAX_ROWS=250
MAX_TABLES=32
MAX_TABLE_DEPTH=3


def _title(raw):
    text=" ".join(raw.split())
    text=re.split(r"\s*(?:№|N[°o]\.?|от\s+\d)\s*",text,maxsplit=1,flags=re.I)[0].strip(" :;.-")
    if not TITLE.match(text) or not 3<=len(text)<=120 or re.search(r"\d|[«»@]|\b(?:ООО|АО|ИП|ТОО)\b",text):
        return ""
    return text


def _purpose_prefixes(query):
    """A deliverable can itself contain a preposition, so check each
    explicit boundary. Never match words from the subject of the request."""
    tail = matching.delivery_tail(query)
    boundaries = re.finditer(
        r"\s+(?:для|по|на|согласно|в отношении|о|об|с пропусками)\b", tail)
    return [tail[:m.start()].strip() for m in boundaries] + [tail]


def _title_matches(title,query):
    if not title:
        return False
    normalized = norm(title)
    prefixes = _purpose_prefixes(query)
    # AOSR is a specifically named statutory subtype, not an incidental
    # mention anywhere in the work description.
    if any(re.fullmatch(r"(?:аоср|акт\s+(?:освидетельствовани\w*\s+)?скрыт\w*\s+работ)", p)
           for p in prefixes):
        return bool(re.fullmatch(r"акт\s+освидетельствовани\w*\s+скрыт\w*\s+работ",normalized))
    tokens = matching.terms(title)
    separators = re.compile(r"\b(?:для|по|на|согласно|в отношении|о|об)\b")
    # Small connecting words are absent from terms(). Keep them here so
    # "акт на монтаж..." is not mistaken for the exact title "акт монтажа..."
    # merely because the subject group has matching nouns.
    joins = separators.findall(normalized)
    # Do not permit a generic or shorter title to win a more specific
    # request (e.g. акт освидетельствования работ vs демонтажных работ).
    return len(tokens)>1 and any(matching.terms(p)==tokens and separators.findall(p)==joins for p in prefixes)


def _generic(query,title):
    match=matching.CREATE.search(norm(query))
    if not match:
        return False
    tail=norm(query)[match.end():].strip()
    tail=re.split(r"\s+по (?:образцу|форме|бланку)\s+",tail,maxsplit=1)[0].strip()
    return bool(re.fullmatch(r"(?:мне\s+)?(?:акт|лист|форму|ведомость|протокол|карточку|журнал|отч[её]т|наряд|справку|записку|реестр|заявку|опись)(?:\s+с пропусками)?",tail)
                and matching.terms(tail.split()[0]) & matching.terms(title.split()[0]))


def _preview_titles(doc):
    # Preview only, never authority to reproduce or choose the form.
    # Native table headings may be split across short adjacent lines.
    lines=[l["text"] for l in (doc.get("layout",[]) or doc.get("lines",[]))[:180]]
    combined=[_title(first)+" "+_qualifier(second) for first,second in zip(lines,lines[1:])
              if len(matching.terms(_title(first)))==1 and _qualifier(second)]
    return [doc["name"].rsplit(".",1)[0],*lines,*combined]


def _plausible(doc,query):
    return any(_title_matches(_title(t),query) or _generic(query,_title(t))
               for t in _preview_titles(doc) if _title(t))


def _source_candidates(graph):
    if graph.blocked or not matching.creation(graph.query):
        return []
    replaced={d.get("replaces") for d in graph.p["docs"]}
    result=[]
    eligible=[]
    # A filled specimen intentionally may come from an old object. It is not
    # admitted to Evidence and contributes zero facts; use only the authorized
    # native form base, not the graph's fact-filtered document list.
    for d in graph.p["docs"]:
        if d.get("shared") or d["id"] in replaced or d["status"] not in {"review","confirmed"} or not d["name"].lower().endswith(".docx"):
            continue
        own=correspondence.own_specimen_document(graph,d)
        knowledge=(d["scope"]=="knowledge" and
                   (d.get("scopeExplicit",True) or any(b["type"]=="knowledge" and b["id"] in d["blocks"] for b in graph.blocks.values()))
                   and all(b["type"] in {"knowledge","project"} for b in graph.blocks.values() if b["id"] in d["blocks"]))
        if not (own or knowledge):
            continue
        eligible.append(d)
        # No need to scan unrelated sources without a plausible table-form
        # title in name or extracted first lines. Explicit filename is allowed.
        texts=_preview_titles(d)
        direct=any(_title_matches(_title(t),graph.query) or _generic(graph.query,_title(t) or "") for t in texts if _title(t))
        # A table extractor may join the title with neighbouring cells.
        possible=any(TITLE.match(" ".join(t.split())) for t in texts)
        if direct or possible or mentioned(d["name"],graph.query):
            result.append(d)
    # Real forms frequently place their title after multiple participant rows;
    # if the extraction projection gives no plausible title, try the bounded
    # explicit base itself rather than assume the document is absent.
    return eligible if len(eligible)<=12 else result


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


SCHEMA_HINT=re.compile(r"\b(?:наименование|указать|указывается|сведения|перечень|следующ|представител|лицо|место|характеристик|результат|документ|номер|фамили|должност|дата|подпис)\w*",re.I)


def _safe_schema_label(label):
    """Recognise only structural wording, not a previous cell's value."""
    label=label.strip()
    # Leading item numbers are schema numbering, not a date/quantity.
    core=re.sub(r"^\d{1,2}[.)]\s+","",label)
    if not 4<=len(core)<=180 or not SCHEMA_HINT.search(core):
        return False
    if re.search(r"\d|[«»@:/;]|\b(?:ООО|АО|ИП|ТОО|мы|нами|уже|выполнили|передали)\b",core,re.I):
        return False
    words=re.findall(r"[^\W_]+",core)
    if any(w[:1].isupper() and w not in {"ИНН","КПП","ОГРН","СРО","ФИО","РФ","БИН"} for w in words[1:]):
        return False
    return True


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
        if _safe_schema_label(label):
            return (label.strip()+": ⟦Уточнить значение⟧" if rest.strip() else label.strip()+":","",True)
    # Common printed form annotations in parentheses and numbered schema
    # prompts are retained only after structural validation. Never copy free
    # unlabelled prose or other cell values.
    if (re.fullmatch(r"\([^()]+(?:\([^()]+\)[^()]*)?\)",value)
        or re.match(r"^\d{1,2}[.)]\s+",value)) and _safe_schema_label(value):
        return (value,"",True)
    return ("","",False)


QUALIFIER=re.compile(r"^(?:освидетельствовани|при[её]мк|провер|испытан|контрол|обследован|осмотр|монтаж|выполнени|выполненн|передач|уч[её]т|инспекц|температур|техническ|согласован|регистрац|качеств|измерени|замер|комисси|дефект|входн|выходн|допуск|обслуживан|ремонт|работ)\w*",re.I)


def _qualifier(raw):
    text=" ".join(raw.split())
    text=re.split(r"\s*(?:№|N[°o]\.?|от\s+\d)\s*",text,maxsplit=1,flags=re.I)[0].strip(" :;.-")
    if not QUALIFIER.match(text) or not 5<=len(text)<=100:
        return ""
    if not re.fullmatch(r"[А-Яа-яЁё -]+",text) or re.search(r"\b(?:ООО|АО|ИП|ТОО|по договору)\b",text,re.I):
        return ""
    return text


def _row_cells(row):
    """Use physical grid coordinates, including sparse rows and merged spans."""
    before=row.find(W+"trPr/"+W+"gridBefore")
    col=int(before.get(W+"val","0")) if before is not None else 0
    result=[]
    for tc in row.findall(W+"tc"):
        grid=tc.find(W+"tcPr/"+W+"gridSpan")
        span=int(grid.get(W+"val","1")) if grid is not None else 1
        if span<1:
            return []
        result.append((col,span,tc));col+=span
    return result


def _headings(doc):
    """First structural heading per document family, never later references.

    A bare family token can join one unique nearby qualifier. Merged spans
    may change their starting column between adjacent rows. Do not require
    equal starting coordinates, and never join a disjoint column.
    """
    found={}
    def add(node,raw,neighbors=()):
        title=_title(raw)
        if not title:
            return
        family=norm(title).split()[0]
        if family in found:
            return
        parts={node:title}
        if len(matching.terms(title))==1:
            valid=[(target,_qualifier(text)) for target,text in neighbors if target is not None and _qualifier(text)]
            # The same cell can be reachable through only one physical
            # direction; two genuinely different labels are ambiguous.
            valid=list({id(target):(target,qualifier) for target,qualifier in valid}.values())
            if len(valid)==1:
                next_node,qualifier=valid[0]
                parts[next_node]=qualifier
                title=title+" "+qualifier
        found[family]=(title,parts)
    children=list(doc._element.body)
    for i,child in enumerate(children):
        if child.tag==W+"p":
            following=children[i+1] if i+1<len(children) and children[i+1].tag==W+"p" else None
            add(child,forms.content(child),[(following,forms.content(following))] if following is not None else [])
        elif child.tag==W+"tbl":
            # A legitimate form title can follow a large participant header.
            # The whole table is bounded already by MAX_ROWS/MAX_CELLS.
            rows=child.findall(W+"tr")
            grid=[_row_cells(row) for row in rows]
            for ri,cells in enumerate(grid):
                for ci,(col,span,tc) in enumerate(cells):
                    neighbors=[]
                    right=cells[ci+1] if ci+1<len(cells) else None
                    if right and right[0]==col+span:
                        neighbors.append((right[2],_cell_text(right[2])))
                    # Allow one genuinely blank overlapping spacer row.
                    for next_row in grid[ri+1:ri+3]:
                        overlap=[n for c,s,n in next_row if max(c,col)<min(c+s,col+span)]
                        populated=[(n,_cell_text(n)) for n in overlap if _cell_text(n)]
                        if populated:
                            neighbors.extend(populated)
                            break
                    add(tc,_cell_text(tc),neighbors)
    # The first non-wrapper qualified heading is the specimen's purpose.
    # Other kinds mentioned below it are references, not alternative titles.
    primary=[item for family,item in found.items() if family not in {"приложение","форма"}]
    strong=[item for item in primary if len(matching.terms(item[0]))>1]
    return strong[:1] or primary[:1] or list(found.values())[:1]


def inspect(raw,query,named=False):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        forms.verify_passive(z)
    doc=Document(io.BytesIO(raw))
    if len(doc.sections)!=1 or not 1<=len(doc.tables)<=8:
        return None
    # Nested tables are ordinary Word layout, not evidence. Accept only
    # bounded direct table-in-cell structures; count every physical row and
    # cell exactly once across the complete tree, not only outer tables.
    all_tables=list(doc._element.body.iter(W+"tbl"))
    def direct_table(t):
        parent=t.getparent()
        if parent.tag==W+"body":
            return True
        # Only physical children that the reconstruction actually traverses.
        # A control/text-box/wrapper around a row is not a direct cell tree.
        return (parent.tag==W+"tc" and parent.getparent().tag==W+"tr"
                and parent.getparent().getparent().tag==W+"tbl")
    if len(all_tables)>MAX_TABLES or any(
        not direct_table(t) or
        1+sum(1 for _ in t.iterancestors(W+"tbl"))>MAX_TABLE_DEPTH
        for t in all_tables
    ):
        return None
    nrows=sum(len(t.findall(W+"tr")) for t in all_tables)
    ncells=sum(len(r.findall(W+"tc")) for t in all_tables for r in t.findall(W+"tr"))
    if nrows>MAX_ROWS or ncells>MAX_CELLS:
        return None
    headings=_headings(doc)
    matches=[(t,parts) for t,parts in headings if _title_matches(t,query)]
    if named and not matches:
        matches=[(t,parts) for t,parts in headings if _generic(query,t)]
        lead=re.split(r"по (?:образцу|форме|бланку)\s+",matching.delivery_tail(query),maxsplit=1)[0].strip()
        if not matches and lead in {"","документ","форму","бланк","черновик"} and len(headings)==1:
            matches=headings
    if not matches:
        matches=[(t,parts) for t,parts in headings if _generic(query,t)]
    if len(matches)!=1:
        return None
    return doc,matches[0][0],matches[0][1]

def derive(raw,query,named=False):
    inspected=inspect(raw,query,named)
    if inspected is None:
        return None
    old,title,title_parts=inspected
    out=Document()
    for k in ("page_width","page_height","top_margin","bottom_margin","left_margin","right_margin","header_distance","footer_distance"):
        if getattr(old.sections[0],k) is not None:
            setattr(out.sections[0],k,getattr(old.sections[0],k))
    body=out._element.body
    sect=body.find(W+"sectPr")
    removed=0
    title_written=set()
    planner=form_fields.Planner()
    paragraphs={node:i for i,node in enumerate(old._element.iter(W+"p"),1)}
    table_numbers={node:i for i,node in enumerate(old._element.body.iter(W+"tbl"),1)}
    rebuilt_tables=set()

    def static_only(original):
        # Retain the existing narrowly recognised printed instructions,
        # never invent an untracked field outside the physical planner.
        text,key,_=_schema(original)
        return text if not key and "{{" not in text else ""

    def rebuild_table(source):
        """Reconstruct structure recursively; never copy a prior payload."""
        nonlocal removed
        rebuilt_tables.add(source)
        rendered=planner.table(source,table_numbers[source],title_parts)
        table=OxmlElement("w:tbl")
        _properties(table,source.find(W+"tblPr"),{"tblW","jc","tblInd","tblBorders","shd","tblLayout","tblCellMar","tblLook","bidiVisual","tblCellSpacing"})
        grid=source.find(W+"tblGrid")
        if grid is not None:
            _properties(table,grid,{"gridCol"})
        for row in source.findall(W+"tr"):
            tr=OxmlElement("w:tr")
            _properties(tr,row.find(W+"trPr"),{"trHeight","cantSplit","tblHeader","gridBefore","gridAfter","wBefore","wAfter","jc","tblCellSpacing"})
            for cell in row.findall(W+"tc"):
                original=form_fields.cell_text(cell)
                if cell in title_parts:
                    title_written.add(cell)
                text=rendered.get(cell,"") or static_only(original)
                if original.strip() and not text:
                    removed+=1
                tc=OxmlElement("w:tc")
                _properties(tc,cell.find(W+"tcPr"),{"tcW","gridSpan","vMerge","hMerge","tcBorders","shd","tcMar","vAlign","textDirection","noWrap","fitText","hideMark"})
                if cell.findall(W+"tbl"):
                    # Keep nested geometry and paragraph order. Parent text
                    # is independently sanitized, child tables independently
                    # planned; no relationship or text is copied wholesale.
                    first=True
                    for item in cell:
                        if item.tag==W+"p":
                            _paragraph(tc,item,text if first else "")
                            first=False
                        elif item.tag==W+"tbl":
                            tc.append(rebuild_table(item))
                    if first or tc[-1].tag!=W+"p":
                        _paragraph(tc,None,text if first else "")
                else:
                    _paragraph(tc,cell.find(W+"p"),text)
                tr.append(tc)
            table.append(tr)
        return table

    for child in old._element.body:
        if child.tag==W+"p":
            original=form_fields.paragraph_text(child)
            if child in title_parts:
                text=title_parts[child];title_written.add(child)
            else:
                text=planner.paragraph(child,paragraphs[child]) or static_only(original)
                if original.strip() and not text:
                    removed+=1
            holder=OxmlElement("w:customXml")
            _paragraph(holder,child,text)
            sect.addprevious(holder[0])
        elif child.tag==W+"tbl":
            sect.addprevious(rebuild_table(child))
    if title_written!=set(title_parts) or rebuilt_tables!=set(table_numbers):
        return None
    out.sections[0].header.paragraphs[0].text="ЧЕРНОВИК · производная разметка формы"
    out.core_properties.author=""
    out.core_properties.title="Производная разметка формы"
    buf=io.BytesIO();out.save(buf);clean=buf.getvalue()
    allowed={h["field"]:h for h in planner.map}
    aliases={**ALIASES,**{name.casefold():name for name in allowed}}
    layout,slots=forms.inspect_word(clean,aliases)
    # Empty-cell guesses from inspect_word are not part of this physical plan.
    slots=[s for s in slots if s["key"] in allowed and s["raw"].startswith("{{")]
    if len(slots)!=len(allowed) or len({s["key"] for s in slots})!=len(slots):
        return None
    for slot in slots:
        allowed[slot["key"]]["outputSlot"]={k:slot[k] for k in ("id","part","paragraph","start","raw","ref")}
    with zipfile.ZipFile(io.BytesIO(clean)) as z:
        fingerprint=sha256(z.read("word/document.xml")).hexdigest()
    return dict(raw=clean,title=title,layout=layout,slots=slots,
                fieldMap=planner.map,fieldFit=planner.fieldFit,fingerprint=fingerprint,removed=removed)


def _shape_signature(result):
    """Conservative signature of the *clean derivative*, not original data.

    Compare the ordered semantic field map and all physical table/section
    positions, dimensions and printed labels. Harmless styling differences
    (e.g. an old filled entry's font weight) do not create a new template.
    """
    def props(parent, names):
        if parent is None:
            return []
        return [(ET_LOCAL(n.tag),sorted((ET_LOCAL(k),v) for k,v in n.attrib.items()),
                 [(ET_LOCAL(c.tag),sorted((ET_LOCAL(k),v) for k,v in c.attrib.items())) for c in n])
                for n in parent if ET_LOCAL(n.tag) in names]
    with zipfile.ZipFile(io.BytesIO(result["raw"])) as z:
        root=forms.xml(z.read("word/document.xml"))
    body=root.find(W+"body")
    def table_shape(node):
        table_grid=props(node.find(W+"tblGrid"),{"gridCol"})
        table_props=props(node.find(W+"tblPr"),{"tblW","tblLayout","tblInd","bidiVisual","tblCellMar","tblCellSpacing"})
        rows=[]
        for row in node.findall(W+"tr"):
            row_props=props(row.find(W+"trPr"),{"trHeight","gridBefore","gridAfter","wBefore","wAfter","cantSplit"})
            cells=[]
            for cell in row.findall(W+"tc"):
                cell_props=props(cell.find(W+"tcPr"),{"tcW","gridSpan","vMerge","hMerge","tcMar","textDirection","noWrap","fitText"})
                # Do not treat two distinct nested layouts as equivalent.
                children=[("table",table_shape(n)) if n.tag==W+"tbl" else
                          ("p",norm(forms.content(n))) for n in cell if n.tag in {W+"tbl",W+"p"}]
                cells.append((cell_props,children))
            rows.append((row_props,cells))
        return ("table",table_grid,table_props,rows)
    structure=[]
    for node in body:
        if node.tag==W+"p":
            structure.append(("p",norm(forms.content(node))))
        elif node.tag==W+"tbl":
            structure.append(table_shape(node))
        elif node.tag==W+"sectPr":
            structure.append(("section",props(node,{"pgSz","pgMar","cols","textDirection","docGrid"})))
    # Exact labels, semantics, coordinates, qualifiers and valid field
    # dimensions must agree. It is not sufficient to share an act name.
    mapping=[]
    for hint in result["fieldMap"]:
        mapping.append({k:v for k,v in hint.items() if k!="label"} | {"label":norm(hint["label"])})
    return sha256(json.dumps([norm(result["title"]),structure,mapping],
                             ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def _select_equivalent(candidates):
    if not candidates:
        return None
    if len(candidates)>1 and len({_shape_signature(result) for _,result in candidates})!=1:
        return None
    # Only *equivalent* clean geometry permits an automatic tie breaker.
    # Source bytes and revision stay pinned to this particular specimen.
    return max(candidates,key=lambda pair:(pair[0].get("added",""),pair[0].get("version",0),pair[0]["id"]))


def _specific_work_sample(candidates,query):
    """Choose a layout, not prior values, by explicit work words in its name.
    A single generic match or a number cannot distinguish different geometry.
    An independent native title has already established the document family."""
    if len(candidates)<2:
        return None
    common=matching.terms("аоср акт освидетельствование скрытых работ форма образец бланк документ")
    wanted=matching.work_terms(query)-common
    wanted={w for w in wanted if w.isalpha()}
    scored=[]
    for d,result in candidates:
        words=matching.terms(d["name"].rsplit(".",1)[0])-common-matching.terms(result["title"])
        matches=wanted & {w for w in words if w.isalpha()}
        scored.append((len(matches),(d,result)))
    scored.sort(key=lambda x:x[0],reverse=True)
    if scored[0][0]>=2 and scored[0][0]>scored[1][0]:
        return scored[0][1]
    return None


def recognize(graph,load_original,report=None):
    if report is None:
        report={}
    docs=_source_candidates(graph)
    reference=matching.form_reference(graph.query)
    named=([d for d in docs if matching.named_form(d,graph.query)] if reference else
           [d for d in docs if mentioned(d["name"],graph.query)])
    if reference and not named:
        # Preserve the existing explicit-file route's blocked/clarify
        # semantics. Never try unrelated examples after a missing filename.
        return None
    if len(named)>1:
        report["reason"]="ambiguous"
        report["options"]=[ref(d,"Образец формы") for d in named]
        return None
    docs=named or docs
    if not docs:
        return None
    # Explicitly requested same-purpose organization forms take precedence
    # over generic knowledge-base examples. A bare "составь акт" cannot
    # disambiguate different kinds of acts merely by organization scope.
    own=[d for d in docs if correspondence.own_specimen_document(graph,d)]
    other=[d for d in docs if d not in own]
    generic_only=not matching.form_reference(graph.query) and any(
        _generic(graph.query,family) for family in ("акт","лист","форму","ведомость","протокол","карточку","журнал","отчёт","наряд","справку","записку","реестр","заявку","опись"))
    tiers=[docs] if named or generic_only else [own,other]
    inspected_count=0
    inspected_size=0
    for tier in tiers:
        if not tier:
            continue
        inspected_count+=len(tier)
        inspected_size+=sum(d["size"] for d in tier)
        if inspected_count>12 or inspected_size>48*1024*1024:
            if named or any(_plausible(d,graph.query) for d in tier):
                report["reason"]="limit"
            return None
        candidates=[]
        unsupported=[]
        for d in tier:
            try:
                result=derive(load_original(d),graph.query,bool(named))
            except (ValueError,TypeError,KeyError,AttributeError,zipfile.BadZipFile,HTTPException,XMLSyntaxError):
                result=None
            if result:
                candidates.append((d,result))
            elif named or _plausible(d,graph.query):
                unsupported.append(d)
        if unsupported:
            # A specifically plausible own specimen that cannot be safely
            # separated blocks a lower-scope fallback of the same purpose.
            report["reason"]="unsupported"
            report["options"]=[ref(d,"Образец формы") for d in unsupported+[d for d,_ in candidates]]
            return None
        if not candidates:
            continue
        if generic_only:
            # Different actual purposes cannot be chosen by a bare family
            # label. Same-purpose own candidates may outrank knowledge.
            if len({norm(result["title"]) for _,result in candidates})!=1:
                report["reason"]="ambiguous"
                report["options"]=[ref(d,"Образец формы") for d,_ in candidates]
                return None
            own_matches=[pair for pair in candidates if correspondence.own_specimen_document(graph,pair[0])]
            candidates=own_matches or candidates
        selected=_select_equivalent(candidates)
        selection_policy="same-scope-semantic-geometry-v1"
        if not selected and not named and not generic_only:
            selected=_specific_work_sample(candidates,graph.query)
            if selected:
                selection_policy="explicit-work-name-v1"
        if not selected:
            report["reason"]="ambiguous"
            report["options"]=[ref(d,"Образец формы") for d,_ in candidates]
            return None
        d,result=selected
        meta=dict(revision=d["revision"],digest=d["digest"],blocks=sorted(d["blocks"]),
                               scope=d["scope"],query=graph.query,title=result["title"],
                               layout=result["layout"],slots=result["slots"],
                               fingerprint=result["fingerprint"],removed=result["removed"],named=bool(named),fieldMap=result["fieldMap"],fieldFit=result["fieldFit"],
                               selection={"scope":d["scope"],"equivalentCount":len(candidates),"policy":selection_policy})
        return dict(d,tableDerived=meta)
    return None


MAX_DERIVED_HISTORY = 32
MAX_DERIVED_HISTORY_BYTES = 2 * 1024 * 1024


def _current_meta(doc, meta):
    return bool(meta and meta.get("revision")==doc["revision"] and meta.get("digest")==doc["digest"]
                and meta.get("scope")==doc["scope"] and meta.get("blocks")==sorted(doc["blocks"]))


def remember(doc, meta):
    """Do not overwrite a different order's validated, revision-bound form.

    Retain only current source-scope metadata, newest bounded history. The
    active compatibility property remains the latest selection.
    """
    history=doc.get("tableDerivedHistory", {})
    old=doc.get("tableDerived")
    if _current_meta(doc,old):
        history[sha256(norm(old["query"]).encode()).hexdigest()]=old
    key=sha256(norm(meta["query"]).encode()).hexdigest()
    history.pop(key,None)
    history[key]=meta
    current={k:v for k,v in history.items() if _current_meta(doc,v)}
    while len(current)>MAX_DERIVED_HISTORY or (len(current)>1 and len(json.dumps(current,ensure_ascii=False).encode("utf-8"))>MAX_DERIVED_HISTORY_BYTES):
        current.pop(next(iter(current)))
    doc["tableDerivedHistory"]=current
    doc["tableDerived"]=meta


def meta_for(doc, query):
    key=sha256(norm(query).encode()).hexdigest()
    history=doc.get("tableDerivedHistory", {})
    candidates=(history.get(key), doc.get("tableDerived"))
    return next((m for m in candidates if _current_meta(doc,m) and norm(m["query"])==norm(query)),None)


def derived_layouts(graph,selected=""):
    result=[]
    for d in _source_candidates(graph):
        meta=meta_for(d,graph.query)
        if not meta or selected and d["id"]!=selected:
            continue
        result.append(dict(d,kind="custom_form",status="review",facts=[],layout=meta["layout"],
                           lines=meta["layout"],slots=meta["slots"],formProfile=None,derivedTable=True,
                           tableDerived=meta))
    return result
