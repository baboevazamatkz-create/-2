"""Exact, bounded corporate names and recipient syntax for local letter drafts."""
import re

FULL = {
    "общество с ограниченной ответственностью": "ООО",
    "акционерное общество": "АО",
    "публичное акционерное общество": "ПАО",
    "закрытое акционерное общество": "ЗАО",
    "открытое акционерное общество": "ОАО",
    "товарищество с ограниченной ответственностью": "ТОО",
}
SHORT = r"(?:ООО|АО|ПАО|ЗАО|ОАО|ТОО|ГУП|МУП)"
LONG = "(?:" + "|".join(sorted(FULL,key=len,reverse=True)) + ")"
QUOTED = r'[«"„][^»"“\n]{2,120}[»"“]'
SHORT_NAME = SHORT + r"\s*" + QUOTED
FULL_NAME = LONG + r"\s*" + QUOTED
LEGAL = re.compile(r"(?P<kind>"+SHORT+r"|"+LONG+r")\s*(?P<name>"+QUOTED+r")",re.I)
FULL_PAIR = re.compile(r"(?P<full>"+FULL_NAME+r")\s*\(?\s*(?P<short>"+SHORT_NAME+r")\s*\)?",re.I)

ROLES = {
    "техническому заказчику":"Технический заказчик", "технического заказчика":"Технический заказчик",
    "генподрядчику":"Генподрядчик", "генподрядчика":"Генподрядчик",
    "генеральному подрядчику":"Генподрядчик", "генерального подрядчика":"Генподрядчик",
    "субподрядчику":"Субподрядчик", "субподрядчика":"Субподрядчик",
    "заказчику":"Заказчик", "заказчика":"Заказчик",
    "застройщику":"Застройщик", "застройщика":"Застройщик",
    "подрядчику":"Подрядчик", "подрядчика":"Подрядчик",
    "проектировщику":"Проектировщик", "проектировщика":"Проектировщик",
    "поставщику":"Поставщик", "поставщика":"Поставщик",
}
_ROLE_FORMS = "|".join(sorted(ROLES,key=len,reverse=True))
RECIPIENT = re.compile(r"^(?:(?:на|в\s+адрес)\s+)?(?P<role>"+_ROLE_FORMS+r")(?=\s|$)",re.I)
POSITIONS = {
    "генеральному директору":"Генеральный директор", "генерального директора":"Генеральный директор",
    "главному инженеру":"Главный инженер", "главного инженера":"Главный инженер",
    "руководителю проекта":"Руководитель проекта", "руководителя проекта":"Руководитель проекта",
    "начальнику участка":"Начальник участка", "начальника участка":"Начальник участка",
    "инженеру пто":"Инженер ПТО", "инженера пто":"Инженер ПТО",
}
_POSITION_FORMS="|".join(sorted(POSITIONS,key=len,reverse=True))
PERSON_RECIPIENT=re.compile(r"^(?:(?:на(?:\s+имя)?|в\s+адрес)\s+)?(?P<position>"+_POSITION_FORMS+
                            r")\s+(?P<role>"+_ROLE_FORMS+r")(?=\s|$)",re.I)
FORMAL = {"генеральный подрядчик":"Генподрядчик", **{r.casefold():r for r in ROLES.values()}}
DECLARATION = re.compile(
    r"(?P<company>(?:"+FULL_NAME+r")(?:\s*\(\s*"+SHORT_NAME+r"\s*\))?|"+SHORT_NAME+r")"
    r"\s*\(\s*(?:далее(?:\s+именуем\w*|\s+по\s+тексту)?|именуем\w*\s+в\s+дальнейшем)"
    r"\s*[-–—:]?\s*[«\"„](?P<role>"+
    "|".join(sorted(FORMAL,key=len,reverse=True))+r")[»\"“]\s*\)",re.I
)


def folded(value):
    return " ".join(value.casefold().replace("ё","е").split())


def legal_name(value):
    """Return exact source spelling and an identity preserving legal type."""
    value=" ".join(value.split())
    pair=FULL_PAIR.fullmatch(value)
    if pair:
        first,second=legal_name(pair["full"]),legal_name(pair["short"])
        return second if first and second and first[1]==second[1] else None
    m=LEGAL.fullmatch(value)
    if not m:
        return None
    kind=FULL.get(folded(m["kind"]),m["kind"].upper())
    name=m["name"][1:-1].strip()
    if (not 2<=len(name)<=120 or not re.fullmatch(r"[\w .,'’&()/-]+",name)
            or not any(ch.isalpha() for ch in name)):
        return None
    return value,(kind,folded(name))


def brand_pair(text):
    """Full and short names are independent redundant text, not a guess."""
    normalized=" ".join(text.split())
    m=FULL_PAIR.fullmatch(normalized)
    if not m:
        return None
    first,second=legal_name(m["full"]),legal_name(m["short"])
    if first and second and first[1]==second[1]:
        return {"full":m["full"],"short":m["short"]}


def equal_identity(value, expected):
    a,b=legal_name(value),legal_name(expected)
    if a and b:
        return a[1]==b[1]
    if a and not b:
        return a[1][1]==folded(expected)
    # A card may use a short display name with no legal form. It must
    # be an exact string match, never just a substring or fuzzy title.
    return folded(value)==folded(expected)


def recipient_detail(tail):
    """Delivery role and optional specific position, not incidental body wording."""
    tail=tail.strip()
    person=PERSON_RECIPIENT.match(tail)
    match=person or RECIPIENT.match(tail)
    if not match:
        return "","",tail
    role=ROLES[folded(match["role"])]
    position=POSITIONS[folded(match["position"])] if person else ""
    rest=tail[match.end():].strip()
    if rest and not re.match(r"^(?:о|об|по|с\s+просьбой|просим|на)\b",rest,re.I):
        return "","",tail
    return role,position,rest


def recipient_prefix(tail):
    role,_,rest=recipient_detail(tail)
    return role,rest


def declared_parties(text):
    """Only literal name + explicit formal role, not a nearby mention."""
    out=[]
    for m in DECLARATION.finditer(text):
        name=legal_name(m["company"])
        if not name:
            return []
        out.append({"company":name[0],"identity":list(name[1]),"role":FORMAL[folded(m["role"])],
                    "start":m.start(),"end":m.end()})
    return out
