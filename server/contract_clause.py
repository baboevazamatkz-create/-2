"""Conservative literal readouts of contract text.

Do not promote OCR prose into accepted fields or reinterpret legal terms.
Extract only a clearly stated contract total and cite every contributing line.
"""
import re
from fastapi import HTTPException

from .documents import design_cover
from .evidence import current_document, norm, ref

KINDS = {"contract", "subcontract"}
_MONEY = r"(?<![\w.,-])(?P<amount>\d{1,3}(?:\s\d{3})+|\d+)(?P<dec>[,.]\d{1,2})?(?:\s*\([^()\d]{2,200}\))?\s*(?P<currency>руб(?:л(?:ь|я|ей))?\.?|тенге|тг\.?|₽|₸|RUB|KZT|USD|доллар(?:а|ов)?)(?!\w)"
_PRICE = r"(?:цен[ауые]|сумм[ауые]|стоимост[ьи])"
_CONTRACT = r"(?:(?:настоящего|данного|этого)\s+)?(?:договор[ауе]?(?:\s+субподряд[а]?)?|контракт[ауе]?)"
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


def total_requested(query):
    text = norm(query)
    return bool(_TOTAL.fullmatch(text) or _HOW_MUCH.fullmatch(text))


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
        if len(prefix)>260 or _EXCLUSIONS.search(prefix) or not _DECLARATIVE.search(prefix):
            continue
        if len(money)>1 and not all(_VAT.search(clause[m.end():other.start()]) for other in money[1:]):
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
        found.append((amount, used, bool(vat)))
    return found


def _single_contract(graph):
    if graph.blocked or graph.conflicts:
        return None
    docs = getattr(graph, "docs", []) + getattr(graph, "pending", [])
    replaced = {d.get("replaces") for d in getattr(graph, "p", {}).get("docs", [])}
    docs = [d for d in docs if d["scope"]=="project" and d["kind"] in KINDS | {"amendment"}
            and d["id"] not in replaced and not d.get("shared")]
    # An additional agreement may change the amount/roles; do not choose a
    # raw clause over an amendment. In a project with a main contract and
    # subcontracts the generic contract question refers to its primary contract.
    if any(d["kind"]=="amendment" for d in docs):
        return None
    if re.search(r"\bсубподряд\w*\b",norm(graph.query)):
        docs = [d for d in docs if d["kind"]=="subcontract"]
    elif any(d["kind"]=="contract" for d in docs):
        docs = [d for d in docs if d["kind"]=="contract"]
    if len(docs)!=1 or docs[0]["kind"] not in KINDS:
        return None
    doc = docs[0]
    if design_cover(doc) or not current_document(graph.p["id"],doc):
        return None
    coverage = doc.get("pdf_coverage") or {}
    if coverage.get("incomplete") or (coverage.get("total") and coverage.get("completed") != coverage["total"]):
        return None
    if doc.get("warnings"):
        return None
    return doc


def total_readout(graph):
    """Literal quoted total, only when a unique complete project contract supports it."""
    if not total_requested(graph.query):
        return None
    doc = _single_contract(graph)
    if not doc:
        return None
    candidates = _candidates(doc)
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


def information_readout(graph, con=None):
    """Read the declared parties or locate an explicit requisites section.

    The flattened OCR page may mix addresses of two legal parties on one line;
    do not invent associations or expose it as an already verified field.
    """
    query = norm(graph.query)
    parties_requested = bool(_PARTY_QUERY.fullmatch(query) or _PARTY_RELATION_QUERY.fullmatch(query))
    requisites_requested = bool(_REQUISITES_QUERY.fullmatch(query))
    if not (parties_requested or requisites_requested):
        return None
    doc = _single_contract(graph)
    if not doc:
        return None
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
                return None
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
    return answer,sources
