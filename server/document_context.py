"""Topic-independent retrieval of complete, revision-bound passages.

Ranking chooses anchors, never facts. Expand an anchor only inside its physical
paragraph/numbered clause/table context, and keep exact source rows. The local
model receives the bounded catalogue; it cannot select hidden or foreign data.
"""
import re

from fastapi import HTTPException

from . import provisional, rag, shared_library, source_lookup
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
    if len(out)==1 and heading(out[0]['text']):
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
    sources=[_source(doc,r) for r in rows]
    return {'text':'\n'.join(r['text'] for r in rows),'sources':sources}


def candidates(con,graph,*,allowed_docs=None):
    """Use hybrid search and scoped provisional retrieval, then expand anchors.

    Re-run this after the model and compare the entire catalogue. Source bytes
    and all physical references are revalidated; a new/revoked revision fails.
    """
    if graph.blocked or graph.conflicts:
        return []
    available={d['id']:d for d in graph.docs+provisional.candidates(graph)
               if d['kind'] not in FORMS|{'archive'} and current_document(graph.p['id'],d)
               and (allowed_docs is None or d['id'] in allowed_docs)}
    confirmed=[d for d in graph.docs if d['id'] in available]
    hits=rag.retrieve(con,graph.p,graph.query,confirmed,limit=20)
    if len(hits)<6 or any(d['status']=='review' for d in available.values()):
        hits+=provisional.retrieve(graph,limit=10)
    groups=[]; seen=set(); verified=set()
    for hit in hits:
        d=available.get(hit['doc'])
        if not d or d['version']!=hit['version'] or d['revision']!=hit['revision']:
            continue
        rows=rows_for(d,hit['ref'],hit['text'])
        if not rows: continue
        key=(d['id'],tuple(r['ref'] for r in rows))
        if key in seen: continue
        if d['id'] not in verified:
            try: shared_library.source_bytes(con,graph.p,d)
            except HTTPException: continue
            verified.add(d['id'])
        seen.add(key)
        groups.append(_group(d,rows))
        if len(groups)>=8: break
    return groups


def heading_fallback(con,graph,hits):
    """A layout anchor cannot be asserted as the answer even without a model.

    If the top hit is a heading with an intact first clause, report the literal
    passage, not an invented interpretation. Otherwise admit the gap.
    """
    if not hits or not heading(hits[0].get('text','')):
        return None
    h=hits[0]
    groups=candidates(con,graph,allowed_docs={h['doc']})
    group=next((g for g in groups if any(s['ref']==h['ref'] for s in g['sources'])),None)
    if not group:
        return {'answer':'Найден только заголовок. Содержание раздела однозначно не прочитано.', 'sources':[], 'kind':'clarify','method':METHOD}
    # Return only body following heading (source references remain complete).
    body=' '.join(s['text'] for s in group['sources'] if not s.get('heading'))
    caveat=' По автоматически прочитанному тексту.' if any(s.get('provisional') for s in group['sources']) else ''
    return {'answer':body+caveat,'kind':'clarify' if caveat else 'answer','sources':group['sources'],'method':METHOD}
