"""The command boundary is shared by the canvas and task view. Only allowlisted
read-only queries and local drafts are routable. Model output is never executable."""

import re
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from pydantic import Field

from . import (
    artifacts,
    correspondence,
    decisions,
    form_intent,
    knowledge,
    letter_drafting,
    matching,
    quantities,
    provisional,
    rag,
    semantic_lookup,
    source_lookup,
)
from .model_json import loads as load_model_json
from .evidence import Evidence, current_document, norm, referenced_scope, unique
from .orchestrator import TITLES, Order, assemble, save_order, select_form
from .projects import Key, Model, now, require


class Command(Model):
    query: str = Field(min_length=1, max_length=600)
    automatic: bool = False
    chatOutput: bool = False
    draftContext: Key | None = None
    task: Key | None = None
    version: int | None = None
    proposal: str | None = Field(default=None, max_length=32)
    formChoice: form_intent.Choice | None = None
    context: Key | None = None
    requestId: str | None = Field(default=None, pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")


class Result(Model):
    intent: str
    kind: Literal["draft", "answer", "spec", "search", "download", "package", "clarify"]
    draft: str | None = None
    answer: str = ""
    sources: list[dict] = Field(default_factory=list)
    focus: dict[str, str] | None = None
    method: str = "локально"
    formSuggestion: form_intent.Suggestion | None = None
    context: str | None = None
    summary: str | None = None
    expanded: bool = False
    draftContext: str | None = None
    artifactSha: str | None = None
    aiRoute: str = "core"
    aiModel: str | None = None


@dataclass(frozen=True)
class Skill:
    action: str
    examples: tuple[str, ...]


REGISTRY = {
    "advance": Skill(
        "договоры",
        (
            "Какую предоплату предусматривает договор?",
            "Размер авансового платежа по объекту",
            "Какую сумму оплачивает заказчик перед началом строительства?",
            "Доля от стоимости контракта, перечисляемая подрядчику заранее",
            "Первоначальная выплата до начала выполнения работ",
        ),
    ),
    "signers": Skill(
        "полномочия",
        (
            "Кто уполномочен подписать акт?",
            "Какие представители вправе поставить подпись?",
            "Кто имеет право визировать акт от организации?",
        ),
    ),
    "checklist": Skill(
        "комплектность",
        (
            "Каких документов не хватает для сдачи комплекта?",
            "Проверь готовность исполнительной документации",
            "Все ли документы собраны и готовы для передачи?",
            "Проверка полноты комплекта приложений для сдачи заказчику",
        ),
    ),
    "aosr": Skill(
        "ПТО",
        (
            "Оформи акт освидетельствования скрытых работ",
            "Составь АОСР",
            "Прораб сообщает о завершении армирования, оформить исполнительную документацию",
            "Зафиксировать работы перед закрытием последующими конструкциями",
            "Акт на вязку арматуры перед бетонированием плиты",
        ),
    ),
    "delay": Skill(
        "договоры",
        (
            "Подготовь запрос заказчику о продлении срока",
            "Уведоми о переносе даты завершения работ",
            "Проект задерживается, нужно сообщить о просрочке заказчику",
            "Предложи клиенту согласовать изменение даты сдачи объекта",
        ),
    ),
    "letter": Skill(
        "договоры",
        (
            "Напиши уведомление о приостановлении работ",
            "Письмо заказчику о временной остановке строительства",
        ),
    ),
    "act": Skill("ПТО", ("Собери акт монтажа опоры",)),
    "spec": Skill(
        "снабжение",
        (
            "Сведи объёмы материалов в спецификацию",
            "Сгруппируй одинаковые позиции всех ведомостей по материалам",
        ),
    ),
    "search": Skill(
        "поиск",
        (
            "Поиск по документам или неизвестная цель",
            "Где найти акт в архиве?",
            "Покажи расположение документа",
            "Какой остаток материала на складе?",
            "Найти сведения об адресе площадки",
            "Покажи условия договора",
        ),
    ),
}
FOLLOW = {
    "suspend",
    "partial",
    "package",
    "confirm",
    "download",
    "edit",
    "resume",
    "retry",
}


def classify(query):
    text = norm(query).strip(".!?, ")
    if text in {
        "пауза",
        "приостанови поручение",
        "приостанови задачу",
        "поставь задачу на паузу",
    }:
        return "suspend"
    if text in {
        "возобнови поручение",
        "продолжи поручение",
        "возобнови",
        "сними с паузы",
    }:
        return "resume"
    # A bounded first-person request is a local artifact download, not an
    # instruction to send a document to a third party. Anything with extra
    # recipient/channel/action words still goes through the restrictions below.
    if re.fullmatch(
        r"(?:пожалуйста[, ]+)?(?:отправь|отправьте) мне (?:готовый )?(?:файл|черновик|документ)(?:[, ]+пожалуйста)?",
        text,
    ):
        return "download"
    if re.search(
        r"\b(удали\w*|разошли|подпиши\w*|утверд\w*|оплати\w*|отправ\w*|опубликуй\w*)\b",
        text,
    ):
        from .contract_terms import read_only_obligation_question
        if read_only_obligation_question(query):
            return "search"
        return "restricted"
    # Classify an explicit *deliverable*, not an incidental word in its subject.
    # A report about letters is not an outgoing letter; a register of acts
    # is not an act. Unknown creation requests retain exact-form lookup.
    tail = matching.delivery_tail(query)
    if tail:
        if re.match(r"(?:письм\w*|уведомлени\w*|запрос\w*)\b", tail):
            if re.search("перенос|продлен|продли|сдви|изменен.*срок", tail):
                return "delay"
            if "приостанов" in tail:
                return "letter"
            return "correspondence"
        if re.match(r"(?:(?:наш[аеуы]?|сво[еюи]|собственн\w*)\s+)?(?:коммерческ\w*\s+предложени\w*|кп)\b", tail):
            return "offer"
        if re.match(r"(?:аоср\b|акт\w*\s+(?:освидетельствован\w*\s+)?скрыт\w*\s+работ)", tail):
            return "aosr"
        if re.match(r"акт\w*\b", tail) and "опор" in tail and "монтаж" in tail:
            return "act"
        if re.match(r"спецификац\w*\b", tail):
            return "spec"
        if re.match(r"(?:комплект|архив|пакет|zip)\b", tail) and re.search("собер", text):
            # "Собери форму Комплект ПТО" or an explicitly named sample
            # creates a document, unlike an unqualified "Собери комплект ПТО".
            if matching.form_reference(query) or re.match(
                r"(?:пожалуйста[, ]+)?собер(?:и|ите)\s+(?:форму|бланк|шаблон)\b", text
            ):
                return "search"
            return "package"
        if re.match(r"(?:из того|по имеющимся|с пропусками|как есть|пустым)\b", tail) or re.search(
            r"с пропусками|неполны|остальное.*допиш|без дат",tail
        ):
            return "partial"
        if (re.match(r"(?:перечень|список)\b", tail) and re.search(r"недоста|не хват|не доста", tail)
                and re.search(r"документ|основан|комплект|аоср|исполнительн|сдач|акт\b", tail)):
            return "checklist"
        # Keep the model available for selecting an approved custom form.
        # No generic fixed-document choice from words in the work description.
        return "search"
    from .contract_terms import read_only_contract_question, actual_payment_question
    from .contract_clause import information_requested
    if information_requested(query) or read_only_contract_question(query) or actual_payment_question(query):
        return "search"
    # A question about when a document was signed is not a request for
    # the active draft's signatory permissions, even for an unknown form.
    if re.match(r"^(?:(?:а|и|ну|тогда)[, ]+){0,2}(?:когда|какого числа|в какую дату|дата)\b",text) and re.search(r"\b(?:подписан\w*|подписали|подписывали|подписания|подписано|заключ[её]н\w*)\b",text):
        return "search"
    # Past-tense questions about an existing source also cannot be treated
    # as checking the signatory of the currently active artifact.
    if re.match(r"^(?:(?:а|и|ну|тогда)[, ]+){0,2}(?:кто|кем)\b",text) and re.search(r"\b(?:подписал[аи]?|подписан[оа]?|заключил[аи]?|заключ[её]н)\b",text) and re.search(r"\b(?:договор\w*|контракт\w*|акт\w*|приказ\w*|письм\w*)\b",text):
        return "search"
    if re.search("часть цены.*до (?:выхода|начала)|до мобилизации.*плат", text):
        return "advance"
    if re.search("готовы ли.*к сдаче|полнот.*документ", text) or (
            re.search(r"\bкакие\s+документ\w*\s+(?:нужн\w*|необходим\w*|требу\w*)\b",text)
            and re.search(r"\b(?:сдач\w*|работ\w*|акт\w*|исполнительн\w*)\b",text)):
        return "checklist"
    from . import technical_pages
    if (technical_pages.may_request(query) and not matching.creation(query)
            and re.search(r"\b(?:покажи\w*|найди\w*|прочитай\w*|сколько|како[йея]|какие|укажи\w*)\b",text)):
        return "search"
    if re.search("согласова.*нов.*(?:день|дат).*окончани", text):
        return "delay"
    if re.search(r"коммерческ\w* предложени|\bкп\b", text) and re.search(
        "подготов|состав|оформ|выдай|сдела|созда|напиш|собер", text
    ):
        return "offer"
    if re.search(r"заранее|вперед|до начала|перед началом", text) and re.search(
        "выплат|оплач|плат|перечисл", text
    ):
        return "advance"
    if re.search(
        r"сумм|стоимост|сколько (?:стоит|денег|выдел|залож)|цен[ауые] |бюджет", text
    ) and not re.search("аванс|предоплат|аоср|письм", text):
        return "cost"
    if re.search(
        r"не хват|не доста|\bнедоста(?:ет|ют|ющ\w*|вать|вал\w*)\b|"
        r"недостаточно\s+(?:документ|основан)|комплектн|чего нет|готовност.*документ",
        text,
    ) and re.search(r"документ|основан|комплект|аоср|исполнительн|сдач|акт\b", text):
        return "checklist"
    if re.fullmatch(
        r"(?:пришли|скачай|дай|собери|выгрузи)\s+(?:мне\s+)?(?:готовый\s+)?"
        r"(?:комплект|архив|пакет|zip)(?:\s+пто)?(?:\s+(?:по объекту|для)\s+.+)?", text
    ):
        return "package"
    if re.search("аван[сш]|предоплат", text) and not re.search("письм|уведом", text):
        return "advance"
    if re.search(r"^(исправ|поправ|добав|измени|поменя|обнови)", text):
        return "edit"
    if re.search("подпис|подпиш|полномочи", text):
        return "signers"
    if re.fullmatch(
        r"(?:пришли|скачай|скачать|дай|выдай|покажи)\s+(?:мне\s+)?(?:готовый\s+)?"
        r"(?:файл|черновик|документ|ссылку|word)(?:\s+(?:по объекту|для)\s+.+)?", text
    ):
        return "download"
    if re.match(r"^(?:пришли|скачай|скачать|дай|выдай|покажи)\b", text):
        # Named sources are not follow-ups to an unrelated active draft.
        return "search"
    if text in {
        "да",
        "давай",
        "верно",
        "подтверждаю",
        "создай",
        "хорошо",
        "продолжай",
        "согласен",
        "ок",
    }:
        return "confirm"
    if text in {"повтори", "повтори сборку", "повторить сборку", "попробуй снова"}:
        return "retry"
    if re.match(
        r"(?:когда|где|како[йеяю]|какие|кто|что|чем|кому|сколько|зачем|почему|через|за сколько|в какие)\b",
        text,
    ):
        return "search"
    if re.search("спецификац|собер[иь].*ведомост|сведи объем", text):
        return "spec"
    if re.search("аоср|освидетельствован.*скрыт|скрыт.*работ", text) or re.search(
        "завершил.*армирован|закончил.*армирован", text
    ):
        return "aosr"
    if "опор" in text and ("акт" in text or "монтаж" in text):
        return "act"
    if re.search("письм|уведом|запрос|попроси", text):
        if re.search("перенос|продлен|продли|сдви|изменен.*срок", text):
            return "delay"
        if "приостанов" in text:
            return "letter"
        if re.search(
            r"\b(?:подготов|состав|оформ|сдела|созда|напиш|сформир)\w*\b", text
        ) and re.search(
            r"\b(?:письм\w*|уведомлени\w*|запрос\w*)\s+(?:о|об|по|на|для|с)\s+\S+", text
        ):
            return "correspondence"
        return "purpose"
    if re.search(
        r"что есть|что имеется|неполны|остальное.*допиш|с пропусками|без дат|как есть|пустым",
        text,
    ):
        return "partial"
    return ""


def interpret(query, proposal=None):
    from .passport_visual import requested as passport_requested
    if passport_requested(query):return "search","визуальные поля паспорта"
    target = classify(query)
    if target == "cost":
        from .supplier_quote import gate as quote_gate
        if quote_gate(query): return "search", "контекст и предметные признаки"
    if target == "cost":
        from .completion_cost import gate as completion_cost_gate
        if completion_cost_gate(query):
            return "search", "контекст и предметные признаки"
    if target and target != "purpose":
        return target, "контекст и предметные признаки"
    # A letter with an unclear purpose may only lead to a letter proposal.
    allowed = {"correspondence"} if target == "purpose" else set(REGISTRY)
    if proposal in allowed:
        return proposal, "подтверждённое предложение модели"
    fallback = (
        (target, "нужно уточнение") if target else ("search", "поиск по документам")
    )
    if not knowledge.semantic_enabled() or len(query.split()) < 3:
        return fallback
    pairs = [(k, e) for k, s in REGISTRY.items() for e in s.examples]
    try:
        scores = knowledge.neural_scores("intent", query, [e for k, e in pairs])
    except (OSError, RuntimeError, ValueError):
        return fallback
    # Include retrieval as a competing class. Both the best example and a
    # second independent description contribute to the confidence margin.
    groups = {k: [] for k in REGISTRY}
    for (k, _), score in zip(pairs, scores):
        groups[k].append(score)
    ranks = {}
    for key, group in groups.items():
        ordered = sorted(group, reverse=True)
        ranks[key] = 0.7 * ordered[0] + 0.3 * ordered[min(len(ordered) - 1, 1)]
    first, second = sorted(ranks, key=ranks.get, reverse=True)[:2]
    if first not in allowed or first == "search":
        return fallback
    margin = ranks[first] - ranks[second]
    if first in TITLES:
        if ranks[first] >= 0.87 and margin >= 0.01:
            return "suggest_" + first, "предложение E5"
    elif ranks[first] >= 0.84 and margin >= 0.015:
        return first, "сходство E5"
    return fallback


def parse_proposal(raw):
    try:
        data = load_model_json(raw)
    except (ValueError, TypeError, RecursionError):
        return None
    if (
        not isinstance(data, dict)
        or set(data) != {"intent"}
        or not isinstance(data["intent"], str)
    ):
        return None
    return data["intent"] if data["intent"] in REGISTRY else None


def question(graph, intent, active):
    sources = []
    lines = []
    if not graph.blocked:
        if intent == "advance":
            vals = graph.contractual("Аванс")
            value = unique(vals)
            if value and re.search(r"\d", value["value"]):
                lines.append(
                    "Аванс по договору № "
                    + next(iter(graph.contract_ids))
                    + " — "
                    + value["value"]
                    + "."
                )
                sources.extend(vals)
                sources.extend(f for row in graph.contracts for f in row.get("Договор"))
                if value["kind"] == "amendment":
                    lines.append(
                        "Применено подтверждённое действующее соглашение с тем же номером договора."
                    )
            elif vals:
                lines.append("Противоречивые условия аванса. Сверьте редакции.")
                sources.extend(vals)
            else:
                lines.append("По доступным основаниям размер аванса определить нельзя.")
        elif intent == "signers":
            subject = norm(graph.query)
            kind = (
                "aosr"
                if "аоср" in subject
                else "letter"
                if "письм" in subject
                else active.get("type")
                if active
                else None
            )
            if not kind or ("акт" in subject and kind not in ("act", "aosr")):
                return Result(
                    intent=intent,
                    kind="clarify",
                    answer="Уточните вид акта или откройте его поручение.",
                )
            lines.append(TITLES[kind] + ". Полномочия на дату проверки.")
            roles = (
                ["Генподрядчик"]
                if kind in ("delay", "letter")
                else [
                    "Генподрядчик",
                    "Заказчик",
                    "Застройщик",
                    "Технический заказчик",
                    "Проектировщик",
                    "Подрядчик",
                ]
            )
            for role in roles:
                people = graph.authority(kind, role)
                if (
                    role == "Генподрядчик"
                    and active
                    and active.get("authority")
                    and (
                        active["type"] == kind
                        or {active["type"], kind} == {"letter", "delay"}
                    )
                ):
                    people = [
                        r for r in people if decisions.mandate(r) == active["authority"]
                    ]
                if len(people) == 1:
                    r = people[0]
                    parts = [
                        role,
                        r.one("Должность"),
                        r.one("ФИО") or r.one("Подписант"),
                        "основание " + r.one("Приказ"),
                    ]
                    lines.append(" · ".join(filter(None, parts)))
                    sources.extend(
                        f
                        for k in (
                            "Приказ",
                            "Подписант",
                            "ФИО",
                            "Должность",
                            "Полномочия",
                            "Действует до",
                        )
                        for f in r.get(k)
                    )
                elif people:
                    lines.append(
                        role + " — несколько оснований, выбор требует проверки."
                    )
                elif role == "Генподрядчик" or graph.participants(role):
                    lines.append(role + " — нет достаточных оснований.")
            lines.append("Состав комиссии необходимо сверить с применимой формой.")
        elif intent == "checklist":
            kind = (
                active["type"]
                if active and active["type"] in ("aosr", "act")
                else "aosr"
            )
            if active and active["type"] == kind:
                view = assemble(graph.p, active)
            else:
                view = assemble(
                    graph.p,
                    Order(
                        type=kind,
                        query="",
                        block=graph.site,
                        organization=graph.company,
                    ).model_dump(),
                )
            lines.append(
                "Инженерная проверка · "
                + TITLES[kind]
                + ". Применимость перечня требует сверки."
            )
            for key in (
                "Объект",
                "Работы",
                "Дата работ",
                "Чертёж",
                "Материал",
                "Партия",
                "Сертификат",
                "Исполнительная схема",
                "Протокол",
                "Подписант",
            ):
                item = view["fields"].get(key)
                lines.append(
                    key
                    + " — "
                    + (
                        "подтверждено"
                        if item
                        else "нет подтверждения в проверенных источниках"
                    )
                )
                if item:
                    sources.append(item)
            for f in view["requirements"]:
                lines.append("Проверить по регламенту · " + f["value"])
                sources.append(f)
            if graph.pending:
                lines.append(
                    "Ожидают проверки · "
                    + ", ".join(d["name"] for d in graph.pending[:10])
                )
            lines.extend(view["conflicts"])
    lines.extend(graph.conflicts + graph.issues)
    return Result(
        kind="answer",
        intent=intent,
        answer="\n".join(dict.fromkeys(lines)),
        sources=sources,
    )


def search_graph(p, q, task=None):
    active = next(
        (d for d in p["drafts"] if d["id"] == (task or p.get("activeTask"))), None
    )
    scope = referenced_scope(p["blocks"], q)
    linked = active if active and scope.matches(active) else None
    return Evidence(
        p,
        q,
        linked.get("block", "") if linked else "",
        linked.get("organization", "") if linked else "",
    )


# Explicit questions about timing obligations under a contract are document
# clause lookups, not generic fuzzy matches or a standard's "Требуется" field.
CONTRACT_WORD = re.compile(r"\b(?:договор\w*|контракт\w*|соглашени\w*)\b")
TIMING_WORD = re.compile(r"\b(?:срок\w*|график\w*|календар\w*|своевременн\w*|просроч\w*|задерж\w*)\b")
OBLIGATION_WORD = re.compile(r"\b(?:обяз\w*|долж\w*|предусмотр\w*|требован\w*|ответствен\w*|услови\w*|штраф\w*|пен[ия]\w*|неустойк\w*)\b")
LIABILITY_WORD = re.compile(r"\b(?:ответствен\w*|штраф\w*|пен[ия]\w*|неустойк\w*)\b")
NOTICE_WORD = re.compile(r"\b(?:уведом\w*|извещ\w*|сообщ\w*)\b")
PARTY_WORD = re.compile(r"\b(генподрядчик|субподрядчик|подрядчик|заказчик|застройщик|проектировщик)\w*\b")
CONTRACT_KINDS = {"contract", "subcontract", "amendment"}


def contractual_timing(con, graph):
    from .contract_terms import readout
    literal = readout(graph)
    if literal is not None:
        return Result(intent="search", method="Локально · положения договора", **literal)
    query = norm(graph.query)
    if not (CONTRACT_WORD.search(query) and TIMING_WORD.search(query) and OBLIGATION_WORD.search(query)):
        return None
    method = "Локально · положения договора"
    def clarify(answer):
        return Result(kind="clarify", intent="search", answer=answer, method=method)
    if graph.blocked or graph.conflicts:
        return clarify(" ".join(graph.issues + graph.conflicts) or "Уточните договор и объект.")
    docs = [d for d in graph.docs if d["scope"] == "project" and d["kind"] in CONTRACT_KINDS]
    # A generic paraphrase cannot resolve conflicting or amended contracts.
    # Keep actual legal interpretation, precedence and completeness explicit.
    if (len(docs) != 1 or docs[0]["kind"] == "amendment" or docs[0].get("warnings")
            or any(d["scope"] == "project" and d["kind"] in CONTRACT_KINDS for d in graph.pending)):
        return clarify("Не найден единственный полностью проверенный договор с однозначными условиями. "
                       "Уточните номер или раздел договора и проверьте возможные дополнительные соглашения.")
    roles = set(PARTY_WORD.findall(query))
    hits = rag.retrieve(con, graph.p, graph.query, docs, limit=24)
    related = []
    for hit in hits:
        text = norm(hit["text"])
        if (hit["ref"].endswith(rag.MANUAL_REFERENCE) or not TIMING_WORD.search(text)
                or not OBLIGATION_WORD.search(text)
                or (roles and not roles <= set(PARTY_WORD.findall(text)))
                or (LIABILITY_WORD.search(query) and not LIABILITY_WORD.search(text))
                or (NOTICE_WORD.search(query) and not NOTICE_WORD.search(text))):
            continue
        related.append(hit)
    if not related:
        return clarify("В проверенном договоре не найдены непосредственно относящиеся к вопросу условия о сроках. "
                       "Уточните пункт договора, сторону или вид обязательства; это не доказывает их отсутствие.")
    selected = related[:3]
    return Result(kind="clarify", intent="search", method=method, sources=selected,
                  answer="Найдены относящиеся к срокам выдержки для сверки (не полный перечень обязательств):\n"
                         + "\n".join(f'«{h["text"]}» — {h["name"]}, {h["ref"]}.' for h in selected))


def search_result(con, graph, principal, model_proposal=()):
    from .contract_terms import actual_payment_question
    if actual_payment_question(graph.query):
        # No validated actual-payment reader is installed. Never substitute
        # a contractual advance or payment promise for money received.
        return Result(kind="clarify",intent="search",answer="Договор определяет условия оплаты, но не подтверждает фактическое поступление денег. Для суммы фактических платежей нужен платёжный документ или выписка.",method="Локально · проверка фактического источника")
    from . import technical_pages
    actual_only=technical_pages.actual_work_question(graph.query)
    from .execution_grid import readout, periodic_code
    execution = readout(con, graph)
    if execution is not None:
        return Result(intent="search", method="Локально · журнал выполненных работ", **execution)
    if periodic_code(graph.query):
        return Result(kind="clarify",intent="search",method="Локально · журнал выполненных работ",
                      answer="В доступных журналах не найден однозначный фактический объём по этой расценке и периоду. Уточните журнал или период.")
    actual_docs={d["id"] for d in graph.docs+graph.pending if d["scope"]=="project"
                 and d["kind"] in technical_pages.ACTUAL_KIND|{"record"}}
    if actual_only and not actual_docs:
        return Result(kind="clarify",intent="search",answer="В базе проекта не найден журнал, исполнительная схема или протокол, подтверждающий фактическое выполнение этой работы. Сроки и объёмы договора или чертежа не подтверждают факт.",
                      method="Локально · проверка фактического источника")
    from .supplier_quote import readout as quote_readout
    quote = quote_readout(con, graph)
    if quote is not None:
        return Result(intent="search", method="Локально · предложение поставщика", **quote)
    from .completion_cost import readout as completion_cost_readout
    completion = completion_cost_readout(con, graph)
    if completion is not None:
        return Result(intent="search", method="Локально · стоимость по акту/справке", **completion)
    from .contract_clause import total_readout, partial_total_readout, information_readout
    literal = total_readout(graph) or partial_total_readout(graph) or information_readout(graph, con)
    if literal is not None:
        answer, sources = literal
        return Result(kind="clarify" if any(r.get("unresolvedPrice") or r.get("partialRead") for r in sources) else "answer",
                      intent="search", answer=answer, sources=sources, method="Локально · положения договора")
    contract_result = contractual_timing(con, graph)
    if contract_result is not None:
        return contract_result
    from .passport_visual import readout as passport_readout
    passport=passport_readout(con,graph)
    if passport is not None:
        return Result(intent="search",method="Локально · повторное визуальное чтение паспорта",**passport)
    from .certificate_clause import lookup as certificate_number
    certificate = certificate_number(graph)
    if certificate is not None:
        kind,answer,sources=certificate
        return Result(kind=kind,intent="search",answer=answer,sources=sources,method="Локально · номер сертификата")
    from .drawing_cover import lookup as cover_code
    drawing = cover_code(graph)
    if drawing is not None:
        kind,answer,sources=drawing
        return Result(kind=kind,intent="search",answer=answer,sources=sources,method="Локально · шифр титульного листа")
    lookup = source_lookup.parse(graph.query)
    # A direct certificate-ID or explicit dimensional document request is a
    # literal source lookup, not an inferred work/material/party relationship.
    # Leave ordinary work questions and known linked drawing/sheet requests
    # with the existing planner. Source type is only a retrieval constraint.
    exact_document = lookup.identifiers and (
        lookup.dimensions or lookup.kinds == {"certificate"}
    )
    if exact_document and not graph.blocked and not graph.conflicts:
        approved = rag.retrieve(con, graph.p, graph.query, graph.docs, limit=5)
        pending = provisional.retrieve(graph, limit=5)
        parts = []
        if approved:
            parts.append("Выдержки из проверенных документов:")
            for h in approved[:3]:
                manual = " (ручное уточнение, не цитата из оригинала)" if h["ref"].endswith(
                    rag.MANUAL_REFERENCE
                ) else ""
                parts.append(f'«{h["text"]}» — {h["name"]}, {h["ref"]}{manual}.')
        if pending:
            parts.append(provisional.render(pending))
        if not parts:
            parts.append("Точное совпадение в запрошенном виде документов не найдено. "
                         "Уточните обозначение и сверьте оригиналы; отсутствие результата не доказывает отсутствие документа.")
        return Result(kind="clarify" if pending or not approved else "answer", intent="search",
                      answer="\n".join(parts), sources=approved+pending,
                      method=provisional.METHOD if pending else "Локальный поиск · точный источник")
    planned = semantic_lookup.try_answer(
        graph, principal=principal, model_proposal=model_proposal
    )
    if planned is not None:
        # Actual work cannot be established from a planning document or
        # an unrelated contract passage, even if a journal exists.
        if actual_only and any(source.get("doc") not in actual_docs for source in planned["sources"]):
            planned=None
    if planned is not None:
        if (not actual_only and planned.get("kind") == "clarify" and not planned["sources"]
                and not graph.blocked and not graph.conflicts):
            pending = provisional.retrieve(graph)
            if pending:
                return Result(kind="clarify", intent="search",
                              answer=planned["answer"] + "\n" + provisional.render(pending),
                              sources=pending, method=provisional.METHOD)
        return Result(
            kind=planned.get("kind", "answer"),
            intent="search",
            answer=planned["answer"],
            sources=planned["sources"],
            method=planned["method"],
        )
    if actual_only:
        return Result(kind="clarify",intent="search",answer="Фактический результат этой работы по доступным исполнительным источникам однозначно не установлен. Укажите конкретную позицию, период или документ.",
                      method="Локально · проверка фактического источника")
    quantity = quantities.requested_volume(graph)
    answer, sources = quantity if quantity is not None else rag.answer(con, graph)
    if quantity is None and sources:
        from . import document_context
        expanded=document_context.heading_fallback(con,graph,sources)
        if expanded is not None:
            return Result(intent="search",**expanded)
    if answer == rag.UNKNOWN and not sources:
        pending = provisional.retrieve(graph)
        if pending:
            return Result(kind="clarify", intent="search",
                          answer=provisional.render(pending), sources=pending,
                          method=provisional.METHOD)
    return Result(
        kind="clarify" if answer == rag.IDENTITY_UNKNOWN else "answer",
        intent="search",
        answer=answer,
        sources=sources,
        method="Локально · три базы",
    )


def execute(
    con, p, cmd, intent, method, *, principal=None, model_proposal=(), confirmed_form="", correspondence_template="", table_template="", letter_plan=None, letter_attempted=False
):
    tic = monotonic()
    q = cmd.query.strip()
    require(q, "Введите поручение")
    require(
        cmd.version is None or p["version"] == cmd.version,
        "Проект изменился. Обновите страницу.",
        409,
    )
    active = next(
        (d for d in p["drafts"] if d["id"] == (cmd.task or p.get("activeTask"))), None
    )
    require(not cmd.task or active, "Неизвестное поручение", 404)
    if cmd.task:
        p["activeTask"] = cmd.task
    if intent in {"package", "download"}:
        # Local delivery is a follow-up to the active, scoped artifact.
        # A similarly named native form must never redirect it into a new
        # document, even when the user says "собери комплект".
        require(not (table_template or confirmed_form),
                "Для выгрузки выберите существующее поручение, а не новый бланк.", 409)
    elif table_template:
        intent, method = "custom", "Производная разметка заполненной формы · только черновик"
    elif confirmed_form:
        intent, method = "custom", "Явно подтверждённая форма и карта полей"
    elif intent != "restricted" and matching.creation(q):
        graph = Evidence(p, q)
        if any(
            d["kind"] == "custom_form" and (
                matching.named_form(d, q) if matching.form_reference(q) else matching.title_score(d, q)
            )
            for d in graph.docs
        ) or matching.pending_layouts(graph):
            intent, method = "custom", "Заголовок подтверждённой формы и карта полей"
        elif intent == "search" and matching.form_reference(q):
            return Result(kind="clarify", intent="search",
                          answer="Указанная форма не найдена среди доступных подходящих бланков. Выберите точный файл; встроенный образец не использован.")
        elif intent == "search" and re.match(
            r"(?:приказ\w*|акт\w*|протокол\w*|лист\w*|карточк\w*|ведомост\w*|наряд\w*|справк\w*|реестр\w*|опись|форма|отч[её]т\w*)\b",
            matching.delivery_tail(q),
        ):
            # This is an explicitly requested new document type, not a
            # question or a lookup. Never return an unrelated source result
            # as if the requested form had been created.
            return Result(kind="clarify", intent="purpose",
                          answer="Не найден однозначный безопасный бланк запрошенного вида документа. Загрузите подходящий образец в базу организации или уточните форму. Учебный образец не использован.")
        elif intent == "partial" and matching.work_terms(q):
            return Result(
                kind="clarify",
                intent="search",
                answer="Уточните название и подтвердите бланк. Прошлое поручение не изменено.",
            )
    if intent == "correspondence":
        graph = Evidence(p, q)
        named = correspondence.requested_sample(graph)
        if (named and not correspondence.named_derived(graph)) or (
            re.search(r"по образцу\s+.+\.docx", q, re.I) and not named
        ):
            return Result(kind="clarify", intent="correspondence",
                          answer="Указанный образец не найден в базе собственной организации или его разметку нельзя безопасно отделить от старого содержания и подписи. Выберите другой файл либо загрузите пустой бланк.",
                          sources=correspondence.sample_options(graph))
        if not any(
            correspondence.eligible(graph, d) and current_document(p["id"], d)
            for d in graph.docs + correspondence.recognized_layouts(graph) + correspondence.derived_layouts(graph)
        ):
            examples = correspondence.sample_options(graph)
            if examples:
                return Result(
                    kind="clarify", intent="correspondence", sources=examples,
                    answer="Не удалось однозначно и безопасно выбрать разметку из заполненных писем. "
                           "Укажите точное имя нужного файла в поручении, например: "
                           "«Составь письмо по образцу " + examples[0]["name"] + "». "
                           "Если в выбранном образце нельзя отделить старое содержание и подпись, нужен пустой бланк.",
                )
            return Result(
                kind="clarify",
                intent="purpose",
                answer="Не найдено единственного подходящего бланка письма с однозначным местом текста в базе собственной организации. Если загружены разные или заполненные письма без однозначной безопасной структуры, выберите нужный образец либо загрузите пустой бланк с местом текста. Учебный бланк не использован.",
            )
    result = Result(intent=intent, kind="draft", method=method)
    if intent in TITLES:
        stale_letter = False
        if (intent == "correspondence" and letter_attempted and active and not cmd.task
                and active["type"] == intent and norm(active["query"]) == norm(q)
                and active.get("autoDraft") and not active.get("paused")):
            current_graph = Evidence(p, q, active["block"], active.get("organization", ""))
            current_form, _, current_error, _ = select_form(current_graph, active)
            stale_letter = bool(current_error or not letter_drafting.current(
                current_graph, current_form, active.get("correspondenceText", ""), active["autoDraft"]))
        if (
            not active or stale_letter
            or active["type"] != intent
            or norm(active["query"]) != norm(q)
            or ((confirmed_form or correspondence_template or table_template) and active.get("template") != (confirmed_form or correspondence_template or table_template))
        ):
            partial = bool(
                re.search(
                    "по имеющимся|из того|с пропусками|неполны|остальное.*допиш",
                    norm(q),
                )
            )
            partial = partial or bool(table_template) or (
                cmd.automatic
                and (intent == "aosr" or cmd.chatOutput)
                and not re.search(
                    "только полн|без пропуск|неполный не|сначала покажи", norm(q)
                )
            )
            active = save_order(
                p, Order(type=intent, query=q, partial=partial, template=confirmed_form or correspondence_template or table_template)
            )
            artifacts.event(
                active,
                "План",
                (
                    "Бланк организации и текст пользователя"
                    if intent == "correspondence"
                    else "Карта полей"
                    if intent == "custom"
                    else "Договоры"
                    if intent == "offer"
                    else REGISTRY[intent].action
                )
                + " · "
                + TITLES[intent],
                method=method,
            )
        if (intent == "correspondence" and letter_attempted and active
                and not active.get("correspondenceText") and not active.get("paused")):
            # Actual stationery must have been resolved by the existing path.
            # Never synthesize a different form to accommodate proposed prose.
            graph = Evidence(p, q, active["block"], active.get("organization", ""))
            selected, _, form_error, _ = select_form(graph, active)
            generated = letter_drafting.materialize(q, graph, selected, letter_plan) if not form_error else None
            if generated and letter_drafting.current(graph, selected, *generated):
                body, meta = generated
                active.update(correspondenceText=body, autoDraft=meta, partial=True,
                              template=selected["id"], templateRevision=selected["revision"])
                artifacts.event(active, "Черновик", "Текст составлен автоматически, требует проверки.",
                                method=meta["method"])
                result.method = meta["method"]
                result.answer = (
                    "Составлен нейтральный черновик по указанной теме. Уточните желаемое решение и факты, если нужно конкретное уведомление."
                    if meta.get("neutral") else
                    "Дословная просьба перенесена на выбранный бланк. Проверьте текст и пропуски перед использованием."
                    if meta.get("literal") else
                    "Составлен черновик на выбранном бланке. Проверьте текст, пропуски и основания перед использованием."
                )
                if meta.get("omittedTerms"):
                    result.answer += " Часть поручения могла не войти в текст: " + ", ".join(meta["omittedTerms"]) + "."
            elif not form_error:
                result.answer = "Не удалось безопасно составить текст по поручению. Уточните цель письма или заполните черновик вручную."
    elif intent in FOLLOW:
        if not active:
            return Result(
                kind="clarify",
                intent=intent,
                answer="В этом проекте нет активного поручения. Откройте черновик или укажите задачу.",
            )
        if not referenced_scope(p["blocks"], q).matches(active):
            return Result(
                kind="clarify",
                intent=intent,
                answer="Объект или генподрядчик не совпадает с поручением. Проверьте название и откройте нужный черновик.",
            )
        # A generic «Да» (or «сделай из того, что есть») must never
        # authorize an unrelated old active draft after an informational answer,
        # another clarification, or a project edit. The editor can explicitly
        # identify its own task. An idempotent repeat on an already allowed
        # partial draft does not grant any new permission.
        grants_partial = (
            not active.get("paused")
            and not active.get("partial")
            and (intent == "partial" or intent == "confirm" and active.get("awaiting") == "partial")
        )
        if grants_partial and not cmd.task:
            last = p.get("lastCommand", {})
            if (last.get("draft") != active["id"] or last.get("kind") != "draft"
                    or not last.get("awaitingPartial") or last.get("version") != p["version"]):
                return Result(
                    kind="clarify", intent=intent,
                    answer="Уточните, какой черновик разрешаете собрать с пропусками. Откройте нужное поручение и подтвердите это решение явно.",
                )
        if intent in {"suspend", "resume"}:
            active["paused"] = intent == "suspend"
            artifacts.event(
                active,
                "Состояние",
                "Поручение приостановлено"
                if active["paused"]
                else "Поручение возобновлено",
            )
        if active.get("paused"):
            result.answer = (
                "Обновление и выгрузка приостановлены. Нажмите «Возобновить»."
            )
        elif (
            intent == "partial"
            or intent == "confirm"
            and active.get("awaiting") == "partial"
        ):
            active["partial"] = True
            artifacts.event(
                active, "Решение", "Разрешён неполный черновик в этом поручении."
            )
        if intent == "edit" and not active.get("paused"):
            result.answer = "Сверьте значение с источником справа. Изменить дату или подписанта можно только по подтверждённому источнику."
        if intent in ("download", "package"):
            result.kind = intent
    elif intent in ("advance", "signers", "checklist", "cost", "search"):
        scope = referenced_scope(p["blocks"], q)
        linked = active if active and scope.matches(active) else None
        graph = Evidence(
            p,
            q,
            linked.get("block", "") if linked else "",
            linked.get("organization", "") if linked else "",
        )
        if intent in ("cost", "search"):
            result_method = "Локально · три базы"
            result_kind = "answer"
            if intent == "cost":
                from .contract_clause import total_requested, total_readout, partial_total_readout
                # Direct contract clauses are evidence-bound and do not benefit
                # from a whole-project vector search, especially during OCR/indexing.
                literal=(total_readout(graph) or partial_total_readout(graph)) if total_requested(q) else None
                if literal:
                    answer,sources=literal
                else:
                    hits = rag.retrieve(con, p, q, [d for d in graph.docs if d["scope"] == "project"])
                    answer, sources = quantities.cost(graph, hits)
                if any(source.get("unresolvedPrice") for source in sources) or (
                    total_requested(q) and not sources
                ):
                    result_kind = "clarify"
                result = Result(
                    kind=result_kind,
                    intent=intent,
                    answer=answer,
                    sources=sources,
                    method=result_method,
                )
            else:
                result = search_result(con, graph, principal, model_proposal)
        else:
            result = question(graph, intent, linked)
            result.method = method
        # Total/contract-ID questions already use only scoped contract
        # clauses. The generic pending retrieval would otherwise quote an
        # unrelated contract when the requested number was not found.
        from .contract_clause import total_requested
        if (intent in ("advance", "cost") and not result.sources
                and not (intent == "cost" and total_requested(q))
                and not graph.blocked and not graph.conflicts):
            pending = provisional.retrieve(graph)
            if pending:
                result.kind = "clarify"
                result.answer += "\n" + provisional.render(pending)
                result.sources = pending
                result.method = provisional.METHOD
    elif intent == "spec":
        from .orchestrator import specification
        if not specification(p):
            return Result(kind="clarify", intent=intent,
                          answer="Не найдено ни одной однозначной позиции с наименованием, единицей и количеством. "
                                 "Укажите конкретный чертёж, страницу или марку: открою таблицу и покажу прочитанные позиции отдельно. "
                                 "Пустую спецификацию не выдаю за готовую.", method="Локально · проверка материалов")
        return Result(kind="spec", intent=intent)
    elif intent.startswith("suggest_"):
        return Result(
            kind="clarify",
            intent=intent,
            answer="Возможная цель · " + TITLES[intent[8:]],
            method=method,
        )
    else:
        return Result(
            kind="clarify",
            intent=intent,
            answer="Подписание, утверждение и внешняя отправка недоступны. Можно подготовить черновик."
            if intent == "restricted"
            else "Для этого вида письма нет однозначно выбранной поддерживаемой формы. Укажите название подтверждённого бланка и необходимый результат.",
        )
    if result.kind in ("draft", "download", "package"):
        assert active is not None
        p["activeTask"] = active["id"]
        view = artifacts.ensure(
            con, p, active, retry=intent == "retry" and bool(active.get("failure"))
        )
        if not view["blocked"] and not active.get("block") and view["activeBlock"]:
            active["block"] = view["activeBlock"]
        if (
            not view["blocked"]
            and not active.get("organization")
            and view["activeCompany"]
        ):
            active["organization"] = view["activeCompany"]
        active["awaiting"] = (
            "partial"
            if view["stage"] == "review"
            and view["missing"]
            and active["type"] in ("aosr", "custom", "correspondence")
            else ""
        )
        if intent == "edit" and not active.get("paused"):
            desired = (
                "Дата работ"
                if "дат" in norm(q) and active["type"] in {"aosr", "act"}
                else "Подписант"
                if "подпис" in norm(q)
                else ""
            )
            source = view["fields"].get(desired)
            if not source and desired == "Дата работ":
                source = view["fields"].get("Работы")
            if source:
                result.focus = {
                    "doc": source["doc"],
                    "ref": source["ref"],
                    "field": desired,
                }
                result.answer = "Сверьте источник. После подтверждения будет обновлено это же поручение."
            elif desired == "Подписант":
                result.answer = "Выберите действующее основание подписи или загрузите приказ с указанием полномочий."
            elif desired == "Дата работ":
                result.answer = (
                    "Нужна подтверждённая запись журнала по выбранным работам."
                )
        result.draft = active["id"]
        if not view["artifact"]:
            result.kind = "draft"
            if view["blocked"] and not result.answer and not view.get("activeTemplate") and view.get("warnings"):
                result.answer=view["warnings"][0]
    p["journey"] = (
        p.get("journey", [])
        + [
            dict(
                time=now(),
                query=q,
                intent=intent,
                task=result.draft,
                method=method,
                ms=round(1000 * (monotonic() - tic)),
            )
        ]
    )[-60:]
    return result
