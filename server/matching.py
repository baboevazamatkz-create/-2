"""Conservative local matching for reviewed Word headings and journal records."""

import re

from .evidence import norm
from .extraction import ALIASES
from .forms import SLOT

CREATE = re.compile(
    r"\b(?:заполн|состав|оформ|сформир|подготов|сдела|созда|собер|сгенерир)\w*\b"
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
    return len(tokens) if tokens and tokens <= terms(query) else 0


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
