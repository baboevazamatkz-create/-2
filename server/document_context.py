"""Topic-independent retrieval of complete, revision-bound passages.

Ranking chooses anchors, never facts. Expand an anchor only inside its physical
paragraph/numbered clause/table context, and keep exact source rows. The local
model receives the bounded catalogue; it cannot select hidden or foreign data.
"""
import re

from fastapi import HTTPException

from . import knowledge, provisional, rag, shared_library, source_lookup
from .documents import FORMS
from .evidence import current_document, norm, ref

METHOD = 'Локальный поиск · связанные фрагменты документа'
MAX_ROWS = 10
MAX_CHARS = 1000
_NUMBERED = re.compile(r'^\s*(\d{1,3}(?:\.\d{1,3})*)([.,)]?)\s+(.+)$')
_REF = re.compile(r'^(.*) · (\d+)$')
_TERMINAL = re.compile(r'[.!?;][»”\)]?\s*$')
_PLACEHOLDERS = re.compile(r'\{\{|\[\[|_{3,}|\.{5,}\s*\d+\s*$')


def _numbered(text):
    m=_NUMBERED.fullmatch(text.strip())
    return m if m and (m[2] or "." in m[1]) else None


def heading(text):
    """Recognize layout, not a dictionary of subject names."""
    value = text.strip()
    numbered = _numbered(value)
    label = numbered.group(3) if numbered else value
    if not label or len(label) > 100 or len(label.split()) > 10:
        return False
    if _PLACEHOLDERS.search(label) or re.search(r'\d|[.!?;=]', label):
        return False
    letters = [c for c in label if c.isalpha()]
    if not letters:
        return False
    # Top-level numbered or uppercase titles. A colon-terminated short label
    # is also only a heading, never a standalone factual answer.
    return bool((numbered and '.' not in numbered.group(1)) or
                (len(letters) >= 4 and all(c.isupper() for c in letters)) or label.endswith(':'))


def _visible(row):
    return bool(row.get('text', '').strip()) and not _PLACEHOLDERS.search(row['text'])


def _adjacent(a,b):
    if not (_visible(a) and _visible(b)):
        return False
    x,y = _REF.fullmatch(a['ref']),_REF.fullmatch(b['ref'])
    # A physical source row is not a logical relation between separate
    # tables/pages. Crossing them requires independent, explicit evidence.
    return bool(x and y and x[1] == y[1] and re.match(r"^(?:Стр\. \d+|Текст|Абзац)$",x[1]) and int(y[2]) == int(x[2])+1)


def _new_clause(row):
    return bool(_numbered(row['text']) or heading(row['text']))


def _wrap(a,b):
    if not _adjacent(a,b) or _new_clause(b):
        return False
    return not _TERMINAL.search(a['text'].rstrip()) or a['text'].rstrip().endswith((',',':','—','-'))


def rows_for(doc,loc,text):
    """Find an exact original row and its full local clause (never splice files)."""
    lines=doc.get('lines',[])
    indexes=[i for i,row in enumerate(lines) if row['ref']==loc and text in row['text']]
    if len(indexes)!=1:
        return []
    i=indexes[0]; row=lines[i]
    if not _visible(row):
        return []
    start=end=i
    if heading(row['text']):
        if i+1>=len(lines) or not _adjacent(row,lines[i+1]) or heading(lines[i+1]['text']):
            return []
        # A numbered heading anchors the first substantive clause. Never
        # return the title itself as the requested content.
        end=i+1
    elif not _new_clause(row):
        # Include the clause beginning before a wrapped line, but never a
        # different section or previous completed sentence.
        while start and i-start<MAX_ROWS-1 and _wrap(lines[start-1],lines[start]):
            start-=1
    while end+1<len(lines) and end-start+1<MAX_ROWS and _wrap(lines[end],lines[end+1]):
        end+=1
    out=lines[start:end+1]
    # Do not truncate a statement mid-line or silently lose a qualifier.
    if end+1<len(lines) and _wrap(lines[end],lines[end+1]):
        return []
    if sum(len(r['text'])+1 for r in out)>MAX_CHARS:
        return []
    if len(out)==1 and (heading(out[0]['text']) or (len(out[0]['text'].split())<3 and not re.search(r"\d|:",out[0]['text']))):
        return []
    return out


def _source(doc,row):
    status=doc['status']; loc=row['ref']
    source=ref(doc,loc)
    source.update(text=row['text'],sourceStatus=status)
    if heading(row['text']): source['heading']=True
    if status!='confirmed' or doc.get('ocr'):
        source['provisional']=True
    if loc in doc.get('uncertain',[]): source['confidence']='low'
    coverage=doc.get('pdf_coverage') or {}
    if coverage.get('incomplete') or (coverage.get('total') and coverage.get('completed')!=coverage['total']):
        source['partialRead']=True
    return source


def _group(doc,rows):
    sources=[]; seen=set()
    for row in rows:
        for context in row.get('context',[]):
            if (context.get('relation') not in {'section','merged-above','label-above','column-header'}
                    or not context.get('ref') or not _visible(context) or len(context['text'])>150):
                continue
            k=(context['ref'],context['text'])
            if k in seen: continue
            seen.add(k); related=_source(doc,context); related['heading']=True
            related['relation']=context['relation']; sources.append(related)
        k=(row['ref'],row['text'])
        if k not in seen:
            seen.add(k); sources.append(_source(doc,row))
    return {'text':'\n'.join(r['text'] for r in sources),'sources':sources}


# Grammatical interrogatives are retrieval hints across every document type.
# They never return an answer or set a business-domain topic. The original
# question remains unchanged for the language model and evidence validation.
_INTERROGATIVES = (
    (r"^(?:а |и )?где\b", "место адрес расположение"),
    (r"^(?:а |и )?(?:для кого|кому|в чьих интересах)\b", "получатель адресат для нужд"),
    (r"^(?:а |и )?(?:когда|до какого числа|с какого числа)\b", "дата время срок"),
    (r"^(?:а |и )?(?:почему|по какой причине|на каком основании)\b", "основание причина"),
    (r"^(?:а |и )?(?:как|каким образом|в каком порядке)\b", "порядок способ процедура"),
    (r"^(?:а |и )?(?:кто|кем)\b", "ответственное лицо исполнитель"),
)


def query_views(query,prior_question=""):
    q=norm(query).strip(" ?!.,")
    for pattern,hint in _INTERROGATIVES:
        m=re.match(pattern,q)
        if m:
            # No topic or source-name dictionary: search for the grammatical
            # slot plus the untouched subject words, alongside the original.
            subject=q[m.end():].strip()
            # An elliptical continuation ("а ...?") inherits only the
            # previous query's subject words, not its interrogative facet.
            if len(subject.split())<2 and prior_question:
                prev=norm(prior_question).strip(" ?!.,")
                for pattern,_ in _INTERROGATIVES:
                    pm=re.match(pattern,prev)
                    if pm:
                        prev=prev[pm.end():].strip()
                        break
                if prev and len(prev)<=120:
                    subject=(subject+" "+prev).strip()
            return (query,hint+" "+subject)
    return (query,)


def _nearby(doc,refs):
    """Sibling clauses near a previously cited literal source, separately cited.

    Search the same physical paragraph region, not an entire unrelated project.
    A following question can choose another page/document through normal search.
    """
    lines=doc.get('lines',[]); locs={r['ref'] for r in refs}; found=[]
    for i,row in enumerate(lines):
        if row['ref'] not in locs: continue
        start=i;end=i
        while start>0 and i-start<14 and _adjacent(lines[start-1],lines[start]): start-=1
        while end+1<len(lines) and end-i<20 and _adjacent(lines[end],lines[end+1]): end+=1
        for j in range(start,end+1):
            r=lines[j]
            if heading(r['text']) or _new_clause(r) or j==start or (j>0 and not _wrap(lines[j-1],r)):
                found.append(r)
    # Stable source ordering across repeated selected line references.
    return list({r['ref']:r for r in found}.values())[:28]


def candidates(con,graph,*,allowed_docs=None,prior_sources=(),prior_question=""):
    """Rank complete source passages with lexical, semantic and verified context.

    Rank and answer are separate. Each source is rechecked after the LLM;
    neither retrieval nor the model can create a new fact or change state.
    """
    if graph.blocked or graph.conflicts:
        return []
    available={d['id']:d for d in graph.docs+provisional.candidates(graph)
               if d['kind'] not in FORMS|{'archive'} and current_document(graph.p['id'],d)
               and (allowed_docs is None or d['id'] in allowed_docs)}
    confirmed=[d for d in graph.docs if d['id'] in available]
    views=query_views(graph.query,prior_question if prior_sources else "")
    lexical=rag.retrieve(con,graph.p,views[0],confirmed,limit=20)
    lists=[lexical]
    if knowledge.semantic_enabled():
        lists.append(rag.retrieve(con,graph.p,views[0],confirmed,limit=24,semantic_floor=0.72,semantic_rank=True))
    for q in views[1:]:
        lists.append(rag.retrieve(con,graph.p,q,confirmed,limit=20))
        if knowledge.semantic_enabled(): lists.append(rag.retrieve(con,graph.p,q,confirmed,limit=16,semantic_floor=0.72,semantic_rank=True))
    if any(d['status']=='review' for d in available.values()):
        lists.append(provisional.retrieve(graph,limit=10))
    group_by_key={}; rank={}; verified=set(); pinned=[]; nearby_keys=set()
    def add(hit,weight,*,pin=False):
        d=available.get(hit['doc'])
        if not d or d['version']!=hit['version'] or d['revision']!=hit['revision']:
            return
        rows=rows_for(d,hit['ref'],hit['text'])
        if not rows: return
        key=(d['id'],tuple(r['ref'] for r in rows))
        if d['id'] not in verified:
            try: shared_library.source_bytes(con,graph.p,d)
            except HTTPException: return
            verified.add(d['id'])
        if key not in group_by_key: group_by_key[key]=_group(d,rows)
        rank[key]=rank.get(key,0)+weight
        if pin and key not in pinned: pinned.append(key)
        return key
    for i in range(max(map(len,lists),default=0)):
        for n,ls in enumerate(lists):
            if i>=len(ls): continue
            h=ls[i]
            # An exact matching structural title remains a high-priority
            # navigation anchor even if full-body embedding dilutes its score.
            pin=(n==0 and i==0 and heading(h['text']))
            add(h,1/(i+3),pin=pin)
    for ident in {s.get('doc') for s in prior_sources}:
        d=available.get(ident)
        if not d: continue
        refs=[s for s in prior_sources if s.get('doc')==ident and s.get('revision')==d['revision'] and s.get('version')==d['version']]
        for row in _nearby(d,refs):
            key=add(dict(doc=ident,revision=d['revision'],version=d['version'],ref=row['ref'],text=row['text']),0.24)
            if key: nearby_keys.add(key)
    # Prefer literal grammatical slot labels in the expanded search view,
    # not only the broad subject shared by dozens of unrelated obligations.
    cue={}
    if len(views)>1:
        hint=next((h for pattern,h in _INTERROGATIVES if re.match(pattern,norm(graph.query).strip(" ?!.,"))),"")
        for key,g in group_by_key.items():
            text=norm(g['text']);words=hint.split()
            hits=sum(1 for w in words if len(w)>3 and re.search(r"\b"+re.escape(w[:5])+r"[а-яё]*\b",text))
            pairs=sum(1 for a,b in zip(words,words[1:]) if (a+" "+b) in text)
            lead=text[:140]
            label=any(re.search(r"(?:^|[\d.)]\s+)"+re.escape(w)+r"\b[^\n]{0,85}[:—–]",lead) for w in words if len(w)>3)
            cue[key]=0.025*hits+0.11*pairs+0.13*label
            if key in nearby_keys and (hits or pairs or label): cue[key]+=0.07
            rank[key]+=0.16*hits+0.3*pairs+0.5*label
    # On context-dependent follow-ups retain the most relevant neighboring
    # clause even if a repetitive document elsewhere dominates global search.
    if nearby_keys and cue:
        best=max(nearby_keys,key=lambda k:cue.get(k,0)+0.05*rank[k])
        if cue.get(best,0)>0.06 and best not in pinned: pinned.append(best)
    prior_ids={s.get('doc') for s in prior_sources}
    if prior_ids:
        # Prior source is an explicit, revision-checked conversational anchor,
        # not a previous topic. Other documents remain candidates for a new fact.
        for key in rank:
            if key[0] in prior_ids: rank[key]+=0.35
    keys=sorted(group_by_key,key=lambda k:-rank[k])
    # Keep enough of each ranking to include a relevant sibling/semantic hit.
    keys=list(dict.fromkeys(pinned+keys))[:32]
    if len(keys)>1 and knowledge.semantic_enabled():
        try:
            texts=[knowledge.mask(group_by_key[k]['text']) for k in keys]
            all_scores=[knowledge.neural_scores(graph.p['id'],q,texts) for q in views]
            scores=[max(v[i] for v in all_scores) for i in range(len(keys))]
            keys=[k for _,k in sorted(zip(scores,keys),key=lambda v:-(v[0]+0.11*rank[v[1]]+cue.get(v[1],0)))]
        except (OSError,ValueError,RuntimeError):
            pass
    keys=list(dict.fromkeys(pinned+keys))
    return [group_by_key[k] for k in keys[:8]]

def heading_fallback(con,graph,hits):
    """A layout anchor cannot be asserted as the answer even without a model.

    If the top hit is a heading with an intact first clause, report the literal
    passage, not an invented interpretation. Otherwise admit the gap.
    """
    if not hits or not heading(hits[0].get('text','')):
        return None
    h=hits[0]
    d=next((d for d in graph.docs+provisional.candidates(graph) if d['id']==h['doc'] and d['revision']==h['revision'] and d['version']==h['version']),None)
    rows=rows_for(d,h['ref'],h['text']) if d else []
    group=None
    if d and rows and current_document(graph.p['id'],d):
        try:
            shared_library.source_bytes(con,graph.p,d)
            group=_group(d,rows)
        except HTTPException:
            pass
    if not group:
        return {'answer':'Найден только заголовок. Содержание раздела однозначно не прочитано.', 'sources':[], 'kind':'clarify','method':METHOD}
    # Return only body following heading (source references remain complete).
    body=' '.join(s['text'] for s in group['sources'] if not s.get('heading'))
    caveat=' По автоматически прочитанному тексту.' if any(s.get('provisional') for s in group['sources']) else ''
    return {'answer':body+caveat,'kind':'clarify' if caveat else 'answer','sources':group['sources'],'method':METHOD}
