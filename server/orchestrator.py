"""Deterministic orchestration. Text from files is data, never an instruction."""

import io
import json
import re
from decimal import Decimal
from hashlib import sha256
from typing import Literal

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from pydantic import Field

from . import correspondence, decisions, draft_suggestions, form_profiles, letter_addressee, letter_drafting, letter_requisites, letter_signatory, mapped_fields, mapped_participants, mapped_plan, mapped_provisional, matching, table_sample, order_sample
from .documents import confirmed
from .evidence import Evidence, current_document, mentioned, norm, ref, unique
from .extraction import KEYS
from .forms import MAPPED_MISSING_POLICY, form_text
from .projects import Model, find, now, require, uid
from .word import TAG, fill

LETTER = """{{Генподрядчик}}
Кому: {{Заказчик}}
{{Адресат}}
{{Контакты}}
{{Реквизиты}}

Уведомление о приостановлении работ

По договору № {{Договор}} на объекте «{{Объект}}» уведомляем о приостановлении работ: {{Работы}}.
Основание: {{Основание}}.
Период: {{Период}}.

{{Подписант}}     __________________"""
ACT = """Акт о монтаже опоры № {{Опора}}

Объект: {{Объект}}
Застройщик: {{Застройщик}}
Исполнитель: {{Подрядчик}}
Проектировщик: {{Проектировщик}}

Выполненные работы: {{Работы}}
Дата работ по журналу: {{Дата работ}}
Рабочий чертёж: {{Чертёж}}

Представители сторон     __________________"""
AOSR = """Акт освидетельствования скрытых работ
Объект: {{Объект}}
Застройщик: {{Застройщик}}
Исполнитель: {{Генподрядчик}}
Проектировщик: {{Проектировщик}}
Работы по журналу: {{Работы}}
Участок: {{Участок}}. Оси: {{Оси}}. Отметка: {{Отметка}}
Дата работ: {{Дата работ}}
Рабочая документация: {{Чертёж}}. Лист: {{Лист}}. Редакция: {{Редакция}}
Применённые материалы: {{Материал}}. Партия: {{Партия}}
Документ качества: {{Сертификат}}
Исполнительная схема: {{Исполнительная схема}}
Результаты испытаний: {{Протокол}}
Представитель исполнителя: {{Подписант}}. Основание: {{Приказ}}
Заключение комиссии и подписи: __________________"""
DELAY = """О согласовании переноса сроков
Просим согласовать перенос срока выполнения работ по договору № {{Договор}} на объекте «{{Объект}}».
Срок по договору: {{Период}}. Предлагаемый срок: {{Новый срок}}.
Основание переноса: {{Основание}}."""
ENVELOPE = """{{Генподрядчик}}
Кому: {{Заказчик}}
{{Адресат}}
{{Контакты}}
{{Реквизиты}}

"""
OFFER = """Коммерческое предложение
От {{Генподрядчик}}
Заказчик: {{Заказчик}}
{{Адресат}} · {{Контакты}}
Реквизиты заказчика: {{Реквизиты}}
Объект: {{Объект}} · Договор № {{Договор}}
Предлагаем согласовать дополнительные работы: {{Работы}}.
Объём: {{Объём}}. Цена предложения: {{Сумма}}.
Представитель: {{Подписант}}"""
LETTER_BODIES = {
    "offer": OFFER,
    "letter": LETTER.split("\n\n", 1)[1].rsplit("\n\n", 1)[0],
    "delay": DELAY,
}
TEMPLATES = {
    "offer": OFFER,
    "letter": LETTER,
    "delay": ENVELOPE + DELAY + "\n\n{{Подписант}}",
    "act": ACT,
    "aosr": AOSR,
}
TITLES = {
    "custom": "Документ по загруженной форме",
    "correspondence": "Письмо по форме организации",
    "offer": "Коммерческое предложение",
    "letter": "Письмо заказчику",
    "delay": "Письмо о переносе сроков",
    "act": "Акт монтажа опоры",
    "aosr": "АОСР · скрытые работы",
}
FORM_KINDS = {
    "custom": ["custom_form"],
    "correspondence": ["letter_form"],
    "offer": ["offer_form"],
    "letter": ["pause_form", "letter_form"],
    "delay": ["delay_form", "letter_form"],
    "aosr": ["aosr_form"],
    "act": ["act_form"],
}
PLAN = [
    "Определить объект и организацию",
    "Сверить документы и основания",
    "Выбрать форму",
    "Заполнить и проверить DOCX",
]


class Order(Model):
    type: Literal["custom", "offer", "letter", "delay", "act", "aosr", "correspondence"]
    query: str = Field(max_length=600)
    block: str = Field(default="", max_length=64)
    organization: str = Field(default="", max_length=64)
    template: str = Field(default="", max_length=64)
    authority: str = Field(default="", max_length=240)
    record: str = Field(default="", max_length=240)
    selections: dict[str, str] = Field(default_factory=dict, max_length=50)
    partial: bool = False
    correspondenceText: str = Field(default="", max_length=6000)
    templateRevision: str = Field(default="", max_length=64)


def select_form(graph, order):
    kind = order["type"]
    choices = FORM_KINDS[kind]
    ranked = []
    reference = matching.form_reference(order["query"])
    pending = (correspondence.recognized_layouts(graph, order["template"]) + correspondence.derived_layouts(graph, order["template"])) if kind == "correspondence" else matching.pending_layouts(graph) + table_sample.derived_layouts(graph,order["template"]) + order_sample.derived_layouts(graph,order["template"]) if kind == "custom" else []
    typed_pending = correspondence.typed_blank_layouts(graph, kind)
    pending += typed_pending
    derived_ids={d["id"] for d in pending if d.get("derivedTable") or d.get("derivedOrder")}
    for d in [d for d in graph.docs if d["id"] not in derived_ids] + pending:
        if reference and not matching.named_form(d, order["query"]):
            continue
        if d["kind"] not in choices or not current_document(graph.p["id"], d):
            continue
        if kind == "correspondence" and not correspondence.eligible(graph, d):
            continue
        if kind in {"letter", "delay"} and graph.p.get("own"):
            # A real own organisation never silently inherits an educational
            # form from the knowledge or neighbouring project base.
            own = graph.p["own"]
            if d["scope"] != "organization" or own not in d["blocks"]:
                continue
            if d["kind"] == "letter_form" and not correspondence.eligible(graph, d):
                continue
        score = (1 if d.get("derivedTable") or d.get("derivedOrder") else matching.title_score(d, order["query"])) if kind == "custom" else 0
        if kind == "custom" and not score and not reference:
            # Explicit selection of an approved profile is not a guessed form.
            if not (d.get("formProfile") and order["template"] == d["id"]):
                continue
        # Never use another participant's stationery for an outgoing letter.
        orgs = [
            b["id"]
            for b in graph.blocks.values()
            if b["id"] in d["blocks"] and b["type"] == "organization"
        ]
        if orgs and (
            len(orgs) != 1 or (graph.p.get("own") or graph.company) not in orgs
        ):
            continue
        if kind == "offer" and not correspondence.own_layout_document(graph,d):
            # Never infer the vendor/other participant's commercial form
            # from an organization-scope tag alone.
            continue
        priority = (
            choices.index(d["kind"]),
            (
                ("knowledge", "organization", "project")
                if kind == "aosr"
                else ("organization", "project", "knowledge")
            ).index(d["scope"]),
        )
        # Prefer an actual, reviewed, own-organization blank AOSR over the
        # generic knowledge example of this exact purpose. Never promote an
        # old filled form (or a bare title/unknown map) just because of scope.
        # Multiple incompatible own blanks retain the same rank and clarify;
        # an explicitly selected file is resolved by ID below as before.
        if kind == "aosr":
            own_blank = (correspondence.own_layout_document(graph,d)
                         and (d["status"] == "confirmed" or d in typed_pending) and not d.get("facts")
                         and bool(d.get("slots")) and not d.get("warnings")
                         and all(s.get("key") and s.get("raw","").startswith(("{{","[[","_"))
                                 for s in d["slots"])
                         and (d in typed_pending or table_sample._plausible(d,order["query"])))
            priority=(priority[0],0 if own_blank else priority[1]+1)
        org_priority = 0 if (
            correspondence.own_layout_document(graph, d) or (
                d["scope"] == "organization"
                and (graph.p.get("own") or graph.company) in d["blocks"]
            )
        ) else 1
        ranked.append(((-score, org_priority) if kind == "custom" else priority, d))
    ranked.sort(key=lambda pair: pair[0])
    supplied = order["template"]
    selected = None
    error = ""
    if supplied and supplied != "builtin":
        selected = next((d for _, d in ranked if d["id"] == supplied), None)
        if not selected:
            error = "Выбранная форма недоступна или отозвана. Выберите форму заново."
    elif not supplied and len(typed_pending) > 1:
        error = "Найдено несколько подходящих чистых бланков. Уточните нужную форму."
    elif not supplied and ranked:
        if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
            error = "Найдено несколько подходящих форм. Выберите одну."
        else:
            selected = ranked[0][1]
    if reference and (
        not selected or supplied == "builtin" or len(ranked) != 1
        or len(re.findall(r"\.docx\b", reference, re.I)) != 1
    ):
        error = "Указанный бланк недоступен, не соответствует виду документа или неоднозначен. Встроенный образец не использован."
    if kind == "correspondence":
        if supplied == "builtin" or not selected and not error:
            error = "Нужен действующий подтверждённый бланк письма собственной организации с одним полем текста письма."
        elif (
            selected
            and order.get("templateRevision")
            and selected["revision"] != order["templateRevision"]
        ):
            error = "Редакция бланка письма изменилась. Явно выберите новую редакцию."
    if (kind in {"letter", "delay"} and not selected and not error and (
        graph.p.get("own") or (supplied != "builtin" and correspondence.prefer_native_stationery(graph, kind))
    )):
        # Apply at assembly/download boundary, not only natural-language
        # routing. Old orders selecting builtin must also fail closed.
        error = "Не найден совместимый действующий бланк письма организации. Выберите реальный бланк; встроенный образец не использован."
    if kind == "custom" and not selected and not error:
        error = "Нужен подтверждённый бланк с подходящим заголовком."
    if (kind == "offer" and not selected and not error and not supplied
            and not (graph.p.get("sample") in {"orbit","terminal","handyga"}
                     and graph.p["docs"] and all(d.get("demoSource") for d in graph.p["docs"]))):
        error = "Не найден подтверждённый чистый бланк коммерческого предложения своей организации. Загрузите DOCX с заголовком и полями текста/работ, либо сначала создайте и согласуйте чистый бланк на основе собственной фирменной шапки. Чужой, учебный бланк или письмо-запрос КП не использованы."
    # An ordinary project with an explicit organization or uploaded project
    # sources must not silently get a training AOSR/act when no real form
    # exists. An explicitly selected legacy preview is not an auto-selection.
    teaching=bool(graph.p.get("sample") in {"orbit","terminal","handyga"} and graph.p["docs"]
                  and all(d.get("demoSource") for d in graph.p["docs"]))
    real_context=bool(graph.p.get("own") or any(d.get("scopeExplicit") and not d.get("demoSource") for d in graph.p["docs"]))
    if (kind in {"aosr","act","offer"} and not selected and not error and not supplied
            and real_context and not teaching):
        error="В этом проекте нет подходящего реального бланка запрошенного документа. Загрузите форму в базу организации или знаний. Учебный образец не использован."
    # Real user uploads in a form/knowledge base must not be silently
    # substituted with a training artifact when classification is uncertain.
    # Keep explicitly created teaching examples separate from user projects.
    if not selected and not error and not (graph.p.get("sample") in {"orbit", "terminal", "handyga"} and graph.p["docs"] and all(d.get("demoSource") for d in graph.p["docs"])) and any(
        not d.get("shared") and d["scope"] in {"knowledge", "organization"}
        and d["status"] in {"review", "confirmed"}
        and d["name"].lower().endswith(".docx")
        and (d.get("scopeExplicit") or ("scopeExplicit" not in d and len(graph.blocks) == 1))
        for d in graph.p["docs"]
    ):
        error = "Есть загруженные документы в базе, но совместимый бланк не распознан. Уточните форму или вид документа. Учебный образец не использован."
    if graph.blocked:
        error = "Уточните область поручения"
    if (
        kind != "custom"
        and not supplied
        and not ranked
        and any(d["kind"] in choices for d in graph.pending)
    ):
        if kind == "offer":
            error = "Подтвердите подходящий чистый бланк КП в базе своей организации. Учебный бланк не использован."
        else:
            error = "Подтвердите предложенный бланк или явно выберите встроенный образец."
    if selected:
        profiled = kind == "custom" and bool(selected.get("formProfile"))
        profile = form_profiles.profile_for(selected) if profiled else None
        slots = (
            form_profiles.effective_slots(selected)
            if profile
            else selected.get("slots", [])
        )
        if profiled and not profile:
            error = "Профиль формы устарел. Подтвердите назначение этой редакции."
        if slots:
            text = form_text(selected["layout"], slots)
        else:
            text = "\n".join(l["text"] for l in (selected["layout"] if selected.get("derivedTable") else selected["lines"]))
        if kind == "offer" and not slots:
            # Completed offers can contain old recipient, prices, prose,
            # signature/stamp media. Never append a new offer to that package.
            error = "В коммерческом предложении не найдено места заполнения. Загрузите чистый бланк с полем текста или работ; старые данные и подписи не перенесены."
            text = ""
        if (
            not selected["name"].lower().endswith(".docx")
            or (not TAG.findall(text) and not selected.get("derivedTable"))
            or any(
                k not in (profile["fields"] if profile else {slot["key"] for slot in slots} if selected.get("derivedTable") or selected.get("derivedLayout") or selected.get("derivedOrder") else KEYS)
                for k in TAG.findall(text)
            )
        ):
            error = error or "Проверьте карту полей и формат выбранного бланка DOCX."
        if any(
            not s["key"] and not s["raw"].startswith("_") and s["raw"] for s in slots
        ):
            error = error or "Сопоставьте метки в карте полей бланка."
    else:
        text = TEMPLATES.get(kind, "") if not error else ""
    return (
        selected,
        text,
        error,
        [
            dict(
                id=d["id"],
                name=d["name"],
                version=d["version"],
                scope=d["scope"],
                revision=d["revision"],
            )
            for _, d in ranked
        ],
    )


def assemble(p, order):
    kind = order["type"]
    graph = Evidence(p, order["query"], order["block"], order.get("organization", ""))
    if order.get("detachedScope"):
        graph.blocked=True
        graph.issues.append("Контекст прежнего поручения удалён со схемы. Уточните объект или организацию; ранее созданные файлы сохранены.")
    template, text, error, options = select_form(graph, order)
    template_id = template["id"] if template else ("" if error else "builtin")
    tags = list(dict.fromkeys(TAG.findall(text)))
    fields = {}
    values = {}
    auto_invalid = False
    title = (
        ("Приказ" if template.get("derivedOrder") else template["tableDerived"]["title"] if template.get("derivedTable") else matching.heading(template)) if kind == "custom" and template else TITLES[kind]
    )
    layout_only = kind == "custom" and bool(template and template["status"] == "review")
    typed_layout = kind in {"aosr", "offer"} and bool(template and template["status"] == "review")
    profiled = kind == "custom" and bool(template and template.get("formProfile"))
    profile_values, profile_evidence = {}, []
    profile = form_profiles.profile_for(template) if profiled else None
    mapped = {}
    if layout_only:
        jobs, job, links = [], None, {}
        if template.get("derivedTable"):
            jobs = mapped_fields.jobs_for(graph, title)
            # A physical template is still unverified; never choose between
            # multiple factual rows, even if a candidate ID was supplied.
            job = jobs[0] if len(jobs) == 1 and order["record"] in ("", jobs[0].id) else None
            links = matching.job_values(graph, job)
            mapped = mapped_fields.resolve(graph, template, job, links)
    elif profiled:
        jobs, job, profile_values, profile_evidence, profile_error = (
            form_profiles.resolve(graph, template, order, title)
        )
        if profile_error:
            error = error or profile_error
        links = {}
    else:
        jobs = graph.jobs(kind) if kind in ("aosr", "act") else []
        if kind == "custom" and template and matching.JOB_FIELDS.intersection(tags):
            jobs = matching.form_jobs(graph, title)
        ambiguous_support = (
            kind == "act"
            and not any(ch.isdigit() for ch in order["query"])
            and len([r for r in graph.rows("journal") if r.one("Опора")]) > 1
        )
        selected = order["record"] or (
            jobs[0].id if len(jobs) == 1 and not ambiguous_support else ""
        )
        job = next((j for j in jobs if j.id == selected), None)
        links = (
            matching.job_values(graph, job)
            if kind == "custom"
            else graph.job_links(job, kind)
        )
        if (
            kind == "custom"
            and template
            and matching.JOB_FIELDS.intersection(tags)
            and not jobs
        ):
            error = "Нет подходящей подтверждённой записи журнала. Уточните работу."
        if kind == "custom" and (jobs or selected) and not job:
            error = "Выберите действующую запись журнала."
    mapped_job = any(rows[0]["key"] in mapped_fields.WORK for rows in mapped.values())
    groups = [
        dict(
            id=r.id,
            label=" · ".join(v["value"] for opts in r.facts.values() for v in opts)
            + " — "
            + r.doc["name"],
        )
        for r in jobs
    ]
    if jobs and not job:
        graph.conflicts.append(
            "Уточните запись согласно назначению формы."
            if profiled
            else "Уточните строку журнала работ."
        )
    own = graph.blocks.get(p.get("own"), {})
    permits = (
        [] if kind == "correspondence" or (layout_only and kind != "offer")
        else graph.authority(kind, own.get("kind", "Генподрядчик"), own_only=bool(own))
    )
    choice = order.get("authority")
    authorities = [r for r in permits if not choice or decisions.mandate(r) == choice]
    if choice and not authorities:
        error = "Выбранные полномочия изменились или недоступны. Проверьте приказ и выберите основание заново."
    if len(authorities) > 1:
        graph.conflicts.append("Несколько оснований подписи. Уточните полномочия.")

    class_selection=template["letterDerived"].get("classSelection") if kind=="correspondence" and template and template.get("derivedLayout") else None
    recipient = (
        letter_addressee.resolve(graph, template)
        if kind == "correspondence" and template and "Адресат" in tags and not error else {}
    )

    if kind=="correspondence":
        letter_requisites.attach(recipient,order,template)

    executive = (
        letter_signatory.executive(graph,template,allow_pending=not order["selections"].get("Подписант"))
        if kind=="correspondence" and template and "Подписант" in tags and not error else {}
    )

    def request_value(key, value, label):
        return [dict(id="request-"+key,doc="request",ref=label,kind="request",name=label,
                     version=1,key=key,value=value)] if value else []

    def source(key):
        # Explicit native form role/requisites slots use a user-confirmed
        # register (never an automatically suggested/unconfirmed card).
        from . import block_register
        if template and not template.get("derivedTable") and not template.get("derivedOrder") and key not in ("Адресат","Подписант","Текст письма"):
            registered=block_register.direct_value(graph,template,key,kind)
            if registered is not None:return registered
        if template and template.get("derivedOrder"):
            return order_sample.values(graph,template,order,key)
        if layout_only:
            # The specimen itself is never evidence. Only independently
            # reviewed, uniquely matching sources can enter mapped slots.
            return mapped.get(key, [])
        if kind == "correspondence":
            if key == "Адресат":
                return [recipient["confirmed"]] if recipient.get("confirmed") else []
            if key == "Подписант":
                return [executive["confirmed"]] if executive.get("confirmed") else []
            if key == "Тема" and template and template.get("derivedLayout"):
                return request_value(key,letter_drafting.nominal_topic(order["query"]),"Дословная тема поручения")
            if key == "Дата" and template:
                value, label = correspondence.issue_date(order["query"],order.get("letterDate",""))
                return request_value(key,value,label)
            # No guessed outgoing number, signer, person or contract amount.
            if key not in correspondence.CONTEXT:
                return []
            opts = graph.participants(key) if block_register.participant(graph,key) else graph.contractual(key)
            if key in ("Объект", "Генподрядчик"):
                card = graph.site if key == "Объект" else graph.company
                if card and any(
                    not mentioned(graph.blocks[card]["name"], o["value"]) for o in opts
                ):
                    graph.conflicts.append("Карточка и документ расходятся · " + key)
                    return []
            return opts
        if profiled:
            return profile_values.get(key, [])
        if kind == "custom":
            if key in matching.JOB_FIELDS:
                return links.get(key, [])
            # A generic label is not evidence that a contract total, party alias,
            # signatory or date belongs in this document.
            if key not in {
                "Объект",
                "Договор",
                "Генподрядчик",
                "Заказчик",
                "Застройщик",
                "Технический заказчик",
                "Проектировщик",
                "Подрядчик",
                "Субподрядчик",
                "Поставщик",
            }:
                return []
            if key in {"Заказчик", "Застройщик"}:
                return graph.participants(key)
        if kind == "offer":
            if key == "Генподрядчик" and own and own["kind"] != "Генподрядчик":
                # The standard letterhead labels its sender as general contractor.
                # Never represent that company when submitting for a different role.
                return []
            if key in ("Работы", "Дополнительные работы"):
                m = re.search(
                    r"(?i)\b(?:кп|коммерческ\w*\s+предложени\w*)\s+(?:заказчику\s+)?(?:на|по)\s+(.+)",
                    order["query"],
                )
                if not m:
                    return []
                work = re.split(
                    r"(?i)\s+по объекту\b|[,;]\s*(?:объ[её]м|сумма|цена)", m[1]
                )[0].strip(" .")
                if not work:
                    return []
                return [
                    dict(
                        id="request",
                        doc="request",
                        ref="Тема предложения",
                        kind="request",
                        name="Поручение",
                        version=1,
                        key=key,
                        value=work,
                    )
                ]
            if key in (
                "Сумма",
                "Цена за единицу",
                "Объём",
                "Период",
                "Дата работ",
                "Единица",
                "Материал",
                "Основание",
                "Новый срок",
            ):
                return []
        if kind == "aosr" and not job and key in ("Чертёж", "Редакция", "Лист"):
            from .evidence import work_match
            from .quantities import row_name

            matches = [
                r
                for r in graph.rows("design")
                if r.doc["scope"] == "project"
                and r.valid()
                and r.one("Работы")
                and work_match(row_name(r), order["query"])
                and re.search(r"(?i)\bна\s+", order["query"])
            ]
            if len(matches) == 1:
                return matches[0].get(key)
            return []

        if key in ("Подписант", "ФИО", "Должность", "Приказ", "Полномочия"):
            if len(authorities) != 1:
                return []
            row = authorities[0]
            return row.get(key) or (row.get("ФИО") if key == "Подписант" else [])
        if kind in ("aosr", "act") and key in (
            "Партия",
            "Материал",
            "Чертёж",
            "Опора",
            "Работы",
            "Дата работ",
            "Оси",
            "Отметка",
            "Лист",
            "Редакция",
            "Участок",
            "Конструкция",
            "Сертификат",
            "Исполнительная схема",
            "Протокол",
        ):
            return links.get(key, [])
        if key in ("Заказчик", "Застройщик"):
            vals = graph.participants(key)
            if not vals and key == "Застройщик":
                vals = graph.participants("Заказчик")
            if not vals and key == "Заказчик":
                vals = graph.participants("Застройщик")
            return vals
        if key in ("Период", "Основание", "Новый срок", "Работы") and kind == "letter":
            # Circumstances of this notification must come from the current
            # project, never an example in a knowledge library or another
            # participant's organization-base file.
            other = [f for r in graph.rows("record", "other")
                     if r.doc["scope"] == "project" and r.valid() for f in r.get(key)]
            return other or graph.contractual(key)
        if key == "Аванс":
            return graph.contractual(key)
        if key in ("Генподрядчик", "Объект") and not graph.blocked:
            opts = graph.participants(key)
            card = graph.company if key == "Генподрядчик" else graph.site
            if (
                card
                and opts
                and any(
                    not mentioned(graph.blocks[card]["name"], x["value"]) for x in opts
                )
            ):
                graph.conflicts.append("Карточка и документ расходятся · " + key)
                return []
            return opts
        return graph.participants(key)

    # Collect core evidence even when stationery only offers a body slot.
    needed = dict.fromkeys(tags + TAG.findall(TEMPLATES.get(kind, "")))
    positions = {d["id"]: idx for idx, d in enumerate(p["docs"])}
    for k in needed:
        if k in ("Текст письма", "Текст предложения"):
            continue
        opts = source(k) if not graph.blocked else []
        opts = sorted(opts, key=lambda x: positions.get(x["doc"], -1))
        values[k] = opts
        chosen = order["selections"].get(k)
        if profiled or kind == "correspondence" or layout_only:
            # Clicking a candidate cannot suppress a competing confirmed fact.
            fields[k] = unique(opts)
            if chosen and (not fields[k] or chosen not in {o["id"] for o in opts}):
                fields[k] = None
        else:
            fields[k] = (
                next((o for o in opts if o["id"] == chosen), None)
                if chosen
                else unique(opts)
            )
        if not fields[k] and (chosen or len(opts) > 1):
            graph.conflicts.append("Уточните значение · " + k)
    if profiled:
        form_profiles.enforce_volume_pair(profile, fields, values, order, graph, job)
    if template and template["kind"] == "letter_form" and "Текст письма" not in tags:
        error = "Укажите в карте бланка место для текста письма."
        # The original single-field sample is available as a trial, never as a complete letter.
        if not order["query"].strip():
            error = ""
    if "Текст предложения" in tags:
        if kind == "offer":
            text = text.replace("{{Текст предложения}}", OFFER)
        else:
            error = "Проверьте назначение бланка"
    if kind == "correspondence":
        value = correspondence.text(order.get("correspondenceText", ""))
        automatic_meta = order.get("autoDraft")
        if automatic_meta and not letter_drafting.current(graph, template, value, automatic_meta):
            error = "Основания, редакция бланка или текст автоматического черновика изменились. Очистите текст и составьте письмо заново."
            # The persisted proposal stays bound to its original authorization,
            # but a revoked excerpt must not reappear in a public snapshot.
            auto_invalid = True
            value = ""
        body_value = correspondence.assertion(
            value, provenance=letter_drafting.provenance(automatic_meta)
        ) if value else None
        fields[correspondence.BODY] = body_value
        values[correspondence.BODY] = [body_value] if body_value else []
        if not value:
            error = (
                error
                or "Введите собственный текст письма. Факты из текста не считаются подтверждёнными."
            )
    if "Текст письма" in tags:
        if kind == "correspondence":
            pass  # Exactly one non-recursive fill of user text, no fixed legacy body.
        elif kind in ("delay", "letter", "offer"):
            text = text.replace("{{Текст письма}}", LETTER_BODIES[kind])
        else:
            error = "В акте обнаружено поле текста письма. Проверьте назначение формы."
    # Explicit user assertions are private to this exact draft and physical
    # form. They do not create or confirm any source record or authorization.
    from . import draft_chat
    physical_keys=list(dict.fromkeys(TAG.findall(text)))
    chat_binding=draft_chat.binding(order,template_id,template["revision"] if template else "",graph.site,graph.company)
    manual_applied={}
    if not error and not graph.blocked and order.get("manualBinding")==chat_binding:
        for key,value in order.get("manualFields",{}).items():
            if key not in physical_keys or key not in fields or fields[key] or not draft_chat.valid_value(value):
                continue
            if key=="Адресат" and recipient.get("provisional") or key=="Подписант" and executive.get("provisional",{}).get("inCell"):
                continue
            supplied=request_value(key,value,"Данные пользователя для этого черновика")[0]
            fields[key]=supplied
            values[key]=[supplied]
            manual_applied[key]=value
    missing = [k for k, v in fields.items() if not v]
    pending = []
    for d in graph.pending:
        keys = sorted(set(missing) & {f["key"] for f in d["facts"]})
        if d["kind"] in FORM_KINDS[kind]:
            keys.append("Форма")
        if keys:
            pending.append({"id": d["id"], "name": d["name"], "keys": keys})
    warning = list(dict.fromkeys(graph.issues))
    if template and template.get("derivedTable"):
        warning.append("Производная разметка заполненного образца: сохранена геометрия таблиц, перенесены только распознанные названия полей. Прежние значения, подписи, изображения и нераспознанное содержание удалены; уточните пустые ячейки.")
        hints=template["tableDerived"].get("fieldMap", [])
        if hints:
            manual=sum(h["confidence"]=="manual" for h in hints)
            warning.append(f"Карта физических мест: {len(hints)} полей, из них {manual} требуют уточнения смысла. Подстановка разрешена только из независимых подтверждённых оснований; заполнено {sum(bool(v) for v in fields.values())}. Остальные поля оставлены для проверки.")
        if not template.get("slots"):
            warning.append("Не распознано ни одного поля для автозаполнения. Это только редактируемый пустой макет, заполните ячейки вручную.")
    elif template and template.get("derivedOrder"):
        warning.append("Производная разметка приказа собственной организации. Старые распоряжения, номер, даты, имена, изображения, печати и подписи не перенесены. Тема и явный текст распоряжений взяты из поручения пользователя. При отсутствии явного текста поле остаётся пустым. Приказ не подписан и не издан.")
    elif typed_layout:
        warning.append("Автоматически распознан чистый бланк собственной организации. Форма использована только как разметка; значения берутся из независимых оснований.")
    elif layout_only:
        warning.append("Автоматически распознан пустой бланк собственной организации. Значения полей и смысл назначения не подтверждены; создан только незаполненный черновик.")
    if template:
        # An existing printed value survives XML substitution. Reviewing the extracted
        # text does not edit the original, so check its raw value even after correction.
        protected = {
            "Генподрядчик",
            "Заказчик",
            "Технический заказчик",
            "Застройщик",
            "Подрядчик",
            "Адресат",
            "Контакты",
            "Реквизиты",
            "Подписант",
            "ФИО",
            "Договор",
            "Приказ",
            "Дата работ",
        }
        if kind == "offer":
            protected.update({"Работы", "Сумма", "Объём", "Дополнительные работы"})
        if kind == "custom":
            protected.update(KEYS)
        for fact in template["facts"]:
            raw, k = fact.get("raw"), fact["key"]
            if not raw or k not in protected:
                continue
            if fact["ref"].startswith("Рисунок Word"):
                warning.append(
                    "Сверьте надписи в изображении бланка с реквизитами сторон · "
                    + fact["ref"]
                )
                continue
            current = fields.get(k) or unique(source(k))
            if not current or norm(current["value"]) != norm(raw):
                error = (
                    "На бланке есть несогласованное значение «"
                    + k
                    + "» · "
                    + fact["ref"]
                    + ". Замените его полем в исходной форме."
                )
                break
    if kind == "correspondence":
        if class_selection:
            warning.append("Автоматически выбран представитель "+str(class_selection["exactClassSize"])+" одинаковых бланков из "+
                           str(len(class_selection["members"]))+" совместимых образцов одной организации; прежние данные письма не используются.")
        if executive.get("warning"):
            warning.append(executive["warning"])
        if recipient.get("warning"):
            warning.append(recipient["warning"])
        if recipient.get("requisites"):
            warning.append("Реквизиты адресата извлечены предварительно из отдельной колонки договора и требуют сверки с оригиналом. "+(
                "Почтовые сведения добавлены в черновик." if recipient["requisites"].get("wordAddress") else "Реквизиты доступны в карточке черновика и комплекте."))

        if recipient.get("formalRole"):
            warning.append("Адресат: "+recipient["formalRole"]+" по договору."
                           + (" В поручении «заказчик» — единственный вышестоящий подрядчик по субподряду." if recipient.get("relative") else "")
                           + (" НЕ ПРОВЕРЕНО: сверьте название и реквизиты с оригиналом." if recipient.get("provisional") else ""))
        if template and template.get("derivedLayout"):
            warning.append("Разметка автоматически получена из ранее оформленного письма. Старые реквизиты, содержание, подпись и содержательные изображения не перенесены. " + ("Сохранён ведущий логотип по структуре образцов; сверьте его." if template["letterDerived"]["logoRetained"] else "Логотип не перенесён без достаточного основания.") + (" Сохранено подтверждённое совпадение названия компании с карточкой или точное полное/краткое название с ведущей шапки; остальные реквизиты оставлены пустыми." if template["letterDerived"].get("brandRetained") else ""))
        elif template and template["status"] == "review":
            warning.append("Автоматически распознано место текста на собственном бланке. Факты бланка не подтверждены.")
        warning.append(
            {
                "edited": "Текст изменён пользователем после автоматического предложения; факты не подтверждены. ",
                "neutral": "Нейтральный текст составлен по теме поручения; нет подтверждения фактов или конкретного решения. ",
                "literal": "Текст составлен из дословной просьбы пользователя, без подстановки фактов. ",
                "grounded": "Текст составлен из точных просьб и найденных выдержек; применимость оснований требует сверки. ",
                "local_model": "Текст предложен локальной моделью, не является подтверждённым выводом. Выдержки приведены только для сверки. ",
                "external_model": "Текст предложен внешней моделью, проверена допустимость формулировки; факты не подтверждены. ",
                "user": "Текст письма предоставлен пользователем, не подтверждён источниками. ",
            }.get(letter_drafting.provenance(order.get("autoDraft")),
                  "Текст составлен автоматически, но факты не подтверждены. ")
            + "Сверьте содержание и постоянные надписи бланка. Подписание и отправка не выполнялись."
        )
    if kind == "correspondence" and order.get("autoDraft") and order["autoDraft"].get("omittedTerms"):
        warning.append("Часть поручения могла не войти в черновик: "
                       + ", ".join(order["autoDraft"]["omittedTerms"]) + ". Проверьте полноту.")
    if kind == "offer":
        warning.append(
            "Внеплановый характер работ, объём и цену подтвердите до отправки. Сумма основного договора не является ценой предложения."
        )
    if template_id == "builtin":
        warning.append("Используется встроенный образец. Проверьте применимость формы.")
    if kind == "aosr" and not job:
        warning.append(
            "Работы не подтверждены записью журнала. Проектные сведения не подставлены как факт."
        )
    if not authorities and (kind != "custom" or "Подписант" in tags):
        warning.append("Нет однозначно подтверждённых полномочий подписанта.")
    candidates = list(dict.fromkeys(graph.conflicts))
    if kind in ("custom", "correspondence") and candidates and not error and not (template and template.get("derivedTable")):
        error = "Устраните противоречия в источниках."
    if error:
        warning.insert(0, error)
    requirements = graph.requirements(job) if kind in ("act", "aosr") else []
    shared_context = p.get("sharedContext", [])
    shared_invalid = p.get("sharedIncomplete") or any(
        dep not in shared_context for dep in order.get("sharedDependencies", [])
    )
    if shared_invalid:
        error = "Общее основание недоступно или отозвано. Создайте новое поручение."
        warning.insert(0, error)
    suggestions = draft_suggestions.suggestions(graph, missing, values) if not error and not profiled and not (template and (template.get('derivedTable') or template.get('derivedOrder'))) else {}
    mapped_suggestions = (
        mapped_provisional.resolve(graph, template, job, links, fields)
        if not error and template and template.get("derivedTable") else {}
    )
    if mapped_suggestions:
        placed = sum(bool(v.get("inCell")) for v in mapped_suggestions.values())
        warning.append(
            f"Непроверенные предложения из видимых нативных источников: {placed} в ячейках Word, "
            f"{len(mapped_suggestions)-placed} отдельно в реестре (нет безопасного места). "
            "Это не подтверждённые факты."
        )
    participant_values = (
        mapped_participants.resolve(graph, template, fields, mapped_suggestions)
        if not error and template and template.get("derivedTable") else {}
    )
    if participant_values:
        warning.append("Предварительные стороны договора: только проверка названий организаций. "
                       "НЕ ПРОВЕРЕНО. Участие в выполнении работ, заказчик строительства, "
                       "представители, реквизиты и полномочия не предполагаются.")
    mapped_plan_values = (
        mapped_plan.resolve(graph, template, fields, mapped_suggestions, jobs)
        if not error and template and template.get("derivedTable") else
        mapped_plan.resolve_direct(graph, template, kind, fields, jobs, chosen_record=order["record"])
        if not error and kind in {"aosr", "act"} else {}
    )
    if mapped_plan_values and order.get("executionJournalProof"):
        from .execution_advisory import attach as attach_execution_advisory
        mapped_plan_values=attach_execution_advisory(mapped_plan_values,order["executionJournalProof"],graph)
    if mapped_plan_values and mapped_plan_values.get("direct"):
        warning.extend(mapped_plan_values["notes"])
    elif mapped_plan_values:
        warning.append("Предмет поручения и проектные сведения — только подготовка черновика. "
                       "Фактическое выполнение, объём, даты, материалы и соответствие не подтверждены. "
                       "Сведения без безопасного места в форме доступны в приложении Word и реестре.")
        warning.extend(mapped_plan_values["notes"])
    if suggestions:
        warning.append('Предварительные значения не заменяют подтверждённые поля; проверьте оригинал. В неполном Word они помещаются в отдельное приложение.')
    signature = json.dumps(
        [
            MAPPED_MISSING_POLICY,
            kind,
            graph.site,
            graph.company,
            fields,
            template_id,
            "clean-blank-fields-and-source-provenance-v2",
            template and template["revision"],
            *([template["orderDerived"]["fingerprint"]] if template and template.get("derivedOrder") else []),
            *([template["tableDerived"]["fingerprint"], template["tableDerived"].get("fieldMap", []), MAPPED_MISSING_POLICY] if template and template.get("derivedTable") else []),
            *([template["letterDerived"]["fingerprint"], template["letterDerived"]["logoRetained"], template["letterDerived"].get("brandRetained"), template["letterDerived"].get("companyName")] if template and template.get("derivedLayout") else []),
            *([job.id, job.doc["revision"]] if kind == "custom" and job else []),
            *([profile, profile_evidence, values] if profiled else []),
            *([mapped, [job.get(k) for k in ("Работы", "Участок", "Конструкция", "Материал", "Партия", "Опора")]] if template and template.get("derivedTable") and job else []),
            text,
            candidates,
            requirements,
            error,
            *([shared_context] if shared_context else []),
            *([suggestions, bool(order.get('partial'))] if suggestions else []),
            *([mapped_suggestions] if mapped_suggestions else []),
            *([participant_values] if participant_values else []),
            *([mapped_plan_values] if mapped_plan_values else []),
            *([order["autoDraft"]] if kind == "correspondence" and order.get("autoDraft") else []),
            *([recipient,template["letterDerived"].get("brandIdentity"),template["letterDerived"].get("layoutVersion")]
              if kind=="correspondence" and template and template.get("derivedLayout") else [recipient] if recipient else []),
            *([executive] if executive else []),
            *([class_selection] if class_selection else []),
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    basis = sha256(signature.encode()).hexdigest()
    artifact = order.get("artifact") or {}
    if artifact.get("basis") != basis:
        artifact = {}
    blocked = bool(error or graph.blocked)
    if blocked or order.get("paused"):
        artifact = {}
    displayed = {**fields, **{key: {"value": value["value"]}
                               for key, value in mapped_suggestions.items() if value.get("inCell")}}
    displayed.update({k: {'value': v["value"]} for k, v in participant_values.get('slots', {}).items()})
    if kind=="correspondence" and template and template.get("derivedLayout"):
        displayed = {k:(v or {"value":""}) for k,v in displayed.items()}
    if recipient.get("provisional") and not fields.get("Адресат"):
        displayed["Адресат"]={"value":letter_addressee.word_value(recipient["provisional"])}
    if executive.get("provisional", {}).get("inCell") and not fields.get("Подписант"):
        displayed["Подписант"]={"value":executive["provisional"]["value"]}
    displayed.update({k: {'value': v["value"]} for k, v in mapped_plan_values.get('slots', {}).items()})
    # Even a legacy partial/builtin preview uses empty missing fields.
    # Pending source values remain separately attributed in its advisory
    # registry and, when enabled, the verified Word appendix.
    chat_fields=draft_chat.field_entries(physical_keys,fields,displayed,
                    template["tableDerived"].get("fieldMap",[]) if template and template.get("derivedTable") else [],manual_applied)
    if kind=="correspondence" and fields.get("Текст письма") and order.get("correspondenceText"):
        for entry in chat_fields:
            if entry["key"]=="Текст письма":
                entry["manual"]=True
    body = error if shared_invalid else fill(text, displayed, blank_missing=True)
    if not body:
        body = error
    return {
        **{k:v for k,v in order.items() if k not in {"letterRequisiteProof","letterRequisiteAttempt","executionJournalProof"}},
        **({"autoDraft": {**order["autoDraft"], "provenance": letter_drafting.provenance(order["autoDraft"])}}
           if kind == "correspondence" and order.get("autoDraft") and not auto_invalid else {}),
        **({"correspondenceText": "", "autoDraft": None, "autoDraftInvalid": True} if auto_invalid else {}),
        "artifact": artifact,
        "basis": basis,
        "pending": pending,
        "provisionalSuggestions": suggestions,
        "mappedProvisionalSuggestions": mapped_suggestions,
        "mappedParticipants": participant_values,
        "letterAddressee": recipient,
        "letterExecutive": executive,
        "mappedPlan": mapped_plan_values,
        "letterFormSelection": class_selection or {},
        "body": body,
        "title": title,
        "fields": fields,
        "requirements": requirements,
        "values": values,
        "records": groups,
        "activeRecord": job.id if job else "",
        "profilePurpose": profile["purpose"] if profile else None,
        "linkEvidence": recipient.get("evidence",[])+executive.get("evidence",[]) if kind=="correspondence" else profile_evidence
        if profiled
        else (
            [
                f
                for k in (
                    "Работы",
                    "Участок",
                    "Конструкция",
                    "Материал",
                    "Партия",
                    "Опора",
                )
                for f in job.get(k)
            ]
            if kind == "custom" and job and (
                not layout_only or mapped_job
                or any(v["key"] in mapped_fields.WORK for v in mapped_suggestions.values())
            )
            else []
        ),
        "activeTemplate": template_id,
        "layoutOnly": layout_only or typed_layout,
        "formFieldMap": template["tableDerived"].get("fieldMap", []) if template and template.get("derivedTable") else [],
        "activeBlock": graph.site,
        "activeCompany": graph.company,
        "authorityOptions": [
            dict(
                id=decisions.mandate(r),
                doc=r.doc["id"],
                name=r.doc["name"],
                permit=r.one("Приказ"),
                person=r.one("ФИО") or r.one("Подписант"),
                position=r.one("Должность"),
            )
            for r in permits
        ],
        "activeAuthority": decisions.mandate(authorities[0])
        if len(authorities) == 1
        else "",
        "preferences": {}
        if kind == "correspondence"
        else decisions.context(p, kind, graph.site, graph.company),
        "templates": options,
        "warnings": warning,
        "conflicts": candidates,
        "missing": missing,
        "chatFields": chat_fields,
        "chatBinding": chat_binding,
        "blankFields": [e for e in chat_fields if not e["filled"]],
        "manualInput": bool(manual_applied),
        "blocked": blocked,
        "stage": (
            "paused"
            if order.get("paused")
            else "blocked"
            if blocked
            else "verified"
            if artifact
            else "failed"
            if order.get("failure")
            else "review"
        ),
        "plan": [
            PLAN[0] + " · " + ("уточнить область" if graph.blocked else "проверено"),
            PLAN[1] + f" · источников {len(graph.docs)}, пробелов {len(missing)}",
            PLAN[2]
            + " · "
            + (
                template["name"]
                if template
                else (
                    "встроенный образец" if template_id == "builtin" else "нужен выбор"
                )
            ),
            PLAN[3]
            + " · "
            + (
                "пауза"
                if order.get("paused")
                else "выполнено"
                if artifact
                else "нужна проверка"
            ),
        ],
    }


def save_order(p, order, key=None):
    require(
        all(k in KEYS and len(v) < 100 for k, v in order.selections.items()),
        "Недопустимый выбор",
    )
    data = order.model_dump()
    require(
        order.type == "correspondence"
        or not order.correspondenceText
        and not order.templateRevision,
        "Текст письма допустим только для произвольной корреспонденции.",
    )
    if order.type == "correspondence":
        data["correspondenceText"] = correspondence.text(order.correspondenceText)
        require(
            not order.authority and not order.record and not order.selections,
            "В произвольном письме не выбираются подпись, запись или спорное значение.",
        )
    if key:
        saved = find(p["drafts"], key)
        require(not saved.get("paused"), "Сначала возобновите поручение", 409)
        require(saved["type"] == order.type, "Нельзя заменить вид поручения")
        # Legacy/minimal edit requests may omit the scope fields. Absence
        # means retain the current bound scope; an explicitly supplied
        # different scope still clears selections and text as before.
        if "block" not in order.model_fields_set:
            data["block"] = saved["block"]
        if "organization" not in order.model_fields_set:
            data["organization"] = saved.get("organization", "")
        if (
            order.type == "correspondence"
            and saved.get("template") == order.template
            and not order.templateRevision
        ):
            data["templateRevision"] = saved.get("templateRevision", "")
        if (data["block"], data["organization"]) != (
            saved["block"],
            saved.get("organization", ""),
        ):
            data.update(
                partial=False, selections={}, record="", template="", authority=""
            )
            if order.type == "correspondence":
                data.update(correspondenceText="", templateRevision="")
            saved.pop("awaiting", None)
            saved.setdefault("events", []).append(
                dict(
                    time=now(),
                    action="Смена области",
                    detail="Выбор формы, полей и разрешение пропусков сброшены.",
                )
            )
        if order.type == "correspondence" and saved.get("autoDraft"):
            # User may edit the text. Keep quoted-source provenance until
            # they explicitly clear the whole body (or change project scope).
            if not data["correspondenceText"]:
                saved.pop("autoDraft", None)
            elif data["correspondenceText"] != saved.get("correspondenceText"):
                saved["autoDraft"] = dict(
                    saved["autoDraft"],
                    textDigest=letter_drafting.digest(data["correspondenceText"]),
                    edited=True,
                    omittedTerms=[],
                )
        if any(data.get(k)!=saved.get(k) for k in ("query","template","block","organization","record")):
            saved.pop("manualFields",None);saved.pop("manualBinding",None)
        saved.update(data)
        for scope_key in list(saved.get("detachedScope",{})):
            if data.get(scope_key):
                saved["detachedScope"].pop(scope_key,None)
        if not saved.get("detachedScope"):
            saved.pop("detachedScope",None)
        if order.type=="custom" and order_sample.wants(order.query) and not saved.get("orderDate"):
            saved["orderDate"]=order_sample.creation_date(saved)
        if order.type=="correspondence" and not saved.get("letterDate"):
            from datetime import date
            saved["letterDate"]=date.today().strftime("%d.%m.%Y")
    else:
        require(len(p["drafts"]) < 100, "Лимит — 100 черновиков на проект")
        saved = dict(**data, id=uid(), created=now(), events=[])
        if order.type == "correspondence":
            from datetime import date
            saved["letterDate"]=date.today().strftime("%d.%m.%Y")
        if order.type != "correspondence":
            decisions.apply(p, saved)
        if order.type=="custom" and order_sample.wants(order.query):
            saved["orderDate"]=order_sample.creation_date(saved)
        p["drafts"].insert(0, saved)
    p["activeTask"] = saved["id"]
    return saved


def specification(p):
    """Aggregate reviewed row values, never stale extraction suggestions."""
    from .documents import MANUAL_REFERENCE, is_original_fact, series
    from .extraction import quantity
    from collections import Counter

    grouped = {}
    # A second unchanged copy is not a second quantity. Non-current design
    # revisions with the same series and no explicit replacement remain
    # ambiguous; never sum them as independent material schedules.
    docs = [
        d for d in confirmed(p)
        if d.get("scope") == "project" and d.get("kind") in {"estimate", "design"}
        and d.get("items") and current_document(p["id"], d)
    ]
    series_count = Counter(series(p, d) for d in docs)
    visited = set()
    for d in docs:
        if series_count[series(p, d)] != 1:
            continue
        fields_by_ref = {}
        for i, fact in enumerate(d["facts"]):
            if fact["key"] in {"Работы", "Единица", "Объём"}:
                fields_by_ref.setdefault(fact["ref"], {}).setdefault(fact["key"], []).append((i, fact))
        for row in d["items"]:
            identity = (d.get("digest", d["id"]), row["ref"])
            if identity in visited:
                continue
            visited.add(identity)
            fields = fields_by_ref.get(row["ref"], {})
            accepted = {}
            source_facts = []
            for k in ("Работы", "Единица", "Объём"):
                entries = fields.get(k, [])
                if not entries or any(f["state"] != "confirmed" for _, f in entries):
                    break
                values = {f["value"].strip() for _, f in entries}
                if len(values) != 1:
                    break
                accepted[k] = next(iter(values))
                source_facts.extend(entries)
            if len(accepted) != 3:
                continue
            name, unit = accepted["Работы"], accepted["Единица"]
            qty = quantity(accepted["Объём"])
            if not name or not unit or not qty:
                continue
            key = (" ".join(name.casefold().split()), unit.strip(), d["kind"])
            item = grouped.setdefault(
                key, dict(name=name, unit=unit, qty=Decimal(0), sources=[])
            )
            item["qty"] += Decimal(qty)
            corrected = any(not is_original_fact(d, i, f) for i, f in source_facts)
            loc = row["ref"] + (MANUAL_REFERENCE if corrected else "")
            item["sources"].append(dict(**ref(d, loc), qty=qty))
    collisions = Counter(key[:2] for key in grouped)
    basis = {"estimate":"смета", "design":"рабочая документация"}
    return [
        {**v, "name": v["name"] + (" · " + basis[key[2]] if collisions[key[:2]] > 1 else ""),
         "qty": format(v["qty"], "f")}
        for key,v in grouped.items()
    ]


def spreadsheet(p):
    book = Workbook()
    sheet = book.active
    sheet.title = "Спецификация"
    detail = book.create_sheet("Источники")
    sheet.append(["Наименование", "Ед. изм.", "Количество"])
    detail.append(["Наименование", "Ед. изм.", "Количество", "Документ", "Источник"])
    rows = specification(p)
    require(rows, "Нет подтверждённых позиций")
    for row in rows:
        sheet.append([row["name"], row["unit"], Decimal(row["qty"])])
        for s in row["sources"]:
            detail.append(
                [row["name"], row["unit"], Decimal(s["qty"]), s["name"], s["ref"]]
            )
    for page in book:
        for row in page.rows:
            for c in row:
                if isinstance(c.value, str):
                    c.data_type = "s"
                if c.row == 1:
                    c.font = Font(color="FFFFFF", bold=True)
                    c.fill = PatternFill("solid", fgColor="2563EB")
        page.freeze_panes = "A2"
        for col, w in zip("ABCDE", [52, 15, 18, 48, 40]):
            page.column_dimensions[col].width = w
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
