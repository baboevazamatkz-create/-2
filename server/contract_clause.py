"""Conservative literal readouts of contract text.

Do not promote OCR prose into accepted fields or reinterpret legal terms.
Extract only a clearly stated contract total and cite every contributing line.
"""
import re
from fastapi import HTTPException

from .documents import design_cover, is_original_fact
from .evidence import current_document, norm, ref

KINDS = {"contract", "subcontract"}
_MONEY = r"(?<![\w.,-])(?P<amount>\d{1,3}(?:\s\d{3})+|\d+)(?P<dec>[,.]\d{1,2})?(?:\s*\([^()\d]{2,200}\))?\s*(?P<currency>руб(?:л(?:ь|я|ей))?\.?|тенге|тг\.?|₽|₸|RUB|KZT|USD|доллар(?:а|ов)?)(?!\w)"
_PRICE = r"(?:цен[ауые]|сумм[ауые]|стоимост[ьи])"
_CONTRACT = r"(?:(?:настоящего|данного|этого)\s+)?(?:договор[ауе]?(?:\s+(?:субподряд[а]?|генподряд[а]?|(?:генерального\s+|строительного\s+)?подряд[а]?|поставки|оказания\s+услуг|на\s+выполнение\s+работ|на\s+строительство))?|контракт[ауе]?)"
# Explicit total, not a work-line budget, advance, penalty, or unit price.
_TOTAL = re.compile(
    r"^(?:(?:какая|какова|какую|какой|сколько|укажи(?:те)?|назови(?:те)?|покажи(?:те)?|скажи(?:те)?|узнать)\s+)?"
    r"(?:(?:общ[аяуюей]+|итогов[аяуюей]+|полная|полн[уюой])\s+)?"
    + _PRICE + r"\s+(?:(?:по|в)\s+)?" + _CONTRACT + r"\s*[?.!]*$", re.I
)
_HOW_MUCH = re.compile(r"^(?:сколько\s+(?:стоит|составляет)\s+(?:весь\s+)?(?:договор|контракт)|на\s+какую\s+сумму\s+(?:заключ[её]н|подписан)\s+(?:договор|контракт))[?.!]*$", re.I)
_ANCHOR = re.compile(
    r"^\s*(?:\d{1,3}(?:[.,]\d{1,3})*\.?\s+)?"
    r"(?:(?:общая|итоговая|полная|предельная)\s+)?"
    + _PRICE + r"\s+(?:по\s+)?" + _CONTRACT + r"\b", re.I
)
_AMOUNT = re.compile(_MONEY, re.I)
_DECLARATIVE = re.compile(r"\b(?:составляет|установлен[ао]?|определен[ао]?|равна|равен|в\s+размере)\b|^\s*[:=—–]", re.I)
_EXCLUSIONS = re.compile(r"\b(?:неустойк\w*|штраф\w*|аванс\w*|обеспечительн\w*|пен[ия]\w*|предоплат\w*|цен[ауые]\s+(?:единицы|за\s+единицу)|не\s+составляет|ориентировочн\w*|определяется\s+по\s+факту)\b", re.I)
_VAT = re.compile(r"(?i)\b(?:без\s+(?:уч[её]та\s+)?ндс|(?:включая|с\s+уч[её]том|в\s+том\s+числе)\s+ндс|ндс\s+(?:начисляется|исчисляется|уплачивается|входит|не\s+включ[её]н))\b")
_PDF_REF = re.compile(r"^Стр\. (\d+) · (\d+)$")
_PAR_REF = re.compile(r"^Абзац (\d+)$")
_LINE_REF = re.compile(r"^Строка (\d+)$")
_NEW_CLAUSE = re.compile(r"^\d{1,3}(?:\.\d{1,3})+\.?\s+\D")


# An explicit contract identifier narrows a total query rather than turning it
# into a work-line search or choosing the only currently reviewed contract.
_ID = r"[\w][\w./–—-]{0,79}"
_ID_SUFFIX = re.compile(r"\s+(?P<label>№\s*|номер\s+)?(?P<id>"+_ID+r")\s*[?!]*$", re.I)
_HEADER_ID = re.compile(
    r"^\s*(?:договор(?:\s+(?:субподряда|генподряда|(?:генерального\s+|строительного\s+)?подряда|поставки|оказания\s+услуг|на\s+выполнение\s+работ|на\s+строительство))?|контракт)"
    r"\s*(?:№|номер)\s*(?P<id>"+_ID+r")(?=\s|$|[,;])", re.I
)
_AMENDMENT_ID = re.compile(
    r"\bк\s+(?:договору|контракту)(?:\s+(?:субподряда|генподряда|(?:генерального\s+|строительного\s+)?подряда|поставки|оказания\s+услуг|на\s+выполнение\s+работ|на\s+строительство))?"
    r"\s*(?:№|номер)\s*(?P<id>"+_ID+r")(?=\s|$|[,;])", re.I
)
_PRICE_CHANGE = re.compile(r"\b(?:цен(?:а|ы|е|у|ой|ою)|стоимост\w*|сумм(?:а|ы|е|у|ой|ою)|ндс|смет\w*|объ[её]м\w*)\b", re.I)


def _identifier(value):
    return norm(value).replace("–", "-").replace("—", "-").rstrip(".")


def total_query(query):
    text = norm(query)
    if _TOTAL.fullmatch(text) or _HOW_MUCH.fullmatch(text):
        return True, ""
    match = _ID_SUFFIX.search(text)
    if match and (match["label"] or any(ch.isdigit() for ch in match["id"])):
        prefix = text[:match.start()]
        if _TOTAL.fullmatch(prefix) or _HOW_MUCH.fullmatch(prefix):
            return True, _identifier(match["id"])
    return False, ""


def total_requested(query):
    return total_query(query)[0]


def contract_numbers(doc):
    # These identities only scope a source. Pending text is not a verified
    # price or party, and conflicting identities never resolve a contract.
    out = {_identifier(f["value"]) for f in doc.get("facts", [])
           if f["key"] == "Договор" and f["value"].strip() and f.get("state") != "rejected"}
    rx = _AMENDMENT_ID if doc["kind"] == "amendment" else _HEADER_ID
    for row in doc.get("lines", [])[:12]:
        out.update(_identifier(m["id"]) for m in rx.finditer(row["text"]))
    return out - {""}


def contract_selection(graph):
    docs = getattr(graph, "docs", []) + getattr(graph, "pending", [])
    replaced = {d.get("replaces") for d in getattr(graph, "p", {}).get("docs", [])}
    docs = [d for d in docs if d["scope"] == "project" and d["kind"] in KINDS and d["id"] not in replaced]
    _, requested = total_query(graph.query)
    if re.search(r"\bсубподряд\w*\b", norm(graph.query)):
        docs = [d for d in docs if d["kind"] == "subcontract"]
    if requested:
        return [d for d in docs if contract_numbers(d) == {requested}]
    primary = [d for d in docs if d["kind"] == "contract"]
    return primary or docs


def relevant_amendments(graph, contract_ids):
    # A known *different* contract may be excluded. An absent, competing
    # or unreadable reference cannot establish that an amendment is unrelated.
    replaced = {d.get("replaces") for d in getattr(graph, "p", {}).get("docs", [])}
    return [d for d in getattr(graph, "docs", []) + getattr(graph, "pending", [])
            if d["scope"] == "project" and d["kind"] == "amendment" and d["id"] not in replaced
            and (not contract_ids or len(contract_numbers(d)) != 1 or bool(contract_numbers(d) & contract_ids))]


def price_related_amendment(doc):
    coverage = doc.get("pdf_coverage") or {}
    return bool(doc.get("warnings") or coverage.get("incomplete")
                or (coverage.get("total") and coverage.get("completed") != coverage["total"])
                or any(f["key"] in {"Сумма", "Объём"} for f in doc.get("facts", []))
                or any(_PRICE_CHANGE.search(r["text"]) for r in doc.get("lines", [])))


def amendment_readout(doc):
    # A literal clause is shown explicitly as an unresolved amendment, never
    # as the current price. Cite its exact location and status for the UI.
    rows = [r for r in doc.get("lines", []) if _PRICE_CHANGE.search(r["text"])][:2] or doc.get("lines", [])[:1]
    preliminary = doc.get("ocr") or doc["status"] != "confirmed"
    message = "Дополнительное соглашение может изменить цену. Действующую сумму пока нельзя определить."
    if rows:
        message += "\n" + "\n".join("«"+r["text"]+"» — "+r["ref"] for r in rows)
    sources = [dict(**ref(doc, r["ref"]), text=r["text"], unresolvedPrice=True, **(
        {"provisional": True, "sourceStatus": doc["status"],
         "warning": "Применимость изменения цены не установлена."} if preliminary else {})) for r in rows]
    return message, sources


def _consecutive(a, b):
    left, right = _PDF_REF.fullmatch(a), _PDF_REF.fullmatch(b)
    if left or right:
        return bool(left and right and left[1] == right[1] and int(right[2]) == int(left[2]) + 1)
    for rx in (_PAR_REF, _LINE_REF):
        left, right = rx.fullmatch(a), rx.fullmatch(b)
        if left or right:
            return bool(left and right and int(right[1]) == int(left[1])+1)
    return False


def _window(doc, i):
    rows = doc["lines"]
    out = [rows[i]]
    for next_row in rows[i+1:i+4]:
        if (not _consecutive(out[-1]["ref"], next_row["ref"])
                or _NEW_CLAUSE.match(next_row["text"])
                or "|" in next_row["text"]):
            break
        out.append(next_row)
    return out


def _candidates(doc):
    found = []
    for i, row in enumerate(doc["lines"]):
        text = row["text"]
        if "|" in text or any(m in text for m in ("{{", "[[", "___")):
            continue
        head = _ANCHOR.match(text)
        if not head:
            continue
        rows = _window(doc, i)
        clause = " ".join(r["text"] for r in rows)
        if any(m in clause for m in ("{{", "[[", "___")):
            continue
        money = list(_AMOUNT.finditer(clause, head.end()))
        # A second independent amount (e.g. taxes) can appear after the total,
        # but only if its relationship to VAT is explicitly marked. No
        # choosing which amount is the total by magnitude or position alone.
        if not money:
            continue
        m = money[0]
        prefix = clause[head.end():m.start()]
        if (len(prefix)>260 or _EXCLUSIONS.search(prefix) or not _DECLARATIVE.search(prefix)
                # Do not salvage a trailing subgroup of a malformed OCR number.
                or re.search(r"\d\s+$", prefix)):
            continue
        if len(money)>2 or (len(money)==2 and not _VAT.search(clause[m.end():money[1].start()])):
            continue
        amount = m["amount"] + (m["dec"] or "") + " " + m["currency"]
        # Preserve the actual source until the end of the price sentence or
        # relevant VAT statement. Never compute a VAT-inclusive total.
        last = m.end()
        suffix = clause[last:]
        vat = _VAT.search(suffix)
        if vat:
            last += min(len(suffix), vat.end()+160)
        used, offset = [], 0
        for r in rows:
            if offset < last:
                used.append(r)
            offset += len(r["text"])+1
        found.append((amount, used, bool(vat or _VAT.search(prefix))))
    return found


def _single_contract(graph, *, price=False, allow_partial=False, selected_doc=None):
    if graph.blocked:
        return None
    docs = contract_selection(graph)
    if selected_doc:
        replaced={d.get("replaces") for d in graph.p.get("docs",[])}
        docs=[d for d in graph.docs+graph.pending if d["id"]==selected_doc
              and d["scope"]=="project" and d["kind"] in KINDS and d["id"] not in replaced]
    # Explicit contract ID disambiguates a generic multiple-contract issue,
    # but never overrides conflicting parties or another scope conflict.
    _, number = total_query(graph.query)
    if graph.conflicts and not ((number or selected_doc) and len(docs)==1 and
            graph.conflicts == ["Несколько договоров. Уточните номер в поручении."]):
        return None
    if len(docs)!=1 or docs[0].get("shared"):
        return None
    doc = docs[0]
    numbers = contract_numbers(doc)
    if any(not price or a["status"] != "confirmed" or len(contract_numbers(a)) != 1
           or price_related_amendment(a) for a in relevant_amendments(graph, numbers)):
        return None
    if design_cover(doc) or not current_document(graph.p["id"],doc):
        return None
    coverage = doc.get("pdf_coverage") or {}
    incomplete=bool(coverage.get("incomplete") or (coverage.get("total") and coverage.get("completed") != coverage["total"]))
    if incomplete or doc.get("warnings"):
        if not (allow_partial and incomplete and doc["name"].lower().endswith(".pdf")
                and type(coverage.get("total")) is int and type(coverage.get("completed")) is int
                and 0 < coverage["completed"] <= coverage["total"]
                and coverage.get("first",1)==1 and isinstance(coverage.get("incomplete"),list)):
            return None
    return doc


def _read_pages(doc, rows):
    coverage=doc.get("pdf_coverage") or {}
    pages=[_PDF_REF.fullmatch(r["ref"]) for r in rows]
    return bool(pages and all(p and 1<=int(p[1])<=coverage.get("completed",0)
                              and int(p[1]) not in coverage.get("incomplete",[]) for p in pages))


def partial_total_readout(graph, *, selected_doc=None):
    """Expose a readable, unique literal clause without claiming the current price.
    Unread portions may change the original condition; no fact is promoted."""
    if not total_requested(graph.query) or _single_contract(graph,price=True,selected_doc=selected_doc):
        return None
    doc=_single_contract(graph,price=True,allow_partial=True,selected_doc=selected_doc)
    if not doc:
        return None
    candidates=_candidates(doc)
    if len(candidates)!=1:
        return None
    value,rows,vat=candidates[0]
    if not _read_pages(doc,rows) or any(f["key"]=="Сумма" and not f.get("group")
            and f.get("state")=="confirmed" for f in doc.get("facts",[])):
        return None
    # A low-confidence numeric row itself is not safe even as a literal answer.
    if any(r["ref"] in doc.get("uncertain",[]) and _AMOUNT.search(r["text"]) for r in rows):
        return None
    answer=f"В прочитанном положении договора указана цена: {value.rstrip(chr(46))}. "
    text=" ".join(r["text"] for r in rows)
    tax=_VAT.search(text)
    if tax:answer+=f"НДС: «{tax.group(0)}». "
    answer+="Договор прочитан не полностью; актуальность всей суммы не установлена. Сверьте оригинал."
    answer+="\n"+"\n".join(f'«{r["text"]}» — {r["ref"]}' for r in rows)
    sources=[dict(**ref(doc,r["ref"]),text=r["text"],provisional=True,sourceStatus=doc["status"],
                  unresolvedPrice=True,warning="Прочитанный пункт; полная редакция договора не проверена.") for r in rows]
    return answer,sources


def _structured_pending_amount(doc):
    """A small, native contract card can carry a literal unreviewed total.

    An unqualified “Сумма:” in a large contract, table or OCR stream could
    belong to an advance, penalty or work row. Only accept it in a simple
    key-value card with a unique contract reference and total, not prose.
    """
    if doc["status"] != "review" or doc.get("ocr") or len(doc.get("lines", [])) > 14:
        return None
    if len(contract_numbers(doc)) != 1:
        return None
    rows = [r for r in doc["lines"] if r["text"].strip()]
    if not rows or not all(re.fullmatch(
        r"(?:договор|сумма|заказчик|генподрядчик|субподрядчик|подрядчик|объект|статус)\s*:\s*.+",
        row["text"].strip(), re.I
    ) for row in rows):
        return None
    amounts = [(i, f) for i, f in enumerate(doc.get("facts", [])) if f["key"] == "Сумма"]
    if len(amounts) != 1:
        return None
    index, fact = amounts[0]
    if fact.get("group") or fact.get("state") == "rejected" or not is_original_fact(doc, index, fact):
        return None
    money = _AMOUNT.fullmatch(fact["value"].strip())
    if not money:
        return None
    matching = [r for r in rows if r["ref"] == fact["ref"] and
                re.fullmatch(r"Сумма\s*:\s*"+re.escape(fact["value"])+r"\s*", r["text"], re.I)]
    if len(matching) != 1:
        return None
    amount = money["amount"] + (money["dec"] or "") + " " + money["currency"]
    return amount, matching, False



def total_readout(graph, *, selected_doc=None):
    """Literal quoted total, only when a unique complete project contract supports it."""
    if not total_requested(graph.query):
        return None
    doc = _single_contract(graph, price=True, selected_doc=selected_doc)
    if not doc:
        return None
    candidates = _candidates(doc)
    if not candidates and (structured := _structured_pending_amount(doc)):
        candidates = [structured]
    # Multiple monetary statements may express different effective prices or
    # tax treatment. The ordinary typed-record resolver handles such cases.
    if len(candidates)!=1:
        return None
    value, rows, vat = candidates[0]
    # Do not silently replace an explicitly reviewed conflicting edited value.
    for f in doc["facts"]:
        if f["key"]=="Сумма" and not f.get("group") and f.get("state")=="confirmed":
            return None
    preliminary = doc.get("ocr") or doc["status"] != "confirmed"
    note = (" По распознанному тексту; обязательно сверьте оригинал." if preliminary else "")
    answer = f"В договоре указана цена: {value.rstrip(chr(46))}." + note
    if vat:
        answer += " Условие о НДС приведено в цитате; итог с НДС отдельно не рассчитан."
    answer += "\n" + "\n".join(f'«{r["text"]}» — {r["ref"]}' for r in rows)
    sources = [dict(**ref(doc,r["ref"]), text=r["text"], **({"provisional": True, "sourceStatus": doc["status"],
            "warning": "Автоматически распознанный текст; сверьте оригинал."} if preliminary else {}))
            for r in rows]
    return answer, sources

_PARTY_QUERY = re.compile(
    r"^(?:(?:кто|какие|какая|какое|назови(?:те)?|покажи(?:те)?|укажи(?:те)?|перечисли(?:те)?|дай(?:те)?)\s+)?"
    r"(?:сторон(?:ы|а)?|участник(?:а|и|ов)|организаци(?:и|я|й)|заказчик(?:а)?|генподрядчик(?:а)?|подрядчик(?:а)?|субподрядчик(?:а)?)"
    r"(?:\s+(?:по|в))?\s+(?:договор[ауе]|контракт[ауе])[?.!]*$", re.I)
# Natural questions may ask who *is* a party rather than name the bare heading.
_PARTY_RELATION_QUERY = re.compile(
    r"^(?:(?:какие|какая)\s+(?:организации|организация|компании|компания|лица)\s+"
    r"(?:являются|является|выступают|выступает)\s+(?:сторонами|стороной|участниками|участником)"
    r"|кто\s+(?:является|выступает)\s+(?:сторонами|стороной|участником|заказчиком|генподрядчиком|подрядчиком|субподрядчиком)"
    r"|(?:кто|какие организации|какие компании)\s+(?:заключил[аи]?|заключили)\s+)"
    r"\s*(?:(?:по|в)\s+)?(?:договор[ауе]?|контракт[ауе]?)[?.!]*$", re.I)
_REQUISITES_QUERY = re.compile(
    r"^(?:(?:какие|где|покажи(?:те)?|укажи(?:те)?|найди(?:те)?|назови(?:те)?|перечисли(?:те)?|дай(?:те)?)\s+)?"
    r"(?:(?:юридические|платежные|платёжные|банковские|почтовые)\s+)?реквизиты"
    r"(?:\s+(?:сторон|стороны|заказчика|генподрядчика|подрядчика|субподрядчика|организаций))?"
    r"\s+(?:(?:по|в|из)\s+)?(?:договор[ауе]|контракт[ауе])[?.!]*$", re.I)


_ROLE_WORD = r"(?:заказчик|генподрядчик|подрядчик|субподрядчик|поставщик|исполнитель)(?:а|и|ов|ом|ами)?"
_PARTY_LIST_QUERY = re.compile(
    r"^(?:(?:кто|назови(?:те)?|укажи(?:те)?|перечисли(?:те)?)\s+)?"
    + _ROLE_WORD + r"(?:\s*(?:,|и|а также)\s*" + _ROLE_WORD + r"){1,3}"
    r"\s+(?:(?:по|в)\s+)?(?:договор[ауе]|контракт[ауе])[?.!]*$",re.I
)
_IDENTITY_QUERY = re.compile(
    r"^(?:(?:какой|какая|какие|укажи(?:те)?|назови(?:те)?|покажи(?:те)?)\s+)?"
    r"(?:(?:номер|дата)(?:\s+(?:и|,\s*)\s*(?:номер|дата))?(?:\s+(?:заключения|подписания))?"
    r"|(?:номер\s+и\s+дата|дата\s+и\s+номер))\s+(?:договор[ауе]|контракт[ауе])[?.!]*$",re.I
)
_HEADER_DATE = re.compile(r"(?<!\d)(?:\d{1,2}[./]\d{1,2}[./](?:19|20)\d{2}|(?:19|20)\d{2}-\d{2}-\d{2})(?!\d)")
# Paper forms often print separate day/month blanks rather than a dotted date.
# Require a closing day quote or an explicit year suffix, and all three
# numeric components; unreadable handwritten digits are never guessed.
_HEADER_SPACED_DATE = re.compile(
    r"(?<!\d)[«\"„“]?\s*(?P<day>\d{1,2})\s*(?P<daymark>[»\"”]|[._/\-])?\s+"
    r"(?P<month>\d{1,2})\s*[_./\-]?\s+(?P<year>(?:19|20)\d{2})(?P<yearmark>\s*г(?:ода)?\.?)?(?!\d)",re.I
)



# Past-tense or passive signing questions ask for a historical date;
# they are never commands to sign a draft or check someone's authority.
_SIGN_DATE = re.compile(
    r"^(?:(?:а|и|ну|тогда|теперь)[, ]+){0,2}"
    r"(?:когда|какого\s+числа|в\s+какую\s+дату)\s+"
    r"(?:(?:был\s+)?(?:подписан|заключ[её]н|оформлен)|подписали|заключили|оформили)"
    r"\s+(?:этот\s+)?(?:договор|контракт)(?:\s+(?:был\s+)?(?:подписан|заключ[её]н))?[?.!]*$"
    r"|^(?:(?:а|и|ну|тогда|теперь)[, ]+){0,2}"
    r"(?:когда|какого\s+числа|в\s+какую\s+дату)\s+(?:этот\s+)?(?:договор|контракт)"
    r"\s+(?:был\s+)?(?:подписан|заключ[её]н|оформлен|подписали|заключили)[?.!]*$",
    re.I,
)
_SIGN_DATE_CONTEXT = re.compile(
    r"^(?:(?:а|и|ну|тогда|теперь)[, ]+){0,2}(?:когда|какого\s+числа|в\s+какую\s+дату)"
    r"\s+(?:(?:его|он)\s+)?(?:был\s+)?(?:подписан|заключ[её]н|оформлен|подписали|заключили|оформили)[?.!]*$",
    re.I,
)


def signing_date_requested(query, *, implicit=False):
    q=norm(query).strip()
    return bool(_SIGN_DATE.fullmatch(q) or implicit and _SIGN_DATE_CONTEXT.fullmatch(q))


def information_requested(query):
    q=norm(query)
    if signing_date_requested(q):return "identity"
    q=re.sub(r"^(?:(?:а|и|ну)[, ]+){1,2}", "", q)
    if _IDENTITY_QUERY.fullmatch(q):return "identity"
    if _PARTY_QUERY.fullmatch(q) or _PARTY_RELATION_QUERY.fullmatch(q) or _PARTY_LIST_QUERY.fullmatch(q):return "parties"
    if _REQUISITES_QUERY.fullmatch(q):return "requisites"
    return ""


def _identity_readout(doc,query):
    from . import letter_addressee
    # Only the beginning of this contract, not dates from its appendices.
    head=letter_addressee.top_rows(doc)[:12]
    heading=next((r for r in head if letter_addressee.CONTRACT_TITLE.match(r["text"].strip())),None)
    if not heading:return None
    i=head.index(heading)
    rows=[heading]+head[i+1:i+3]
    number=re.search(r"№\s*([\w./—-]+)",heading["text"])
    from datetime import datetime
    def valid_date(value):
        for fmt in ("%d.%m.%Y","%d/%m/%Y","%Y-%m-%d"):
            try:
                datetime.strptime(value,fmt)
                return True
            except ValueError:
                pass
        return False
    dates=[(m.group(),row) for row in rows for m in _HEADER_DATE.finditer(row["text"]) if valid_date(m.group())]
    for row in rows:
        for m in _HEADER_SPACED_DATE.finditer(row["text"]):
            if not (m["daymark"] or m["yearmark"]):continue
            value=f'{int(m["day"]):02d}.{int(m["month"]):02d}.{m["year"]}'
            if valid_date(value):dates.append((value,row))
    dates=list(dict.fromkeys((value,row["ref"]) for value,row in dates))
    q=norm(query); fields=[]; used=[heading]
    if "номер" in q:
        fields.append("Номер договора: "+(number[1] if number else "не удалось однозначно прочитать в шапке."))
    if "дата" in q or signing_date_requested(q):
        if len(dates)==1:
            fields.append("Дата договора: "+dates[0][0])
            used.extend(r for r in rows if r["ref"]==dates[0][1])
        else:
            clue=_HEADER_DATE.search(doc["name"])
            fields.append("Дата договора: в шапке не установлена."
                          +(" В имени файла указано "+clue[0]+", это не подтверждение даты." if clue else ""))
            used.extend(rows[1:])
    preliminary=bool(doc.get("ocr") or doc["status"]!="confirmed")
    extra={"provisional":True,"sourceStatus":doc["status"],
           "warning":"Распознанная шапка; сверьте оригинал."} if preliminary else {}
    sources=[dict(**ref(doc,r["ref"]),text=r["text"],**extra) for r in {r["ref"]:r for r in used}.values()]
    return "\n".join(fields)+(" Сверьте оригинал." if preliminary else ""),sources


def information_readout(graph, con=None, *, selected_doc=None):
    """Read the declared parties or locate an explicit requisites section.

    The flattened OCR page may mix addresses of two legal parties on one line;
    do not invent associations or expose it as an already verified field.
    """
    query = norm(graph.query)
    mode=information_requested(query)
    if not mode:return None
    doc = _single_contract(graph, selected_doc=selected_doc)
    partial=False
    if not doc and mode in {"parties","identity"}:
        doc=_single_contract(graph,allow_partial=True,selected_doc=selected_doc)
        partial=bool(doc)
        if doc and not _read_pages(doc,[{"ref":"Стр. 1 · 1"}]):
            return None
    if not doc:
        return None
    if mode=="identity":
        result=_identity_readout(doc,query)
        if partial and result:
            answer,sources=result
            return answer+" Договор прочитан не полностью; приведена видимая шапка.",[dict(r,partialRead=True,provisional=True,sourceStatus=doc["status"]) for r in sources]
        return result
    requisites_requested=mode=="requisites"
    from . import letter_addressee, party_names, letter_requisites

    preliminary = doc.get("ocr") or doc["status"] != "confirmed"
    if requisites_requested:
        section = letter_requisites.section(doc)
        if not section:
            return None
        rows = [r for r in doc["lines"] if r["ref"] == section["headingRef"]]
        # Two independent OCR passes on physically separated columns bind
        # fields only to exact declared party headings. Never use flattened
        # page rows to attribute a bank detail, personal contact or address.
        answer = f'Реквизиты сторон находятся на странице {section["page"]} договора.'
        proof = letter_addressee.pdf_preamble(doc) if doc.get("ocr") else None
        verified = []
        if proof and con is not None:
            from . import shared_library
            try:
                raw = shared_library.source_bytes(con,graph.p,doc)
                first = letter_requisites.run_worker(raw,section["page"])
                if first:
                    checked = [(party,letter_requisites.prove(first,proof["parties"],party["role"]))
                               for party in proof["parties"]]
                    if any(data for _,data in checked):
                        repeat = letter_requisites.run_worker(raw,section["page"])
                        if repeat:
                            verified = [(party,data) for party,data in checked if data and
                                        data == letter_requisites.prove(repeat,proof["parties"],party["role"])]
            except (HTTPException,KeyError,ValueError,TypeError,OSError):
                pass
        if verified:
            answer += "\n" + "\n".join(
                f'{party["role"]}: {party["displayCompany"]}\n'
                + "\n".join(f'{key}: {field["value"]}' for key,field in data["fields"].items())
                for party,data in verified)
            answer += "\nУказаны только реквизиты, подтверждённые согласованным раздельным чтением колонок; остальные не определены."
        else:
            answer += (" Откройте оригинал раздела. В OCR данные двух колонок могут смешиваться; "
                       "без раздельной проверки нельзя отнести их к конкретной организации.")
    else:
        if doc.get("ocr"):
            proof = letter_addressee.pdf_preamble(doc)
            if not proof:
                return None
            parties = proof["parties"]
            refs = {loc for party in parties for loc in party["refs"]}
            rows = [r for r in doc["lines"] if r["ref"] in refs]
        else:
            head = letter_addressee.top_rows(doc)
            if not any(letter_addressee.CONTRACT_TITLE.match(r["text"].strip()) for r in head[:12]):
                return None
            text = " ".join(r["text"] for r in head)
            parties = party_names.declared_parties(text)
            if (len(parties)!=2 or len({tuple(p["identity"]) for p in parties})!=2
                    or len({p["role"] for p in parties})!=2):
                # Some native contracts use explicit header labels instead
                # of narrative definitions «далее — Заказчик». Only exact
                # legal identities on unique role-labelled original rows.
                pairs=[]
                for row in head[:12]:
                    m=re.fullmatch(r"\s*(Заказчик|Генподрядчик|Подрядчик|Субподрядчик|Поставщик|Покупатель|Исполнитель)\s*[:=]\s*(.+)",row["text"],re.I)
                    if m and (identity:=party_names.card_identity(m[2])):
                        pairs.append((m[1].capitalize(),m[2].strip(),tuple(identity),row))
                if len(pairs)!=2 or len({v[0] for v in pairs})!=2 or len({v[2] for v in pairs})!=2:
                    return None
                parties=[dict(role=v[0],displayCompany=v[1]) for v in pairs]
                rows=[v[3] for v in pairs]
            else:
                rows, offset = [], 0
                for row in head:
                    end = offset+len(row["text"])
                    if any(offset < party["end"] and party["start"] < end for party in parties):
                        rows.append(row)
                    offset=end+1
        answer = ("Стороны прямо указаны в преамбуле договора:\n"
                  + "\n".join(f'{party["role"]}: {party["displayCompany"]}.' for party in parties)
                  + "\nРоли приведены так, как названы в самом договоре.")
    if preliminary:
        answer += " По распознанному тексту; сверьте оригинал."
    sources = [dict(**ref(doc,r["ref"]),text=r["text"],**({"provisional":True, "sourceStatus":doc["status"],
                "warning":"Автоматически распознанный текст; сверьте оригинал."} if preliminary else {}))
                for r in rows]
    if requisites_requested:
        sources.append(dict(**ref(doc, "Стр. "+str(section["page"])), provisional=bool(preliminary),sourceStatus=doc["status"],
                            warning="Страница реквизитов: сверяйте по оригиналу."))
    if partial:
        answer+=" Договор прочитан не полностью; приведены только стороны из видимой преамбулы."
        sources=[dict(r,partialRead=True,provisional=True,sourceStatus=doc["status"]) for r in sources]
    return answer,sources
