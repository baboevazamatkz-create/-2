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
_HEADING = re.compile(r"^\s*(\d+(?:\.\d+)+)\.?(?:\s+|(?=[а-яa-z]))\S", re.I)
_PARTY = re.compile(r"\b(генподрядчик|субподрядчик|подрядчик|заказчик|застройщик|проектировщик|исполнитель|поставщик|покупатель|арендатор|арендодатель|продавец)(?:а|у|ом|е|и|ов|ам|ами|ах|я|ю|ем|ей|ям|ями|ях)?\b")
_CLOCK = re.compile(
    r"\b(?:срок\w*|когда|скольк\w*|график\w*|календар\w*|период\w*|"
    r"просроч\w*|задерж\w*|врем\w*|дн(?:я|ей|и|ям)|дат[ауые]|числа)\b"
)
_WORK = re.compile(r"\b(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b")
_START = re.compile(r"\b(?:начал\w*|начат\w*|начин\w*|приступ\w*|старт\w*)\b")
_END = re.compile(r"\b(?:оконч\w*|заверш\w*|законч\w*|конечн\w*|сдат\w*|сдач\w*)\b")
_EXECUTION = re.compile(r"\b(?:выполн\w*|исполн\w*|производств\w*|продолжительност\w*)\b")
_VALIDITY = re.compile(r"\b(?:действи\w*|действует|действител\w*|вступ\w*\s+в\s+силу)\b")
_PAYMENT = re.compile(r"\b(?:оплат\w*|оплач\w*|платеж\w*|расчет\w*|перечисл\w*|аванс\w*|предоплат\w*)\b")
_PAYMENT_SOURCE = re.compile(
    r"\b(?:оплат\w*|оплач\w*|платеж\w*|перечисл\w*|аванс\w*|предоплат\w*|"
    r"расчет\w*\s+(?:за|между|по\s+договору)|(?:окончательн\w*|промежуточн\w*)\s+расчет\w*)\b"
)
_PAYMENT_ACTION = re.compile(
    r"\b(?:оплатить|оплачива\w*|подлеж\w*\s+оплате|перечислить|перечисля\w*|"
    r"(?:расчет\w*|оплат\w*|платеж\w*)\s+за\s+[^.!?]{1,100}\s+(?:производ\w*|осуществ\w*)|"
    r"(?:оплата|предоплата|платеж|аванс)\s*(?:[:—–]|производ\w*|"
    r"осуществ\w*|выплач\w*|перечисл\w*|поступ\w*|в\s+течение|не\s+позднее))"
)
_TARGET_ACTIONS = {
    "provide": (r"предоставить|представить|передать|подать|выдать", r"предостав\w*|представ\w*|переда\w*|пода\w*|выда\w*"),
    "prepare": (r"оформить|подготовить|разработать", r"оформ\w*|подготов\w*|разработ\w*"),
    "approval": (r"согласовать|утвердить", r"согласов\w*|согласу\w*|утверд\w*|утвержд\w*"),
    "receive": (r"получить|принять", r"получ\w*|приня\w*|приним\w*"),
    "sign": (r"подписать", r"подпис\w*"),
}
_TARGET_ACTION_QUERY = re.compile(r"\b(?:"+"|".join(pair[0] for pair in _TARGET_ACTIONS.values())+r")\b")
_TARGET_ACTION_SOURCE = {key:re.compile(r"\b(?:"+pair[1]+r")\b") for key,pair in _TARGET_ACTIONS.items()}
_TARGET_OBJECT_STOP={"свой","свою","свои","все","весь","полный","полную","необходимый","необходимую",
                     "соответствующий","соответствующую","договору","договора","договором","контракту",
                     "по","для","или","при","согласно","надлежащий","надлежащую"}
_GUARANTEE = re.compile(r"\b(?:банковск\w*\s+гарант\w*|гарант\w*\s+банка)\b")
_GUARANTEE_ACTION = re.compile(r"\b(?:предостав\w*|представ\w*|переда\w*|выда\w*|оформ\w*)\b")
_REPLACEMENT = re.compile(r"\b(?:нов\w*\s+банковск\w*\s+гарант\w*|замен\w*|переоформ\w*|продлен\w*|продлит\w*)\b")
_REMEDY = re.compile(r"\b(?:нарушени\w*|просроч\w*|задерж\w*|расторж\w*|непредостав\w*|несвоевремен\w*|отказ\w*)\b")
_PERFORMED = re.compile(r"\bфактически\s+выполненн\w*\s+работ\w*\b")
_SCHEDULE_HEAD = {
    "start": re.compile(r"^(?:(?:дата|срок)\s+)?(?:начал\w*|старт\w*)\s+(?:выполн\w*\s+|исполн\w*\s+|производств\w*\s+)?(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b"),
    "end": re.compile(r"^(?:(?:дата|срок)\s+)?(?:оконч\w*|заверш\w*|законч\w*|сдач\w*)\s+(?:выполн\w*\s+|исполн\w*\s+|производств\w*\s+)?(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b"),
}
_SCHEDULE_PREDICATE = {
    "start": re.compile(r"\b(?:приступить\s+к|приступает\s+к|начать|начинает|начинаются|начинается|начаты|начато)\s+(?:выполн\w*\s+|исполн\w*\s+|производств\w*\s+)?(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b|\b(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\s+(?:(?:долж\w*|буд\w*|быть)\s+){0,3}(?:начат\w*|начина\w*)\b"),
    "end": re.compile(r"\b(?:завершить|завершает|закончить|заканчивает|сдать|окончить)\s+(?:выполн\w*\s+|исполн\w*\s+|производств\w*\s+)?(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b|\b(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\s+(?:(?:долж\w*|буд\w*|быть)\s+){0,3}(?:заверш\w*|законч\w*|оконч\w*|сдан\w*)\b"),
}
_DURATION_HEAD = re.compile(
    r"^(?:(?:срок\w*|продолжительност\w*)\s+(?:(?:выполн\w*|исполн\w*|производств\w*)\s+)?"
    r"(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*|договор\w*|контракт\w*))\b"
)
_DURATION_PREDICATE = re.compile(
    r"\b(?:выполнить|выполняет|исполнить|исполняет|произвести)\s+(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\b|"
    r"\b(?:работ\w*|строительств\w*|монтаж\w*|поставк\w*|услуг\w*)\s+(?:(?:долж\w*|буд\w*|быть)\s+){0,3}(?:выполн\w*|исполн\w*|производ\w*)\b"
)
_CROSSREF = re.compile(r"\b(?:указан\w*|установлен\w*|предусмотрен\w*|определен\w*)\s+(?:в|пунктом)\s+(?:пункт\w*\s+|п\.\s*)?\d+(?:\.\d+)+")
_SENTENCE_SPLIT = re.compile(r"[.!?]\s+(?=[А-ЯЁA-Z])")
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
    r"\b(?:фактически|по\s+факту|выполнены|выполнен|выполнена|завершены|завершен|завершена|оплачено|оплачены|оплачен|оплачена|уплачено|подписан|подписана|подписано|подписали|"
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
    r"(?<![\d.,])(?:\d{1,3}(?:\s\d{3})+|\d+)(?:[.,]\d+)?\s*"
    r"(?:\([^()]{1,150}\)\s*)?(?:%|процент\w*|руб\w*|₽|тенге|₸|доллар\w*)"
)
_EVENT_DEADLINE = re.compile(
    r"\b(?:до\s+(?:(?:полного\s+)?исполнен\w*|подписан\w*|приемк\w*|окончан\w*|выполнен\w*|поставк\w*)|"
    r"в\s+день\s+(?:подписан\w*|приемк\w*|поставк\w*)|"
    r"с\s+(?:момента|дат[ыа]|дня)\s+(?:подписан\w*|приемк\w*|поступлен\w*|получен\w*)|"
    r"(?:на|не\s+позднее)\s+следующ\w*\s+(?:рабоч\w*\s+)?д(?:ень|ня)|незамедлительно|немедленно)\b"
)
_ACTOR_VERB = (
    r"(?:обязан\w*|обязуется|должен|должна|вправе|начинает|приступает|завершает|"
    r"исполняет|оплачивает|уплачивает|перечисляет|производит|уведомляет|"
    r"предупреждает|извещает|сообщает|несет|выплачивает|оплатит|"
    r"возмещает|платит|выполняет|предоставляет|представляет|передает|подает|выдает|согласовывает|утверждает|получает|подписывает)"
)
_MODIFIES = re.compile(
    r"\b(?:пункт\w*|раздел\w*|подпункт\w*)\s+\d+(?:\.\d+)*\s+"
    r"(?:договор\w*\s+)?(?:изложить|изменить|заменить|исключить|считать)\b"
)
_ASK_INTERPRET = re.compile(
    r"\b(?:рассчитай\w*|рассчитать|вычисли\w*|можно\s+ли|имеем\s+ли\s+право|"
    r"имею\s+ли\s+право|сколько\s+начислить|подлежит\s+ли)\b"
)


def _target_action(q):
    m=_TARGET_ACTION_QUERY.search(q)
    if not m:
        return "",set()
    key=next(k for k,pair in _TARGET_ACTIONS.items() if re.fullmatch(pair[0],m.group()))
    tail=re.split(r"\b(?:по\s+(?:договору|контракту)|в\s+(?:договоре|контракте)|"
                  r"согласно\s+(?:договору|контракту)|не\s+позднее|в\s+течение)\b|[?!,;]",q[m.end():],maxsplit=1)[0]
    roots={w[:5] for w in re.findall(r"[а-яa-z]{3,}",tail)
           if w not in _TARGET_OBJECT_STOP and not _PARTY.fullmatch(w)}
    return key,roots


def actual_payment_question(query):
    """Actual receipt/payment is a record question, not a contract promise."""
    q=norm(query)
    return bool(_PAYMENT.search(q) and not _CREATION.search(q)
                and re.search(r"\b(?:фактически|по\s+факту|уже|получил\w*|поступил\w*|перечислил\w*|перечислен\w*|оплатил\w*|оплачен\w*|уплатил\w*|остаток\s+аванс\w*)\b",q)
                and not re.search(r"\b(?:должен\w*|обязан\w*|предусмотр\w*)\b",q)
                and not _PERFORMED.search(q))


def advance_amount_requested(query):
    """Independent financial facet, never a guessed deadline refinement."""
    if len(query)>150 or any(c in query for c in ";\n\r:«»"):
        return False
    q=_short_subject(query)
    q=re.sub(r"\b(?:по\s+(?:этому\s+)?(?:договору|контракту)|в\s+(?:этом\s+)?(?:договоре|контракте)|согласно\s+(?:договору|контракту)|(?:договора|контракта))\b"," ",q)
    q=" ".join(q.split())
    if not _ADVANCE.search(q) or _FOLLOWUP_TIME.search(q) or _ACTUAL.search(q) or _CREATION.search(q):
        return False
    return all(re.fullmatch(r"(?:аванс\w*|предоплат\w*|платеж\w*|размер\w*|сумм\w*|процент\w*|рубл\w*|деньг\w*|сколько|како[йе]|кака[яю]|каков\w*|какие|предусмотр\w*|установл\w*|составля\w*|положен\w*|есть|ли|у|нас|нам|он|его|по|в|каком|величин\w*)",w)
               for w in re.findall(r"[а-яa-z]+",q)) and not re.search(r"\d",q)


def request(query):
    q = norm(query)
    actual_check=_PERFORMED.sub("",q) if _PAYMENT.search(q) and _EXPLICIT_TIME.search(q) else q
    actual_query=bool(_ACTUAL.search(actual_check) and (
        re.search(r"\b(?:фактически|по\s+факту)\b",actual_check) or not re.search(r"\b(?:должен|должна|должны|обязан\w*|необходимо|следует)\b",actual_check)
    ))
    if not _CONTRACT.search(q) or actual_query or _CREATION.search(q):
        return None
    # Penalty amount questions are contractual clauses even without "срок".
    broad=bool(_BROAD_OBLIGATIONS.search(q))
    action,object_roots=_target_action(q)
    if broad and (_CLOCK.search(q) or _PENALTY.search(q)):
        topic = "obligations"
    elif _PENALTY.search(q):
        topic = "penalty"
    elif advance_amount_requested(q):
        topic = "advance_amount"
    elif (_PRICE_QUESTION.search(q) and not _EXPLICIT_TIME.search(q)) or (not _CLOCK.search(q) and not (_VALIDITY.search(q) and "до " in q)):
        return None
    elif _GUARANTEE.search(q):
        topic = "guarantee_validity" if _VALIDITY.search(q) and not _GUARANTEE_ACTION.search(q) else "guarantee"
    elif re.search(r"\bгарант(?:ия|ии|ию|ий\w*)\b",q):
        topic = "warranty" if re.search(r"\bгарантийн\w*\s+срок\w*|гарант\w*\s+(?:качества|на\s+работ\w*)",q) else "guarantee_unspecified"
    elif _NOTICE.search(q):
        topic = "notice"
    elif _PAYMENT.search(q):
        topic = "payment"
    elif action:
        topic = "obligation_deadline"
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
    defaulted_work=(topic=="general" and bool(re.search(
        r"\b(?:какой|каков|какие|каковы)\s+срок(?:и)?\b|^срок(?:и)?\s+по\s+(?:договору|контракту)\b",q))
        and not _VALIDITY.search(q))
    if defaulted_work:
        topic="duration"
    numbers = {_identifier(m.group(1)) for m in _NUMBER.finditer(q)}
    numbers.update(_identifier(m.group(1)) for m in _BARE_NUMBER.finditer(q) if any(c.isdigit() for c in m.group(1)))
    roles = set(_PARTY.findall(q))
    recipient = ""
    notice_subject = set()
    if topic == "notice":
        recipient_match = re.search(
            r"\b(?:сообщени\w*|уведомлени\w*|извещени\w*|сообщить|уведомить|известить)"
            r"\s+(?:письменно\s+)?(заказчику|подрядчику|субподрядчику|генподрядчику|поставщику|покупателю|исполнителю)\b", q)
        if recipient_match:
            recipient=recipient_match[1]
            # The recipient in dative case is not the actor of the obligation.
            roles.difference_update(_PARTY.findall(recipient))
        subject=re.search(r"\b(?:о|об)\s+(.+?)(?:[?!.]|$)",q)
        if subject:
            notice_subject={w[:5] for w in re.findall(r"[а-яa-z]{3,}",subject[1])
                            if w not in {"договору","договора","договоре","контракту","контракта","условиях","этом","том","сроках","данном"}}
    point = {m.group(1) for m in _POINT.finditer(q)}
    phrase=_TARGET_PHRASE.search(q) if topic in {"start","end","execution","duration","general"} else None
    target={w[:5] for w in re.findall(r"[а-яa-z]{3,}",phrase.group(1))
            if w not in _TARGET_STOP and not any(rx.fullmatch(w) for rx in (_START,_END,_EXECUTION,_CLOCK,_PARTY))} if phrase else set()
    obligation=("payment" if _PAYMENT.search(q) else "notice" if _NOTICE.search(q) else
                "execution" if _WORK.search(q) else "") if topic=="penalty" else (
                "penalty" if _PENALTY.search(q) else "notice" if _NOTICE.search(q) else ""
                ) if topic=="obligations" else ""
    return dict(topic=topic, numbers=numbers, roles=roles, points=point, target=target, obligation=obligation,
                action=action, object_roots=object_roots,recipient=recipient,notice_subject=notice_subject,
                interpret=bool(_ASK_INTERPRET.search(q)),defaulted_work=defaulted_work,
                qualifier=("performed" if topic=="payment" and _PERFORMED.search(q) else
                           "replacement" if topic=="guarantee" and _REPLACEMENT.search(q) else
                           "advance" if _ADVANCE.search(q) else "balance" if _BALANCE.search(q) else ""))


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
    req=request(q)
    return bool(req and req["topic"]!="advance_amount" and re.match(
        r"^(?:когда|како[йеяю]|каков\w*|какие|через\s+сколько|за\s+сколько|"
        r"в\s+какой|в\s+какие|до\s+какой|сколько\s+дней|срок\w*|дат[ауые]|"
        r"неустойк\w*|штраф\w*|пеня|пени|продолжительност\w*)\b", q
    ))


def _topic(topic, text):
    if topic == "obligations":
        return bool(_OBLIGATION.search(text) and (_CLOCK.search(text) or _PENALTY.search(text)))
    if topic == "penalty":
        return bool(_PENALTY.search(text))
    if topic == "advance_amount":
        return bool(_ADVANCE.search(text) and not _PENALTY.search(text))
    if _PENALTY.search(text):
        return False  # a remedy for late payment is not a payment due date
    if topic == "obligation_deadline":
        return bool(any(rx.search(text) for rx in _TARGET_ACTION_SOURCE.values()) and not _REMEDY.search(text))
    if topic == "guarantee":
        return bool(_GUARANTEE.search(text) and _GUARANTEE_ACTION.search(text) and not _REMEDY.search(text))
    if topic == "guarantee_validity":
        return bool(_GUARANTEE.search(text) and _VALIDITY.search(text))
    if topic == "warranty":
        return bool(not _GUARANTEE.search(text) and re.search(
            r"\b(?:гарантийн\w*\s+срок\w*|срок\w*\s+гарантии|гарантия\s+качества|гарант\w*\s+на\s+работ\w*)\b",text))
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
        return bool(_VALIDITY.search(text) and _CONTRACT.search(text) and not _GUARANTEE.search(text) and re.search(r"\b(?:договор\w*|контракт\w*)\s+(?:вступ\w*\s+в\s+силу|действует|действител\w*)|\bсрок\s+действия\s+(?:настоящего\s+)?(?:договора|контракта)\b",text))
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


def _without_clause_numbers(text):
    heading=_HEADING.match(text)
    if heading and not re.fullmatch(r"\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}",heading.group(1)):
        text=re.sub(r"^\s*"+re.escape(heading.group(1))+r"\.?\s*","",text,count=1)
    return _POINT.sub("",text)


_ADVANCE_NEGATIVE = re.compile(r"\b(?:аванс\w*|предоплат\w*)(?:\s+платеж\w*)?\s+не\s+(?:предусмотр\w*|выплач\w*|перечисл\w*|предостав\w*)\b")
_ADVANCE_EXCLUDED = re.compile(r"\b(?:возврат\w*|возвратит\w*|зачет\w*|засчитыва\w*|удерж\w*|налог\w*|неустойк\w*|пеня|пени|штраф\w*|гарант\w*|страхов\w*)\b")
_ADVANCE_LINK = re.compile(r"(?:^|\b)(?:(?:размер|сумма)\s+(?:аванса|предоплаты|авансового\s+платежа)|аванс|предоплата|авансовый\s+платеж)\s*(?:(?:[:—–-]|составля\w*|составит|равн\w*|установлен\w*|предусмотрен\w*|выплачива\w*|перечисля\w*|предоставля\w*|в\s+размере|в\s+сумме)\s*){0,4}$")


def _advance_value(text):
    if _ADVANCE_NEGATIVE.search(text) and not re.search(r"\bндс\b",text):
        return True
    # A bare reference to an earlier advance, tax or a recovery obligation
    # is not a contractual amount. Keep the exact amount and conditions.
    if _ADVANCE_EXCLUDED.search(text):
        return False
    for match in _RATE.finditer(text):
        prefix=text[:match.start()].strip()
        suffix=text[match.end():].strip()
        if _ADVANCE_LINK.search(prefix) and not re.search(r"\bндс\b",prefix):
            # Do not treat a VAT or interest rate as the amount.
            if not re.match(r"^(?:ндс|годовых|за\s+каждый)", suffix):
                return True
    return False


def _value(topic, text):
    text=_without_clause_numbers(text)
    if topic=="obligations":
        return bool(re.search(r"\b(?:обязан\w*|обязуется|должен|должна|должны|несет|несут|"
                              r"предусмотрено|вправе|требуется|не\s+допускается|уплач\w*)\b",text)
                    or (_PENALTY.search(text) and _RATE.search(text)))
    if topic=="advance_amount":
        return _advance_value(text)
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
    if topic not in {"payment","notice","penalty","start","end","execution","duration","guarantee","obligation_deadline"}:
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


def _direct(topic, text):
    """A date or duration modifying an ancillary action is not a work deadline."""
    if not _topic(topic,text) or not _value(topic,text):
        return False
    stripped=re.sub(r"^\s*(?:[-–—]\s*|\d+\.\s+)","",_without_clause_numbers(text),count=1)
    if topic in {"start","end"}:
        anchor=_SCHEDULE_HEAD[topic].search(stripped)
        predicate=_SCHEDULE_PREDICATE[topic].search(text)
        if not (anchor or predicate) or _REMEDY.search(text):
            return False
        # An obligation merely tied to a separately defined milestone is not
        # the clause establishing that milestone.
        cross=_CROSSREF.search(text)
        if cross and not _value(topic,text[:cross.start()]):
            return False
    if topic in {"execution","duration"}:
        return bool(not _REMEDY.search(text) and (
            _DURATION_HEAD.search(stripped) or _DURATION_PREDICATE.search(text) or
            _direct("start",text) or _direct("end",text)
        ))
    if topic=="general":
        return bool(re.match(r"^\s*срок\s*:",stripped) or any(
            _direct(t,text) for t in ("start","end","duration","execution","notice","payment","validity")
        ))
    if topic=="payment":
        return bool(_PAYMENT_ACTION.search(text) or re.match(
            r"^(?:срок\s+оплат\w*|оплат\w*|(?:расчет\w*|оплат\w*|платеж\w*)\s+за\s+[^.!?]{1,100})\s*(?:[:—–]|производ\w*|осуществ\w*|в\s+течение|не\s+позднее)",stripped
        ))
    return True


def _sentences(rows):
    """Keep original row handles for each bounded literal sentence."""
    chunks=[]
    offsets=[]
    pos=0
    for row in rows:
        value=row["text"]
        offsets.append((pos,pos+len(value),row))
        chunks.append(value)
        pos+=len(value)+1
    whole=" ".join(chunks)
    start=0
    for m in _SENTENCE_SPLIT.finditer(whole):
        end=m.start()+1
        prefix=whole[start:end]
        if re.fullmatch(r"\s*\d+(?:\.\d+)*\.",prefix) or re.search(r"\b(?:г|руб|коп|стр|п|пп|им|т|д)\.$",prefix,re.I):
            continue
        physical=[r for a,b,r in offsets if a<end and b>start]
        if physical:
            yield norm(whole[start:end]),physical
        start=m.end()
    physical=[r for a,b,r in offsets if a<len(whole) and b>start]
    if physical:
        yield norm(whole[start:]),physical


def _heading_window(rows,i):
    out=[rows[i]]
    for following in rows[i+1:i+8]:
        if not _safe(following) or not _consecutive(out[-1]["ref"],following["ref"]):
            break
        text=norm(following["text"])
        if _HEADING.match(text) or re.match(r"^[-–—]\s+",text):
            break
        out.append(following)
    return out


def _eligible(req,text):
    t=req["topic"]
    if not _direct(t,text) or _HISTORICAL.search(text) or not _actor(text,req["roles"],t):
        return False
    roots={w[:5] for w in re.findall(r"[а-яa-z]{3,}",text)}
    if t=="obligation_deadline" and (not req["object_roots"] or not req["object_roots"]<=roots or not _TARGET_ACTION_SOURCE[req["action"]].search(text)):
        return False
    if req["target"] and not req["target"] <= roots:
        return False
    if t=="notice":
        if req.get("notice_subject") and not req["notice_subject"] <= roots:
            return False
        if req.get("recipient") and not re.search(r"\b"+re.escape(req["recipient"])+r"\b",text):
            return False
    target=req["obligation"]
    if target=="penalty" and not _PENALTY.search(text) or target=="payment" and not _PAYMENT.search(text) or target=="notice" and not _NOTICE.search(text) or target=="execution" and (
        not _WORK.search(text) or _PAYMENT.search(text) or _NOTICE.search(text)
    ):
        return False
    qualifier=req["qualifier"]
    if qualifier=="advance" and not _ADVANCE.search(text) or qualifier=="balance" and not _BALANCE.search(text):
        return False
    if qualifier=="performed" and not _PERFORMED.search(text):
        return False
    if t=="guarantee" and bool(_REPLACEMENT.search(text))!=(qualifier=="replacement"):
        return False
    return True


def _candidate_rows(doc, req):
    out = []
    rows = doc["lines"]
    t = req["topic"]
    covered=set()
    if doc.get("ocr"):
        for i,row in enumerate(rows):
            if not _safe(row):
                continue
            heading=_HEADING.match(norm(row["text"]))
            if not heading or (req["points"] and heading.group(1) not in req["points"]):
                continue
            window=_heading_window(rows,i)
            for sentence,physical in _sentences(window):
                if _eligible(req,sentence):
                    out.append(physical)
                    covered.update(r["ref"] for r in physical)
    for i, row in enumerate(rows):
        if not _safe(row) or row["ref"] in covered:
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
            if any(_topic(x,continuation) for x in independent if x not in compatible) and not _topic(t,continuation) and not _CONDITION.search(used[-1]["text"]):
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
        if not _CONDITION.search(used[-1]["text"]):
            for sentence,physical in _sentences(used):
                if _eligible(req,sentence) and not any(r["ref"] in covered for r in physical):
                    out.append(physical)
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


# Elliptical factual questions only: parse a bounded noun phrase, never an
# arbitrary command or previous chat text. The caller validates the source.
_FOLLOWUP_WORDS = re.compile(
    r"^(?:нет|ну|а|и|же|тогда|теперь|еще|именно|пожалуйста|уточни(?:те)?|скажи(?:те)?|"
    r"покажи(?:те)?|како[йея]|каков[аоы]?|какие|какую|когда|сколько|в|на|за|до|по|нужно|надо|необходимо|должен|должны|должна|требуется|"
    r"каког[оа]|срок\w*|дат\w*|продолжительност\w*|длительност\w*|времен\w*|"
    r"дн\w*|день|недел\w*|месяц\w*|год\w*|час\w*|"
    r"начал\w*|начат\w*|начина\w*|оконч\w*|законч\w*|заканчива\w*|заверш\w*|сдач\w*|"
    r"общ\w*|планов\w*|начальн\w*|конечн\w*|календарн\w*|рабоч\w*|"
    r"выполнени\w*|выполненн\w*|исполнени\w*|производств\w*|"
    r"работ(?:а|ы|у|е|ой|ою|ам|ами|ах)?|строительств\w*|монтаж\w*|поставк\w*|услуг\w*|"
    r"оплат\w*|выплат\w*|аванс\w*|предоплат\w*|расчет\w*|"
    r"действи\w*|банковск\w*|гарант\w*|уведомлени\w*|извещени\w*)$"
)
_FOLLOWUP_TIME = re.compile(r"\b(?:срок\w*|дат\w*|когда|продолжительност\w*|длительност\w*|"
                            r"начал\w*|начат\w*|начина\w*|оконч\w*|законч\w*|заканчива\w*|заверш\w*|сдач\w*|"
                            r"сколько\s+(?:врем\w*|дней|недель|месяцев|лет|часов))\b")
_FOLLOWUP_START = re.compile(r"\b(?:начал\w*|начат\w*|начина\w*)\b")
_FOLLOWUP_END = re.compile(r"\b(?:оконч\w*|законч\w*|заканчива\w*|заверш\w*|сдач\w*)\b")


# Normalize conversational framing separately from the factual subject.
# These are intent classes, not fixed answer strings or document names.
def _short_subject(query):
    q=norm(query).strip(" ?.! ,")
    return re.sub(r"^(?:(?:а|и|ну|нет|тогда|именно|по поводу|насчет|насчёт)\b[, ]+){1,3}","",q).strip()


def _colloquial_schedule(query):
    q=_short_subject(query)
    # These subjects are independent contract conditions, not a continuation
    # of whichever topic the person happened to ask about last.
    if re.fullmatch(r"(?:какие?\s+|какая\s+|каков\w*\s+|по\s+)?(?:неустойк\w*|штраф\w*|пеня|пени|пеню|пеней)",q):
        return "неустойка"
    if re.fullmatch(r"(?:какая\s+|какой\s+|по\s+)?гарант(?:ия|ии|ию)",q):
        return "срок гарантии"
    if re.fullmatch(r"(?:какая\s+|какой\s+|по\s+)?гарант\w*\s+(?:на\s+работ\w*|качества)",q):
        return "гарантийный срок на работы"
    if re.fullmatch(r"(?:по\s+)?(?:оплат(?:а|ы|е|у)|платеж(?:а|ей|ам|и|у))",q):
        return "срок оплаты"
    if re.fullmatch(r"(?:по\s+)?срок(?:ам|и|у|ов)?(?:\s+(?:выполнения|исполнения)(?:\s+работ)?)?",q):
        return "срок выполнения работ"
    if re.fullmatch(r"(?:сколько\s+(?:по\s+)?времени|как\s+долго|сколько\s+(?:займут|занимают)\s+работы)(?:\s+(?:на\s+)?(?:работы|работу|выполнение\s+работ))?",q):
        return "срок выполнения работ"
    if re.fullmatch(r"когда\s+(?:(?:нужно|надо|необходимо)\s+)?(?:сдавать|сдать|заканчивать|завершать|закончить|завершить)(?:\s+работы)?",q):
        return "срок окончания работ"
    if re.fullmatch(r"когда\s+(?:(?:нужно|надо|необходимо)\s+)?(?:начинать|начать|приступать|приступить)(?:\s+(?:к\s+)?работ(?:ам|ы))?",q):
        return "срок начала работ"
    if re.fullmatch(r"когда\s+(?:(?:нужно|надо|необходимо|нам)\s+)?(?:оплатят|оплачивают|платят|заплатят|перечислят)(?:\s+(?:за\s+)?работы)?",q):
        return "срок оплаты"
    return ""


def followup_request(query):
    if len(query) > 150 or any(c in query for c in ";\n\r:«»"):
        return None
    q=norm(query)
    if not _CONTRACT.search(q) and (canonical := _colloquial_schedule(query)):
        req=request(canonical+" по договору")
        if req and canonical=="срок выполнения работ":
            req["defaulted_work"]=True
        if req and canonical=="срок оплаты":
            req["defaulted_payment"]=True
        return req
    if _CONTRACT.search(q) or not _FOLLOWUP_TIME.search(q):
        return None
    if not re.fullmatch(r"[а-яa-z ,?.!-]+", q):
        return None
    words=re.findall(r"[а-яa-z]+", q)
    if not words or len(words)>16 or any(not _FOLLOWUP_WORDS.fullmatch(w) for w in words):
        return None
    if _ACTUAL.search(q):
        return None  # Actual completion must come from records, not the contract.
    # Parse only this bounded factual phrase. Grammatical endings do not
    # affect the work/deadline class. A different explicit object or action
    # is not accepted by this grammar.
    canon=q.rstrip(" ?.!")
    if not _CLOCK.search(canon):
        canon="срок "+canon
    # A bare conversational deadline question means the main work schedule,
    # rather than an indiscriminate list of unrelated notification deadlines.
    bare_schedule=bool(re.fullmatch(r"(?:а\s+|ну\s+|и\s+|нет\s*,?\s*)?(?:(?:какие|какой|каковы|каков)\s+)?срок(?:и)?",canon))
    req=request(("срок выполнения работ" if bare_schedule else canon)+" по договору")
    if not req:
        return None
    if _WORK.search(q) and not (_PAYMENT.search(q) or _GUARANTEE.search(q) or _NOTICE.search(q)):
        req["topic"]=("start" if _FOLLOWUP_START.search(q) else
                      "end" if _FOLLOWUP_END.search(q) else "duration")
        # Generic work inflections are not specific target entities. Named
        # scope words such as монтаж/поставка remain target constraints.
        req["target"]={r for r in req["target"] if r != "работ"}
    if bare_schedule:
        req["defaulted_work"]=True
    if req["topic"]=="payment" and not any(req[k] for k in ("roles","qualifier","target","points")) and re.fullmatch(r"(?:какой\s+)?срок(?:и)?\s+оплаты",_short_subject(q)):
        req["defaulted_payment"]=True
    return req


# A short answer to a preceding contract deadline question is a typed
# refinement, not an independent keyword search. No arbitrary concatenation.
def fragment_request(query):
    if len(query)>100 or any(c in query for c in ";\n\r:«»"):
        return None
    q=_short_subject(query)
    subjects=(
        (r"(?:по\s+)?(?:работ(?:ам|ы|а|е)?|выполнени(?:я|ю|е)(?:\s+работ)?|исполнени(?:я|ю|е))", "срок выполнения работ"),
        (r"(?:по\s+)?монтаж(?:а|у|е)?", "срок монтажа"),
        (r"(?:по\s+)?начал(?:а|о|у)(?:\s+работ)?", "срок начала работ"),
        (r"(?:по\s+)?(?:окончани|завершени|сдач)(?:я|е|ю|и|а)(?:\s+работ)?", "срок окончания работ"),
        (r"(?:по\s+)?действи(?:я|ю|е)(?:\s+договора)?", "срок действия договора"),
        (r"(?:по\s+)?банковск(?:ой|ая)\s+гаранти(?:и|я)", "срок банковской гарантии"),
    )
    for pattern,canon in subjects:
        if re.fullmatch(pattern,q):
            req=request(canon+" по договору")
            if req and canon=="срок оплаты":
                req["defaulted_payment"]=True
            return req
    return None


def readout(graph, *, request_data=None, selected_doc=None):
    req=request_data if request_data is not None else request(graph.query)
    if not req:
        return None
    if graph.blocked or len(req["numbers"])>1 or len(req["points"])>1:
        return _clarify("Уточните договор, пункт и объект. "+" ".join(graph.issues))
    docs=_available(graph)
    number=next(iter(req["numbers"]),None)
    if selected_doc:
        docs=[d for d in docs if d["id"]==selected_doc]
    elif number:
        docs=[d for d in docs if contract_numbers(d)=={number}]
    elif re.search(r"\bдоговор\w*\s+субподряда?\b|\bпо\s+субподряду\b",norm(graph.query)):
        docs=[d for d in docs if d["kind"]=="subcontract"]
    else:
        docs=[d for d in docs if d["kind"]=="contract"] or docs
    if graph.conflicts and not ((number or selected_doc) and len(docs)==1 and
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
    if req["topic"]=="guarantee_unspecified":
        # Two different legal concepts must not be collapsed into one term.
        bank=_candidate_rows(doc,dict(req,topic="guarantee"))[:1]
        warranty=_candidate_rows(doc,dict(req,topic="warranty"))[:1]
        rows=[r for group in bank+warranty for r in group]
        return _clarify("Имеете в виду гарантийный срок на работы или банковскую гарантию?",_sources(doc,rows,unsafe=not _complete(doc)))
    groups=_candidate_rows(doc,req)
    # If a general schedule question has no literal duration, an explicit
    # completion date is still the nearest supported answer.
    if req.get("defaulted_payment") and req["topic"]=="payment" and not req.get("qualifier"):
        # A generic conversational payment question is about remuneration for
        # the contract subject, not the contractor's incidental insurance bill.
        # If no direct work-payment condition exists, preserve ambiguity.
        performed=_candidate_rows(doc,dict(req,qualifier="performed"))
        main=[rows for rows in groups if re.search(
            r"\b(?:оплат\w*|расчет\w*|платеж\w*)\s+(?:за\s+)?(?:(?:фактически\s+)?выполненн\w*\s+)?(?:работ\w*|услуг\w*|поставленн\w*\s+товар\w*)\b"
            r"|\b(?:после|с\s+даты|с\s+момента)\s+(?:подписан\w*\s+акт\w*|приемк\w*\s+(?:работ\w*|услуг\w*|товар\w*))\b",
            norm(" ".join(row["text"] for row in rows)))]
        groups=performed or main or groups
    if not groups and req.get("defaulted_work"):
        groups=_candidate_rows(doc,dict(req,topic="end"))
    if not groups:
        if req["topic"]=="advance_amount" or req["topic"]=="payment" and req.get("qualifier")=="advance":
            rows=[r for r in doc["lines"] if _safe(r) and _ADVANCE.search(norm(r["text"]))][:2]
            if not rows:rows=[r for r in doc["lines"][:3] if _safe(r)][:1]
            msg=("Размер аванса" if req["topic"]=="advance_amount" else "Срок перечисления аванса")+" в выбранном договоре однозначно не найден."
            if not _complete(doc):msg+=" Документ прочитан не полностью."
            return _clarify(msg,_sources(doc,rows,unsafe=not _complete(doc)))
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
    if req["topic"]=="advance_amount" and (doc["status"]!="confirmed" or doc.get("ocr")) and not (incomplete or len(groups)>1):
        detail=_quote(chosen)
        return dict(kind="clarify",answer="Предварительное условие об авансе (не проверено):\n"+detail,
                    summary="Предварительно: "+" ".join(r["text"] for r in chosen[0])[:230]+" (не проверено).",sources=sources)
    if incomplete or len(groups)>1 or req["interpret"]:
        why=("Договор прочитан не полностью; актуальность условий не установлена." if incomplete else
             ("Найдено "+str(len(groups))+" разных условий о неустойке. Уточните вид нарушения." if req["topic"]=="penalty" else
              "Найдены несколько относящихся к вопросу условий. Уточните пункт или обязательство.") if len(groups)>1 else
             "В договоре указано следующее; наступление обязательства или расчёт по нему не определены.")
        result=_clarify(why+"\n"+_quote(chosen),sources)
        if len(groups)>1 and not incomplete and not req["interpret"]:
            prompts={
                "payment":"Найдено несколько сроков оплаты. Уточните вид платежа.",
                "duration":"В договоре несколько сроков выполнения. Уточните этап или вид работ.",
                "execution":"В договоре несколько сроков выполнения. Уточните этап или вид работ.",
                "notice":"Есть разные сроки уведомления. Уточните, о чём уведомлять.",
                "general":"Уточните, какой срок нужен: выполнения, оплаты или другой.",
                "penalty":why,
            }
            result["summary"]=prompts.get(req["topic"],"Найдено несколько условий. Уточните, какое имеется в виду.")
            if sources and sources[0].get("provisional"):
                result["summary"]+=" По распознанному тексту."
        return result
    note=" По автоматически прочитанному тексту; сверьте оригинал." if sources and sources[0].get("provisional") else ""
    lead = ("Если речь о сроке выполнения работ, в договоре указано:\n"
            if req.get("defaulted_work") else "В договоре указано:\n")
    # The literal clause stays inspectable; chat displays only its substance.
    short=" ".join(r["text"] for r in chosen[0]).strip()
    short=re.sub(r"^\s*\d+(?:\.\d+)+\.?\s*", "", short)
    if short:
        short=short[0].upper()+short[1:].rstrip(";")
        if not short.endswith((".", "!", "?")):
            short+="."
    if len(short)<=240 and short:
        if sources and sources[0].get("provisional"):
            short+=" По распознанному тексту."
    else:
        # For a long unique clause present the exact single duration, but
        # keep all triggers/conditions in the expandable original clause.
        labels={"payment":"Срок оплаты","duration":"Срок выполнения","execution":"Срок выполнения",
                "notice":"Срок уведомления","guarantee":"Срок предоставления гарантии",
                "guarantee_validity":"Срок действия гарантии","validity":"Срок действия договора"}
        spans=list(_DURATION.finditer(short))
        if len(spans)==1 and req["topic"] in labels:
            short=labels[req["topic"]]+": "+spans[0].group()+". Условия отсчёта — в источнике."
            if sources and sources[0].get("provisional"):
                short+=" По распознанному тексту."
        else:
            short=None
    return dict(kind="answer",answer=lead+_quote(chosen)+note,sources=sources,summary=short)
