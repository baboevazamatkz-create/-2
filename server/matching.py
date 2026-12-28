"""Conservative local matching for reviewed Word headings and journal records."""

import re

from .evidence import norm
from .extraction import ALIASES
from .forms import SLOT

CREATE = re.compile(
    r"\b(?:заполн|состав|оформ|сформир|подготов|сдела|созда|собер|сгенерир|напиш)\w*\b"
)
WORD = re.compile(r"[^\W_]+(?:[-‑–./][^\W_]+)*")
JOB_FIELDS = {
    "Работы",
    "Материал",
    "Партия",
    "Сертификат",
    "Требуется",
    "Протокол",
    "Чертёж",
    "Редакция",
    "Лист",
    "Исполнительная схема",
    "Дата работ",
    "Конструкция",
    "Участок",
    "Оси",
    "Отметка",
    "Опора",
    "Объём",
    "Единица",
}


def terms(text):
    """Keep identifiers intact. Only fold common inflections of Russian words."""
    result = set()
    for word in WORD.findall(norm(text)):
        if any(c.isdigit() for c in word):
            result.add(word.replace("‑", "-").replace("–", "-"))
        elif len(word) >= 3:
            result.add(
                re.sub(
                    r"(?<=...)(?:ями|ами|ого|ому|ую|ая|ой|ые|ых|ов|ам|ом|ах|ия|ие|ии|ию|[аяыеиуо])$",
                    "",
                    word,
                )
            )
    return result


def heading(doc):
    # Use the original Word content, never the filename, OCR or an extracted value.
    for line in doc.get("layout", []):
        if line["ref"].startswith("Абзац"):
            title = SLOT.sub("", line["text"]).strip(" :№-")
            if title and len(title) <= 150 and ":" not in title:
                return title
    return ""


def title_score(doc, query):
    tokens = terms(heading(doc))
    # Match document title against the requested deliverable, not the
    # subject of the work. E.g. "отчёт о наряде" must not select "Наряд".
    # Apply the boundary only after the creation verb, with content before it.
    text = norm(query)
    requested = CREATE.search(text)
    if requested:
        tail = text[requested.end():].strip()
        purpose = re.split(r"\s+(?:для|по|на|согласно|в отношении|о|об)\s+", tail, maxsplit=1)[0]
        # Some headings themselves contain a purpose separator. Permit
        # the exact heading at the start, but never a title in the subject.
        if tokens and tokens <= terms(tail) and tokens <= terms(purpose):
            return len(tokens)
        title = norm(heading(doc))
        if title and re.match(re.escape(title) + r"(?!\w)", tail):
            return len(tokens)
        return 0
    return 0


def creation(query):
    text = norm(query)
    return CREATE.search(text) and not re.search(
        r"\b(?:не|кто|где|когда|как|како\w*)\b", text
    )


def work_terms(query):
    text = re.split(
        r"\b(?:по объекту|на объекте|по имеющимся|из того|с пропусками)\b", norm(query)
    )[0]
    return terms(CREATE.sub("", text)) - terms(
        "пожалуйста для нужен нужна нужно мне документ бланк черновик работы"
    )


def select_jobs(graph, wanted):
    from .quantities import row_name

    jobs = []
    for row in graph.rows("journal"):
        if row.doc["scope"] != "project" or not row.valid() or not row.one("Работы"):
            continue
        content = " ".join(
            [row_name(row), row.one("Участок"), row.one("Партия"), row.one("Опора")]
        )
        if wanted <= terms(content):
            jobs.append(row)
    return jobs


def form_jobs(graph, title):
    wanted = work_terms(graph.query) - terms(title)
    if graph.site:
        wanted -= terms(graph.blocks[graph.site]["name"])
    return select_jobs(graph, wanted)


def job_values(graph, job):
    links = graph.job_links(job, "custom")
    if job:
        links["Требуется"] = graph.requirements(job)
        for key in ("Объём", "Единица"):
            links[key] = job.get(key)
    return links


def linked_answer(graph):
    """Join requested fields via a single approved record, before ranking excerpts."""
    from .evidence import unique

    if not graph.rows("journal"):
        return None
    tokens = terms(graph.query)
    requested = {}
    for label, key in ALIASES.items():
        if (
            key in JOB_FIELDS - {"Работы"}
            and (words := terms(label))
            and words <= tokens
        ):
            requested.setdefault(key, set()).update(words)
    if not requested:
        return None
    wanted = work_terms(graph.query) - terms(
        "какой какая какие что когда при где покажи подскажи найди есть для номер"
    )
    wanted -= set.union(*requested.values())
    if not wanted:
        return None
    jobs = select_jobs(graph, wanted)
    if len(jobs) != 1:
        return "Уточните работу и участок. Нет однозначной записи журнала.", []
    job = jobs[0]
    links = job_values(graph, job)
    lines, sources = [], []
    for key in requested:
        options = links.get(key, [])
        fact = unique(options)
        if fact:
            lines.append(key + " — " + fact["value"])
            sources.append(fact)
        else:
            lines.append(
                key + (" — есть расхождения" if options else " — нет подтверждения")
            )
    if sources:
        sources.extend(job.get("Работы"))
        if "Сертификат" in requested:
            sources.extend(job.get("Материал") + job.get("Партия"))
    return "\n".join(lines), sources


def pending_layouts(graph):
    """Recognise a native own-organization blank draft layout, not evidence.

    This decision is derived again from current revision, placement and original
    slot coordinates on each assembly/download. It cannot confer grants,
    signatory rights, or confirmation of any field.
    """
    if graph.blocked or graph.conflicts or not creation(graph.query):
        return []
    own = graph.p.get("own")
    if not own or graph.company != own:
        return []
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    result = []
    for doc in graph.pending:
        slots = doc.get("slots") or []
        if (
            doc["status"] != "review"
            or doc.get("shared")
            or doc["id"] in replaced
            or doc["kind"] != "custom_form"
            or doc["scope"] != "organization"
            or not doc["name"].lower().endswith(".docx")
            or set(doc["blocks"]) != {own}
            or doc["facts"]
            or doc.get("formProfile")
            or len(slots) < 2
            or not title_score(doc, graph.query)
            or any(
                s.get("plainBody")
                or not s["key"]
                or s["key"] in {"Текст письма", "Текст предложения"}
                or not s["raw"].startswith(("{{", "[["))
                for s in slots
            )
        ):
            continue
        result.append(doc)
    return result
