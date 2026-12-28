"""Materialise and validate results inside the same SQLite transaction as the order."""

import io
import re
import sqlite3
import time
import zipfile
from hashlib import sha256

from docx import Document
from fastapi import HTTPException
from lxml.etree import XMLSyntaxError

from . import correspondence, form_profiles, forms, letter_sample, shared_library
from .evidence import acceptable, norm
from .extraction import ALIASES
from .orchestrator import LETTER_BODIES, OFFER, assemble
from .projects import find, now, require
from .word import TAG, builtin, fill


def event(order, action, detail, **meta):
    order["events"] = (
        order.get("events", [])
        + [dict(time=now(), action=action, detail=detail, **meta)]
    )[-60:]


def verify(data, draft, slots):
    Document(io.BytesIO(data))
    rows, _ = forms.inspect_word(data, ALIASES)
    text = norm(" ".join(l["text"] for l in rows))
    require(
        text and acceptable(text),
        "Незаполненные метки или недопустимые значения в файле",
        409,
    )
    kind = draft["type"]
    if kind == "aosr":
        require(
            (
                "освидетельствован" in text
                and "скрыт" in text
                or re.search(r"\bаоср\b", text)
            )
            and ("работ" in text or "аоср" in text)
            and "приказ о назначении" not in text,
            "Ожидался акт освидетельствования скрытых работ",
            409,
        )
        if slots:
            require(
                {"Объект", "Работы"} <= {s["key"] for s in slots},
                "На бланке АОСР нужны объект и работы",
                409,
            )
    if kind == "act":
        require("опор" in text and "монтаж" in text, "Проверьте вид акта", 409)
    if kind in ("letter", "delay"):
        require(
            not re.search(
                r"(^|\s)(приказ о назначении|акт освидетельствования|аоср\b)", text
            ),
            "Выбрана форма другого вида",
            409,
        )
        if kind == "delay":
            require(
                "перенос" in text and "приостанов" not in text,
                "Проверьте тему письма",
                409,
            )
        if kind == "letter" and draft["query"]:
            require("приостанов" in text, "Проверьте тему уведомления", 409)
    if kind == "offer":
        require(
            "коммерческ" in text
            and "предложени" in text
            and "акт освидетельствования" not in text,
            "Проверьте заголовок коммерческого предложения",
            409,
        )
        if slots:
            require(
                {"Работы", "Дополнительные работы", "Текст предложения", "Текст письма"}
                & {s["key"] for s in slots},
                "На бланке нужно место для работ или текста предложения",
                409,
            )
    expected = {s["key"] for s in slots} if slots else set(draft["fields"])
    if expected & {"Текст письма", "Текст предложения"} and kind != "correspondence":
        expected.update(TAG.findall(LETTER_BODIES[kind]))
    if kind == "correspondence":
        bodies = [s for s in slots if s["key"] == correspondence.BODY]
        require(
            len(bodies) == 1 and bodies[0]["part"] == "word/document.xml",
            "Бланк письма не имеет однозначного поля текста.",
            409,
        )
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            ps = list(forms.xml(z.read("word/document.xml")).iter(forms.W + "p"))
            paragraph = ps[bodies[0]["paragraph"] - 1]
            visible = "".join(
                n.text or "" if n.tag == forms.W + "t" else "\n"
                for n in paragraph.iter(forms.W + "t", forms.W + "br")
            )
        body = draft["fields"][correspondence.BODY]
        require(
            body and body["doc"] == "request" and body["value"] in visible,
            "Не подтверждена точная вставка текста пользователя.",
            409,
        )
        expected.discard(correspondence.BODY)
    for k, v in draft["fields"].items():
        if v and k in expected:
            require(
                v["doc"] and v["ref"] and norm(v["value"]) in text,
                "Не подтверждена подстановка поля «" + k + "»",
                409,
            )


def render(con, p, draft):
    selected = draft["activeTemplate"]
    slots = []
    if selected == "builtin":
        data = builtin(draft["body"])
    else:
        source = find(p["docs"], selected)
        raw = shared_library.source_bytes(con, p, source)
        if draft["type"] == "correspondence" and source.get("letterDerived"):
            meta = source["letterDerived"]
            derived = letter_sample.derive(raw, preserve_logo=meta["logoRetained"], company_name=meta["companyName"])
            require(derived and derived["fingerprint"] == meta["fingerprint"]
                    and derived["layout"] == meta["layout"] and derived["slots"] == meta["slots"]
                    and derived["logoRetained"] == meta["logoRetained"]
                    and derived["brandRetained"] == meta["brandRetained"],
                    "Безопасная производная разметка письма изменилась", 409)
            raw, slots = derived["raw"], derived["slots"]
        elif draft["type"] == "custom" and source.get("formProfile"):
            slots = form_profiles.effective_slots(source)
            require(slots, "Профиль бланка устарел.", 409)
        else:
            slots = source.get("slots") or forms.inspect_word(raw, ALIASES)[1]
        values = dict(draft["fields"])
        if draft["type"] != "correspondence" and any(
            s["key"] == "Текст письма" for s in slots
        ):
            paragraph = LETTER_BODIES[draft["type"]]
            values["Текст письма"] = {"value": fill(paragraph, values)}
        if draft["type"] == "offer":
            values["Текст предложения"] = {"value": fill(OFFER, values)}
        if draft["type"] == "offer" and not slots:
            with zipfile.ZipFile(io.BytesIO(raw)) as src:
                forms.verify_passive(src)
            doc = Document(io.BytesIO(raw))
            for line in fill(OFFER, values).splitlines():
                doc.add_paragraph(line)
            result = io.BytesIO()
            doc.save(result)
            data = result.getvalue()
        else:
            data = forms.render(raw, values, slots)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if not any(n.startswith("word/header") for n in z.namelist()):
                copy = Document(io.BytesIO(data))
                copy.sections[0].header.paragraphs[0].text = "ЧЕРНОВИК · для проверки"
                marked = io.BytesIO()
                copy.save(marked)
                data = marked.getvalue()
                with zipfile.ZipFile(io.BytesIO(data)) as edited:
                    for n in z.namelist():
                        if n.startswith("word/media/"):
                            require(
                                edited.read(n) == z.read(n), "Потеря изображения", 409
                            )
    require(0 < len(data) < 16 * 1024 * 1024, "Проверьте размер результата", 409)
    verify(data, draft, slots)
    return data


def read(con, p, draft):
    pid = p["id"]
    item = draft["artifact"]
    require(
        item and item["basis"] == draft["basis"] and not draft["blocked"],
        "Обновите черновик и проверьте форму",
        409,
    )
    row = con.execute(
        "SELECT sha256,data FROM artifacts WHERE project=? AND task=? AND basis=?",
        (pid, draft["id"], draft["basis"]),
    ).fetchone()
    require(
        row and row[0] == item["sha256"] == sha256(row[1]).hexdigest(),
        "Файл недоступен или повреждён. Повторите сборку.",
        409,
    )
    # Stored output may predate the current visibility/passivity policy.
    # Do not grandfather an unsafe package merely because its old hash matches.
    try:
        with zipfile.ZipFile(io.BytesIO(row[1])) as stored:
            forms.verify_passive(stored)
    except HTTPException as exc:
        raise HTTPException(409, exc.detail) from exc
    except (ValueError, zipfile.BadZipFile, XMLSyntaxError) as exc:
        raise HTTPException(409, "Сохранённый бланк не прошёл проверку.") from exc
    shared_library.validate_dependencies(
        con, pid, draft["id"], draft["basis"], draft.get("sharedDependencies", []), item
    )
    # Same authoritative source list as the private ZIP, but without materialising
    # a ZIP. This also checks native evidence bytes on Word and preview reissue.
    from .dossier import delivery_index

    docs = {d["id"]: d for d in p["docs"]}
    for key in delivery_index(p, draft):
        doc = docs[key]
        if not doc.get("shared"):
            shared_library.source_bytes(con, p, doc)
    return row[1]


def ensure(con, p, order, *, retry=False):
    start = time.monotonic()
    draft = assemble(p, order)
    if order.get("paused"):
        return draft
    if draft["blocked"]:
        order.pop("artifact", None)
        event(order, "Проверка", " · ".join(draft["warnings"][:1]))
        return draft
    context = p.get("sharedContext", [])
    if context != order.get("sharedDependencies", []):
        # Conservative: pin the complete linked context, including candidate evidence.
        order["sharedDependencies"] = context
        draft = assemble(p, order)
    if draft["artifact"] and not retry:
        try:
            read(con, p, draft)
            return draft
        except HTTPException:
            event(order, "Проверка", "Хеш не совпал. Требуется восстановление файла.")
    order.pop("artifact", None)
    order.pop("failure", None)
    if (
        draft["type"] in ("aosr", "custom", "correspondence")
        and draft["missing"]
        and not order.get("partial")
        and not draft.get("layoutOnly")
    ):
        event(
            order, "Проверка", "Не хватает сведений. Нужен выбор о неполном черновике."
        )
        return assemble(p, order)
    if draft["activeTemplate"] != "builtin":
        # Pin the approved version, including an automatically chosen one. Never silently fall back.
        order["template"] = draft["activeTemplate"]
        if draft["type"] == "correspondence":
            order["templateRevision"] = find(p["docs"], order["template"])["revision"]
    for attempt in range(2):
        con.execute("SAVEPOINT materialize")
        try:
            data = render(con, p, draft)
            digest = sha256(data).hexdigest()
            con.execute(
                "INSERT OR REPLACE INTO artifacts VALUES(?,?,?,?,?)",
                (p["id"], order["id"], draft["basis"], digest, data),
            )
            item = dict(sha256=digest, basis=draft["basis"], size=len(data), time=now())
            if context:
                con.executemany(
                    "INSERT INTO artifact_shared_dependencies(project,task,basis,grant_id,revision,digest) VALUES (?,?,?,?,?,?)",
                    [
                        (
                            p["id"],
                            order["id"],
                            draft["basis"],
                            x["grant"],
                            x["revision"],
                            x["digest"],
                        )
                        for x in context
                    ],
                )
                item["sharedDependencies"] = shared_library.dependency_digest(context)
            read(con, p, {**draft, "artifact": item})
        except Exception as exc:
            con.execute("ROLLBACK TO materialize")
            con.execute("RELEASE materialize")
            transient = isinstance(
                exc, (TimeoutError, OSError, sqlite3.OperationalError)
            )
            category = (
                "ввод-вывод"
                if transient
                else "форма"
                if isinstance(
                    exc, (ValueError, zipfile.BadZipFile, XMLSyntaxError, HTTPException)
                )
                else "обработка"
            )
            message = (
                str(exc.detail)
                if isinstance(exc, HTTPException)
                else "Ошибка сборки DOCX. Проверьте файл и карту полей."
            )
            event(
                order,
                "Сбой · " + category,
                message,
                code=type(exc).__name__,
                attempt=attempt + 1,
            )
            if transient and not attempt:
                continue
            order["failure"] = message
            break
        else:
            con.execute("RELEASE materialize")
            order["artifact"] = item
            event(
                order,
                "Проверка DOCX",
                "Файл открыт, структура и сохранённые байты проверены",
                ms=round(1000 * (time.monotonic() - start)),
                attempt=attempt + 1,
            )
            break
    return assemble(p, order)
