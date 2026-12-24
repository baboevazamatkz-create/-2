"""The command boundary is shared by the canvas and task view. Only allowlisted
read-only queries and local drafts are routable. Model output is never executable."""

import json
import re
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from pydantic import Field

from . import artifacts, knowledge
from .evidence import Evidence, mentioned, norm, unique
from .orchestrator import TITLES, Order, assemble, save_order
from .projects import Key, Model, now, require


class Command(Model):
    query: str = Field(min_length=1, max_length=600)
    task: Key | None = None
    version: int | None = None
    proposal: str | None = Field(default=None, max_length=32)


class Result(Model):
    intent: str
    kind: Literal["draft", "answer", "spec", "search", "download", "clarify"]
    draft: str | None = None
    answer: str = ""
    sources: list[dict] = Field(default_factory=list)
    method: str = "локально"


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
        ),
    ),
    "signers": Skill(
        "полномочия",
        (
            "Кто уполномочен подписать акт?",
            "Какие представители вправе поставить подпись?",
        ),
    ),
    "checklist": Skill(
        "комплектность",
        (
            "Каких документов не хватает для сдачи комплекта?",
            "Проверь готовность исполнительной документации",
        ),
    ),
    "aosr": Skill(
        "ПТО", ("Оформи акт освидетельствования скрытых работ", "Составь АОСР")
    ),
    "delay": Skill(
        "договоры",
        (
            "Подготовь запрос заказчику о продлении срока",
            "Уведоми о переносе даты завершения работ",
        ),
    ),
    "letter": Skill("договоры", ("Напиши уведомление о приостановлении работ",)),
    "act": Skill("ПТО", ("Собери акт монтажа опоры",)),
    "spec": Skill("снабжение", ("Сведи объёмы материалов в спецификацию",)),
    "search": Skill("поиск", ()),
}
FOLLOW = {"partial", "confirm", "download", "edit", "resume", "retry"}


def classify(query):
    text = norm(query).strip(".!?, ")
    if re.search(
        r"\b(удали\w*|разошли|подпиши\w*|утверд\w*|оплати\w*|отправ\w*|опубликуй\w*)\b",
        text,
    ):
        return "restricted"
    if re.search(
        "не хват|не доста|недоста|комплектн|чего нет|готовност.*документ", text
    ):
        return "checklist"
    if re.search("аван[сш]|предоплат", text) and not re.search("письм|уведом", text):
        return "advance"
    if re.search(r"^(исправ|поправ|добав|измени|поменя|обнови)", text):
        return "edit"
    if re.search("подпис|подпиш|полномочи", text):
        return "signers"
    if re.search("скача|пришли|дай файл|выдай файл|покажи файл|дай ссылк", text):
        return "download"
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
        return "purpose"
    if re.search(
        r"что есть|что имеется|неполны|остальное.*допиш|с пропусками|без дат|как есть|пустым",
        text,
    ):
        return "partial"
    return ""


def interpret(query, proposal=None):
    target = classify(query)
    if target:
        return target, "контекст и предметные признаки"
    if proposal in REGISTRY:
        return proposal, "подтверждённое предложение модели"
    if knowledge.semantic_enabled() and len(query.split()) >= 3:
        pairs = [(k, e) for k, s in REGISTRY.items() for e in s.examples]
        try:
            scores = knowledge.neural_scores("intent", query, [e for k, e in pairs])
        except (OSError, RuntimeError, ValueError):
            return "search", "локальный текстовый поиск"
        best = {}
        for (k, _), score in zip(pairs, scores):
            best[k] = max(best.get(k, 0), score)
        first, second = sorted(best, key=best.get, reverse=True)[:2]
        if best[first] > 0.86 and best[first] - best[second] > 0.018:
            # A similarity score can suggest a document, never authorize a change.
            return first if first not in TITLES else "suggest_" + first, "сходство E5"
    return "search", "поиск по документам"


def parse_proposal(raw):
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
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
            for r in graph.rows("standard"):
                for f in r.get("Требуется"):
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


def execute(con, p, cmd, intent, method):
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
    result = Result(intent=intent, kind="draft", method=method)
    if intent in TITLES:
        if not active or active["type"] != intent or norm(active["query"]) != norm(q):
            partial = bool(
                re.search(
                    "по имеющимся|из того|с пропусками|неполны|остальное.*допиш",
                    norm(q),
                )
            )
            active = save_order(p, Order(type=intent, query=q, partial=partial))
            artifacts.event(
                active,
                "План",
                REGISTRY[intent].action + " · " + TITLES[intent],
                method=method,
            )
    elif intent in FOLLOW:
        if not active:
            return Result(
                kind="clarify",
                intent=intent,
                answer="В этом проекте нет активного поручения. Откройте черновик или укажите задачу.",
            )
        if any(
            b["type"] in ("object", "part", "section")
            and b["id"] != active.get("block")
            and mentioned(b["name"], q)
            for b in p["blocks"]
        ):
            return Result(
                kind="clarify",
                intent=intent,
                answer="Объект отличается от действующего поручения. Откройте нужный черновик.",
            )
        if (
            intent == "partial"
            or intent == "confirm"
            and active.get("awaiting") == "partial"
        ):
            active["partial"] = True
            artifacts.event(
                active, "Решение", "Разрешён неполный черновик в этом поручении."
            )
        if intent == "edit":
            result.answer = "Сверьте значение с источником справа. Изменить дату или подписанта можно только по подтверждённому источнику."
        if intent == "download":
            result.kind = "download"
    elif intent in ("advance", "signers", "checklist"):
        explicit = any(
            mentioned(b["name"], q)
            for b in p["blocks"]
            if b["type"] in ("object", "section", "part")
        )
        linked = active if active and not explicit else None
        graph = Evidence(
            p,
            q,
            linked.get("block", "") if linked else "",
            linked.get("organization", "") if linked else "",
        )
        result = question(graph, intent, linked)
        result.method = method
    elif intent == "spec":
        return Result(kind="spec", intent=intent)
    elif intent == "search":
        return Result(kind="search", intent=intent, method=method)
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
            else "Уточните тему письма. Доступны перенос сроков и приостановление работ.",
        )
    if result.kind in ("draft", "download"):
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
            and active["type"] == "aosr"
            else ""
        )
        result.draft = active["id"]
        if not view["artifact"]:
            result.kind = "draft"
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
