"""Project-local evidence graph. Only facts admitted here may enter a result."""

import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from threading import Lock

from .documents import (
    FORMS,
    PDF_UNBOUND_GROUP,
    SITES,
    confirmed,
    design_cover,
    fact_reference,
    is_original_fact,
)
from .projects import require


def norm(s):
    return " ".join(s.casefold().replace("ё", "е").split())


def mentioned(name, query):
    return bool(re.search(r"(?<!\w)" + re.escape(norm(name)) + r"(?!\w)", norm(query)))


@dataclass(frozen=True)
class ScopeReference:
    sites: frozenset[str]
    companies: frozenset[str]
    unknown: bool
    unknown_site: bool = False

    def matches(self, task):
        return (
            not self.unknown
            and (not self.sites or self.sites == {task.get("block")})
            and (not self.companies or self.companies == {task.get("organization")})
        )


def referenced_scope(blocks, query):
    """Check explicit names before inheriting an active task's identifiers."""
    sites = {b["id"]: b["name"] for b in blocks if b["type"] in SITES}
    companies = {
        b["id"]: b["name"]
        for b in blocks
        if b["type"] == "organization" and b["kind"] == "Генподрядчик"
    }
    text = norm(query)

    def unknown(marker, names):
        for m in re.finditer(r"\b(?:" + marker + r")\s+(?![?.,]|по\b)(?=\S)", text):
            target = text[m.end() :].lstrip('«"„')
            if not any(re.match(re.escape(norm(n)) + r"(?!\w)", target) for n in names):
                return True
        return False

    unknown_site = unknown("по объекту|на объекте", sites.values())
    return ScopeReference(
        frozenset(k for k, name in sites.items() if mentioned(name, text)),
        frozenset(k for k, name in companies.items() if mentioned(name, text)),
        unknown_site or unknown(
            "от генподрядчика|для генподрядчика|у генподрядчика", companies.values()
        ),
        unknown_site,
    )


def ref(d, loc):
    return dict(
        doc=d["id"],
        name=d["name"],
        ref=loc,
        version=d["version"],
        revision=d["revision"],
        scope=d["scope"],
        kind=d["kind"],
        **(
            {
                k: d[k]
                for k in (
                    "shared",
                    "libraryRevision",
                    "sourceProject",
                    "sourceDoc",
                    "sourceRevision",
                )
            }
            if d.get("shared")
            else {}
        ),
    )


def parse_date(value):
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            parsed = datetime.strptime(value, fmt).date()
            if parsed.year >= 1900:
                return parsed
        except ValueError:
            pass
    return None


def acceptable(value):
    return not re.search(
        r"(?i)\b(?:0001[-./]01[-./]01|01[./]01[./]0001|00[.]00[.]0000|none|null|undefined)\b|\{\{|\[\[",
        value,
    )


@dataclass
class Record:
    doc: dict
    group: str
    facts: dict[str, list[dict]]

    @property
    def id(self):
        return self.doc["id"] + ":" + self.group

    def get(self, key):
        return self.facts.get(key, [])

    def one(self, key):
        vals = {f["value"] for f in self.get(key)}
        return next(iter(vals)) if len(vals) == 1 else ""

    def valid(self, *, explicit=False):
        # An ambiguous date, condition or withdrawal never implies permission.
        if any(
            f["key"] in {"Статус", "Действует с", "Действует до"}
            and f["state"] != "confirmed"
            and f.get("group", "") in ("", self.group)
            for f in self.doc["facts"]
        ):
            return False
        if len(self.get("Статус")) > 1:
            return False
        state = norm(self.one("Статус"))
        if (state or explicit) and state not in (
            "действует",
            "действующий",
            "действующая",
            "в силе",
            "вступило в силу",
            "утверждено",
        ):
            return False
        for k in ("Действует с", "Действует до"):
            if self.get(k):
                v = parse_date(self.one(k))
                if not v or (
                    v > date.today() if k == "Действует с" else v < date.today()
                ):
                    return False
        return True


_index = OrderedDict()
_index_lock = Lock()


def indexed_records(pid, d):
    key = (pid, d["id"], d["revision"], d["scope"], d["kind"], tuple(d["blocks"]))
    with _index_lock:
        data = _index.get(key)
        if data is not None:
            _index.move_to_end(key)
    if data is None:
        data = [(row.group, row.facts) for row in records(d)]
        if sum(len(row) for _, row in data) <= 500:
            with _index_lock:
                _index[key] = data
                while len(_index) > 160:
                    _index.popitem(last=False)
    return [Record(d, group, facts) for group, facts in data]


def records(d):
    rows = {}
    for i, f in enumerate(d["facts"]):
        if f["state"] != "confirmed":
            continue
        k, v = f["key"], f["value"].strip()
        group = f.get("group", "")
        if group.startswith(PDF_UNBOUND_GROUP):
            # A reviewed value remains visible in the document, but no unique
            # physical-page anchor supports its use as a typed work record.
            continue
        # Keep invalid bounds for the validity check, never substitute them.
        if not acceptable(v) and k not in ("Действует с", "Действует до"):
            continue
        fact = dict(
            **ref(d, fact_reference(d, i, f)),
            key=k,
            blocks=d["blocks"],
            received=d.get("added"),
            id=f"{d['revision']}:{i}",
            record="",
            value=v,
            confirmed=d.get("checked"),
            effective="confirmed",
            original=is_original_fact(d, i, f),
            confidence="low"
            if f["ref"] in d["uncertain"]
            else ("ocr" if d["ocr"] else "text"),
        )
        rows.setdefault(group, {}).setdefault(k, []).append(fact)
    for group, fields in rows.items():
        if not group and len(rows) > 1 and "Сумма" not in fields:
            continue
        common = rows.get("", {})
        if group and "Работы" in fields:
            # The contract total is not a work item's price.
            common = {
                k: v
                for k, v in common.items()
                if k not in {"Сумма", "Объём", "Единица", "Фундамент", "Конструкция"}
            }
        row = Record(d, group, {**common, **fields})
        bounds = {
            label: row.one(key)
            for label, key in (
                ("validFrom", "Действует с"),
                ("validTo", "Действует до"),
            )
            if parse_date(row.one(key))
        }
        if bounds:
            # Common fields may belong to several records with different terms.
            row.facts = {
                k: [dict(fact, **bounds) for fact in values]
                for k, values in row.facts.items()
            }
        yield row


def current_document(pid, doc):
    """A raw excerpt has no reliable row context. Suppress mixed-validity files."""
    bounds = {"Действует с", "Действует до", "Статус"}
    flags = [f for f in doc["facts"] if f["key"] in bounds]
    if not flags:
        return True
    rows = indexed_records(pid, doc)
    return (
        bool(rows)
        and all(f["state"] == "confirmed" for f in flags)
        and all(r.valid() for r in rows)
    )


def unique(opts):
    return opts[0] if opts and len({norm(x["value"]) for x in opts}) == 1 else None


def work_match(work, query):
    # Match activity and construction member together. Do not allow another slab or location.
    def roots(text):
        return {
            w[:5]
            for w in re.findall(r"[а-яa-z]{4,}", norm(text))
            if not w.startswith(
                (
                    "аоср",
                    "номер",
                    "работ",
                    "оформ",
                    "подгот",
                    "соста",
                    "сдела",
                    "строит",
                    "объект",
                    "скрыт",
                    "налич",
                    "докум",
                    "сведен",
                    "освиде",
                    "загру",
                    "имеющ",
                    "созда",
                    "данны",
                    "проект",
                    "нужен",
                    "нужно",
                    "матер",
                    "завер",
                    "выпол",
                    "акт",
                    "прос",
                    "приш",
                    "данн",
                    "прове",
                )
            )
        }

    from .quantities import member

    if member(query) and member(query) != member(work):
        return False
    focus = re.split(
        r"\b(?:по объекту|на объекте|на участке|по имеющимся|по загруженным|из того)\b",
        norm(query),
    )[0]
    if re.search(r"\bна\s+", norm(query)) and not re.search(
        r"\bна (?:объекте|участке)", norm(query)
    ):
        focus = norm(query).split(" на ", 1)[-1].split(" по ")[0]
    wanted = roots(focus)
    actual = roots(work)
    return not wanted or wanted <= actual


class Evidence:
    """One owner-authorized snapshot, indexed by block, source kind and record."""

    def __init__(self, p, query="", block="", organization=""):
        self.p = p
        self.query = query
        self.blocks = {b["id"]: b for b in p["blocks"]}
        sites = {k for k, b in self.blocks.items() if b["type"] in SITES}
        companies = {
            k
            for k, b in self.blocks.items()
            if b["type"] == "organization" and b["kind"] == "Генподрядчик"
        }
        self.issues = []
        self.conflicts = []
        self.pending = []
        self.excluded = []
        self.docs = []
        self.by_kind = {}

        def resolve(pool, key, label):
            require(not key or key in pool, label + " не найден")
            if key:
                return key
            choices = [k for k in pool if mentioned(self.blocks[k]["name"], query)]
            if len(choices) == 1:
                return choices[0]
            if len(pool) == 1:
                return next(iter(pool))
            if len(pool) > 1:
                self.issues.append(label + " не выбран")
            return ""

        self.site = resolve(sites, block, "Объект")
        # A typed, direct edge can narrow the context. It grants no permission
        # and supplies neither a legal name nor a signatory on its own.
        associated = set()
        for edge in p["links"]:
            endpoints = {edge["from"], edge["to"]}
            if self.site in endpoints and norm(edge["relation"]) in {
                "генподряд",
                "генподрядчик",
            }:
                associated.update(companies & endpoints)
        self.company = resolve(
            companies if organization else (associated or companies),
            organization,
            "Генподрядчик",
        )
        if organization and associated and organization not in associated:
            self.issues.append("Выбранная организация больше не связана с объектом")
        if (
            associated
            and any(
                mentioned(self.blocks[k]["name"], query) for k in companies - associated
            )
            and not any(mentioned(self.blocks[k]["name"], query) for k in associated)
        ):
            self.issues.append("Указанный генподрядчик не связан с объектом")
        self.blocked = bool(self.issues)
        scope = referenced_scope(p["blocks"], query)
        if (not block and scope.unknown) or (
            block and (scope.unknown_site or scope.sites and scope.sites != {block})
        ):
            # Selecting a card cannot silently replace a different object
            # explicitly named in the order. Keep all factual fields blocked
            # until the query and selected site describe the same context.
            self.blocked = True
            self.issues.append("Объект в поручении и выбранная карточка не совпадают либо название неизвестно")
        approved = {d["id"] for d in confirmed(p)}
        for d in p["docs"]:
            attached = set(d["blocks"])
            here = attached & sites
            owners = attached & companies
            if here and here != {self.site}:
                continue
            if owners and owners != {self.company}:
                continue
            if (
                len(companies) > 1
                and not owners
                and (
                    d["kind"]
                    in {"card", "authority", "contract", "amendment", "other", "record"}
                    or d["kind"] in FORMS
                    and d["scope"] != "knowledge"
                )
            ):
                self.excluded.append(d)
                continue
            if d["scope"] == "organization" and len(companies) > 1 and not owners:
                continue
            if (
                not here
                and len(sites) > 1
                and d["scope"] == "project"
                and d["kind"] not in FORMS
            ):
                self.excluded.append(d)
                continue
            if d["status"] == "review":
                self.pending.append(d)
                continue
            if d["id"] not in approved or self.blocked:
                continue
            doc_sites = [
                f["value"]
                for f in d["facts"]
                if f["state"] == "confirmed" and f["key"] == "Объект"
            ]
            if (
                self.site
                and doc_sites
                and any(
                    not mentioned(self.blocks[self.site]["name"], value)
                    for value in doc_sites
                )
            ):
                self.excluded.append(d)
                self.conflicts.append("Уточните объект документа · " + d["name"])
                continue
            self.docs.append(d)
            if d["kind"] in FORMS | {"archive"}:
                continue
            for row in indexed_records(p["id"], d):
                self.by_kind.setdefault(d["kind"], []).append(row)
        self.contracts = [
            r for r in self.rows("contract") if r.doc["scope"] == "project" and r.one("Договор") and r.valid() and not design_cover(r.doc)
        ]
        self.contract_ids = {r.one("Договор") for r in self.contracts}
        if len(self.contract_ids) > 1:
            wanted = [n for n in self.contract_ids if mentioned(n, query)]
            if len(wanted) == 1:
                self.contracts = [
                    r for r in self.contracts if r.one("Договор") == wanted[0]
                ]
                self.contract_ids = set(wanted)
            else:
                self.conflicts.append(
                    "Несколько договоров. Уточните номер в поручении."
                )
        if len(self.contracts) > 1 and len(self.contract_ids) == 1:
            clients = {
                norm(f["value"]) for r in self.contracts for f in r.get("Заказчик")
            }
            if len(clients) > 1:
                self.conflicts.append(
                    "Номер договора совпадает у разных заказчиков. Уточните стороны."
                )
                self.contract_ids = set()
                self.blocked = True
        self.amendments = [
            r for r in self.rows("amendment") if r.doc["scope"] == "project" and r.one("Договор") in self.contract_ids
        ]
        if self.excluded:
            self.issues.append("Есть документы без привязки к объекту")
        if self.pending or any(d["warnings"] for d in self.docs):
            self.issues.append(
                "Архив проверен частично. Ненайденные сведения могут быть в других источниках."
            )

    def rows(self, *kinds):
        return [r for k in kinds for r in self.by_kind.get(k, [])]

    def contractual(self, key):
        if len(self.contract_ids) != 1:
            return []
        if key in {"Период", "Аванс", "Новый срок"}:
            for doc in self.pending:
                if doc["kind"] != "amendment" or doc["scope"] != "project":
                    continue
                numbers = {f["value"] for f in doc["facts"] if f["key"] == "Договор"}
                if not numbers or numbers & self.contract_ids:
                    self.conflicts.append(
                        "Сначала проверьте возможное изменение договора · "
                        + doc["name"]
                    )
                    return []
        clauses = [r for r in self.amendments if r.get(key)]
        if clauses:
            if any(not r.valid(explicit=True) for r in clauses):
                self.conflicts.append(
                    "Уточните применимость соглашения для поля «" + key + "»"
                )
                return []
            return [f for r in clauses for f in r.get(key)]
        return [f for r in self.contracts for f in r.get(key)]

    def authority(self, kind, role="Генподрядчик", *, own_only=False):
        allowed = []
        if kind == "custom":
            # No reviewed mandate vocabulary for an arbitrary uploaded document.
            return []
        if self.blocked or len(self.contract_ids) > 1:
            return allowed
        for r in self.rows("authority"):
            if r.doc["scope"] not in {"project", "organization"}:
                continue
            mandate = norm(r.one("Полномочия"))
            if any(
                f["key"] in ("Действует до", "Действует с", "Статус")
                and f["state"] != "confirmed"
                for f in r.doc["facts"]
            ):
                continue
            if not r.one("Приказ") or not r.valid() or not mandate:
                continue
            if re.search(r"\bне\b|запре|отмен|без прав|исключ|отозв", mandate):
                continue
            action = {
                "offer": r"коммерческ\w* предложени|\bкп\b",
                "aosr": r"\bаоср\b|скрытых работ",
                "act": r"монтаж\w* опор",
            }.get(kind, r"пис(?:ьм|ем)")
            if not re.search(action, mandate):
                continue
            parties = {
                k
                for k in (
                    "Генподрядчик",
                    "Заказчик",
                    "Технический заказчик",
                    "Застройщик",
                    "Подрядчик",
                    "Субподрядчик",
                    "Поставщик",
                    "Проектировщик",
                    "Технадзор",
                )
                if r.get(k)
            }
            if parties and parties != {role}:
                continue
            cards = [
                b
                for b in self.blocks.values()
                if b["type"] == "organization"
                and b["kind"] == role
                and b["id"] in r.doc["blocks"]
            ]
            if (
                not parties
                and len(
                    [
                        b
                        for b in self.blocks.values()
                        if b["type"] == "organization" and b["id"] in r.doc["blocks"]
                    ]
                )
                != 1
            ):
                continue
            if len(cards) > 1 or (not cards and not parties):
                continue
            company = r.one(role)
            if parties and not company:
                continue
            if own_only:
                own = self.blocks.get(self.p.get("own"))
                attached_participants = {b["id"] for b in self.blocks.values()
                                         if b["type"] == "organization" and b["id"] in r.doc["blocks"]}
                if (not own or own["kind"] != role
                        or attached_participants and attached_participants != {own["id"]}
                        or company and norm(company) != norm(own["name"])
                        or not attached_participants and not company):
                    continue
            if cards and company and norm(company) != norm(cards[0]["name"]):
                continue
            if (
                role == "Генподрядчик"
                and self.company
                and company
                and norm(company) != norm(self.blocks[self.company]["name"])
            ):
                continue
            names = {norm(f["value"]) for f in self.contractual(role)}
            if names and names != {norm(company or cards[0]["name"])}:
                continue
            if len(r.get("ФИО") + r.get("Подписант")) != 1:
                continue
            allowed.append(r)
        return allowed

    def participants(self, key):
        from . import block_register
        registered = block_register.participant(self, key)
        original = self._document_participants(key)
        # Keep competing evidence visible, so uniqueness checks cannot silently
        # select a conflicting legal identity. Prefer a confirmed register only
        # where source evidence is absent or agrees exactly.
        if registered:
            from .party_names import equal_identity
            agrees = (lambda a,b: norm(a)==norm(b)) if key=='Объект' else equal_identity
            if original and any(not agrees(f['value'],registered[0]['value']) for f in original):
                return original + registered
            return registered
        return original

    def _document_participants(self, key):
        if len(self.contract_ids) > 1:
            return []
        if key == "Субподрядчик":
            owners = {norm(f["value"]) for f in self.contractual("Генподрядчик")}
            return self.contractual(key) or [
                f
                for row in self.rows("subcontract")
                if row.doc["scope"] == "project"
                and row.valid()
                and row.one("Договор")
                and (not owners or norm(row.one("Генподрядчик")) in owners)
                for f in row.get(key)
            ]
        values = self.contractual(key)
        if (
            values
            or any(r.get(key) for r in self.amendments)
            or (
                key in {"Период", "Новый срок"}
                and any(d["kind"] == "amendment" and d["scope"] == "project" for d in self.pending)
            )
        ):
            return values
        rows = self.rows("other", "record", "card") + [
            r for r in self.rows("contract") if not r.get("Договор") and r.valid()
        ]
        return [f for r in rows if r.valid()
                and (r.doc["scope"] == "project" or (r.doc["scope"] == "organization" and r.doc["kind"] == "card"))
                for f in r.get(key)]

    def jobs(self, kind):
        support = re.search(
            r"опор[аыуюе]?\s*(?:№|номер|#)?\s*(\d+[а-яa-z-]*)", norm(self.query)
        )
        from .quantities import row_name

        jobs = []
        query = re.sub(r"(?i)^.*?(?:завершили|закончили)\s+", "", self.query)
        if self.site:
            query = re.sub(
                re.escape(self.blocks[self.site]["name"]), "", query, flags=re.I
            )
        area = re.search(r"(?i)на участке\s+([^,.;]+)", query)
        for r in self.rows("journal"):
            if r.doc["scope"] != "project" or not r.valid() or not r.one("Работы"):
                continue
            if kind == "act":
                if not r.one("Опора") or not re.search("опор", norm(r.one("Работы"))):
                    continue
                if support and norm(r.one("Опора")).strip("№ ") != support[1]:
                    continue
            elif area and norm(r.one("Участок")) != norm(area[1]):
                continue
            elif not work_match(row_name(r), query):
                continue
            jobs.append(r)
        return jobs

    def requirements(self, job):
        """Only confirmed requirements that match the activity, member and area."""
        items = []
        for row in self.rows("standard"):
            if row.doc["scope"] not in {"knowledge", "project"} or not row.valid():
                continue
            if any(
                row.get(k)
                and (not job or not row.one(k) or norm(row.one(k)) != norm(job.one(k)))
                for k in (
                    "Работы",
                    "Участок",
                    "Конструкция",
                    "Материал",
                    "Партия",
                    "Опора",
                )
            ):
                continue
            items.extend(row.get("Требуется"))
        return items

    def job_links(self, job, kind):
        related = {}
        if not job:
            return related
        for k in (
            "Опора",
            "Дата работ",
            "Работы",
            "Материал",
            "Оси",
            "Отметка",
            "Партия",
            "Участок",
            "Конструкция",
        ):
            related[k] = [
                dict(f, record=job.id)
                for f in job.get(k)
                if k != "Дата работ" or parse_date(f["value"])
            ]
        batch, material = job.one("Партия"), job.one("Материал")
        if batch and material:
            related["Сертификат"] = [
                v
                for r in self.rows("certificate")
                if (r.doc["scope"] == "project" or (
                    r.doc["scope"] == "organization" and bool(self.company) and self.company in r.doc["blocks"]
                )) and r.valid()
                and all(
                    not r.get(k) or (r.one(k) and norm(r.one(k)) == norm(job.one(k)))
                    for k in ("Работы", "Конструкция", "Участок", "Опора")
                )
                and r.one("Партия") == batch
                and norm(r.one("Материал")) == norm(material)
                for v in r.get("Сертификат")
            ]
        for k, source in [
            ("Чертёж", "design"),
            ("Исполнительная схема", "scheme"),
            ("Протокол", "protocol"),
        ]:
            for r in self.rows(source):
                if r.doc["scope"] != "project":
                    continue
                from .quantities import member, row_name

                if member(row_name(job)) != member(row_name(r)):
                    continue
                if not r.valid() or norm(r.one("Работы")) != norm(job.one("Работы")):
                    continue
                if any(
                    r.get(loc)
                    and (not r.one(loc) or norm(r.one(loc)) != norm(job.one(loc)))
                    for loc in ("Участок", "Конструкция", "Опора", "Партия")
                ):
                    continue
                if (
                    source != "design"
                    and r.get("Материал")
                    and (not material or norm(material) != norm(r.one("Материал")))
                ):
                    continue
                related.setdefault(k, []).extend(r.get(k))
                if k == "Чертёж":
                    if (
                        material
                        and r.one("Материал")
                        and norm(material) != norm(r.one("Материал"))
                    ):
                        self.conflicts.append(
                            "Материал по проекту "
                            + r.one("Материал")
                            + " отличается от журнала "
                            + material
                            + " · "
                            + r.doc["name"]
                        )
                    for tag in ("Редакция", "Лист"):
                        related.setdefault(tag, []).extend(r.get(tag))
        return related
