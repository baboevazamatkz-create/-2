"""Materialise and validate results inside the same SQLite transaction as the order."""

import io
import re
import sqlite3
import time
import zipfile
from hashlib import sha256

from docx import Document
from docx.shared import Pt, RGBColor
from fastapi import HTTPException
from lxml.etree import XMLSyntaxError

from . import correspondence, draft_privacy, draft_suggestions, form_profiles, forms, letter_addressee, letter_layout_class, letter_pending_executive, letter_requisites, letter_sample, mapped_participants, mapped_plan, shared_library, table_sample, order_sample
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
        # A correct recipient elsewhere in the body is not proof that the
        # addressee slot was filled. Check exact server-derived position.
        for key in ("Адресат","Тема","Дата","Подписант"):
            value=draft["fields"].get(key)
            suggestion=draft.get("letterAddressee",{}).get("provisional") if key=="Адресат" else None
            if suggestion:
                require(not value,"Непроверенный адресат не является подтверждённым полем",409)
                value={"value":letter_addressee.word_value(suggestion)}
            executive=draft.get("letterExecutive",{}).get("provisional") if key=="Подписант" else None
            if executive and executive.get("inCell"):
                require(not value,"Непроверенное имя не является подтверждённым полем",409)
                value={"value":executive["value"]}
            if not value:
                continue
            targets=[s for s in slots if s["key"]==key]
            require(len(targets)==1,"Неоднозначное поле письма: "+key,409)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                slot=targets[0]
                ps=list(forms.xml(z.read(slot["part"])).iter(forms.W+"p"))
                require(1<=slot["paragraph"]<=len(ps) and norm(value["value"]) in norm(forms.content(ps[slot["paragraph"]-1])),
                        "Не подтверждено точное место поля «"+key+"»",409)
                if executive and executive.get("inCell"):
                    require(slot["id"]==executive["slot"] and forms.content(ps[slot["paragraph"]-1])==value["value"],
                            "Не подтверждена отдельная печатная строка руководителя.",409)
    # An order body may contain a literal numbered list spanning lines.
    # inspect_word's concatenation is appropriate for slot offsets, but
    # cannot prove a visible w:br between directives. Verify the physical
    # generated paragraph instead of accepting an occurrence elsewhere.
    if kind == "custom" and draft.get("title") == "Приказ":
        for key in (order_sample.TOPIC, order_sample.BODY):
            value = draft["fields"].get(key)
            if not value or key not in expected:
                continue
            targets = [s for s in slots if s["key"] == key]
            require(len(targets) == 1 and targets[0]["part"] == "word/document.xml",
                    "Неоднозначное поле приказа: " + key, 409)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                ps = list(forms.xml(z.read("word/document.xml")).iter(forms.W + "p"))
                require(1 <= targets[0]["paragraph"] <= len(ps), "Место поля приказа отсутствует", 409)
                paragraph = ps[targets[0]["paragraph"] - 1]
                visible = "".join(n.text or "" if n.tag == forms.W + "t" else "\n"
                                  for n in paragraph.iter(forms.W + "t", forms.W + "br"))
            require(value["doc"] == "request" and value["ref"] and visible == value["value"],
                    "Не подтверждена точная вставка текста приказа", 409)
            expected.discard(key)
    # For a mapped specimen, success requires the value in the precise
    # server-derived output paragraph, not merely somewhere in the document.
    if draft.get("formFieldMap"):
        indexed = {slot["key"]: slot for slot in slots}
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            paragraphs = {}
            for hint in draft["formFieldMap"]:
                value = draft["fields"].get(hint["field"])
                candidate = draft.get("mappedProvisionalSuggestions", {}).get(hint["field"])
                if candidate and candidate.get("inCell"):
                    require(not value and candidate["outputSlot"] == hint["outputSlot"]
                            and candidate["valueCoordinate"] == hint["valueCoordinate"],
                            "Непроверенное значение не соответствует карте", 409)
                    value = {"value": candidate["value"]}
                party = draft.get("mappedParticipants", {}).get("slots", {}).get(hint["field"])
                if party:
                    require(not value and not candidate and party["outputSlot"] == hint["outputSlot"]
                            and party["valueCoordinate"] == hint["valueCoordinate"],
                            "Предварительная сторона не соответствует физическому полю",409)
                    value = {"value": party["value"]}
                planned = draft.get("mappedPlan", {}).get("slots", {}).get(hint["field"])
                if planned:
                    require(not value and not candidate and planned["outputSlot"] == hint["outputSlot"]
                            and planned["valueCoordinate"] == hint["valueCoordinate"],
                            "Проектное значение не соответствует карте", 409)
                    value = {"value": planned["value"]}
                slot = indexed.get(hint["field"])
                require(slot and slot["id"] == hint["outputSlot"]["id"], "Карта поля изменилась", 409)
                if slot["part"] not in paragraphs:
                    paragraphs[slot["part"]] = list(forms.xml(z.read(slot["part"])).iter(forms.W + "p"))
                ps = paragraphs[slot["part"]]
                require(1 <= slot["paragraph"] <= len(ps), "Место поля отсутствует", 409)
                paragraph = forms.content(ps[slot["paragraph"] - 1])
                if value:
                    require(norm(value["value"]) in norm(paragraph), "Не подтверждено точное место поля «" + hint["field"] + "»", 409)
                else:
                    require(forms.MAPPED_MISSING_MARKER not in paragraph and not (slot["raw"] and slot["raw"] in paragraph) and "⟦" + hint["field"] + "⟧" not in paragraph,
                            "Не обозначено незаполненное физическое поле «" + hint["field"] + "»", 409)

    direct_plan = draft.get("mappedPlan", {})
    if direct_plan.get("direct"):
        for key, item in direct_plan["slots"].items():
            targets = [s for s in slots if s["key"] == key]
            require(draft["type"] in {"act", "aosr"} and not draft["fields"].get(key)
                    and len(targets) == 1 and targets[0] == item["outputSlot"],
                    "Предмет поручения не соответствует полю формы.", 409)
            slot = targets[0]
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                ps = list(forms.xml(z.read(slot["part"])).iter(forms.W + "p"))
                require(1 <= slot["paragraph"] <= len(ps)
                        and item["value"] in forms.content(ps[slot["paragraph"] - 1]),
                        "Предмет поручения не внесён в точное поле Word.", 409)

    party_appendix = mapped_participants.appendix_lines(draft.get("mappedParticipants", {}))
    appendix = mapped_plan.appendix_lines(draft.get("mappedPlan", {}))
    if party_appendix:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = forms.xml(z.read("word/document.xml"))
            direct = [forms.content(p) for p in root.find(forms.W+"body") if p.tag==forms.W+"p"]
            expected_parties = [mapped_participants.APPENDIX_TITLE, *party_appendix]
            if appendix:
                expected_parties += ["", mapped_plan.APPENDIX_TITLE, *appendix]
            require(len(direct)>=len(expected_parties) and direct[-len(expected_parties):]==expected_parties,
                    "Нет отдельного точного приложения о сторонах договора",409)
    if appendix:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = forms.xml(z.read("word/document.xml"))
            body = root.find(forms.W + "body")
            direct = [forms.content(p) for p in body if p.tag == forms.W + "p"]
            expected_appendix = [mapped_plan.APPENDIX_TITLE, *appendix]
            # The advisory is a distinct trailing body section, never in a
            # signed/form assertion cell. Verify exact paragraph text and order.
            require(len(direct) >= len(expected_appendix)
                    and direct[-len(expected_appendix):] == expected_appendix,
                    "Нет точного отдельного приложения о поручении и проекте", 409)
    for k, v in draft["fields"].items():
        if v and k in expected:
            require(
                v["doc"] and v["ref"] and norm(v["value"]) in text,
                "Не подтверждена подстановка поля «" + k + "»",
                409,
            )



def visible_draft_mark(z):
    for name in z.namelist():
        if name == "word/document.xml" or re.fullmatch(r"word/(?:header|footer)\d+\.xml", name):
            root = forms.xml(z.read(name))
            if any("черновик" in (n.text or "").casefold() for n in root.iter(forms.W+"t")):
                return True
    return False


def mark_document_draft(data, *, provenance=""):
    """Keep existing letterhead graphics, while every issued file is an unsigned draft."""
    document = Document(io.BytesIO(data))
    seen = set()
    for section in document.sections:
        headers = [section.header]
        if section.different_first_page_header_footer:
            headers.append(section.first_page_header)
        if document.settings.odd_and_even_pages_header_footer:
            headers.append(section.even_page_header)
        for header in headers:
            part = header.part.partname
            if part in seen:
                continue
            seen.add(part)
            if not any(re.match(r"^\s*черновик(?:\s*[·:—-]|\s*$)", line.text, re.I)
                       for line in header.paragraphs):
                first = header.paragraphs[0] if header.paragraphs else None
                # Never replace an existing graphics-only or branded paragraph.
                line = first if first is not None and not first.runs and not first.text.strip() else header.add_paragraph()
                run = line.add_run("ЧЕРНОВИК · для проверки")
                run.bold = True
                run.font.size = Pt(8)
                run.font.color.rgb = RGBColor(90,90,90)
            # The single draft label applies to the complete document.
            # Distinguish image-based identity from native-card person
            # proof without repeating a [НЕ ПРОВЕРЕНО] marker in each field.
            if provenance and not any(line.text == provenance for line in header.paragraphs):
                run = header.add_paragraph().add_run(provenance)
                run.font.size = Pt(8)
                run.font.color.rgb = RGBColor(90,90,90)
    marked = io.BytesIO()
    document.save(marked)
    result = marked.getvalue()
    with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(io.BytesIO(result)) as edited:
        require(visible_draft_mark(edited), "Нет видимой пометки черновика", 409)
        for name in before.namelist():
            if name.startswith("word/media/"):
                require(edited.read(name) == before.read(name), "Потеря изображения", 409)
    return result


def render(con, p, draft):
    slot_receipt = {}
    letter_layout_class.verify(con,p,draft)
    selected = draft["activeTemplate"]
    slots = []
    if selected == "builtin":
        data = draft_privacy.redact(builtin(draft["body"]))[0]
    else:
        source = dict(find(p["docs"], selected))
        if draft["type"] == "custom":
            meta = table_sample.meta_for(source,draft["query"])
            if meta:
                source["tableDerived"] = meta
            else:
                source.pop("tableDerived",None)
        raw = shared_library.source_bytes(con, p, source)
        if draft["type"] == "correspondence" and source.get("letterDerived"):
            meta = source["letterDerived"]
            if meta.get("singleImageRetained"):
                proof=meta.get("brandImageProof")
                pair=letter_layout_class.own_pair(proof.get("proof")) if proof else None
                require(meta["logoRetained"] and pair
                        and letter_layout_class.known_company(pair,meta["companyName"]),
                        "Не подтверждена организация на единственной шапке письма.",409)
                from . import letter_image_brand
                letter_image_brand.verify(con,p,proof)
            derived = letter_sample.derive(raw, preserve_logo=meta["logoRetained"], company_name=meta["companyName"])
            require(derived and derived["fingerprint"] == meta["fingerprint"]
                    and derived["layout"] == meta["layout"] and derived["slots"] == meta["slots"]
                    and derived["logoRetained"] == meta["logoRetained"]
                    and derived["brandRetained"] == meta["brandRetained"]
                    and derived["brandIdentity"] == meta.get("brandIdentity"),
                    "Безопасная производная разметка письма изменилась", 409)
            raw, slots = derived["raw"], derived["slots"]
        elif draft["type"]=="custom" and source.get("orderDerived"):
            meta=source["orderDerived"]
            derived=order_sample.derive(raw)
            require(derived and derived["fingerprint"]==meta["fingerprint"]
                    and derived["layout"]==meta["layout"] and derived["slots"]==meta["slots"],
                    "Производная разметка приказа изменилась. Выберите образец заново.",409)
            raw,slots=derived["raw"],derived["slots"]
        elif draft["type"]=="custom" and source.get("tableDerived"):
            meta=source["tableDerived"]
            derived=table_sample.derive(raw,meta["query"],meta["named"])
            require(derived and derived["fingerprint"]==meta["fingerprint"]
                    and derived["layout"]==meta["layout"] and derived["slots"]==meta["slots"]
                    and derived["fieldMap"]==meta.get("fieldMap", [])
                    and ("fieldFit" not in meta or derived["fieldFit"]==meta["fieldFit"]),
                    "Производная разметка формы изменилась. Выберите образец заново.",409)
            raw,slots=derived["raw"],derived["slots"]
        elif draft["type"] == "custom" and source.get("formProfile"):
            slots = form_profiles.effective_slots(source)
            require(slots, "Профиль бланка устарел.", 409)
        else:
            slots = source.get("slots") or forms.inspect_word(raw, ALIASES)[1]
        original_for_privacy=raw
        derived_layout=(draft["type"]=="correspondence" and bool(source.get("letterDerived"))) or (draft["type"]=="custom" and bool(source.get("tableDerived") or source.get("orderDerived")))
        if draft["type"]=="correspondence" and not derived_layout:
            draft_privacy.verify_direct_letter(raw,p)
        if draft["type"] in {"aosr", "act", "offer"} and not derived_layout:
            draft_privacy.verify_direct_typed(raw)
        raw = draft_privacy.redact(raw, trusted_derived=derived_layout)[0]
        if not derived_layout:
            draft_privacy.verify_retained_ocr(original_for_privacy,raw,source,draft,p)
        values = dict(draft["fields"])
        address = draft.get("letterAddressee",{}).get("provisional")
        if address:
            require(draft["type"]=="correspondence" and values.get("Адресат") is None
                    and len([s for s in slots if s["key"]=="Адресат"])==1,
                    "Неоднозначное место адресата",409)
            letter_addressee.verify(con,p,address)
            letter_requisites.verify(con,p,draft["letterAddressee"])
            values["Адресат"]={"value":letter_addressee.word_value(address)}
        executive=draft.get("letterExecutive",{}).get("provisional")
        if executive:
            letter_pending_executive.verify(con,p,draft)
            if executive.get("inCell"):
                targets=[s for s in slots if s["key"]=="Подписант"]
                require(len(targets)==1 and targets[0]["id"]==executive["slot"] and values.get("Подписант") is None,
                        "Неоднозначное место печатного имени руководителя.",409)
                values["Подписант"]={"value":executive["value"]}
        mapped = draft.get("mappedProvisionalSuggestions", {})
        if mapped:
            require(draft["type"] == "custom" and source.get("tableDerived")
                    and all(k in values and values[k] is None for k in mapped),
                    "Непроверенное значение не является подтверждённым полем", 409)
            draft_suggestions.verify_originals(con, p, {"provisionalSuggestions": mapped})
            values.update({k: {"value": v["value"]}
                           for k, v in mapped.items() if v.get("inCell")})
        if draft.get("mappedParticipants"):
            party_slots = draft["mappedParticipants"]["slots"]
            require(draft["type"]=="custom" and source.get("tableDerived")
                    and all(k in values and values[k] is None for k in party_slots),
                    "Предварительная сторона не является подтверждённым полем",409)
            mapped_participants.verify(con,p,draft)
            values.update({k:{"value":v["value"]} for k,v in party_slots.items()})
        if draft.get("mappedPlan"):
            plan_slots = draft["mappedPlan"]["slots"]
            direct_plan = draft["mappedPlan"].get("direct")
            require(((draft["type"] == "custom" and source.get("tableDerived") and not direct_plan)
                     or (direct_plan and draft["type"] in {"aosr", "act"} and not derived_layout))
                    and all(k in values and values[k] is None for k in plan_slots),
                    "Проектные сведения не являются подтверждённым полем", 409)
            mapped_plan.verify(con, p, draft)
            values.update({k: {"value": v["value"]} for k, v in plan_slots.items()})
        if draft["type"] != "correspondence" and any(
            s["key"] == "Текст письма" for s in slots
        ):
            paragraph = LETTER_BODIES[draft["type"]]
            values["Текст письма"] = {"value": fill(paragraph, values, blank_missing=True)}
        if draft["type"] == "offer":
            values["Текст предложения"] = {"value": fill(OFFER, values, blank_missing=True)}
        require(
            draft["type"] != "offer" or bool(slots),
            "Заполненное коммерческое предложение нельзя использовать как чистый бланк",
            409,
        )
        data = forms.render(
            raw, values, slots,
            mapped_missing=(draft["type"] == "custom" and bool(source.get("tableDerived"))),
            blank_missing={s["key"] for s in slots if s["key"]},
            receipt=slot_receipt,
        )
    own_image = bool(draft.get("letterAddressee", {}).get("ownImageProof"))
    executive_image = (draft.get("letterExecutive", {}).get("provisional", {})
                       .get("ownIdentity", {}).get("method") == "image-native-pair")
    provenance = ("Принадлежность шапки и адресат — OCR" if own_image else
                  "Принадлежность шапки — OCR" if executive_image else "")
    if executive_image:
        provenance += "; имя руководителя — нативная карточка"
    if draft.get("manualInput"):
        provenance += ("; " if provenance else "")+"Часть данных указана пользователем; не подтверждение фактов"
    data = mark_document_draft(data, provenance=provenance)
    if draft.get('partial') and draft.get('provisionalSuggestions'):
        draft_suggestions.verify_originals(con, p, draft)
        marked = Document(io.BytesIO(data))
        marked.add_page_break()
        marked.add_paragraph('ПРИЛОЖЕНИЕ К ЧЕРНОВИКУ · НЕ ПРОВЕРЕНО').runs[0].bold = True
        for note in draft_suggestions.notes(draft['provisionalSuggestions']):
            marked.add_paragraph(note)
        result = io.BytesIO()
        marked.save(result)
        with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(io.BytesIO(result.getvalue())) as after:
            for name in before.namelist():
                if name.startswith('word/media/'):
                    require(before.read(name) == after.read(name), 'Потеря изображения', 409)
        data = result.getvalue()
    party_appendix = mapped_participants.appendix_lines(draft.get("mappedParticipants", {}))
    if party_appendix:
        marked = Document(io.BytesIO(data))
        marked.add_page_break()
        marked.add_paragraph(mapped_participants.APPENDIX_TITLE).runs[0].bold = True
        for line in party_appendix:
            marked.add_paragraph(line)
        result = io.BytesIO()
        marked.save(result)
        with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(io.BytesIO(result.getvalue())) as after:
            for name in before.namelist():
                if name.startswith("word/media/"):
                    require(before.read(name)==after.read(name),"Потеря изображения",409)
        data = result.getvalue()
    appendix = mapped_plan.appendix_lines(draft.get("mappedPlan", {}))
    if appendix:
        marked = Document(io.BytesIO(data))
        marked.add_page_break()
        marked.add_paragraph(mapped_plan.APPENDIX_TITLE).runs[0].bold = True
        for line in appendix:
            marked.add_paragraph(line)
        result = io.BytesIO()
        marked.save(result)
        with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(io.BytesIO(result.getvalue())) as after:
            for name in before.namelist():
                if name.startswith("word/media/"):
                    require(before.read(name) == after.read(name), "Потеря изображения", 409)
        data = result.getvalue()
    require(0 < len(data) < 16 * 1024 * 1024, "Проверьте размер результата", 409)
    forms.verify_slot_receipt(data,slot_receipt)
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
            require(draft_privacy.is_redacted(stored) and visible_draft_mark(stored),
                    "Черновик создан до проверки старых подписей, метаданных и маркировки. Пересоберите документ.",409)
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
    letter_layout_class.verify(con,p,draft)
    address=draft.get("letterAddressee",{}).get("provisional")
    if address:
        letter_addressee.verify(con,p,address)
        letter_requisites.verify(con,p,draft["letterAddressee"])
    letter_pending_executive.verify(con,p,draft)
    if draft.get('partial'):
        draft_suggestions.verify_originals(con, p, draft)
    if draft.get("mappedProvisionalSuggestions"):
        draft_suggestions.verify_originals(con, p, {"provisionalSuggestions": draft["mappedProvisionalSuggestions"]})
    mapped_participants.verify(con,p,draft)
    mapped_plan.verify(con, p, draft)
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
    if draft["type"]=="correspondence" and letter_requisites.prepare(con,p,draft,order):
        draft=assemble(p,order)
    from .execution_advisory import prepare as prepare_execution_advisory
    if prepare_execution_advisory(con,p,draft,order):
        draft=assemble(p,order)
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
            from . import block_register
            block_register.assign_archive(p,order)
            event(
                order,
                "Проверка DOCX",
                "Файл открыт, структура и сохранённые байты проверены",
                ms=round(1000 * (time.monotonic() - start)),
                attempt=attempt + 1,
            )
            break
    return assemble(p, order)
