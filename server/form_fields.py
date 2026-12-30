"""Conservative physical and semantic field planning for filled DOCX forms.

Only schema labels reach a clean derivative. Old values never enter hints.
A coordinate and semantic hint are not confirmation or a grant of authority.
"""
import re
from dataclasses import dataclass
from hashlib import sha256

from . import forms
from .extraction import ALIASES

W = forms.W
SAFE_ACRONYMS = {"ИНН","КПП","ОГРН","ОГРНИП","БИК","СРО","ФИО","РФ","БИН","ИИН","АОСР","СП","ГОСТ","НТД","РД","ПД","ИД"}
PRIVATE = re.compile(r"\b(?:ООО|АО|ИП|ТОО|мы|нами|уже|выполнили|передали|поставили|составили)\b|[«»@]|\d|https?://", re.I)
PERSON = re.compile(r"\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:ович|евич|овна|евна)\b|\b[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+|\b[А-ЯЁ][а-яё-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.")
LABEL_START = re.compile(r"^(?:наименован|номер|дат|сведени|перечен|вид|место|характеристик|результат|документ|фамили|ф\s*\.?\s*и\s*\.?\s*о|должност|подпис|реквизит|об[ъь][её]м|количеств|единиц|адрес|шифр|основани|период|срок|участок|объект|материал|представител|лицо|застройщик|заказчик|подрядчик|генподрядчик|субподрядчик|проектировщик|поставщик|начало|окончание|категори|услови|описани|примечани|проектн|фактическ|планов|расч[её]тн|сметн|договорн|к\s+освидетельствовани)\w*", re.I)
ASSERTION = re.compile(r"\b(?:завершен[аыо]?|завершён[аыо]?|передан[аыо]?|выполнен[аыо]?|применен[аыо]?|использован[аыо]?|согласован[аыо]?|получен[аыо]?)\b",re.I)
PRINTED_CLAUSE = re.compile(
    r"^(?:"
    r"при (?:выполнении|производстве|проведении) (?:работ|испытаний|измерений) (?:применены|использованы)"
    r"|(?:работы|испытания|измерения) (?:выполнены|проведены) (?:по|согласно|в соответствии с) (?:проектной|рабочей|технической|нормативной) документации"
    r"|(?:предъявлены|представлены) документы,? подтверждающие соответствие (?:работ|материалов|оборудования)(?: предъявляемым к ним требованиям| требованиям)?"
    r"|разрешается (?:производство|выполнение) последующих работ"
    r")$",re.I)
CUE = re.compile(r"\b(?:наименован|указыва|указать|сведени|перечен|следующ|представител|лицо|место|характеристик|результат|документ|номер|фамили|должност|дата|подпис|реквизит|объем|объём|количеств|единиц|работ|материал|организаци|адрес|шифр|основани|период|срок|участок|проект|чертеж|чертёж|сертификат|паспорт|протокол)\w*", re.I)

# General domain ontology: overlapping senses remain candidates, never
# silently determine a source or legal party.
FIELD_RULES = {
    "Объект": r"\b(?:наименовани\w*\s+)?объект\w*(?:\s+капитальн\w*\s+строительств\w*|\s+строительств\w*)\b|\b(?:адрес|местоположени\w*)\s+объект\w*",
    "Работы": r"\b(?:наименовани\w*|перечен\w*|вид\w*|следующ\w*|предъявлен\w*)\b.{0,50}\bработ\w*\b|\bработ\w*\b.{0,45}\b(?:предъявлен|выполненн|освидетельствован)\w*",
    "Дата работ": r"\b(?:дат\w*|срок\w*|начал\w*|окончани\w*|завершени\w*)\b.{0,40}\b(?:работ\w*|монтаж\w*|строительств\w*)\b|\bработ\w*\b.{0,18}\b(?:начат\w*|окончен\w*)",
    "Дата": r"\bдат\w*\s+(?:составлени\w*|оформлени\w*|документ\w*|подписани\w*)\b",
    "Период": r"\b(?:период\w*|срок\w*)\s+(?:выполнени\w*|проведени\w*|производств\w*)\b",
    "Чертёж": r"\b(?:проектн\w*|рабоч\w*)\s+документац\w*\b|\b(?:шифр\w*|номер\w*)\s+(?:черт[её]ж\w*|проект\w*)\b",
    "Лист": r"\b(?:номер\w*\s+)?лист\w*\s+(?:черт[её]ж\w*|документац\w*|проект\w*)",
    "Редакция": r"\b(?:номер\w*\s+)?(?:редакци\w*|ревизи\w*|изменени\w*)\s+(?:документац\w*|черт[её]ж\w*)",
    "Материал": r"\b(?:использован\w*|примен[её]н\w*|строительн\w*|наименовани\w*|марка\w*)\b.{0,35}\bматериал\w*\b|\bматериал\w*\s*,\s*издели\w*|^при (?:выполнении|производстве|проведении) (?:работ|испытаний|измерений) (?:применены|использованы)$",
    "Сертификат": r"\b(?:документ\w*|паспорт\w*|сертификат\w*)\b.{0,40}\b(?:качеств\w*|соответстви\w*)\b|\bдеклараци\w*\s+(?:о\s+)?соответстви\w*",
    "Протокол": r"\bпротокол\w*\s+(?:испытан\w*|провер\w*|измерен\w*)\b|\bрезультат\w*\s+(?:испытан\w*|измерен\w*)",
    "Исполнительная схема": r"\bисполнительн\w*\s+(?:схем\w*|с[ъь][её]м\w*|черт[её]ж\w*)",
    "Партия": r"\b(?:номер\w*|марка\w*)\s+парти\w*",
    "Объём": r"\b(?:количеств\w*|об[ъь][её]м\w*)\b.{0,24}\b(?:работ\w*|материал\w*|издели\w*|фактическ\w*|проектн\w*)\b|\b(?:фактическ\w*|проектн\w*)\s+(?:количеств\w*|об[ъь][её]м\w*)",
    "Единица": r"\bединиц\w*\s+(?:измерен\w*|уч[её]т\w*)\b|\bед\.?\s*изм\b",
    "Сумма": r"\b(?:общая|итогов\w*|фактическ\w*|проектн\w*|договорн\w*)\s+стоимост\w*\b|\bстоимост\w*\s+(?:выполненн\w*|дополнительн\w*)\s+работ\w*",
    "Цена за единицу": r"\bцен\w*\s+за\s+единиц\w*\b|\bединичн\w*\s+расценк\w*",
    "Оси": r"\bоси\s+(?:строительн\w*|конструкци\w*|здани\w*)\b|\bкоординационн\w*\s+оси",
    "Отметка": r"\b(?:высотн\w*|уровень)\s+отметк\w*\b",
    "Участок": r"\b(?:номер\w*|границ\w*|наименовани\w*|место)\s+участк\w*",
    "Конструкция": r"\b(?:вид\w*|марка\w*|наименовани\w*)\s+конструкци\w*",
    "Договор": r"\b(?:номер\w*|реквизит\w*|дат\w*)\b.{0,18}\bдоговор\w*\b|\bдоговор\w*\s+(?:подряд\w*|поставк\w*)",
    "ФИО": r"\bфамили\w*\s*,?\s*имя\s*,?\s*отчеств\w*\b|\bф\s*\.?\s*и\s*\.?\s*о\b",
    "Должность": r"\bдолжност\w*\b",
    "Полномочия": r"\bдокумент\w*\b.{0,55}\b(?:подтверждающ\w*|устанавливающ\w*)\s+полномочи\w*\b|\bосновани\w*\s+(?:полномочи\w*|представительств\w*)",
    "Приказ": r"\b(?:номер\w*|дат\w*|реквизит\w*)\b.{0,22}\b(?:приказ\w*|доверенност\w*)\b",
    "Подписант": r"\bподпис\w*\b|\bпредставител\w*\b",
    "Реквизиты": r"\b(?:реквизит\w*|инн|огрн|огрнип|кпп|бин|иин|бик|банк)\b|\b(?:расч[её]тн\w*|корреспондентск\w*)\s+сч[её]т\w*|\b[рк]/с\b|\bместо\s+нахождени\w*\s+организаци\w*",
    "Контакты": r"\b(?:контактн\w*\s+данн\w*|телефон\w*|электронн\w*\s+почт\w*|адрес\w*\s+для\s+уведомлени\w*)",
    "Требуется": r"\b(?:перечен\w*|состав\w*)\s+(?:приложени\w*|документ\w*)\b|\bдополнительн\w*\s+требовани\w*",
}
ROLE_RULES = {
    "Застройщик": r"\bзастройщик\w*\b",
    "Технический заказчик": r"\bтехническ\w*\s+заказчик\w*\b|\bтехзаказчик\w*\b",
    "Заказчик": r"\bзаказчик\w*\b",
    "Генподрядчик": r"\bгенподрядчик\w*\b|\bгенеральн\w*\s+подрядчик\w*\b",
    "Подрядчик": r"\bподрядчик\w*\b|\bлиц\w*\b.{0,25}\bосуществляющ\w*\s+(?:строительств\w*|работ\w*)",
    "Субподрядчик": r"\bсубподрядчик\w*\b",
    "Проектировщик": r"\bпроектировщик\w*\b|\bлиц\w*\b.{0,30}\b(?:подготовк\w*|разработк\w*)\s+проектн\w*",
    "Поставщик": r"\bпоставщик\w*\b",
    "Строительный контроль": r"\bстроительн\w*\s+контрол\w*",
    "Авторский надзор": r"\bавторск\w*\s+надзор\w*",
}
PERSON_FIELDS={"ФИО","Должность","Подписант","Полномочия","Приказ","Реквизиты","Контакты"}
ORG_FIELDS={"Застройщик","Технический заказчик","Заказчик","Генподрядчик","Подрядчик","Субподрядчик","Проектировщик","Поставщик"}
FIELD_LIMIT=220
FOLDED_ALIASES={a.replace("ё","е"):k for a,k in ALIASES.items()}


def paragraph_text(p):
    chunks=[]
    for n in p.iter(W+"t",W+"br",W+"cr",W+"tab"):
        if next(n.iterancestors(W+"p"),None) is p:
            chunks.append((n.text or "") if n.tag==W+"t" else "\n" if n.tag in {W+"br",W+"cr"} else " ")
    return "".join(chunks)


def cell_text(tc):
    return "\n".join(paragraph_text(p) for p in tc if p.tag==W+"p").strip()


def safe_label(raw,explicit=False):
    text=" ".join(raw.strip().split())
    core=re.sub(r"^\d{1,2}[.)]\s+","",text)
    if not 2<=len(core)<=200 or PRIVATE.search(core) or PERSON.search(core):
        return ""
    if not re.fullmatch(r"[\w\s.,():№/─–—-]+",core):
        return ""
    normalized_acronyms=re.sub(r"\bФ\s*\.\s*И\s*\.\s*О\s*\.?", "ФИО", core, flags=re.I)
    words=re.findall(r"[^\W_]+",normalized_acronyms)
    if not core.isupper() and any(w[:1].isupper() and w not in SAFE_ACRONYMS for w in words[1:]):
        return ""
    if not explicit and not CUE.search(core) and core.strip(" :.,").casefold() not in ALIASES:
        if not any(re.search(r,core,re.I) for r in ROLE_RULES.values()):
            return ""
    return text


def participant_roles(label):
    found=[k for k,r in ROLE_RULES.items() if re.search(r,label,re.I)]
    if "Технический заказчик" in found:
        residue=re.sub(ROLE_RULES["Технический заказчик"],"",label,flags=re.I)
        if not re.search(ROLE_RULES["Заказчик"],residue,re.I):
            found=[k for k in found if k!="Заказчик"]
    if "Генподрядчик" in found or "Субподрядчик" in found:
        found=[k for k in found if k!="Подрядчик"]
    if "Подрядчик" in found and re.search(r"лиц\w*.{0,25}осуществляющ",label,re.I) and "генподряд" not in label.casefold():
        found.append("Генподрядчик")
    return list(dict.fromkeys(found))


def meanings(label):
    folded=label.strip(" :.,()").casefold().replace("ё","е")
    if folded in FOLDED_ALIASES:
        return [FOLDED_ALIASES[folded]],"exact"
    roles=participant_roles(label)
    hits=[k for k,r in FIELD_RULES.items() if re.search(r,label,re.I)]
    if PRINTED_CLAUSE.fullmatch(label.strip(" :.")) and re.search(r"предъявлены|представлены",label,re.I):
        hits=["Сертификат","Протокол","Исполнительная схема"]
    # A section naming a participant who prepares documentation is a party
    # identity, not a drawing. A representative is a person, not the work
    # or design referenced in their title.
    if roles and re.match(r"^(?:представител)\w*",label,re.I):
        hits=[k for k in hits if k in PERSON_FIELDS or k in ORG_FIELDS]
    elif roles and re.match(r"^лиц\w*\b",label,re.I) and not any(k in hits for k in PERSON_FIELDS):
        hits=[r for r in roles if r in ORG_FIELDS]
    for dominant,other in (("Дата работ","Дата"),("Исполнительная схема","Чертёж"),("Цена за единицу","Сумма"),("ФИО","Подписант"),("Должность","Подписант")):
        if dominant in hits and other in hits:
            hits.remove(other)
    if roles and not hits:
        hits=[r for r in roles if r in ORG_FIELDS]
    return hits,"semantic" if hits else "manual"


def source_role(label,key):
    if not key:
        return "manual"
    if key in ORG_FIELDS:
        return "contract_party"
    if key in {"Реквизиты","Контакты"}:
        return "organization"
    if key in {"Подписант","ФИО","Должность","Полномочия","Приказ","Дата"}:
        return "manual"
    if key=="Требуется":
        return "normative"
    if re.search(r"\b(?:проектн|предусмотрен|планов)\w*",label,re.I):
        return "planned"
    if re.search(r"\b(?:фактическ|выполненн|предъявлен)\w*",label,re.I) or key in {"Дата работ","Протокол","Исполнительная схема"}:
        return "actual"
    return "manual"


def qualifier(label):
    start=bool(re.search(r"\b(?:начал|начат)\w*\b",label,re.I))
    end=bool(re.search(r"\b(?:окончан|окончен|завершен|завершён)\w*\b",label,re.I))
    if start and end:
        return "начало и окончание"
    if start:
        return "начало"
    if end:
        return "окончание"
    if re.search(r"\b(?:проектн|предусмотрен|планов)\w*\b",label,re.I):
        return "проект"
    if re.search(r"\bфактическ\w*\b",label,re.I):
        return "факт"
    return ""


@dataclass
class Label:
    text:str
    keys:list
    roles:list
    method:str
    mode:str


def _label(phrase,mode):
    keys,method=meanings(phrase)
    return Label(phrase,keys,participant_roles(phrase),method,mode)


def structural(phrase,mode):
    core=re.sub(r"^\d{1,2}[.)]\s+","",phrase).strip("() ")
    canonical=core.strip(" :.,").casefold().replace("ё","е") in FOLDED_ALIASES
    if canonical or PRINTED_CLAUSE.fullmatch(core.strip(" :.")):
        return True
    if ASSERTION.search(core) and not re.search(r"\b(?:следующ|наименован|перечен|указат)\w*",core,re.I):
        # A previous affirmative statement is not a printed field name.
        return False
    if mode in {"caption","caption_inline","inline","above"}:
        return bool(LABEL_START.search(core) or participant_roles(core))
    return bool((LABEL_START.search(core) or participant_roles(core)) and meanings(core)[0])


def labels(text):
    explicit=[]
    for mark in forms.SLOT.finditer(text):
        phrase=safe_label(mark[1] or mark[2] or "",True)
        if phrase:
            explicit.append(_label(phrase,"explicit"))
    if explicit:
        return explicit
    lines=[l.strip() for l in text.splitlines() if l.strip()]
    for l in reversed(lines):
        if l.startswith("(") and l.endswith(")"):
            phrase=safe_label(l[1:-1])
            mode="caption_inline" if len(lines)>1 else "caption"
            if phrase and structural(phrase,mode):
                return [_label(phrase,mode)]
    for l in lines:
        if ":" in l:
            prefix,remainder=l.split(":",1)
            phrase=safe_label(prefix)
            mode="inline" if remainder.strip() else "above"
            # A split label "Даты: начала работ" is a printed compound,
            # not a prior date. Only this closed sublabel grammar is joined.
            if phrase and re.fullmatch(r"(?:дата|даты)",phrase,re.I) and re.fullmatch(
                r"(?:начала|окончания|завершения)(?: выполнения|проведения|производства)? работ",remainder.strip(),re.I
            ):
                compound=safe_label(phrase+" "+remainder.strip())
                if compound and structural(compound,"above"):
                    return [_label(compound,"above")]
            if phrase and structural(phrase,mode):
                return [_label(phrase,mode)]
    phrase=safe_label(" ".join(lines))
    return [_label(phrase,"direct")] if phrase and structural(phrase,"direct") else []


@dataclass(eq=False)
class Cell:
    node:object
    table:int
    row:int
    physical:int
    col:int
    span:int
    continuation:bool
    origin:object=None

    def contains_table(self):
        return bool(self.node.findall(W+"tbl"))

    def fit(self):
        """Conservative original geometry; absent/unknown means no auto placement."""
        if self.contains_table():
            return {}
        try:
            row=self.node.getparent()
            table=row.getparent()
            grid=table.findall(W+"tblGrid/"+W+"gridCol")
            widths=[int(g.get(W+"w","0")) for g in grid[self.col-1:self.col-1+self.span]]
            grid_width=sum(widths) if len(widths)==self.span and min(widths)>0 else 0
            cell_width=self.node.find(W+"tcPr/"+W+"tcW")
            width=int(cell_width.get(W+"w","0")) if cell_width is not None and cell_width.get(W+"type")=="dxa" else 0
            width=min(width,grid_width) if width and grid_width else (width or grid_width)
            if width<=0:
                return {}
            # Exact height, unlike minimum height, cannot grow to show a
            # wrapped candidate. Be conservative for narrow fixed rows.
            height=row.find(W+"trPr/"+W+"trHeight")
            exact_height=int(height.get(W+"val","0")) if height is not None and height.get(W+"hRule")=="exact" else None
            sizes=[int(n.get(W+"val","0")) for n in self.node.iter(W+"sz") if n.get(W+"val")]
            return {"widthTwips":width,"exactHeightTwips":exact_height,
                    "fontHalfPoints":max([22]+sizes)}
        except (TypeError,ValueError,IndexError,AttributeError):
            return {}

    def coordinate(self):
        return {"table":self.table,"row":self.row,"cell":self.physical,
                "column":self.col,"span":self.span,
                "ref":f"Таблица {self.table} · строка {self.row} · ячейка {self.physical} · столбцы {self.col}–{self.col+self.span-1}"}


def cells(table,number):
    rows=[]
    for i,row in enumerate(table.findall(W+"tr"),1):
        before=row.find(W+"trPr/"+W+"gridBefore")
        col=1+(int(before.get(W+"val","0")) if before is not None else 0)
        current=[]
        for j,tc in enumerate(row.findall(W+"tc"),1):
            g=tc.find(W+"tcPr/"+W+"gridSpan")
            span=int(g.get(W+"val","1")) if g is not None else 1
            vm=tc.find(W+"tcPr/"+W+"vMerge")
            hm=tc.find(W+"tcPr/"+W+"hMerge")
            vertical=vm is not None and vm.get(W+"val","continue")!="restart"
            horizontal=hm is not None and hm.get(W+"val","continue")!="restart"
            c=Cell(tc,number,i,j,col,span,vertical or horizontal)
            if vertical and rows:
                prev=next((p for p in rows[-1] if p.col==col and p.span==span),None)
                c.origin=(prev.origin or prev) if prev else None
            elif horizontal and current:
                c.origin=current[-1].origin or current[-1]
            else:
                c.origin=c
            current.append(c);col+=span
        rows.append(current)
    return rows


def _same_span(rows,cell,index):
    if not 0<=index<len(rows):
        return None
    candidates=[c for c in rows[index] if c.col==cell.col and c.span==cell.span]
    if len(candidates)!=1:
        return None
    target=candidates[0].origin
    return target if target is not None and not target.continuation and not target.contains_table() else None


@dataclass
class Paragraph:
    index:int
    def fit(self):
        return {"flow":True}
    def coordinate(self):
        return {"part":"word/document.xml","paragraph":self.index,
                "ref":f"Абзац {self.index}"}


class Planner:
    def __init__(self):
        self.map=[]
        self.names={}
        self.fieldFit={}

    def _key(self,label,roles):
        canonical=label.keys[0] if len(label.keys)==1 else ""
        display=canonical or "Уточнить: "+label.text.strip(" :().")
        if len(roles)==1 and (canonical in PERSON_FIELDS or not canonical):
            display+=" — "+roles[0]
        elif len(roles)>1 and canonical in PERSON_FIELDS:
            display+=" — роль уточнить"
        q=qualifier(label.text)
        if q and canonical:
            display+=" — "+q
        display=display[:80].strip()
        n=self.names.get(display,0)+1
        self.names[display]=n
        return display if n==1 else display+" · "+str(n)

    def assign(self,label,source,target,placement,roles):
        if len(self.map)>=FIELD_LIMIT:
            return ""
        # A preceding participant section may qualify fields about people or
        # organization, not nearby work amounts, dates or material values.
        roles=label.roles or (roles if set(label.keys) & (PERSON_FIELDS | ORG_FIELDS) else [])
        canonical=label.keys[0] if len(label.keys)==1 else None
        key=self._key(label,roles)
        self.fieldFit[key]=target.fit()
        choices=[]
        for candidate in label.keys[:5]:
            for party in roles[:3] or [""]:
                raw=key+"|"+candidate+"|"+party
                choices.append(dict(id=sha256(raw.encode()).hexdigest()[:16],key=candidate,participant=party or None,
                                    sourceRole=source_role(label.text,candidate)))
        self.map.append(dict(field=key,canonical=canonical,label=label.text,
                             labelCoordinate=source.coordinate(),valueCoordinate=target.coordinate(),
                             placement=placement,participantRoles=roles,sourceRole=source_role(label.text,canonical),
                             confidence="manual" if not canonical or len(roles)>1 or placement=="label_cell" or qualifier(label.text)=="начало и окончание" or (isinstance(source,Cell) and source.contains_table()) or (isinstance(target,Cell) and target.contains_table()) else label.method,
                             choices=choices))
        return "{{"+key+"}}"

    def paragraph(self,node,index):
        ls=labels(paragraph_text(node))
        if not ls:
            return ""
        coord=Paragraph(index)
        ss=[self.assign(l,coord,coord,l.mode if l.mode in {"inline","explicit","caption_inline"} else "label_cell",[]) for l in ls]
        ss=[s for s in ss if s]
        if not ss:
            return ""
        text=" ".join(ss)
        if ls[0].mode=="caption_inline" or ls[0].mode=="caption":
            return text+" ("+ls[0].text+")"
        if ls[0].mode=="explicit":
            return text
        return ls[0].text+": "+text

    def table(self,table,number,title_parts):
        grid=cells(table,number)
        known={}
        rendered={}
        for row in grid:
            for c in row:
                if c.node in title_parts:
                    rendered[c.node]=title_parts[c.node]
                    continue
                known[c]=[] if c.continuation else labels(cell_text(c.node))
                rendered[c.node]=""
        # Participant contexts follow grid ranges, not the whole row.
        # Two side-by-side owner/contractor sections must never borrow each
        # other's name or role. Blank spacer rows do not age a context.
        contexts={}
        anchors=[]
        epoch=0
        for row in grid:
            if any(known.get(c) for c in row):
                epoch+=1
            anchors=[a for a in anchors if epoch-a[0]<=5]
            for j,c in enumerate(row):
                roles=list(dict.fromkeys(r for l in known.get(c,[]) for r in l.roles))
                if not roles:
                    continue
                end=c.col+c.span
                right=row[j+1] if j+1<len(row) else None
                if right and not known.get(right) and not right.continuation and not right.contains_table() and right.node not in title_parts:
                    end=right.col+right.span
                anchors.append((epoch,c.col,end,roles))
            for c in row:
                overlaps=[]
                for age,start,end,roles in anchors:
                    overlap=max(0,min(c.col+c.span,end)-max(c.col,start))
                    if overlap:
                        overlaps.append((age,overlap,roles))
                if overlaps:
                    score=max((a,o) for a,o,_ in overlaps)
                    contexts[c]=list(dict.fromkeys(r for a,o,roles in overlaps if (a,o)==score for r in roles))
        occupied=set()
        for i,row in enumerate(grid):
            for c in row:
                ls=known.get(c,[])
                if not ls or ls[0].mode not in {"explicit","inline","caption_inline"}:
                    continue
                ss=[self.assign(l,c,c,l.mode,contexts.get(c,[])) for l in ls]
                ss=[s for s in ss if s]
                if ss:
                    text=" ".join(ss)
                    if ls[0].mode=="inline":
                        text=ls[0].text+": "+text
                    if ls[0].mode=="caption_inline":
                        text+=" ("+ls[0].text+")"
                    rendered[c.node]=text;occupied.add(c)
        for i,row in enumerate(grid):
            for c in row:
                ls=known.get(c,[])
                if not ls or ls[0].mode!="caption":
                    continue
                label=ls[0]
                target=_same_span(grid,c,i-1)
                rendered[c.node]="("+label.text+")"
                if target and not c.contains_table() and target not in occupied and not known.get(target) and target.node not in title_parts:
                    slot=self.assign(label,c,target,"caption_above",contexts.get(c,[]))
                    if slot:
                        rendered[target.node]=slot;occupied.add(target)
                else:
                    slot=self.assign(label,c,c,"label_cell",contexts.get(c,[]))
                    if slot:
                        rendered[c.node]=slot+" ("+label.text+")";occupied.add(c)
        for i,row in enumerate(grid):
            for j,c in enumerate(row):
                ls=known.get(c,[])
                if not ls or ls[0].mode not in {"direct","above"} or c in occupied:
                    continue
                label=ls[0]
                rendered[c.node]=label.text+(":" if label.mode=="above" else "")
                below=_same_span(grid,c,i+1)
                # A role-only spanning heading can be local context rather
                # than a second value field when the next row has fields.
                right=row[j+1] if j+1<len(row) else None
                next_labels=any(known.get(x) and max(c.col,x.col)<min(c.col+c.span,x.col+x.span)
                                for next_row in grid[i+1:i+4] for x in next_row)
                if (label.roles and set(label.keys) <= ({"Подписант"} | ORG_FIELDS)
                        and (right is None or known.get(right)) and next_labels
                        and not (below and cell_text(below.node).strip() and not known.get(below))):
                    continue
                target=None;placement="label_cell"
                if not c.contains_table() and right and not right.continuation and not right.contains_table() and right not in occupied and not known.get(right) and right.node not in title_parts:
                    extra=row[j+2] if j+2<len(row) else None
                    if cell_text(right.node).strip() or not extra or known.get(extra) or extra.node in title_parts:
                        target=right;placement="right"
                if target is None and not c.contains_table() and (label.mode=="above" or label.roles) and below and below not in occupied and not known.get(below) and below.node not in title_parts and not right:
                    target=below;placement="below"
                target=target or c
                slot=self.assign(label,c,target,placement,contexts.get(c,[]))
                if slot:
                    rendered[target.node]=(rendered[c.node]+" "+slot) if target is c else slot
                    occupied.add(target)
        return rendered
