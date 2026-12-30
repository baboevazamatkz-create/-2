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



def exact_identity(value):
    """Strict OCR-to-source comparison; never change any letter inside names."""
    pair=FULL_PAIR.fullmatch(" ".join(value.split()))
    if pair:
        a,b=exact_identity(pair["full"]),exact_identity(pair["short"])
        return b if a and a==b else None
    legal=legal_name(value)
    if not legal:
        return None
    match=LEGAL.fullmatch(legal[0])
    if not match:
        return None
    return legal[1][0]," ".join(match["name"][1:-1].casefold().split())


def card_identity(value):
    """Exact whole name of a user-entered organization node.
    Omitted quotation marks are only a UI spelling variant, never inferred
    from prose/OCR. Legal form and every letter of the name must agree."""
    exact=exact_identity(value)
    if exact:
        return exact
    normalized=" ".join(value.split())
    m=re.fullmatch(r"(?P<kind>"+SHORT+r"|"+LONG+r")\s+(?P<name>[\w .,'’&()/-]{2,120})", normalized,re.I)
    if not m or re.search(r"\b(?:ООО|АО|ПАО|ЗАО|ОАО|ТОО|ГУП|МУП)\b",m["name"],re.I):
        return None
    return exact_identity(m["kind"]+" «"+m["name"].strip()+"»")


_OCR_SHORT=r"(?:"+SHORT+r"|[ОO0]{3})"
_OCR_PAIR=re.compile(r"(?<!\w)(?P<full>"+FULL_NAME+r")\s*[([]?\s*"
                     r"(?P<abbrev>"+_OCR_SHORT+r")\s*(?P<quoted>"+QUOTED+r")",re.I)


def image_brand_pair_gate(text):
    """Redundant full/short identity on one leading raster banner.

    Only ООО abbreviation may contain OCR zeros/Latin O. The company name
    itself is never corrected, and must independently agree in both forms.
    """
    text=" ".join(text.split())
    if re.search(r"(?i)\b(?:кому|адресат|получатель|подпись|подписант|исходящий номер)\s*[:=]",text):
        return None,"recipient-signature-label"
    hits=list(_OCR_PAIR.finditer(text))
    if len(hits)!=1:
        return None,"ambiguous-full-short-sequence"
    m=hits[0]
    if len(list(re.finditer(FULL_NAME,text,re.I)))!=1:
        return None,"ambiguous-full-name"
    raw_abbrev=m["abbrev"]
    abbrev="ООО" if re.fullmatch(r"[ОO0]{3}",raw_abbrev,re.I) else raw_abbrev.upper()
    first,second=legal_name(m["full"]),legal_name(abbrev+" "+m["quoted"])
    if not first or not second or exact_identity(first[0])!=exact_identity(second[0]):
        return None,"full-short-name-mismatch"
    # Any unrelated explicit corporate name on the same graphic makes the
    # sender ambiguous. A duplicate identical short name is not new proof.
    for name in LEGAL.finditer(text):
        if exact_identity(name[0])!=exact_identity(first[0]):
            return None,"competing-legal-identity"
    for name in re.finditer(r"(?<!\w)[ОO0]{3}\s*(?P<quoted>"+QUOTED+r")",text,re.I):
        if exact_identity("ООО "+name["quoted"])!=exact_identity(first[0]):
            return None,"competing-abbreviation-identity"
    return {"full":first[0],"short":second[0],"abbreviationRead":raw_abbrev,
            "start":m.start(),"end":m.end()},"ok"


def image_brand_pair(text):
    return image_brand_pair_gate(text)[0]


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


# A parenthetical abbreviation immediately before an explicit role marker
# binds the two source names only for that party in this particular contract.
# It is not a global synonym and never permits fuzzy cross-company linking.
_DECLARED_ALIAS=re.compile(r"(?P<full>"+FULL_NAME+r")\s*\(\s*(?P<short>"+SHORT_NAME+r")\s*\)",re.I)


def declared_parties(text):
    """Literal legal name(s) plus explicit formal role in the same declaration."""
    out=[]
    for m in DECLARATION.finditer(text):
        source=m["company"]
        pair=_DECLARED_ALIAS.fullmatch(source)
        if pair:
            full=legal_name(pair["full"])
            short=legal_name(pair["short"])
            a=exact_identity(pair["full"])
            b=exact_identity(pair["short"])
            if not full or not short or not a or not b or a[0]!=b[0]:
                return []
            # Distinct full and abbreviated names are explicitly associated
            # by this parenthetical declaration, rather than guessed aliases.
            company=short[0]
            aliases=[full[0],short[0]]
            display=company if a==b else full[0]+" ("+short[0]+")"
            entry={"fullCompany":full[0],"companyAliases":aliases,"displayCompany":display,
                   "aliasIdentities":[list(a),list(b)]}
            identity=b
        else:
            name=legal_name(source)
            identity=exact_identity(source)
            if not name or not identity:
                return []
            company=name[0]
            entry={"companyAliases":[company],"displayCompany":company,"aliasIdentities":[list(identity)]}
        out.append({"company":company,"identity":list(identity),"role":FORMAL[folded(m["role"])],
                    "start":m.start(),"end":m.end(),**entry})
    return out
