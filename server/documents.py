import re
from hashlib import sha256
from typing import Literal

from pydantic import Field

from .extraction import KEYS
from .projects import Key, Model, find, now, require, uid

KINDS = {
    "other": "Прочий источник",
    "contract": "Договор",
    "amendment": "Дополнительное соглашение",
    "card": "Карточка организации",
    "authority": "Приказ или доверенность",
    "design": "Рабочая или проектная документация",
    "journal": "Журнал выполнения работ",
    "certificate": "Сертификат или паспорт качества",
    "scheme": "Исполнительная схема",
    "protocol": "Протокол испытаний",
    "standard": "Регламент или требование",
    "estimate": "Ведомость или смета",
    "schedule": "График",
    "custom_form": "Бланк по заголовку и карте полей",
    "offer_form": "Бланк коммерческого предложения",
    "subcontract": "Договор субподряда",
    "letter_form": "Бланк письма",
    "delay_form": "Бланк письма о переносе",
    "pause_form": "Бланк приостановления",
    "aosr_form": "Бланк АОСР",
    "act_form": "Бланк монтажа опоры",
    "archive": "Образец или входящий документ",
    "record": "Сведения по объекту",
}
SCOPES = {
    "project": "Проект",
    "organization": "Организация",
    "knowledge": "База знаний",
}
FORMS = {k for k in KINDS if k.endswith("_form")}
SITES = {"object", "section", "part"}


def ordinary_stationery(d):
    """Recognise a blank letter layout, not a completed document or legal form."""
    if not d["name"].lower().endswith(".docx") or d.get("scope") != "organization":
        return False
    rows = d.get("layout", [])
    body = [r["text"].strip() for r in rows if r["ref"].startswith("Абзац") and " · ячейка" not in r["ref"] and r["text"].strip()]
    cells = [r["text"].strip() for r in rows if " · ячейка" in r["ref"] and r["text"].strip()]
    frame = [r["text"].strip() for r in rows if "колонтитул" in r["ref"].lower() and r["text"].strip()]
    if re.search(r"\b(?:приказ|доверенност|договор|акт|протокол|график|смет|сертификат|паспорт|ведомост|входящ|образец|архивн)\w*", d["name"], re.I):
        return False
    # Body may carry outgoing correspondence labels, but never a substantive
    # previous letter, contract, order or act. Fixed form labels and standard
    # placeholders are allowed; arbitrary prose is not.
    label = re.compile(
        r"^(?:исходящая корреспонденция|(?:фирменный )?бланк(?: письма)?|письмо|"
        r"(?:исх(?:одящий)?\.?|вх\.?|номер|№|дата|адресат|кому|от кого|"
        r"тема|подпись|подписант|исполнитель|контакт(?:ы)?|тел(?:ефон)?\.?|"
        r"руководитель|директор|генеральный директор)\s*[:№._—– -]*"
        r"(?:\{\{[^{}]+\}\}|\[\[[^\[\]]+\]\]|_+|[ .№—–-]*)?)$",
        re.I,
    )
    def fixed(t):
        return label.fullmatch(t) or re.fullmatch(r"\{\{[^{}]+\}\}|\[\[[^\[\]]+\]\]|_+", t)
    if any(not fixed(t) for t in body):
        return False
    # A compact static form designation in a table is layout, not prose.
    # Require uppercase words joined by hyphens; arbitrary dates, names,
    # signatures, amounts and narrative text are not accepted as such codes.
    code = re.compile(r"[A-ZА-ЯЁ]{2,16}(?:-[A-ZА-ЯЁ]{2,16}){1,4}-[0-9]{4,12}")
    if any(not fixed(t) and not (code.fullmatch(t) and {"FORM", "БЛАНК", "ФОРМА", "ШАБЛОН"}.intersection(t.split("-"))) for t in cells):
        return False
    slots = d.get("slots", [])
    explicit = [s for s in slots if s["key"] == "Текст письма"]
    empty = [s for s in slots if s.get("plainBody") and not s["key"]]
    target = explicit or empty
    if len(target) != 1 or target[0]["part"] != "word/document.xml":
        return False
    return bool(
        re.search(r"бланк|шапка|исходящ|корреспонденц", d["name"], re.I)
        or any(re.search(r"исходящая корреспонденция|бланк письма", t, re.I) for t in body)
        or any(re.search(r"\b(?:ООО|АО|ОАО|ПАО|ИП|ТОО|ИНН|КПП|БИН)\b|фирменн|организаци|компани|@|телефон", t, re.I) for t in frame)
    )


def design_cover(d):
    """Prominent design title is not a contract merely naming its agreement.

    Restrict to short explicit full-line titles near the front; incidental
    citations to project documentation inside a real contract do not qualify.
    """
    rows=d.get("lines",[])[:20]
    if d["name"].lower().endswith(".pdf"):
        rows=[r for r in rows if re.fullmatch(r"Стр\. 1(?: · [1-9]\d*)?",r.get("ref",""))]
    return any(re.fullmatch(r"(?:рабочая|проектная)\s+документация(?:\s*[:.])?",
                            r["text"].strip(),re.I) for r in rows)


OFFER_HEADING = re.compile(
    r"^(?:коммерческое\s+предложение|кп|бланк\s+(?:коммерческого\s+предложения|кп))"
    r"(?:\s*(?:№|n[°o]\.?)\s*[^\s]+)?"
    r"(?:\s+от\s+\d{1,2}[./-]\d{1,2}[./-]\d{2,4})?"
    r"(?:\s+(?:на|по)\s+[^\n.!?;]{1,100})?\s*[:.]?$",re.I)
RFQ_SUBJECT = re.compile(
    r"^(?:тема\s*:\s*)?(?:о\s+)?(?:запрос\w*|предоставлени\w*)\s+"
    r"(?:коммерческ\w*\s+предложени\w*|кп)\b",re.I)
RFQ_BODY = re.compile(
    r"\b(?:просим|прошу|запрашиваем)\b.{0,45}\b"
    r"(?:предостав\w*|направ\w*|представ\w*|подготов\w*|высл\w*)\b"
    r".{0,80}\b(?:коммерческое\s+предложение|коммерческие\s+предложения|кп)\b",re.I|re.S)
GREETING = re.compile(r"^(?:уважаем\w*|добрый день|здравствуйте)\b",re.I)
OTHER_HEADING = re.compile(r"^(?:акт|протокол|приказ|договор|ведомость|смета)\b",re.I)


def rfq_document(doc, text):
    """A short RFQ subject or letter salutation + request, never a clause
    inside an unrelated document that merely mentions an offer."""
    for rows in (doc.get("layout",[]),doc.get("lines",[])):
        candidates=[r["text"] for r in rows if r.get("ref","").startswith(("Абзац","Таблица"))]
        for raw in candidates[:30]:
            line=" ".join(raw.split())
            if OTHER_HEADING.match(line):
                break
            if RFQ_SUBJECT.match(line):
                return True
            if GREETING.match(line):
                if RFQ_BODY.search(text):
                    return True
                break
    return False


def offer_heading(doc):
    """Explicit native deliverable, not a filename or incidental RFQ phrase."""
    for rows in (doc.get("layout",[]),doc.get("lines",[])):
        candidates=[r["text"] for r in rows if r.get("ref","").startswith(("Абзац","Таблица"))]
        for raw in candidates[:30]:
            line=" ".join(raw.split())
            if GREETING.match(line):
                break
            if OFFER_HEADING.fullmatch(line):
                return True
            # An unrelated explicit form title before a later mention of an
            # offer must not be reclassified as the offer itself.
            if OTHER_HEADING.match(line):
                break
    return False


# A bounded native document title is stronger than a scanner/export filename.
# An incidental number in a journal, invoice, cover or appendix is not a contract.
_CONTRACT_HEADING = re.compile(
    r"^(?:договор(?:\s+(?:субподряда|генподряда|(?:генерального\s+|строительного\s+)?подряда"
    r"|поставки|оказания\s+услуг|на\s+выполнение\s+работ|на\s+строительство))?|контракт)"
    r"(?:\s*(?:№|номер)\s*[\w./–—-]+)?(?:\s+от\s+\d{1,2}[./]\d{1,2}[./]\d{2,4})?[.]?$", re.I
)
_AMENDMENT_HEADING = re.compile(
    r"^(?:дополнительное\s+соглашение|доп\.?\s*соглашение)"
    r"(?:\s*(?:№|номер)\s*[\w./–—-]+)?(?:\s+к\s+(?:договору|контракту)\b.*)?[.]?$", re.I
)
_OTHER_SOURCE_HEADING = re.compile(
    r"^(?:приложение|журнал|реестр|акт|ведомость|смета|письмо|коммерческое предложение"
    r"|паспорт|сертификат|приказ|карточка|протокол|график|счет|счёт|накладная)\b", re.I
)


def contract_heading(d):
    if not d["name"].lower().endswith((".docx", ".pdf", ".txt")) or design_cover(d):
        return None
    for row in d["lines"][:8]:
        line = " ".join(row["text"].split())
        if line and _AMENDMENT_HEADING.fullmatch(line):
            return "amendment"
        if line and _CONTRACT_HEADING.fullmatch(line):
            return "subcontract" if "субподряд" in line.casefold() else "contract"
        if _OTHER_SOURCE_HEADING.match(line):
            return None
    return None


def classify(d):
    name = d["name"].lower()
    text = "\n".join(l["text"] for l in d["lines"][:100]).lower()
    head = text[:650]
    source = head + " " + name
    keys = {f["key"] for f in d["facts"]}
    slots = [s for s in d.get("slots", []) if not s.get("plainBody")]
    if d.get("slots") and not slots and re.search(r"бланк|шапка|письм|корреспонденц", name) and name.endswith(".docx"):
        if not re.search(r"образец|входящ|архивн|пример заполн", source):
            return "letter_form"
    if re.search(r"образец|входящ|архивн|пример заполн", source):
        return "archive"
    rfq = name.endswith(".docx") and rfq_document(d,text)
    if rfq and not any(s["key"] == "Текст письма" and s["raw"].startswith(("{{","[[")) for s in slots):
        # Completed outgoing request for an offer is correspondence
        # evidence/sample, not a reusable commercial-proposal form. Its
        # safe native letter layout can still be derived independently.
        return "other"
    native_offer = name.endswith(".docx") and offer_heading(d)
    if not slots and native_offer and not rfq:
        return "offer_form"
    if slots or "{{" in text or "[[" in text:
        if re.search(r"^\s*(?:приказ|доверенност)", head[:70]):
            # A blank order can be stationery, never a mandate. Require
            # explicit labels and markers, rather than an empty signature
            # line in an already issued order. The general review and
            # source-scope checks still apply.
            explicit = [s for s in slots if s["raw"].startswith(("{{", "[["))]
            if (
                name.endswith(".docx")
                and not d["facts"]
                and len(explicit) >= 2
                and len(explicit) == len(slots)
            ):
                return "custom_form"
            return "archive"
        if slots:
            # Direct native title, rather than generic words anywhere in the
            # content/field labels. E.g. "Реестр писем" is not correspondence.
            title = next((l["text"].strip().lower() for l in d.get("layout", [])
                          if l["ref"].startswith("Абзац") and "ячейка" not in l["ref"]
                          and l["text"].strip() and not re.search(r"\{\{|\[\[|_{3,}", l["text"])
                          and not re.match(r"^\s*(?:ооо|тоо|ао|оао|пао|ип)\b", l["text"], re.I)), "")
            source = title or head
        if not rfq and (native_offer or any(s["key"] == "Текст предложения" for s in slots)):
            return "offer_form"
        if re.match(r"^(?:аоср\b|акт\w*\s+(?:освидетельствовани\w*\s+)?скрыт\w*)", source):
            return "aosr_form"
        if re.match(r"^акт\w*\b", source) and "опор" in source and ("монтаж" in source or "{{опора" in text):
            return "act_form"
        is_letter = bool(re.match(r"^(?:письм\w*|уведомлени\w*|исходящая корреспонденция|бланк(?: письма)?|текст обращения)\b", source))
        if is_letter and "приостанов" in source:
            return "pause_form"
        if is_letter and "перенос" in source and "срок" in source:
            return "delay_form"
        if is_letter or any(s["key"] == "Текст письма" for s in slots):
            return "letter_form"
        if ordinary_stationery(d):
            return "letter_form"
        if slots and name.endswith(".docx"):
            return "custom_form"
        return "archive"
    if name.endswith(".pdf") and design_cover(d):
        return "design"
    heading = contract_heading(d)
    if heading:
        return heading
    if re.match(r"^договор\b", name) and not re.search("субподряд|соглашени", name):
        return "contract"
    for pattern, kind in [
        ("дополнительное соглашение|доп[. ]*соглаш", "amendment"),
        ("договор субподряд|субподрядный договор", "subcontract"),
        ("договор генподряд|договор генерального подряда", "contract"),
        ("приказ|доверенност", "authority"),
        (
            "рабочая документац|проектная документац|предусмотрен.*проект|спецификаци|черт[её]ж проекта",
            "design",
        ),
        ("регламент|нормативн|требования к комплекту|гост |снип ", "standard"),
        ("журнал", "journal"),
        ("сертификат|паспорт качества", "certificate"),
        ("исполнительная схема", "scheme"),
        ("протокол испытаний", "protocol"),
        ("карточка (?:организации|предприятия|компании)", "card"),
        ("график", "schedule"),
        ("смета|ведомост", "estimate"),
    ]:
        if re.search(pattern, head[:160]) or re.search(pattern, name):
            return kind
    if "договор" in name and "субподряд" not in name:
        return "contract"
    if d["items"]:
        return "estimate"
    if "Договор" in keys or "договор" in name:
        return "contract"
    if "Объект" in keys:
        return "record"
    if ordinary_stationery(d):
        return "letter_form"
    return "other"


def describe_source(p, d):
    if "kind" not in d:
        d["kind"] = classify(d)
    if "scope" not in d:
        attached = [b for b in p["blocks"] if b["id"] in d["blocks"]]
        company = any(
            b["type"] == "organization" and b["kind"] == "Генподрядчик"
            for b in attached
        )
        d["scope"] = (
            "organization"
            if (company and d["kind"] in FORMS | {"authority", "card"})
            or d["kind"] == "offer_form"
            else "knowledge"
            if any(b["type"] == "knowledge" for b in attached)
            and d["kind"] in FORMS | {"standard"}
            else "project"
        )


def series(p, d):
    # Only like-for-like sources in the same responsibility area can replace one another.
    from . import source_scope
    context=d.get("sourceContext")
    if context:
        targets=tuple(sorted(
            (t["type"],t["kind"],source_scope._name(t["name"]),t.get("originalCard","") if t.get("ambiguous") else "")
            for t in context["targets"]
            if t["type"] in SITES or t["type"]=="organization" and d.get("scope")=="organization"
        ))
    else:
        targets = tuple(
            sorted(
                (b["type"],b.get("kind",""),source_scope._name(b["name"]),
                 b["id"] if sum(source_scope.identity(a)==source_scope.identity(b) for a in p["blocks"])>1 else "")
                for b in p["blocks"]
                if b["id"] in d["blocks"]
                and (b["type"] in SITES or b["type"]=="organization" and d.get("scope")=="organization")
            )
        )
    return (d["name"], d.get("scope"), d.get("kind"), targets)


class Decision(Model):
    key: str
    value: str = Field(max_length=500)
    state: Literal["confirmed", "rejected"]
    ref: str = Field(max_length=160)


class Review(Model):
    kind: str | None = None
    scope: str | None = None
    mapping: dict[str, str] = Field(default_factory=dict, max_length=250)
    replaces: Key | None = None
    build_graph: bool = False
    blocks: list[Key] | None = Field(default=None, min_length=1, max_length=100)
    version: str
    status: Literal["confirmed", "rejected"]
    facts: list[Decision] = Field(max_length=300)


def attach(p, doc, ids):
    require(
        ids and set(ids) <= {b["id"] for b in p["blocks"]}, "Выберите существующий блок"
    )
    if set(doc.get("blocks", [])) != set(ids):
        doc.pop("letterLayout", None)
        doc.pop("letterDerived", None)
        doc.pop("tableDerived", None)
        doc.pop("tableDerivedHistory", None)
        doc.pop("orderDerived", None)
    from . import source_scope
    source_scope.set_targets(p,doc,ids)


class Placement(Model):
    blocks: list[Key] = Field(min_length=1, max_length=100)


def add_document(p, name, data, content, blocks):
    docs = p["docs"]
    digest = sha256(data).hexdigest()
    for d in docs:
        if d["digest"] == digest:
            return d, False
    require(
        len(docs) < 100
        and sum(d["size"] for d in docs) + len(data) <= 150 * 1024 * 1024,
        "Лимит тестового проекта — 100 файлов и 150 МБ",
    )
    version = 1 + sum(d["name"] == name for d in docs)
    doc = dict(
        id=uid(),
        name=name,
        size=len(data),
        digest=digest,
        version=version,
        added=now(),
        status="review",
        revision=uid(),
        **content,
    )
    attach(p, doc, blocks)
    describe_source(p, doc)
    # Reuse only a unique, approved mapping for a like-for-like revision.
    # It is still a proposal until this file is reviewed.
    if doc["kind"] in FORMS and doc.get("slots"):
        older = [d for d in confirmed(p) if series(p, d) == series(p, doc)]
        if len(older) == 1:
            old = older[0]
            known = {
                (s["id"], s["label"], s["raw"]): s["key"] for s in old.get("slots", [])
            }
            for slot in doc["slots"]:
                prior = known.get((slot["id"], slot["label"], slot["raw"]))
                if prior and slot["key"] != prior:
                    slot.update(key=prior, learned=old["version"])
    docs.insert(0, doc)
    return doc, True


MANUAL_REFERENCE = " · ручное уточнение (не цитата)"


def original_key(doc, index, fact):
    """Recover the originally parsed key without rewriting old databases."""
    if "source_key" in fact:
        return fact["source_key"]
    for entry in doc.get("history", []):
        if "facts" in entry:
            old = entry["facts"]
            return old[index]["key"] if index < len(old) and fact.get("raw") else ""
    return fact["key"] if fact.get("raw") else ""


def is_original_fact(doc, index, fact):
    return bool(
        fact.get("raw")
        and fact["raw"] == fact["value"]
        and original_key(doc, index, fact) == fact["key"]
        and fact["ref"] != "Вручную"
    )


def fact_reference(doc, index, fact):
    """Keep navigation location, but never label human assertions as quotations."""
    return (
        fact["ref"]
        if is_original_fact(doc, index, fact)
        else fact["ref"] + MANUAL_REFERENCE
    )


PDF_PAGE_GROUP = "pdf-page:"
PDF_UNBOUND_GROUP = "pdf-unbound:"
PDF_VALIDITY = {"Статус", "Действует с", "Действует до"}


def pdf_page(location):
    match = re.fullmatch(r"Стр\. ([1-9]\d*)(?: · [1-9]\d*)?", location)
    return match[1] if match else ""


def group_pdf_work(doc, facts):
    """Keep explicit physical-page work records separate on confirmed review.

    This is only for simple standards/design PDF: existing table/row groups and
    general contract metadata retain their original grouping semantics.
    """
    # Recompute generated groups on every review, including a kind change.
    for f in facts:
        if f.get("group", "").startswith((PDF_PAGE_GROUP, PDF_UNBOUND_GROUP)):
            f["group"] = ""
    if (
        doc["kind"] not in {"standard", "design"}
        or not doc["name"].lower().endswith(".pdf")
        or any(f.get("group") for f in facts)
    ):
        return
    anchors = {}
    for f in facts:
        page = pdf_page(f["ref"])
        if page and f.get("source_key") == "Работы" and f.get("raw"):
            anchors.setdefault(page, []).append(f)
    if not anchors:
        return  # a general standard with no explicit work anchor
    # Two anchors on one page cannot establish which requirement belongs to
    # which activity, even if one is rejected or manually changed in review.
    valid = {
        page
        for page, items in anchors.items()
        if len(items) == 1
        and items[0]["state"] == "confirmed"
        and items[0]["key"] == "Работы"
        and items[0]["value"] == items[0]["raw"]
    }
    for f in facts:
        if f["key"] in PDF_VALIDITY:
            # Preserve global conservative validity; an expiry on the first
            # page cannot disappear merely because a later page has an anchor.
            continue
        page = pdf_page(f["ref"])
        f["group"] = (
            PDF_PAGE_GROUP + page
            if page in valid
            else PDF_UNBOUND_GROUP + (page or "unknown")
        )


def review(p, key, decision, role):
    doc = find(p["docs"], key)
    require(
        doc["revision"] == decision.version,
        "Документ изменился. Откройте его заново.",
        409,
    )
    describe_source(p, doc)
    previous = {
        k: doc[k]
        for k in (
            "status",
            "revision",
            "checked",
            "reviewer",
            "kind",
            "scope",
            "blocks",
            "sourceContext",
            "facts",
            "slots",
            "formProfile",
        )
        if k in doc
    }
    if decision.blocks is not None:
        attach(p, doc, decision.blocks)
    require(
        len(doc.get("history", [])) < 100,
        "Достигнут лимит исправлений. Загрузите новую редакцию.",
    )
    if decision.status == "confirmed":
        kind = decision.kind or doc["kind"]
        scope = decision.scope or doc["scope"]
        require(
            kind in KINDS and scope in SCOPES,
            "Проверьте назначение и область источника",
        )
        doc.update(kind=kind, scope=scope)
        slots = {s["id"]: dict(s) for s in doc.get("slots", [])}
        for loc, field in decision.mapping.items():
            require(
                loc in slots and (not field or field in KEYS),
                "Неизвестное место или поле формы",
            )
            if slots[loc].get("plainBody"):
                require(not field or (kind == "letter_form" and field == "Текст письма"),
                        "Пустой абзац можно назначить только текстом письма")
            slots[loc]["key"] = field
        if slots:
            require(sum(s["key"] == "Текст письма" for s in slots.values()) <= 1 or
                    not any(s.get("plainBody") for s in slots.values()),
                    "Выберите только один абзац для текста письма")
            doc["slots"] = list(slots.values())
        if decision.replaces:
            old = find(p["docs"], decision.replaces)
            require(
                old["status"] == "confirmed"
                and series(p, old) == series(p, doc)
                and old["version"] < doc["version"],
                "Уточните предыдущую редакцию",
            )
            doc["replaces"] = old["id"]
        require(len(decision.facts) >= len(doc["facts"]), "Проверьте все поля")
        facts = []
        refs = {line["ref"] for line in doc["lines"]} | {"Вручную"}
        for i, f in enumerate(decision.facts):
            before = doc["facts"][i] if i < len(doc["facts"]) else None
            require(
                f.key in KEYS and (f.state == "rejected" or f.value.strip()),
                "Уточните значение или отклоните поле",
            )
            if before:
                require(f.ref == before["ref"], "Источник изменился")
            else:
                require(f.ref in refs, "Неизвестный источник")
            group = before["group"] if before else ""
            if not before:
                rows = {
                    v["group"] for v in doc["facts"] if v["ref"] == f.ref and v["group"]
                }
                if len(rows) == 1:
                    group = next(iter(rows))
                elif doc["kind"] == "journal" and any(v["group"] for v in doc["facts"]):
                    require(
                        False,
                        "Выделите конкретную строку журнала перед добавлением поля.",
                    )
            facts.append(
                dict(
                    **f.model_dump(),
                    raw=before["raw"] if before else "",
                    source_key=original_key(doc, i, before) if before else "",
                    group=group,
                )
            )
        group_pdf_work(doc, facts)
        doc["facts"] = facts
    doc.setdefault("history", []).append(previous)
    doc.pop("letterLayout", None)
    doc.pop("letterDerived", None)
    doc.pop("tableDerived", None)
    doc.pop("tableDerivedHistory", None)
    doc.pop("orderDerived", None)
    doc.update(status=decision.status, revision=uid(), checked=now(), reviewer=role)


def confirmed(p):
    from . import source_scope
    replaced = {d.get("replaces") for d in p["docs"]}
    seen = set()
    for d in p["docs"]:
        if d["status"] != "confirmed" or d["id"] in replaced or not source_scope.eligible(p,d):
            continue
        key = series(p, d)
        if key in seen and d.get("kind") in ("other", "record", "estimate", None):
            continue
        seen.add(key)
        yield d
