"""Bounded literal contractual-condition lookup.

Read physical original rows. This answers what a contract says, not whether
an obligation has arisen, a deadline has elapsed, or a penalty is payable.
Pending/OCR text remains visibly provisional; no typed fact is promoted.
"""
import re

from .contract_clause import (
    KINDS, _identifier, _consecutive, contract_numbers, relevant_amendments,
)
from .documents import design_cover
from .evidence import current_document, norm, ref

_CONTRACT = re.compile(r"\b(?:договор\w*|контракт\w*)\b")
_NUMBER = re.compile(
    r"\b(?:договор\w*|контракт\w*)(?:\s+(?:субподряд\w*|генподряд\w*|"
    r"(?:генерального\s+|строительного\s+)?подряд\w*|поставк\w*|оказания\s+услуг|"
    r"на\s+выполнение\s+работ|на\s+строительство))?\s*(?:№|номер)\s*"
    r"([\w][\w./–—-]{0,79})", re.I,
)
_BARE_NUMBER = re.compile(
    r"\b(?:договор\w*|контракт\w*)\s+([\w]+[-/–—][\w./–—-]+)(?=\s|$|[?!,;])"
)
_BROAD_OBLIGATIONS = re.compile(
    r"^(?:какие|перечисли\w*)\b.{0,100}\b(?:обязанност\w*|обязательств\w*|требован\w*)\b|^что\s+предусмотрено\b"
)
_EXPLICIT_TIME = re.compile(r"\b(?:срок\w*|когда|дат[ауые]|дней|через\s+сколько|за\s+сколько|период\w*)\b")
_TARGET_PHRASE = re.compile(
    r"\b(?:начал\w*|начат\w*|оконч\w*|заверш\w*|законч\w*|"
    r"срок\w*(?:\s+(?:выполн\w*|исполн\w*|производств\w*))?)\s+"
    r"(.{1,120}?)\s+(?:по\s+договору|по\s+контракту|"
    r"согласно\s+договору|в\s+договоре)\b"
)
_TARGET_STOP = {"работ", "работы", "работам", "работах", "всех", "весь", "всего",
                "общий", "общая", "общие", "общих", "выполнения", "исполнения",
                "производства", "срок", "плановый", "плановая"}
_POINT = re.compile(r"\b(?:пункт\w*|п\.)\s*(\d+(?:\.\d+)+)\b")
_HEADING = re.compile(r"^\s*(\d+(?:\.\d+)+)\.?\s+\S")
_PARTY = re.compile(r"\b(генподрядчик|субподрядчик|подрядчик|заказчик|застройщик|проектировщик|исполнитель|поставщик|покупатель|арендатор|арендодатель|продавец)\w*\b")
_CLOCK = re.compile(
    r"\b(?:срок\w*|когда|скольк\w*|график\w*|календар\w*|период\w*|"
    r"просроч\w*|задерж\w*|врем\w*|дн(?:я|ей|и|ям)|дат[ауые]|числа)\b"
)
_WORK = re.compile(r"\b(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b")
_START = re.compile(r"\b(?:начал\w*|начат\w*|начин\w*|приступ\w*|старт\w*)\b")
_END = re.compile(r"\b(?:оконч\w*|заверш\w*|законч\w*|конечн\w*|сдат\w*|сдач\w*)\b")
_EXECUTION = re.compile(r"\b(?:выполн\w*|исполн\w*|производств\w*|продолжительност\w*)\b")
_VALIDITY = re.compile(r"\b(?:действи\w*|действует|действител\w*|вступ\w*\s+в\s+силу)\b")
_PAYMENT = re.compile(r"\b(?:оплат\w*|платеж\w*|расчет\w*|перечисл\w*|аванс\w*|предоплат\w*)\b")
_PAYMENT_SOURCE = re.compile(
    r"\b(?:оплат\w*|платеж\w*|перечисл\w*|аванс\w*|предоплат\w*|"
    r"расчет\w*\s+(?:за|между|по\s+договору)|(?:окончательн\w*|промежуточн\w*)\s+расчет\w*)\b"
)
_PAYMENT_ACTION = re.compile(
    r"\b(?:оплатить|оплачивает|подлежит\s+оплате|перечислить|перечисляет|"
    r"(?:оплата|предоплата|платеж|аванс)\s*(?:[:—–]|производ\w*|"
    r"осуществ\w*|выплач\w*|перечисл\w*|поступ\w*|в\s+течение|не\s+позднее))"
)
_NOTICE_ACTION = re.compile(
    r"\b(?:уведомить|уведомляет|известить|извещает|предупредить|предупреждает|"
    r"сообщить|сообщает|направ\w*\s+уведомлен\w*|уведомлен\w*\s+(?:направ\w*|пода\w*))\b"
)
_CONDITION_START = re.compile(
    r"^(?:после|до|от\s+дат[ыа]|с\s+дат[ыа]|с\s+момента|со\s+дня|"
    r"по\s+истечении|при\s+условии|если|при|за|включая)\b"
)
_ADVANCE = re.compile(r"\b(?:аванс\w*|предоплат\w*)\b")
_BALANCE = re.compile(r"\b(?:остат\w*|окончательн\w*|финальн\w*)\b")
_CREATION = re.compile(r"^(?:составь|составьте|подготовь|подготовьте|создай|создайте|"
                       r"оформи|оформите|напиши|напишите|сделай|сделайте|сформируй|сформируйте)\b")
_PRICE_QUESTION = re.compile(r"\b(?:стоил\w*|стоит|стоимост\w*|цен[ауые]|сумм[ауые]|денег|рубл\w*)\b")
_DURATION_QUERY = re.compile(r"\b(?:сколько\s+(?:дней|месяцев|недель|лет)|продолжительност\w*|"
                             r"срок\w*\s+(?:выполн\w*|исполн\w*|производств\w*))\b")
_NOTICE = re.compile(r"\b(?:уведом\w*|извещ\w*|предупред\w*|предупреж\w*|сообщ\w*)\b")
_PENALTY = re.compile(r"\b(?:штраф\w*|пеня|пени|пеню|пеней|неустойк\w*|ответственност\w*)\b")
_OBLIGATION = re.compile(
    r"\b(?:обяз\w*|долж\w*|предусмотр\w*|требован\w*|следует|"
    r"ответственност\w*|штраф\w*|пени|пеня|неустойк\w*)\b"
)
_ACTUAL = re.compile(
    r"\b(?:фактически|по\s+факту|выполнены|завершены|оплачено|уплачено|"
    r"уведомили|получили|просрочили|перечислили|оплатили|выполнили|закончили|завершили)\b"
)
_HISTORICAL = re.compile(
    r"\b(?:ранее\s+действовав\w*|утрат\w*\s+силу|не\s+применяется|недействител\w*)\b"
)
_CONDITION = re.compile(
    r"\b(?:после|от|до|с\s+момента|при\s+условии|при|по\s+истечении|"
    r"с\s+даты|в\s+течение|не\s+позднее|за)\s*$", re.I,
)
_DATE = re.compile(
    r"(?<!\d)(?:\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{2}-\d{2}|"
    r"\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+\d{4})(?!\d)"
)
_COUNT = r"(?:\d+(?:[,.]\d+)?|одн\w*|дв[ауео]\w*|тр[иеё]\w*|четыр\w*|пят\w*|шест\w*|сем\w*|восем\w*|девят\w*|десят\w*|одиннадцат\w*|двенадцат\w*|двадцат\w*|тридцат\w*|сорок\w*|пятидесят\w*|шестидесят\w*|девяност\w*|ст[оа])"
_DURATION = re.compile(
    r"(?<!\w)" + _COUNT + r"\s*(?:\([^()]{1,45}\)\s*)?"
    r"(?:(?:рабоч\w*|банковск\w*|календарн\w*)\s+)?"
    r"(?:д(?:ень|ня|ней|нями|нем|ню)|сут(?:ок|ки|ками)|недел\w*|месяц\w*|год\w*|лет|час\w*)\b"
)
_RATE = re.compile(
    r"(?<![\d.,])\d+(?:[.,]\d+)?\s*(?:%|процент\w*|руб\w*|₽|тенге|₸|доллар\w*)"
)
_EVENT_DEADLINE = re.compile(
    r"\b(?:до\s+(?:(?:полного\s+)?исполнен\w*|подписан\w*|приемк\w*|окончан\w*|выполнен\w*|поставк\w*)|"
    r"в\s+день\s+(?:подписан\w*|приемк\w*|поставк\w*)|"
    r"с\s+момента\s+(?:подписан\w*|приемк\w*|поступлен\w*)|"
    r"(?:на|не\s+позднее)\s+следующ\w*\s+(?:рабоч\w*\s+)?д(?:ень|ня)|незамедлительно|немедленно)\b"
)
_ACTOR_VERB = (
    r"(?:обязан\w*|обязуется|должен|должна|вправе|начинает|приступает|завершает|"
    r"исполняет|оплачивает|уплачивает|перечисляет|производит|уведомляет|"
    r"предупреждает|извещает|сообщает|несет|выплачивает|оплатит|"
    r"возмещает|платит|выполняет)"
)
_MODIFIES = re.compile(
    r"\b(?:пункт\w*|раздел\w*|подпункт\w*)\s+\d+(?:\.\d+)*\s+"
    r"(?:договор\w*\s+)?(?:изложить|изменить|заменить|исключить|считать)\b"
)
_ASK_INTERPRET = re.compile(
    r"\b(?:рассчитай\w*|рассчитать|вычисли\w*|можно\s+ли|имеем\s+ли\s+право|"
    r"имею\s+ли\s+право|сколько\s+начислить|подлежит\s+ли)\b"
)


def request(query):
    q = norm(query)
    if not _CONTRACT.search(q) or _ACTUAL.search(q) or _CREATION.search(q):
        return None
    # Penalty amount questions are contractual clauses even without "срок".
    broad=bool(_BROAD_OBLIGATIONS.search(q))
    if broad and (_CLOCK.search(q) or _PENALTY.search(q)):
        topic = "obligations"
    elif _PENALTY.search(q):
        topic = "penalty"
    elif (_PRICE_QUESTION.search(q) and not _EXPLICIT_TIME.search(q)) or (not _CLOCK.search(q) and not (_VALIDITY.search(q) and "до " in q)):
        return None
    elif _NOTICE.search(q):
        topic = "notice"
    elif _PAYMENT.search(q):
        topic = "payment"
    elif _WORK.search(q) and _START.search(q):
        topic = "start"
    elif _WORK.search(q) and _END.search(q):
        topic = "end"
    elif _WORK.search(q) and _DURATION_QUERY.search(q):
        topic = "duration"
    elif _WORK.search(q) or _EXECUTION.search(q):
        topic = "execution"
    elif _VALIDITY.search(q):
        topic = "validity"
    else:
        topic = "general"
    numbers = {_identifier(m.group(1)) for m in _NUMBER.finditer(q)}
    numbers.update(_identifier(m.group(1)) for m in _BARE_NUMBER.finditer(q) if any(c.isdigit() for c in m.group(1)))
    roles = set(_PARTY.findall(q))
    point = {m.group(1) for m in _POINT.finditer(q)}
    phrase=_TARGET_PHRASE.search(q) if topic in {"start","end","execution","duration","general"} else None
    target={w[:5] for w in re.findall(r"[а-яa-z]{3,}",phrase.group(1))
            if w not in _TARGET_STOP and not any(rx.fullmatch(w) for rx in (_START,_END,_EXECUTION,_CLOCK,_PARTY))} if phrase else set()
    obligation=("payment" if _PAYMENT.search(q) else "notice" if _NOTICE.search(q) else
                "execution" if _WORK.search(q) else "") if topic=="penalty" else (
                "penalty" if _PENALTY.search(q) else "notice" if _NOTICE.search(q) else ""
                ) if topic=="obligations" else ""
    return dict(topic=topic, numbers=numbers, roles=roles, points=point, target=target, obligation=obligation,
                interpret=bool(_ASK_INTERPRET.search(q)),
                qualifier=("advance" if _ADVANCE.search(q) else "balance" if _BALANCE.search(q) else ""))


def read_only_obligation_question(query):
    """Only the factual question form can bypass a lexical action word.

    This never authorizes action. The caller must route it straight to
    search; all actual signing, publication or payment commands stay blocked.
    """
    q=norm(query)
    req=request(q)
    if not req or not re.match(
        r"^(?:когда|(?:в|на)\s+какой\s+срок|какой\s+срок|"
        r"за\s+сколько|через\s+сколько|сколько\s+дней|до\s+какой\s+дат[ые]|"
        r"в\s+течение\s+какого\s+срока)\b", q
    ) or any(mark in query for mark in (";", "\n", "\r")):
        return False
    hits=re.findall(r"\b(?:удали\w*|разошли|подпиши\w*|утверд\w*|"
                    r"оплати\w*|отправ\w*|опубликуй\w*)\b", q)
    allowed={"оплатить"} if req["topic"]=="payment" else {"отправить"} if req["topic"]=="notice" else set()
    return bool(hits and set(hits)<=allowed)


def read_only_contract_question(query):
    q=norm(query)
    return bool(request(q) and re.match(
        r"^(?:когда|како[йеяю]|каков\w*|какие|через\s+сколько|за\s+сколько|"
        r"в\s+какой|в\s+какие|до\s+какой|сколько\s+дней|срок\w*|дат[ауые]|"
        r"неустойк\w*|штраф\w*|пеня|пени|продолжительност\w*)\b", q
    ))


def _topic(topic, text):
    if topic == "obligations":
        return bool(_OBLIGATION.search(text) and (_CLOCK.search(text) or _PENALTY.search(text)))
    if topic == "penalty":
        return bool(_PENALTY.search(text))
    if _PENALTY.search(text):
        return False  # a remedy for late payment is not a payment due date
    if topic == "notice":
        if not _NOTICE.search(text):
            return False
        if _PAYMENT_SOURCE.search(text):
            notice=_NOTICE_ACTION.search(text)
            payment=_PAYMENT_ACTION.search(text)
            return bool(notice and (not payment or notice.start()<payment.start()))
        return True
    if topic == "payment":
        if not _PAYMENT_SOURCE.search(text):
            return False
        if _NOTICE.search(text):
            payment=_PAYMENT_ACTION.search(text)
            notice=_NOTICE_ACTION.search(text)
            return bool(payment and (not notice or payment.start()<notice.start()))
        return True
    if topic == "validity":
        return bool(_VALIDITY.search(text) and _CONTRACT.search(text))
    if topic == "start":
        return bool(_START.search(text) and _WORK.search(text) and not _NOTICE.search(text) and not _PAYMENT.search(text))
    if topic == "end":
        return bool(_END.search(text) and _WORK.search(text) and not _NOTICE.search(text) and not _PAYMENT.search(text))
    if topic == "duration":
        return bool(_WORK.search(text) and (_EXECUTION.search(text) or _CLOCK.search(text))
                    and not _NOTICE.search(text) and not _PAYMENT.search(text))
    if topic == "execution":
        return bool((_WORK.search(text) or (_CONTRACT.search(text) and _EXECUTION.search(text))) and (_EXECUTION.search(text) or _START.search(text)
                    or _END.search(text) or _CLOCK.search(text) or _DURATION.search(text))
                    and not _NOTICE.search(text) and not _PAYMENT.search(text))
    return bool(re.match(r"^\s*срок\s*:",text) or any(_topic(t, text) for t in ("notice", "payment", "validity", "start", "end", "execution")))


def _value(topic, text):
    if topic=="obligations":
        return bool(re.search(r"\b(?:обязан\w*|обязуется|должен|должна|должны|несет|несут|"
                              r"предусмотрено|вправе|требуется|не\s+допускается|уплач\w*)\b",text)
                    or (_PENALTY.search(text) and _RATE.search(text)))
    if topic=="penalty":
        return bool(_RATE.search(text) or ("каждый" in text and _DURATION.search(text)))
    if topic=="duration":
        return bool(_DURATION.search(text))
    return bool(_DATE.search(text) or _DURATION.search(text) or _EVENT_DEADLINE.search(text))


def _safe(row):
    text = row["text"]
    return len(text) <= 2200 and not any(mark in text for mark in ("|", "{{", "[[", "___"))


def _actor(text, roles, topic):
    if not roles:
        return True
    if len(roles)>1:
        # Show a clause only when both named parties are literally present;
        # do not assign the same obligation to both merely by co-occurrence.
        return roles <= set(_PARTY.findall(text))
    role = next(iter(roles))
    if topic not in {"payment","notice","penalty","start","end","execution","duration"}:
        return role in _PARTY.findall(text)
    # In payment/notice/penalty requests, distinguish "Заказчик уплачивает"
    # from a beneficiary such as "уплачивает заказчику".
    direct=re.search(r"\b" + role + r"\b(?:(?:\s+не)?\s+" + _ACTOR_VERB + r"\b)", text)
    if direct:
        return True
    if topic=="penalty":
        return bool(re.search(r"\b(?:неустойк\w*|пеня|пени|штраф\w*)\s+"+role+
                              r"а\s+(?:составля\w*|равн\w*|установ\w*)\b",text))
    if topic=="payment":
        return bool(re.search(r"\b(?:оплат\w*|перечислен\w*)\s+"+role+
                              r"ом\s+(?:производ\w*|осуществ\w*)\b",text))
    return False


def _candidate_rows(doc, req):
    out = []
    rows = doc["lines"]
    t = req["topic"]
    for i, row in enumerate(rows):
        if not _safe(row):
            continue
        text = norm(row["text"])
        if _HISTORICAL.search(text) or not _topic(t,text):
            continue
        if req["points"]:
            point = _HEADING.match(text)
            if not point or point.group(1) not in req["points"]:
                continue
        used=[row]
        for following in rows[i+1:i+4]:
            if not _safe(following) or not _consecutive(used[-1]["ref"],following["ref"]):
                break
            continuation = norm(following["text"])
            if _HEADING.match(continuation):
                break
            independent=("notice","payment","penalty","start","end","execution","validity")
            compatible={"start","end","execution","duration"} if t in {"start","end","execution","duration"} else {t}
            if any(_topic(x,continuation) for x in independent if x not in compatible) and not _topic(t,continuation):
                break
            # Never bridge independent headings or different topics. An OCR
            # clause may wrap over physical lines; native paragraphs are
            # joined only on colon/explicit incomplete condition.
            if _topic(t, continuation) and _value(t, continuation):
                break
            prior=used[-1]["text"].rstrip()
            if _value(t,text) and not _CONDITION.search(prior) and not (
                doc.get("ocr") and not prior.endswith((".", ";", "!", "?")) and
                (_CONDITION_START.search(continuation) or following["text"].lstrip()[:1].islower()) and not
                any(_topic(x,continuation) for x in ("notice","payment","penalty","start","end","execution","validity"))
            ):
                break
            if not doc.get("ocr") and not (prior.endswith(":") or _CONDITION.search(prior)):
                break
            used.append(following)
            text += " "+continuation
        roots={w[:5] for w in re.findall(r"[а-яa-z]{3,}",text)}
        if req["target"] and not req["target"] <= roots:
            continue
        target=req["obligation"]
        if target=="penalty" and not _PENALTY.search(text) or target=="payment" and not _PAYMENT.search(text) or target=="notice" and not _NOTICE.search(text) or target=="execution" and (
            not _WORK.search(text) or _PAYMENT.search(text) or _NOTICE.search(text)
        ):
            continue
        qualifier=req["qualifier"]
        if qualifier=="advance" and not _ADVANCE.search(text) or qualifier=="balance" and not _BALANCE.search(text):
            continue
        if (_value(t,text) and _actor(text,req["roles"],t)
                and not _HISTORICAL.search(text)
                and not _CONDITION.search(used[-1]["text"])):
            out.append(used)
    # Equal text at two locations represents one literal statement, not two
    # competing deadlines; retain a deterministic physical source.
    unique={}
    for used in out:
        unique.setdefault(norm(" ".join(r["text"] for r in used)), used)
    return list(unique.values())


def _complete(doc):
    coverage=doc.get("pdf_coverage") or {}
    return not (doc.get("warnings") or coverage.get("incomplete")
                or (coverage.get("total") and coverage.get("completed")!=coverage["total"]))


def _sources(doc, rows, *, unsafe=False):
    provisional=bool(doc.get("ocr") or doc["status"]!="confirmed" or unsafe)
    extra={"provisional":True,"sourceStatus":doc["status"],
           "warning":"Автоматически прочитанный текст; сверьте оригинал."} if provisional else {}
    rows=list({row["ref"]:row for row in rows}.values())
    return [dict(**ref(doc,row["ref"]),text=row["text"],**extra) for row in rows]


def _quote(groups):
    return "\n".join("«"+" ".join(r["text"] for r in rows)+"» — "+rows[0]["ref"]
                     for rows in groups)


def _clarify(text, sources=None):
    return dict(kind="clarify",answer=text,sources=sources or [])


def _available(graph):
    replaced={d.get("replaces") for d in graph.p.get("docs",[])}
    return [d for d in graph.docs+graph.pending if d["scope"]=="project"
            and d["kind"] in KINDS and d["id"] not in replaced and not d.get("shared")]


def _amendment_issue(doc, req):
    # A related amendment that is not confirmed, not fully read, or whose
    # contract link is unknown cannot safely be treated as immaterial.
    if doc["status"]!="confirmed" or not _complete(doc) or len(contract_numbers(doc))!=1:
        return True
    return any(_topic(req["topic"],norm(row["text"])) or _MODIFIES.search(norm(row["text"]))
               for row in doc["lines"])


def readout(graph):
    req=request(graph.query)
    if not req:
        return None
    if graph.blocked or len(req["numbers"])>1 or len(req["points"])>1:
        return _clarify("Уточните договор, пункт и объект. "+" ".join(graph.issues))
    docs=_available(graph)
    number=next(iter(req["numbers"]),None)
    if number:
        docs=[d for d in docs if contract_numbers(d)=={number}]
    elif re.search(r"\bдоговор\w*\s+субподряда?\b|\bпо\s+субподряду\b",norm(graph.query)):
        docs=[d for d in docs if d["kind"]=="subcontract"]
    else:
        docs=[d for d in docs if d["kind"]=="contract"] or docs
    if graph.conflicts and not (number and len(docs)==1 and
            graph.conflicts==["Несколько договоров. Уточните номер в поручении."]):
        return _clarify(" ".join(graph.conflicts))
    if len(docs)!=1:
        return _clarify("Не найден единственный подходящий договор. Уточните номер или раздел договора.")
    doc=docs[0]
    if design_cover(doc) or not current_document(graph.p["id"],doc):
        return _clarify("Актуальная редакция договора не установлена. Проверьте документ.")
    for amend in relevant_amendments(graph,contract_numbers(doc)):
        if not _amendment_issue(amend,req):
            continue
        groups=_candidate_rows(amend,req)[:2]
        if not groups:
            rows=[row for row in amend["lines"] if _safe(row) and (
                _topic(req["topic"],norm(row["text"])) or _MODIFIES.search(norm(row["text"])))][:2]
            groups=[[row] for row in rows] or [[row] for row in amend["lines"][:1] if _safe(row)]
        cited=[r for rows in groups for r in rows]
        answer="Дополнительное соглашение может изменить условие. Актуальное положение пока не установлено."
        if groups:
            answer+="\n"+_quote(groups)
        return _clarify(answer,_sources(amend,cited,unsafe=not _complete(amend)))
    groups=_candidate_rows(doc,req)
    if not groups:
        return _clarify("Однозначное условие по запросу в договоре не найдено. Уточните пункт или вид обязательства.")
    incomplete=not _complete(doc)
    chosen=groups[:3]
    cited=[row for rows in chosen for row in rows]
    sources=_sources(doc,cited,unsafe=incomplete)
    if req["topic"]=="obligations":
        why="Найдены относящиеся к срокам выдержки для сверки (не полный перечень обязательств):"
        if incomplete:
            why+=" Договор прочитан не полностью."
        if sources and sources[0].get("provisional"):
            why+=" Текст прочитан автоматически; сверьте оригинал."
        return _clarify(why+"\n"+_quote(chosen),sources)
    if incomplete or len(groups)>1 or req["interpret"]:
        why=("Договор прочитан не полностью; актуальность условий не установлена." if incomplete else
             "Найдены несколько относящихся к вопросу условий. Уточните пункт или обязательство." if len(groups)>1 else
             "В договоре указано следующее; наступление обязательства или расчёт по нему не определены.")
        return _clarify(why+"\n"+_quote(chosen),sources)
    note=" По автоматически прочитанному тексту; сверьте оригинал." if sources and sources[0].get("provisional") else ""
    return dict(kind="answer",answer="В договоре указано:\n"+_quote(chosen)+note,sources=sources)
