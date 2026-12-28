"""Native estimate grid proof, independent of reviewed Evidence.

Only visible, literal cells under a uniquely recognized cost-estimate header are
linked. Section markers, operation rows, resource rows and cost adjustments are
kept distinct. Cached formula cells never supply a work quantity or identifier.
"""
from decimal import Decimal, InvalidOperation
import re

POLICY = "native-estimate-grid-v1"
MAX_RECORDS = 1000
MAX_CELL = 1600


def fold(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def label(value):
    return fold(value).strip(" .:")


HEADER = {
    "number": re.compile(r"(?:№\s*(?:п\s*[./]?\s*п)?|номер\s*п(?:\s*/?\s*п)?)"),
    "code": re.compile(r"(?:обоснование|шифр(?:\s+нормы)?|код(?:\s+нормы)?|обоснование\s+расценки)"),
    "name": re.compile(r"(?:наименование(?:\s+(?:работ|работ и затрат|работ и ресурсов))?|описание(?:\s+работ)?)"),
    "unit": re.compile(r"(?:ед(?:иница)?\.?\s*изм(?:ер(?:ения)?)?|единиц(?:а|ы) измерения)"),
    "qty": re.compile(r"(?:кол\.?|кол\s*-?\s*во|количество|объем(?:\s+работ)?)"),
}
COST = re.compile(r"(?:стоимость\s+(?:единицы|всего)|общая\s+стоимость|цена\s+за\s+единицу|цена\s+единицы)(?:\s*[,()]\s*.*)?")
MARK = re.compile(r"(?<!\w)[а-яa-z]{1,6}[-‑–]?\d{1,6}[а-яa-z]?(?!\w)", re.I)
SECTION = re.compile(r"^(?:раздел|подраздел|глава|часть|корпус\w*|секци\w*|зон\w*|участ\w*|конструкци\w*|элемент\w*|марка)\b",re.I)
WORK_CODE = re.compile(r"^(?:фер|тер|гэсн|оер)(?:[рмп])?\s*[-–]?\s*\d",re.I)
RESOURCE_CODE = re.compile(r"^(?:фссц|фсбц|тссц|сцм|фсц)(?:[а-я])?\s*[-–]?\s*\d",re.I)
ADJUSTMENT = re.compile(r"^(?:надбавк\w*|поправк\w*|коэффициент\w*|доплат\w*|индекс\w*|"
                        r"добавля\w*|исключа\w*|удорожани\w*|снижен\w*)\b",re.I)
ADJUSTMENT_WORD = re.compile(r"\b(?:надбавк\w*|поправк\w*|коэффициент\w*|доплат\w*|добавля\w*|исключа\w*)\b",re.I)
CURRENCY_FORMAT = re.compile(r"[$₽₸€£%]|\b(?:руб|тенге|KZT|RUB|USD|EUR)\b",re.I)
LOCALE_FORMAT = re.compile(r"\[\$-[a-z0-9-]+\]",re.I)


def monetary_number_format(value, format_code):
    """Numeric display semantics only. Text headers remain literal even
    when the worksheet inherits a currency number format from a column.
    A bare Excel locale tag (e.g. [$-419]) is not a currency symbol."""
    return (isinstance(value,(int,float,Decimal)) and not isinstance(value,bool)
            and bool(CURRENCY_FORMAT.search(LOCALE_FORMAT.sub("",str(format_code)))))
ALLOWANCE = re.compile(r"\b(?:запас\w*|резерв\w*|потер\w*|нахл[её]ст\w*|отход\w*)\b|[+]\s*\d+(?:[.,]\d+)?\s*%",re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
UNIT = re.compile(r"(?:(\d{1,7}(?: \d{3})?)\s*)?(м[²³23]?|куб\.?\s*м|кв\.?\s*м|шт\.?|кг|т|тонн(?:а|ы)?)")


def mark(value):
    return fold(value).replace("‑","-").replace("–","-")


def scaled_amount(raw_qty, raw_unit):
    """Decimal quantity plus explicit unit factor; no monetary column is read."""
    qty = fold(raw_qty).replace(" ", "").replace(",", ".")
    unit = fold(raw_unit)
    if not NUMBER.fullmatch(qty):
        return None
    match = UNIT.fullmatch(unit)
    if not match:
        return None
    factor = int((match[1] or "1").replace(" ", ""))
    if factor not in {1,10,100,1000,10000,100000,1000000}:
        return None
    canonical = {"м2":"м²","м3":"м³","куб. м":"м³","куб м":"м³",
                 "кв. м":"м²","кв м":"м²","шт.":"шт",
                 "тонн":"т","тонна":"т","тонны":"т"}.get(match[2],match[2])
    try:
        val = Decimal(qty)
        amount = val * factor
        if not (val.is_finite() and 0 < amount <= 10**12 and val.as_tuple().exponent >= -8):
            return None
    except InvalidOperation:
        return None
    return amount, canonical, factor


def _hidden_tail(values, cols, hidden_columns):
    """Only physical visibility metadata, never the hidden header content."""
    essential = set(cols.values())
    # A compact five-column view, followed immediately by an intentionally
    # hidden range. This cannot turn an ordinary visible list into an estimate.
    if essential != set(range(min(essential),min(essential)+5)):
        return []
    if {i for i,v in enumerate(values) if fold(v)} != essential:
        return []
    tail = []
    for i in range(cols["qty"]+1,len(values)):
        if i not in hidden_columns:
            break
        tail.append(i+1)
    return tail if len(tail)>=2 else []


def _head(values, opaque, hidden_columns=()):
    found = {kind:[i for i,v in enumerate(values)
                   if i not in opaque and regex.fullmatch(label(v))]
             for kind,regex in HEADER.items()}
    if not all(len(indices)==1 for indices in found.values()):
        return None
    cols = {kind: indices[0] for kind,indices in found.items()}
    if len(set(cols.values())) != len(cols) or list(cols.values()) != sorted(cols.values()):
        return None
    # Distinguish a cost estimate from an arbitrary list of works and amounts.
    visible_cost = any(i > cols["qty"] and i not in opaque and COST.fullmatch(label(v))
                       for i,v in enumerate(values))
    # A user may intentionally hide the entire monetary tail and use the
    # estimate as an operations/quantities schedule. Five uniquely visible
    # semantic roles and explicit trailing hidden metadata are sufficient
    # for this narrowly typed grid; later work codes and marks still apply.
    if not visible_cost and not _hidden_tail(values, cols, hidden_columns):
        return None
    return cols


def _section(value):
    raw = str(value or "").strip()
    text = fold(raw)
    if not text or len(raw)>MAX_CELL:
        return None
    if MARK.fullmatch(text) and not (WORK_CODE.match(text) or RESOURCE_CODE.match(text)):
        return mark(text)
    if not SECTION.match(text):
        return None
    ids = {mark(m[0]) for m in MARK.finditer(text)}
    return next(iter(ids)) if len(ids)==1 else None


def _operation(raw):
    # Cost-index notes are printed calibration text, not the work description.
    lines = str(raw or "").replace("\r","\n").split("\n")
    result = []
    for line in lines:
        if re.match(r"^\s*индекс\s+к\s+позиции\s*(?:\(справочно\)|:|$)",line,re.I):
            break
        result.append(line)
    return " ".join(" ".join(result).split())


class Scanner:
    """One visible worksheet; all coordinates remain physical and 1-based."""
    def __init__(self, sheet, hidden_columns=()):
        self.sheet = sheet
        self.hidden_columns = frozenset(hidden_columns)
        self.cols = None
        self.header = None
        self.section = None
        self.recognized = False
        self.records = []
        self.incomplete = False
        self.handled_row = 0

    def feed(self,n,values,opaque=()):
        # values are already masked for hidden rows, columns and display
        # formats by the native Excel reader. Opaque positions also include
        # formulas because their cached values may be stale.
        values = ["" if v is None else str(v).strip() for v in values]
        opaque = set(opaque)
        loc = f"{self.sheet} · строка {n}"
        cols = _head(values, opaque, self.hidden_columns)
        if cols:
            self.recognized=True
            self.cols=cols
            tail = _hidden_tail(values, cols, self.hidden_columns)
            self.header={"ref":loc,"columns":{k:i+1 for k,i in cols.items()},
                         "labels":{k:values[i] for k,i in cols.items()},
                         "layout":"visible-five-hidden-tail" if tail else "visible-cost-header",
                         **({"hiddenTrailingColumns":tail} if tail else {})}
            self.section=None
            self.handled_row=n
            return
        if not self.cols:
            return
        # A later header-like estimate row that cannot prove its column
        # mapping must not silently inherit the earlier column positions.
        heading_roles={key for key,rx in HEADER.items()
                       if any(rx.fullmatch(label(v)) for v in values)}
        if (len(heading_roles)>=3 and {"name","qty"} <= heading_roles
                and ({"number","code"} & heading_roles
                     or any(COST.fullmatch(label(v)) for v in values))):
            self.cols=self.header=self.section=None
            self.incomplete=True
            self.handled_row=n
            return
        # A genuinely different explicit work table starts a new parser
        # context. Numeric column-index rows and cost subheaders do not.
        lower={label(v) for v in values}
        if lower & {"работы","вид работ","наименование работ"} and lower & {"объем","объем работ","количество"} and lower & {"единица","ед. изм","единица измерения"}:
            self.cols=self.header=self.section=None
            return
        self.handled_row=n
        if not values:  # hidden/unavailable row: no reliable section continuity
            self.section=None
            return
        if len(values)<=max(self.cols.values()):
            self.section=None
            return
        pop=[i for i,v in enumerate(values) if v]
        # Section title is an explicit single-row heading in the item-number
        # column (merged headings are represented by the first cell).
        number_col=self.cols["number"]
        if pop==[number_col] and number_col not in opaque:
            ident=_section(values[number_col])
            self.section=({"ref":loc,"column":number_col+1,
                           "raw":values[number_col],"mark":ident} if ident else None)
            return
        if not pop:
            # A formula/hidden display at a potential section anchor destroys
            # that anchor. A genuinely blank spacer is not an item.
            if number_col in opaque:
                self.section=None
            return
        fields={k:values[i] for k,i in self.cols.items()}
        # Header numeric column indices (e.g. 1..13) are not item rows.
        if len(pop)>=5 and all(re.fullmatch(r"\d+",values[i]) for i in pop) and [int(values[i]) for i in pop]==list(range(1,len(pop)+1)):
            return
        if not any(fields.values()):
            # Monetary subheaders contain no item values or section identity.
            return
        if not re.fullmatch(r"\d+(?:\.\d+)*",fields["number"]):
            # Unrecognized non-item text may start/end a section. Do not
            # attach later quantities to the last known mark after it.
            self.section=None
            return
        if not self.section:
            return
        raw_name=fields["name"]
        work_name=_operation(raw_name)
        code=fields["code"]
        row_type=("adjustment" if ADJUSTMENT.match(work_name) or ADJUSTMENT_WORD.search(work_name) else
                  "resource" if RESOURCE_CODE.match(code) else
                  "work" if WORK_CODE.match(code) else "unknown")
        identity_literal = not ({self.cols[k] for k in ("number","code","name")} & opaque)
        quantity_literal = not ({self.cols[k] for k in ("qty","unit")} & opaque)
        if not raw_name and self.cols["name"] in opaque:
            # Unknown work identity could compete with any row in this
            # document. Never claim unique context based on its absence.
            self.incomplete=True
        if any(len(v)>MAX_CELL for v in fields.values()):
            self.incomplete=True
            return
        if len(self.records)>=MAX_RECORDS:
            self.incomplete=True
            return
        if not work_name:
            return
        self.records.append({
            "ref":loc,"header":self.header,"section":self.section,
            "raw":fields,"workName":work_name,"rowType":row_type,
            "literal":identity_literal and quantity_literal,
            "literalIdentity":identity_literal,"literalQuantity":quantity_literal,
            "allowance":bool(ALLOWANCE.search(raw_name) or ALLOWANCE.search(code)
                             or ALLOWANCE.search(self.section["raw"])),
        })
