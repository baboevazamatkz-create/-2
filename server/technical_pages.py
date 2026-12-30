"""Read-only routing of explicit technical questions to one physical PDF page.

Exact mark/title occurrences select a *candidate* page, not an entity, quantity,
work record or confirmed source. OCR remains provisional even on a reviewed
source. Never fill a form or turn a drawing quantity into an actual work volume.
"""
import re
import unicodedata
from dataclasses import dataclass

from . import matching, provisional, quantities
from .pdf_numeric import visual_match
from .evidence import current_document, mentioned
from .extraction import PDF_MAX_PAGES, pdf_page_number

METHOD='Локально · автоматический выбор страницы и визуальное OCR (не проверено)'
MAX_SCAN_LINES=80_000
MAX_OPTIONS=8
TECHNICAL=re.compile(r'\b(?:объ[её]м\w*|количеств\w*|сколько|материал\w*|спецификац\w*|ведомост\w*|черт[её]ж\w*|таблиц\w*|бетон\w*|арматур\w*|расход\w*|проектн\w*|глубин\w*|уклон\w*|отметк\w*|размер\w*|диаметр\w*|бурен\w*|скважин\w*|примечан\w*|надпис\w*|пояснен\w*)\b',re.I)
NONTECHNICAL=re.compile(r'\b(?:денег|времени|дней|часов|лет|стоит|стоимост\w*|сумм\w*|цен\w*|аван[сш]\w*|предоплат\w*|штраф\w*)\b',re.I)
TITLE=re.compile(r'\b(?:спецификац\w*|ведомост\w*|specification\w*|schedule\s+of)\b',re.I)
NOTE_LIKE=re.compile(r'\b(?:глубин\w*|уклон\w*|отметк\w*|бурен\w*|скважин\w*|примечан\w*|надпис\w*|пояснен\w*)\b|\b(?:какой|какие|какого|какая)\s+(?:размер\w*|диаметр\w*)\b',re.I)
READ_NOTE=re.compile(r'\b(?:прочитай|прочесть|распознай|сверь|покажи|найди)\b.{0,70}\b(?:надпис\w*|примечан\w*|пояснен\w*)\b',re.I)
READ_TABLE=re.compile(r'\b(?:прочитай|прочесть|распознай|сверь|покажи|найди)\b.{0,70}\b(?:таблиц\w*|спецификац\w*|ведомост\w*)\b',re.I)
# A question about the reference itself is different from opening its
# physical page or reading a value on the drawing. Match the requested
# reference at the start, not incidental words inside the work description.
DRAWING_REFERENCE=re.compile(
    r'^\s*(?:(?:подскажи|скажи|укажи|назови|найди|сообщи)\s+)?(?:'
    r'(?:какой|какая|какие|какое|какого|какую|каком|каких)\s+(?:номер\s+)?'
    r'(?:черт[её]ж\w*|лист\w*|шифр\w*|редакци\w*)'
    r'|(?:номер\w*|шифр\w*|редакци\w*)\s+(?:черт[её]ж\w*|лист\w*)'
    r'|(?:черт[её]ж\w*|лист\w*)\s+и\s+(?:номер\s+)?(?:черт[её]ж\w*|лист\w*))\b',re.I)
VISUAL_CONTENT=re.compile(r'\b(?:сколько|объ[её]м\w*|количеств\w*|таблиц\w*|спецификац\w*|ведомост\w*)\b',re.I)
PHYSICAL=re.compile(r'\b(?:физическ\w*\s+)?(?:страниц[аеуы]|стр\.)\s*(\d{1,4})(?!\d)',re.I)
# Exact designator, including letter/digit suffix and punctuation within a
# mark. Do not equate Ф2, Ф20, Ф-2, F2 or a similar-looking Latin glyph.
MARK=re.compile(r'(?<![\w-])([A-Za-zА-Яа-яЁё]{1,8}[-.]?\d{1,6}(?:[A-Za-zА-Яа-яЁё]{0,4}\d{0,4})?(?:[-.]\d{1,6}[A-Za-zА-Яа-яЁё]{0,3})*)(?![\w-]|\.\d)',re.I)
MARK_CONTEXT=re.compile(r'\b(?:марк\w*|обозначени\w*|тип\w*|позиц\w*|поз\.?|конструкци\w*|элемент\w*|фундамент\w*|сва[яий]\w*|балк\w*|ригел\w*|колонн\w*|плит\w*|стен\w*|ферм\w*|опор\w*|узел|узл\w*|лестниц\w*|участ\w*)\s*(?:№\s*)?[«"\']?\s*$',re.I)
MATERIAL_CLASS=re.compile(r'(?:[вb]\d{1,3}(?:\.\d+)?|[аa]\d{3,4}|[мm]\d{2,4})$',re.I)
ACTUAL=re.compile(r'\b(?:факт\w*|выполненн\w*|исполнительн\w*|журнал\w*|протокол\w*)\b',re.I)
DESIGN=re.compile(r'\b(?:проект\w*|черт[её]ж\w*|рабоч\w*\s+документац\w*)\b',re.I)
ESTIMATE=re.compile(r'\bсмет\w*\b',re.I)
ACTUAL_KIND={'journal','scheme','protocol'}
PLAN_KIND={'design','estimate'}


def actual_work_question(query):
    # A single factual-work question is not an invitation to substitute
    # contractual or designed quantities. Comparisons retain both sources.
    return bool(re.search(r"\b(?:факт\w*|выполненн\w*|выполнен\w*)\b",query,re.I)
                and re.search(r"\b(?:работ\w*|монтаж\w*|армирован\w*|объ[её]м\w*|строительств\w*)\b",query,re.I)
                and not re.search(r"\b(?:договор\w*|контракт\w*|оплат\w*|цен\w*|стоимост\w*)\b",query,re.I)
                and not re.search(r"\b(?:сравн\w*|сопостав\w*|разниц\w*|проектн\w*|сметн\w*)\b",query,re.I))


def canonical(value):
    return unicodedata.normalize('NFC',value).casefold().replace('–','-').replace('‑','-').replace('−','-')


def mark_tokens(text):
    text=canonical(text)
    output=[]
    for match in MARK.finditer(text):
        v=match[1]
        if v in {'м2','м3','m2','m3'}:continue
        prefix=text[:match.start()]
        explicit=bool(MARK_CONTEXT.search(prefix))
        # A material class is not a member mark unless expressly designated
        # as the mark of a construction element. Never route based on B25
        # simply because a question says concrete of that strength class.
        if not explicit and MATERIAL_CLASS.fullmatch(v):continue
        if re.search(r'\bкласс\w*\s*$',prefix):continue
        if v not in output:output.append(v)
    return output


def contains_mark(text,mark):
    """Same token spelling only; punctuation and longer suffix cannot match."""
    return any(m[1]==mark for m in MARK.finditer(canonical(text)))


def source_kinds(query):
    actual=bool(ACTUAL.search(query));design=bool(DESIGN.search(query));estimate=bool(ESTIMATE.search(query))
    if actual and (design or estimate) or design and estimate:return ()  # comparison is not one source
    if actual:
        if re.search(r'\bжурнал\w*\b',query,re.I):return ('journal',)
        if re.search(r'\bпротокол\w*\b',query,re.I):return ('protocol',)
        if re.search(r'\bисполнительн\w*\s+схем\w*\b',query,re.I):return ('scheme',)
        return tuple(sorted(ACTUAL_KIND))
    if estimate:return ('estimate',)
    if design:return ('design',)
    return tuple(sorted(PLAN_KIND))


@dataclass(frozen=True)
class Target:
    doc:str
    revision:str
    digest:str
    version:int
    name:str
    status:str
    kind:str
    blocks:tuple[str,...]
    page:int
    anchor:str
    title_match:bool=False
    mark_match:bool=False


@dataclass(frozen=True)
class Selection:
    state:str  # selected / ambiguous / missing / limit
    mark:str
    targets:tuple[Target,...]
    site:str
    company:str
    reason:str


def eligible(graph,kinds):
    if graph.blocked or graph.conflicts:return []
    return [d for d in graph.docs+provisional.candidates(graph)
            if d['scope']=='project' and d['kind'] in kinds and d['status'] in {'review','confirmed'} and not d.get('shared')
            and d['name'].lower().endswith('.pdf') and current_document(graph.p['id'],d)]


def target(d,page,anchor='',title=False):
    return Target(d['id'],d['revision'],d['digest'],d['version'],d['name'],d['status'],d['kind'],
                  tuple(sorted(d['blocks'])),page,anchor or f'Стр. {page}',title,bool(anchor))


def may_request(query):
    return bool(TECHNICAL.search(query) and not NONTECHNICAL.search(query) and (MARK.search(canonical(query)) or PHYSICAL.search(query)))


def select(graph):
    query=graph.query.strip()
    if not TECHNICAL.search(query) or NONTECHNICAL.search(query) or graph.blocked or graph.conflicts:
        return None
    kinds=source_kinds(query)
    if not kinds:return None
    docs=eligible(graph,kinds)
    if not docs:return None
    # An explicit filename must match an authorized source exactly. Do not
    # fall through to a similarly named PDF or treat its filename code as a
    # construction mark. Document names are matched only within this graph.
    named=[d for d in docs if mentioned(d['name'],query)]
    if re.search(r'\.pdf\b',query,re.I):
        if not named:return Selection('missing','',(),graph.site,graph.company,'Указанный PDF не найден среди подходящих источников этого объекта.')
        docs=named
    clean=canonical(query)
    for d in named:clean=clean.replace(canonical(d['name']),' ')
    marks=mark_tokens(clean)
    pages=tuple(dict.fromkeys(int(n) for n in PHYSICAL.findall(clean)))
    if not marks and not pages:return None
    # Existing approved typed volume answers and conflicts stay authoritative.
    # Visual inspection is a fallback, except an explicit read-table request.
    approved=quantities.requested_volume(graph) if set(kinds)&PLAN_KIND else None
    if approved and approved[1] and not (READ_TABLE.search(query) or READ_NOTE.search(query)):return None
    # Reference metadata, including a confirmed lack of a unique link, belongs
    # to the existing exact journal/design matcher. Visual layout inspection
    # cannot improve that answer and must never conceal it. Explicit physical
    # page, named PDF, table/quantity or drawing-note requests stay on their
    # existing visual path; without a linked answer it remains a fallback.
    if (DRAWING_REFERENCE.search(query)
            and not (pages or named or READ_TABLE.search(query) or READ_NOTE.search(query)
                     or NOTE_LIKE.search(query) or VISUAL_CONTENT.search(query))
            and matching.linked_answer(graph) is not None):
        return None
    if len(marks)>1 and len(pages)==1 and len(named)==1 and re.search(r"\b(?:отдельно|раздельно)\b",query,re.I):
        d=named[0]; page=pages[0]
        if 1<=page<=min(PDF_MAX_PAGES,d.get("pdf_coverage",{}).get("total",PDF_MAX_PAGES)):
            return Selection('selected','',(target(d,page),),graph.site,graph.company,
                             'Указан один PDF и одна физическая страница. Области читаются раздельно; количества не складываются и не приписываются маркам автоматически.')
    if len(marks)>1 or len(pages)>1:
        return Selection('ambiguous',', '.join(marks),(),graph.site,graph.company,'Уточните одну марку конструкции или одну физическую страницу. Несколько поручений не объединены.')
    mark=marks[0] if marks else ''
    page=pages[0] if pages else None
    if page is not None and not 1<=page<=PDF_MAX_PAGES:
        return Selection('missing',mark,(),graph.site,graph.company,'Указана недопустимая физическая страница PDF.')
    if page is not None and not mark:
        choices=tuple(target(d,page) for d in docs if 1<=page<=d.get('pdf_coverage',{}).get('total',PDF_MAX_PAGES))
        state='selected' if len(choices)==1 else 'ambiguous' if choices else 'missing'
        return Selection(state,mark,choices[:MAX_OPTIONS],graph.site,graph.company,
                         'Указана физическая страница.' if state=='selected' else 'Уточните один исходный PDF и физическую страницу; лист чертежа не равнозначен номеру страницы файла.')
    if sum(len(d.get('lines',[])) for d in docs)>MAX_SCAN_LINES:
        return Selection('limit',mark,(),graph.site,graph.company,'Слишком много распознанных строк для однозначного автоматического выбора. Укажите точный PDF.')
    found={}; titles={}
    for d in docs:
        for line in d.get('lines',[]):
            loc=line.get('ref',''); physical=pdf_page_number(loc)
            # Restrict to real physical PDF row refs, never declared sheet
            # numbers, manual edits, table guesses or another project.
            if physical is None or not 1<=physical<=PDF_MAX_PAGES or page is not None and physical!=page:continue
            if not contains_mark(line.get('text',''),mark):continue
            key=(d['id'],physical)
            found.setdefault(key,target(d,physical,loc))
            if TITLE.search(line.get('text','')):titles.setdefault(key,target(d,physical,loc,True))
    pool=titles or found
    choices=tuple(sorted(pool.values(),key=lambda t:(canonical(t.name),t.doc,t.page)))
    if not choices:
        if page is not None:
            # An explicitly requested physical page independently authorizes
            # a visual read even when whole-page OCR missed its tiny/rotated
            # mark. Do not infer the mark from the filename or nearby page;
            # require exactly one in-scope PDF capable of containing that page.
            exact=tuple(target(d,page) for d in docs if 1<=page<=d.get('pdf_coverage',{}).get('total',PDF_MAX_PAGES))
            if len(exact)==1:
                return Selection('selected',mark,exact,graph.site,graph.company,
                    f'Указана физическая страница; точная марка «{mark}» не найдена в основном OCR. Визуальное чтение не подтверждает её наличие.')
            if exact:
                return Selection('ambiguous',mark,exact[:MAX_OPTIONS],graph.site,graph.company,
                    'Указанная физическая страница есть в нескольких PDF; точная марка не прочитана. Уточните один исходный файл.')
        label=' на указанной физической странице' if page else ''
        return Selection('missing',mark,(),graph.site,graph.company,f'Точная марка «{mark}»{label} не найдена среди распознанного текста подходящих PDF. Похожее обозначение не подставлено.')
    if len(choices)>1:
        return Selection('ambiguous',mark,choices[:MAX_OPTIONS],graph.site,graph.company,
                         'Точная марка найдена на нескольких подходящих страницах. Не объединяю их значения; уточните источник или физическую страницу.')
    why='Точное обозначение и заголовок спецификации/ведомости найдены вместе в одной распознанной строке.' if titles else 'Точное обозначение найдено на одной физической странице среди распознанных строк.'
    return Selection('selected',mark,choices,graph.site,graph.company,why)


def source(t,loc=None):
    """Provisional OCR is not reusable as approved conversation evidence."""
    return dict(doc=t.doc,name=t.name,ref=loc or t.anchor,version=t.version,revision=t.revision,
                scope='project',kind=t.kind,provisional=True,visualInspection=True,sourceStatus=t.status,
                warning='Визуальная подсказка · НЕ ПРОВЕРЕНО')


def describe_failure(selection):
    text=selection.reason
    if selection.targets:
        text+='\n'+'\n'.join(f'• {t.name} — физическая стр. {t.page}' for t in selection.targets)
        text+='\nСовпадения найдены по распознанному тексту; не доказывают соответствие конструкции.'
    return text,[source(t) for t in selection.targets]


STOP=matching.terms('какой какая какие сколько объем количество предусмотрено по проекту по чертежу рабочая документация спецификация ведомость материал конструкция марка фундамент элемент позиция фактический фактически выполнено покажи прочитай найди таблица источник страница физическая для это также нужно надо')


def wanted_terms(query,selection):
    cleaned=canonical(query).replace(selection.mark,' ') if selection.mark else canonical(query)
    words=matching.terms(cleaned)-STOP
    return {w for w in words if len(w)>=3}


def preview_rows(rows,wanted,limit):
    # Always retain the first two lines as context, then lexical candidates.
    # The snippets remain raw OCR evidence; term overlap is not a semantic
    # row/column or material association.
    matched=[i for i,r in enumerate(rows) if visual_match(wanted,r.get('text',''))]
    order=list(dict.fromkeys([*range(min(2,len(rows))),*matched,*range(len(rows))]))[:limit]
    return [rows[i] for i in sorted(order)]


def alternate_preview(rows,primary,wanted,limit):
    """Surface alternate OCR near the requested raw visual band, never
    assert a cell relation or combine readings into a quantity.
    """
    bands=[r.get('bbox') for r in primary if visual_match(wanted,r.get('text','')) and r.get('bbox')]
    def near(row):
        box=row.get('bbox')
        if not box:return False
        return any(min(box[3],band[3])-max(box[1],band[1])>=.25*min(box[3]-box[1],band[3]-band[1]) for band in bands)
    close=[i for i,r in enumerate(rows) if near(r)]
    matched=[i for i,r in enumerate(rows) if visual_match(wanted,r.get('text',''))]
    # Alternate segmentation often returns one isolated number per line.
    # Favor all nearby raw candidate readings (including numbers), but do
    # not normalize, select or attach them to primary material descriptions.
    numbers=[i for i,r in enumerate(rows) if re.search(r'\d',r.get('text',''))]
    order=list(dict.fromkeys([*close,*matched,*numbers,*range(min(2,len(rows))),*range(len(rows))]))[:limit]
    return [rows[i] for i in sorted(order)]


def rows_from(table):
    if table.get('mode')=='region':return table.get('rows',[])
    grouped={}
    for cell in table.get('cells',[]):
        if not cell.get('text'):continue
        grouped.setdefault(cell['row'],[]).append(cell)
    rows=[]
    for _,cells in sorted(grouped.items()):
        text=' | '.join(c['text']+(' [повтор: '+c.get('second_reading','')+']' if 'second_reading' in c and c['second_reading']!=c['text'] else '') for c in cells)
        rows.append(dict(ref=cells[0]['ref'],text=text,status='unverified'))
    return rows


def note_terms(wanted):
    # Numeric page/dimension tokens and filenames are not note-subject
    # anchors. Keep only lexical subject hints, not a guessed value.
    return {v for v in wanted if v.isalpha() and len(v)>=3 and v not in {'pdf','файл','лист','стр','физическ'}}


def note_requested(selection,query,wanted):
    # A count of wells/elements is a potential specification question, not
    # a request for an isolated depth/volume note. Explicit read-note wording
    # takes priority; no material quantity is silently converted to note OCR.
    count_only=bool(re.search(r'\b(?:сколько|количество)\s+скважин\w*\b',query,re.I) and not re.search(r'\b(?:глубин\w*|бурен\w*|объ[её]м\w*|примечан\w*)\b',query,re.I))
    table_cue=bool(re.search(r'\b(?:таблиц\w*|спецификац\w*|ведомост\w*)\b',query,re.I))
    return bool(selection.state=='selected' and selection.targets[0].kind in {'design','scheme'}
                and note_terms(wanted) and NOTE_LIKE.search(query) and (not table_cue or READ_NOTE.search(query)) and not count_only)


def note_render(selection,inspection,intro):
    t=selection.targets[0];sources=[];text=[intro]
    notes=inspection.get('notes',[])
    if not notes:
        text.append('Подходящую надпись вне таблиц прочитать не удалось. '+(' '.join(inspection.get('warnings',[])[:3])))
        return '\n'.join(text),[source(t)]
    text.append('Найденные визуальные надписи вне распознанных сеток (не расчёт, не привязка к марке):')
    for note in notes[:2]:
        if note.get('status')!='unverified':continue
        text.append(note['ref']+': «'+note['text'][:500]+'»')
        sources.append({**source(t,note['ref']),'bbox':note['bbox']})
        for reading in note.get('readings',[])[:2]:
            if reading.get('status')!='unverified':continue
            text.append('• '+reading['ref']+': «'+(reading['text'] or 'не прочитано')+'»')
            sources.append({**source(t,reading['ref']),'bbox':reading['crop_bbox']})
        text.append(note['warning'])
    text.append('Числа и единицы приведены дословно из OCR. Объём не вычислен, не подтверждён и не подставлен в АОСР.')
    warnings=inspection.get('warnings',[])
    if warnings:text.append('Предупреждения: '+' '.join(warnings[:3])[:500])
    return '\n'.join(text),sources or [source(t)]


def render(selection,query,inspection):
    t=selection.targets[0]
    title={'design':'Рабочая/проектная документация','estimate':'Смета/ведомость','journal':'Журнал','scheme':'Исполнительная схема','protocol':'Протокол'}.get(t.kind,t.kind)
    intro=f'Автоматически выбрана физическая стр. {t.page} PDF «{t.name}» ({title}). {selection.reason}\nНЕ ПРОВЕРЕНО: визуальное OCR; проектный и фактический объёмы не подменяются друг другом.'
    if selection.mark:
        subject='надписи' if inspection.get('note_requested') else 'соседней таблицы'
        if t.mark_match:
            intro+=f' Совпадение марки «{selection.mark}» на странице не доказывает принадлежность {subject} этой марке.'
        else:
            intro+=f' Марка «{selection.mark}» не подтверждена; прочитанные области не привязаны к ней.'
    if inspection.get('note_requested'):
        return note_render(selection,inspection,intro)
    if not inspection.get('tables'):
        return intro+'\nВизуально прочитать подходящую таблицу не удалось. '+(' '.join(inspection.get('warnings',[])[:2])),[source(t)]
    sources=[];text=[intro];wanted=wanted_terms(query,selection)
    numeric=inspection.get('numeric_checks',{}).get('words',[])[:4]
    source_limit=40-len(numeric)
    for table in inspection['tables'][:4]:
        if len(sources)>=source_limit: text.append('Остальные области доступны в визуальном чтении источника.');break
        rows=rows_from(table)
        if not rows:continue
        label=table['ref']
        # Exact mark in recognized title is only a stronger routing hint.
        # Never assign quantity/material facts to a mark or force a row join.
        if selection.mark and any(contains_mark(r.get('text',''),selection.mark) and TITLE.search(r.get('text','')) for r in rows[:3]):
            label+=' (марка прочитана в заголовке OCR)'
        text.append(label+':')
        for row in preview_rows(rows,wanted,min(6,source_limit-len(sources))):
            if row.get('status')!='unverified':continue
            text.append('• '+row['text'][:240]);sources.append(source(t,row['ref']))
        alternate=table.get('alternate_rows',[])
        if alternate and len(sources)<source_limit:
            text.append('Отдельное повторное OCR области (не сопоставлено со строками/столбцами выше):')
            # Preserve raw alternate order and numbers; never merge an alternate
            # quantity with a primary material label.
            for row in alternate_preview(alternate,rows,wanted,min(8,source_limit-len(sources))):
                if row.get('status')!='unverified':continue
                text.append('• '+row['text'][:180]);sources.append(source(t,row['ref']))
        if len(rows)>6 or len(alternate)>8:text.append('Остальные распознанные строки откройте в визуальном чтении источника.')
    if numeric:
        text.append('Независимое OCR отдельных числовых слов в увеличенном оригинале (не подтверждение):')
        for word in numeric:
            if word.get('status')!='unverified':continue
            readings=' / '.join('«'+(r.get('text') or 'не прочитано')+'»' for r in word.get('readings',[]))
            text.append('• '+word['row_ref']+': исходное OCR «'+word['text']+'»; повторные чтения '+(readings or 'не выполнены')+'. '+word['warning'])
            sources.append(source(t,word['id']))
    text.append('Сверьте оригинал. Эти выдержки не являются подтверждёнными количествами, строками сметы или данными АОСР.')
    warnings=inspection.get('warnings',[])
    if warnings:text.append('Предупреждения: '+' '.join(warnings[:3])[:500])
    return '\n'.join(text),list({(s['doc'],s['ref']):s for s in sources}.values())[:40] or [source(t)]
