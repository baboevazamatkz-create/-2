"""Reusable stationery plus explicit user-authored text; not evidence or a signed letter."""

from .evidence import acceptable
from .projects import require

BODY = "Текст письма"
MARKER = "ЧЕРНОВИК · текст принят пользователем, факты не подтверждены, не подписано"
# Only contract/party context, never arbitrary quantities, dates or signers.
CONTEXT = {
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
}


def text(value):
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    require(
        len(value) <= 6000
        and all(c == "\n" or c.isprintable() for c in value)
        and not any(marker in value for marker in ("{{", "}}", "[[", "]]", "⟦", "⟧"))
        and acceptable(value),
        "Текст письма содержит недопустимые метки или символы.",
    )
    return value


def _demo_layout_owner(graph):
    """The server-seeded Orbit demo has a predefined fictional contractor.

    This is a layout-only recovery for old sample sessions, not identity or
    authority inference in actual/imported projects.
    """
    from . import party_names
    if graph.p.get("sample") != "orbit":
        return ""
    owners = [b for b in graph.blocks.values() if b["type"] == "organization"
              and b["kind"] == "Генподрядчик"]
    if len(owners) != 1:
        return ""
    owner = owners[0]
    sources = [d for d in graph.p["docs"] if d.get("demoSource")
               and d["status"] == "confirmed" and d["scope"] == "organization"
               and set(d["blocks"]) == {owner["id"]} and d["kind"] in {"card", "authority"}]
    names = [f["value"] for d in sources for f in d["facts"]
             if f["key"] == "Генподрядчик" and f["state"] == "confirmed"]
    return owner["id"] if names and all(party_names.equal_identity(n, owner["name"]) for n in names) else ""


def _demo_layout(graph, doc, owner):
    """Only explicitly placed native layout sources in the fictional demo.

    Never retain unverified picture logos or a conflicting printed company.
    An unlabeled photo or foreign brand needs explicit own-org setup/review.
    """
    import re
    from . import party_names
    from .documents import ordinary_stationery
    if (doc.get("shared") or doc.get("demoSource") or not doc.get("scopeExplicit")
            or doc["status"] not in {"review", "confirmed"}
            or not doc["name"].lower().endswith(".docx") or doc["kind"] == "card"
            or owner not in doc["blocks"]
            or set(doc["blocks"]) - {owner, graph.p["blocks"][0]["id"]}):
        return False
    # Filled orders and technical acts have separate native derivation gates
    # which remove old content, signatures and images. Scope alone never
    # turns these documents into an approved factual source.
    if doc["kind"] in {"authority", "other", "archive"}:
        return True
    if (doc["kind"] not in {"letter_form", "offer_form", "aosr_form", "act_form", "custom_form"}
            or doc.get("facts") or doc.get("warnings") or doc.get("ocr")
            or not doc.get("slots") or doc["kind"] == "letter_form" and not ordinary_stationery(doc)):
        return False
    identity = graph.blocks[owner]["name"]
    corporate = re.compile(r"\b(?:" + party_names.SHORT + r"|ИП)\b", re.I)
    for row in doc.get("lines", []) + doc.get("layout", []):
        text = row["text"]
        matches = list(party_names.LEGAL.finditer(text))
        if any(not party_names.equal_identity(m[0], identity) for m in matches):
            return False
        # A corporate abbreviation lacking a parsed exact legal name is not
        # independent brand proof. Do not guess what an unquoted name means.
        remaining = party_names.LEGAL.sub("", text)
        if corporate.search(remaining):
            return False
    return True


def own_scope_identity(graph):
    """The explicitly selected organization base can precede a company card.

    Never infer a legal organization or transfer a participant's document.
    This fallback is owner/project local and usable for draft layout only.
    """
    own = graph.p.get("own")
    if own:
        return own if own in graph.blocks and graph.blocks[own]["type"] == "organization" else ""
    demo_owner = _demo_layout_owner(graph)
    if demo_owner:
        return "demo-layout-" + demo_owner
    if not any(b["type"] == "organization" for b in graph.blocks.values()):
        return "organization-base-" + graph.p["id"]
    return ""


def own_scope_name(graph):
    own = graph.p.get("own")
    return graph.blocks[own]["name"] if own and own in graph.blocks else ""


def own_scope_document(graph, doc):
    identity = own_scope_identity(graph)
    if not identity or doc["scope"] != "organization":
        return False
    own = graph.p.get("own")
    if own:
        orgs = [b["id"] for b in graph.blocks.values()
                if b["type"] == "organization" and b["id"] in doc["blocks"]]
        return orgs == [own]
    # A root-only document in the organization base is a provisional layout.
    # No facts, shared documents or participant affiliations are inferred.
    return (not identity.startswith("demo-layout-")
            and not doc.get("shared") and doc["status"] in {"review", "confirmed"}
            and doc.get("scopeExplicit", True)
            and set(doc["blocks"]) == {graph.p["blocks"][0]["id"]})


def own_layout_document(graph, doc):
    if own_scope_document(graph, doc):
        return True
    owner = _demo_layout_owner(graph)
    if not (not graph.p.get("own") and owner and doc["scope"] == "organization"
            and _demo_layout(graph, doc, owner)):
        return False
    if doc["kind"] == "letter_form":
        # Pending and confirmed clean forms are competing candidates alike.
        return sum(d["scope"] == "organization" and d["kind"] == "letter_form"
                   and _demo_layout(graph, d, owner) for d in graph.p["docs"]) == 1
    return True


def own_specimen_document(graph, doc):
    """Allow only the dedicated order/table reconstruction to inspect a filled form.

    These paths strip previous content; this is never a direct-render or fact gate.
    """
    if own_scope_document(graph, doc):
        return True
    owner = _demo_layout_owner(graph)
    return bool(not graph.p.get("own") and owner and doc["scope"] == "organization"
                and doc.get("scopeExplicit") and not doc.get("shared") and not doc.get("demoSource")
                and doc["status"] in {"review", "confirmed"} and doc["kind"] != "card"
                and doc["name"].lower().endswith(".docx") and owner in doc["blocks"]
                and not (set(doc["blocks"]) - {owner, graph.p["blocks"][0]["id"]}))


def typed_blank_layouts(graph, kind):
    """Independently recognize a clean native placeholder AOSR or offer.

    A pending file is layout only. No source facts are promoted and the
    dossier rechecks the same predicate when reissuing the document.
    """
    import re
    from . import party_names
    from .evidence import current_document
    if kind not in {"aosr", "offer"} or graph.blocked or graph.conflicts:
        return []
    owner_name = own_scope_name(graph)
    if not owner_name and _demo_layout_owner(graph):
        owner_name = graph.blocks[_demo_layout_owner(graph)]["name"]
    title = (r"(?:АОСР|Акт освидетельствования скрытых работ)" if kind == "aosr"
             else r"Коммерческое предложение")
    label = re.compile(r"(?:Объект|Проект|Кому|Адресат|Заказчик|Застройщик|Генподрядчик|Подрядчик|"
                       r"Субподрядчик|Реквизиты заказчика|Реквизиты|Договор|Работы|Дополнительная работа|"
                       r"Дополнительные работы|Дата работ|Дата|Черт[её]ж|Материал|Объ[её]м|Стоимость|"
                       r"Сумма|Подписант|Подпись|Основание|Номер|№|Исх\.?|Текст предложения|Сроки)"
                       r"\s*[:№._—– -]*", re.I)
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    out = []
    for doc in graph.pending:
        slots=doc.get("slots") or []
        if (doc["kind"] != kind+"_form" or doc["id"] in replaced or doc.get("shared")
                or not doc.get("scopeExplicit") or not own_layout_document(graph,doc)
                or not doc["name"].lower().endswith(".docx") or not current_document(graph.p["id"],doc)
                or doc.get("facts") or doc.get("warnings") or doc.get("ocr") or not slots
                or any(not sl.get("key") or sl.get("plainBody") or sl["part"] != "word/document.xml"
                       or not sl["raw"].startswith(("{{","[[")) for sl in slots)):
            continue
        keys={sl["key"] for sl in slots}
        if (kind=="aosr" and not {"Объект","Работы"} <= keys
                or kind=="offer" and not keys.intersection({"Текст предложения","Работы","Дополнительные работы"})):
            continue
        found_title=False
        safe=True
        for row in doc.get("layout",[]):
            text=row["text"].strip()
            if not text:
                continue
            if re.fullmatch(title,text,re.I):
                found_title=True; continue
            # A company heading is only usable if it independently agrees
            # with the explicit own card (or the server-seeded demo identity).
            legal=party_names.legal_name(text)
            if legal:
                if not owner_name or not party_names.equal_identity(text,owner_name): safe=False
                continue
            if owner_name and party_names.folded(text)==party_names.folded(owner_name):
                continue
            rest=text
            for slot in slots:
                rest=rest.replace(slot["raw"],"")
            rest=rest.strip()
            if text==rest or (rest and not label.fullmatch(rest)):
                safe=False; break
        if safe and found_title:
            out.append(doc)
    return out


def eligible(graph, doc):
    bodies = [s for s in doc.get("slots", []) if s["key"] == BODY]
    return (
        own_layout_document(graph, doc)
        and doc["kind"] == "letter_form"
        and len(bodies) == 1
        and bodies[0]["part"] == "word/document.xml"
    )


def prefer_native_stationery(graph, intent):
    """A specialized letter intent must not bypass a user's local stationery."""
    from .evidence import current_document
    from .letter_sample import possible
    dedicated = "pause_form" if intent == "letter" else "delay_form"
    if any(d["kind"] == dedicated and own_layout_document(graph,d)
           and current_document(graph.p["id"],d) for d in graph.docs):
        return False
    # A reviewed native form deliberately set up before the organization-base
    # workflow remains usable for its typed document; this is not a builtin.
    if not graph.p.get("own") and not any(
        d["scope"] == "organization" and d.get("scopeExplicit") for d in graph.p["docs"]
    ) and any(d["kind"] in {dedicated, "letter_form"} and d.get("slots")
               and not d.get("shared") and current_document(graph.p["id"],d)
               for d in graph.docs):
        return False
    if any(own_layout_document(graph,d) and
           (d["kind"] == "letter_form" or possible(d))
           for d in graph.docs + graph.pending):
        return True
    # A blank real project has no educational scenario to fall back on.
    # Explicit organization-base placement likewise takes precedence over
    # a generic built-in form, even when the file requires clarification.
    return (len(graph.blocks) == 1 or any(
        d["scope"] == "organization" and not d.get("shared")
        and d.get("scopeExplicit") and d["status"] in {"review","confirmed"}
        for d in graph.p["docs"]
    ))


def issue_date(query, created):
    """The outgoing letter date is not a work, delivery or fact date.

    A literal issue date is accepted only when the user explicitly names
    it as such. Otherwise retain the draft's pinned local creation date.
    """
    import re
    from datetime import datetime
    cue = re.compile(r"\b(?:датируй(?:те)?(?:\s+письмо)?|дата\s+(?:самого\s+)?письма|"
                     r"дата\s+(?:создания|составления)\s+письма)\s*[:=—–-]?\s*",re.I)
    matches=list(cue.finditer(query))
    if not matches:
        return created, "Дата создания черновика · местное время"
    if len(matches)==1:
        raw = re.match(r"(?:от\s+)?(\d{2}\.\d{2}\.\d{4})\b",query[matches[0].end():],re.I)
        if raw:
            try:
                parsed=datetime.strptime(raw[1],"%d.%m.%Y").strftime("%d.%m.%Y")
            except ValueError:
                pass
            else:
                return parsed, "Дата письма · прямо указана пользователем"
    return "", "Уточните явно заданную дату письма"


def assertion(value, automatic=False, edited=False, neutral=False, literal=False,
              grounded=False, provenance=None):
    # Older callers without a method can only claim automatic text, not a
    # model identity. The assembly path passes the verified method category.
    origin = provenance or (
        "edited" if edited else "neutral" if neutral else "literal" if literal else
        "grounded" if grounded else "automatic" if automatic else "user"
    )
    label = {
        "edited": "Текст изменён пользователем после автоматического предложения",
        "neutral": "Нейтральный текст составлен по точной теме поручения",
        "literal": "Текст составлен из дословной просьбы пользователя",
        "grounded": "Текст составлен из точных просьб и найденных выдержек",
        "local_model": "Текст автоматически предложен локальной моделью",
        "external_model": "Текст автоматически предложен внешней моделью",
        "user": "Текст принят пользователем",
    }.get(origin, "Текст составлен автоматически")
    marker = ("ЧЕРНОВИК · " + label.lower() + ", факты не подтверждены, не подписано"
              if origin != "user" else MARKER)
    return {
        "id": "request",
        "doc": "request",
        "ref": label + " · не источник фактов",
        "kind": "request",
        "name": label,
        "version": 1,
        "key": BODY,
        "value": marker + "\n\n" + value,
    }


def _native_candidates(graph):
    """Only native, pending, explicitly classified own letterheads."""
    from .evidence import current_document
    from .documents import ordinary_stationery

    if graph.blocked or graph.conflicts:
        return []
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    return [
        d for d in graph.pending
        if d["status"] == "review" and not d.get("shared")
        and d["kind"] == "letter_form" and d["scope"] == "organization"
        and ordinary_stationery(d)
        and d["id"] not in replaced
        and d["name"].lower().endswith(".docx")
        and own_layout_document(graph, d)
        and current_document(graph.p["id"], d)
    ]


def recognized_layouts(graph, selected=""):
    """Separate, local automatic draft layout; never a confirmed document."""
    candidates = _native_candidates(graph)
    if selected:
        candidates = [d for d in candidates if d["id"] == selected]
    elif len(candidates) != 1:
        return []
    return [
        d for d in candidates
        if d.get("letterLayout") == {
            "revision": d["revision"], "digest": d["digest"],
            "blocks": sorted(d["blocks"]), "own": own_scope_identity(graph),
        }
        and eligible(graph, d)
    ]


def suggestion(graph):
    from .evidence import current_document

    if recognized_layouts(graph) or any(
        eligible(graph, d) and current_document(graph.p["id"], d) for d in graph.docs
    ):
        return None
    docs = _native_candidates(graph)
    if len(docs) != 1:
        return None
    doc = docs[0]
    body = [s for s in doc.get("slots", []) if s["key"] == BODY]
    if not body:
        body = [s for s in doc.get("slots", []) if s.get("plainBody") and not s["key"]]
    if len(body) != 1 or body[0]["part"] != "word/document.xml":
        return None
    slot = body[0]
    return dict(
        id=doc["id"], revision=doc["revision"], digest=doc["digest"],
        title=doc["name"], query=graph.query, slot=slot["id"], ref=slot.get("ref", slot["id"]),
        layoutOnly=True,
    )


def recognize_layout(graph):
    """Select a uniquely supported stationery layout for an ordinary draft only."""
    from .projects import uid

    candidate = suggestion(graph)
    if not candidate:
        return None
    doc = next(d for d in graph.pending if d["id"] == candidate["id"])
    slot = next(s for s in doc["slots"] if s["id"] == candidate["slot"])
    slot["key"] = BODY
    doc["revision"] = uid()
    doc["letterLayout"] = dict(
        revision=doc["revision"], digest=doc["digest"],
        blocks=sorted(doc["blocks"]), own=own_scope_identity(graph),
    )
    return doc


def _sample_candidates(graph):
    from .letter_sample import possible
    from .evidence import current_document

    if graph.blocked or graph.conflicts or not own_scope_identity(graph):
        return []
    replaced = {d.get("replaces") for d in graph.p["docs"]}
    return [
        d for d in graph.pending + graph.docs
        if not d.get("shared") and d["id"] not in replaced
        and d["scope"] == "organization"
        and own_scope_document(graph, d)
        and current_document(graph.p["id"], d) and possible(d)
    ]


def _named_sample(graph, docs):
    from .evidence import mentioned
    from .matching import form_reference, named_form
    # Explicit cues use exact filename; a casual mention can be ambiguous.
    found = [d for d in docs if (named_form(d, graph.query) if form_reference(graph.query)
                                  else mentioned(d["name"], graph.query))]
    return found[0] if len(found) == 1 else None


def sample_options(graph):
    from .evidence import ref
    result=[]
    for d in _sample_candidates(graph)[:8]:
        loc=next((r["ref"] for r in d.get("layout",[]) if r["ref"].startswith("Абзац") and r["text"]), "Оригинал")
        result.append({**ref(d,loc), "provisional":d["status"]=="review"})
    return result


def _member_list(docs):
    return sorted((d["id"], d["revision"], d["digest"]) for d in docs)


def derived_layouts(graph, selected=""):
    from .letter_sample import LAYOUT_VERSION
    docs = _sample_candidates(graph)
    members = [list(x) for x in _member_list(docs)]
    named = _named_sample(graph, docs)
    if not selected and named:
        selected = named["id"]
    result = []
    for d in docs:
        if selected and d["id"] != selected:
            continue
        meta = d.get("letterDerived")
        if not meta or (
            meta.get("layoutVersion") != LAYOUT_VERSION
            or meta["revision"] != d["revision"] or meta["digest"] != d["digest"]
            or meta["own"] != own_scope_identity(graph) or meta["blocks"] != sorted(d["blocks"])
            or meta.get("companyName","") != own_scope_name(graph)
            or (not selected or meta.get("classSelection")) and meta["members"] != members
            or not selected and meta.get("explicit") and (
                not _named_sample(graph,docs) or _named_sample(graph,docs)["id"] != d["id"]
            )
        ):
            continue
        # These are not actual extracted facts. Never put this projection in
        # graph.docs or any search/index/share path.
        result.append(dict(d, kind="letter_form", layout=meta["layout"], slots=meta["slots"],
                           facts=[], derivedLayout=True))
    return result


def recognize_sample(graph, load_original, *, identity_only=False):
    from . import letter_sample

    docs = _sample_candidates(graph)
    # AOSR identity preparation may use the same vetted own stationery,
    # but cannot choose an old letter by a name mentioned in an act request.
    named = None if identity_only else _named_sample(graph, docs)
    if not identity_only and not named and (_native_candidates(graph) or any(eligible(graph,d) for d in graph.docs)):
        return None
    existing=[d for d in derived_layouts(graph)
              if not identity_only or not d["letterDerived"].get("explicit")]
    if existing:
        # A transient missing OCR runtime (including a launcher without its
        # OCR PATH) must not permanently cache the missing recipient. Retry
        # only a new explicitly addressed letter after such a failure.
        from . import letter_drafting, party_names
        asked,_=party_names.recipient_prefix(letter_drafting.tail_from(graph.query))
        meta=existing[0].get("letterDerived",{}) if len(existing)==1 else {}
        if not ((asked or identity_only) and not meta.get("brandIdentity") and not meta.get("brandImageProof")
                and meta.get("brandImageStatus") in {"ocr-worker-failed","ocr-not-performed","ocr-warnings"}):
            return None
    if not 1 <= len(docs) <= 12 and not named:
        return None
    chosen = [named] if named else docs
    if sum(d["size"] for d in chosen) > 48 * 1024 * 1024:
        return None
    inspected = []
    for d in chosen:
        raw = load_original(d)
        sample = letter_sample.safe_inspect(raw)
        if sample is None:
            if named or letter_sample.raw_letter_state(raw) != "nonletter":
                return None
            continue
        inspected.append((d,raw,sample))
    if not inspected:
        return None
    company_name=own_scope_name(graph)
    class_selection=None
    single_image_proof=None
    single_image_status="not-applicable"
    inspected_ids={d["id"] for d,_,_ in inspected}
    upload_order=[d["id"] for d in graph.p["docs"] if d["id"] in inspected_ids]
    upload_rank={doc:-i for i,doc in enumerate(upload_order)}
    if len({letter_sample.equivalence(s,company_name) for _,_,s in inspected}) != 1:
        # Differently rasterized/positioned letters may represent one
        # physical class only with independent exact identity and anatomy.
        from . import letter_layout_class
        result=letter_layout_class.select(inspected,company_name,upload_order)
        if not result:
            return None
        (doc,raw,sample,derived),class_selection=result
    else:
        brands=[letter_sample.root_brand(s) for _,_,s in inspected]
        if not company_name:
            if len({b["short"] if b else "" for b in brands}) != 1:
                return None
        elif any(brands):
            # Even an identical stationery class must not override a
            # conflicting independently readable company name.
            from . import letter_layout_class
            pairs=[letter_layout_class.own_pair(b) for b in brands if b]
            if any(not pair or not letter_layout_class.known_company(pair,company_name) for pair in pairs):
                return None
        # Identical stationery class: choose newest server upload; the old
        # outgoing date or body matter neither to class nor representative.
        doc,raw,sample=max(inspected,key=lambda x:(x[0].get("added",""),upload_rank[x[0]["id"]],x[0]["id"]))
        preserve_logo=len(inspected)>1 or (not graph.p.get("own") and own_scope_document(graph,doc))
        # With an explicit company card, a single unlabelled graphic is not
        # automatically stationery. Retain only the vetted leading banner
        # when independently read full/short identities match that company
        # exactly; no proof => keep clean geometry but omit the graphic.
        if not preserve_logo and company_name and sample["logo"] and not sample["logo"]["named"]:
            from . import letter_image_brand, letter_layout_class
            if letter_image_brand.banner(sample):
                single_image_proof,single_image_status=letter_image_brand.derive_gate(doc,sample)
                if single_image_proof:
                    pair=letter_layout_class.own_pair(single_image_proof["proof"])
                    if not pair or not letter_layout_class.known_company(pair,company_name):
                        return None
                    preserve_logo=True
        derived=letter_sample.derive(raw,preserve_logo=preserve_logo,company_name=company_name)
    if not derived:
        return None
    brand_image=single_image_proof
    brand_image_status=single_image_status
    if not company_name and not derived["brandIdentity"] and derived["logoRetained"]:
        if class_selection:
            member=next(m for m in class_selection["members"] if m["doc"]==doc["id"])
            brand_image=member["identity"].get("imageProof")
            brand_image_status="ok" if brand_image else "not-applicable"
        else:
            from . import letter_image_brand
            brand_image,brand_image_status=letter_image_brand.derive_gate(doc,sample)
    doc["letterDerived"] = dict(
        revision=doc["revision"], digest=doc["digest"], own=own_scope_identity(graph),
        blocks=sorted(doc["blocks"]), members=[list(x) for x in _member_list(docs)],
        fingerprint=derived["fingerprint"], logoRetained=derived["logoRetained"],
        brandRetained=derived["brandRetained"], companyName=company_name,
        brandIdentity=derived["brandIdentity"], brandImageProof=brand_image, brandImageStatus=brand_image_status, singleImageRetained=bool(single_image_proof), classSelection=class_selection, layoutVersion=letter_sample.LAYOUT_VERSION,
        explicit=bool(named),
        layout=derived["layout"], slots=derived["slots"],
    )
    return doc

def named_derived(graph):
    docs = _sample_candidates(graph)
    named = _named_sample(graph, docs)
    if named and derived_layouts(graph, named["id"]):
        return named["id"]
    return ""

def requested_sample(graph):
    return _named_sample(graph, _sample_candidates(graph))
