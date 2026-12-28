"""Source-bound advisory values, deliberately separate from approved Evidence.

Only plain native TXT or strictly visibility-proved DOCX explicit key/value pairs.
The original file is re-read and verified before a partial Word appendix is issued. No
suggestion can be selected as a confirmed field, a mandate or a shared grant.
"""
import re

from . import draft_visible_word, matching, provisional
from .documents import is_original_fact, series
from .evidence import acceptable, mentioned, norm, ref

LABEL = "НЕ ПРОВЕРЕНО · предварительное значение"
PARTIES = {"Заказчик", "Генподрядчик", "Застройщик", "Технический заказчик",
           "Проектировщик", "Подрядчик", "Субподрядчик", "Поставщик"}
IDENTITY = PARTIES | {"Объект", "Договор"}
# These are suggestions only, not claims of work completion or conformity.
WORK_FIELDS = {
    "journal": {"Работы", "Материал", "Партия", "Участок", "Конструкция", "Опора", "Оси", "Отметка"},
    "design": {"Чертёж", "Лист", "Редакция", "Участок", "Конструкция", "Опора", "Оси", "Отметка"},
    "scheme": {"Исполнительная схема"},
    "protocol": {"Протокол"},
    "standard": {"Требуется"},
}
PAIR = re.compile(r"(.{1,45}?)\s*[:=|]\s*(.+)")


def native(doc):
    if doc['name'].lower().endswith('.txt'):
        return True
    proof = doc.get('provisional_visibility') or {}
    return bool(doc['name'].lower().endswith('.docx') and proof.get('policy') == 'visible-word-pairs-v1'
                and proof.get('digest') == doc.get('digest') and proof.get('lines'))


def original_pairs(doc):
    """Rows must be verbatim parsed explicit pairs, never inferred prose."""
    lines = {line["ref"]: line["text"] for line in doc["lines"]}
    for i, fact in enumerate(doc["facts"]):
        value = fact["value"]
        line = lines.get(fact["ref"], "")
        pair = PAIR.fullmatch(line)
        if doc["name"].lower().endswith(".docx") and (doc.get("provisional_visibility", {}).get("lines", {}).get(fact["ref"]) != draft_visible_word.proof_digest(line)):
            continue
        if (fact["state"] == "pending" and not fact.get("group")
                and fact["ref"] not in doc["uncertain"]
                and is_original_fact(doc, i, fact)
                and pair and pair[2] == value and acceptable(value)
                and 0 < len(value) <= 160 and value.isprintable()):
            yield fact


def suggestions(graph, missing, options, *, excluded=(), candidate_filter=None):
    if graph.blocked or graph.conflicts:
        return {}
    needed = {key for key in missing if not options.get(key)}
    if not needed:
        return {}
    docs = [d for d in provisional.candidates(graph)
            if d["id"] not in excluded and native(d) and not d["warnings"]
            and not d["ocr"] and not d["uncertain"]]
    p = graph.p
    own = p.get("own") or graph.company
    roles = {role: [b for b in graph.blocks.values()
                    if b["type"] == "organization" and b["kind"] == role]
             for role in PARTIES}
    all_contracts = {f["value"] for d in graph.pending if d["kind"] == "contract"
                     and d["scope"] == "project"
                     for f in d["facts"] if f["key"] == "Договор"} | graph.contract_ids

    result, disputed = {}, set()
    for d in docs:
        here = bool(graph.site and graph.site in d["blocks"])
        own_card = bool(own and own in d["blocks"])
        knowledge_card = any(graph.blocks[k]["type"] == "knowledge"
                             for k in d["blocks"] if k in graph.blocks)
        if ((d["scope"] == "project" and not here)
                or (d["scope"] == "organization" and not own_card)
                or (d["scope"] == "knowledge" and not knowledge_card)):
            continue
        pairs = list(original_pairs(d))
        if d['name'].lower().endswith('.docx'):
            exact = {(f['ref'], f['key'], f['value']) for f in pairs}
            disputed.update(f['key'] for f in d['facts'] if f['state']=='pending'
                            and (f['ref'], f['key'], f['value']) not in exact)
        keyvals = {}
        for f in pairs:
            keyvals.setdefault(f["key"], set()).add(f["value"])
        # Unreviewed competing revisions or differing facts never produce a
        # unique answer by ignoring the inconvenient source.
        if (any(len(v) != 1 for v in keyvals.values()) or
                sum(series(p, x) == series(p, d) for x in p["docs"]
                    if x["status"] != "rejected") != 1):
            disputed.update(keyvals)
            continue
        for f in pairs:
            key, value = f["key"], f["value"]
            if key not in needed:
                continue
            allowed = False
            if d["kind"] == "contract" and d["scope"] == "project" and key in IDENTITY:
                nums = keyvals.get("Договор", set())
                named = {n for n in all_contracts if mentioned(n, graph.query)}
                allowed = bool(len(nums) == 1 and (len(all_contracts) == 1 or nums == named)
                               and (not graph.contract_ids or nums == graph.contract_ids))
            elif d["kind"] == "card" and d["scope"] == "organization" and key in PARTIES:
                attached = {k for k in d["blocks"] if k in graph.blocks
                            and graph.blocks[k]["type"] == "organization"}
                allowed = bool(own and attached == {own}
                               and len(roles[key]) == 1 and roles[key][0]["id"] == own)
            elif key in WORK_FIELDS.get(d["kind"], set()):
                work = keyvals.get("Работы", set())
                allowed = bool(len(work) == 1 and len(matching.terms(next(iter(work)))) >= 2
                               and mentioned(next(iter(work)), graph.query)
                               and d["scope"] == ("knowledge" if d["kind"] == "standard" else "project"))
            if allowed and key in PARTIES:
                allowed = len(roles[key]) == 1 and norm(roles[key][0]["name"]) == norm(value)
            if allowed and key == "Объект":
                allowed = bool(graph.site and norm(graph.blocks[graph.site]["name"]) == norm(value))
            if not allowed or (candidate_filter is not None and not candidate_filter(d, f, pairs)):
                continue
            result.setdefault(key, []).append(dict(**ref(d, f["ref"]), key=key,
                                                  value=value, provisional=True,
                                                  warning=LABEL))
    selected = {key: rows[0] for key, rows in sorted(result.items())
                if key not in disputed and len({norm(s['value']) for s in rows}) == 1}
    # Bound download-time proof workers per draft. Additional files stay available
    # in source review; no unproved native values are persisted as fields.
    word_docs = set()
    bounded = {}
    for key, value in selected.items():
        if value['name'].lower().endswith('.docx'):
            if value['doc'] not in word_docs and len(word_docs) >= 3:
                continue
            word_docs.add(value['doc'])
        bounded[key] = value
    return bounded


def notes(values):
    return [f'{LABEL}: {key} = {s["value"]} · {s["name"]}, {s["ref"]}, редакция {s["revision"]}'
            for key, s in values.items()]


def verify_originals(con, p, draft):
    """The current assemble pins applicable scope/revisions; this checks bytes."""
    from . import shared_library
    from .projects import require

    from . import excerpt_visibility

    docs = {d["id"]: d for d in p["docs"]}
    originals = {}
    for suggestion in draft.get("provisionalSuggestions", {}).values():
        doc = docs.get(suggestion["doc"])
        require(doc and not doc.get("shared") and doc["status"] == "review"
                and doc["revision"] == suggestion["revision"] and native(doc)
                and ("sourceDigest" not in suggestion or doc["digest"] == suggestion["sourceDigest"]),
                "Предложенный источник изменился. Обновите черновик.", 409)
        if doc["id"] not in originals:
            raw = shared_library.source_bytes(con, p, doc)
            if doc["name"].lower().endswith(".docx"):
                rows = excerpt_visibility.proof(raw, "docx-draft", timeout=10)
                originals[doc["id"]] = {ref: " ".join(line.split()) for ref,line in rows}
            else:
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw.decode("cp1251")
                originals[doc["id"]] = {
                    (f"Текст · {i}" if "\n" in text else "Текст"): " ".join(line.split())
                    for i,line in enumerate(text.splitlines(),1)
                }
        visible_line = originals[doc["id"]].get(suggestion["ref"], "")
        pair = PAIR.fullmatch(visible_line)
        require(any(f["ref"] == suggestion["ref"] and f["value"] == suggestion["value"]
                    and f["key"] == suggestion["key"] for f in original_pairs(doc))
                and pair and pair[2] == suggestion["value"],
                "Предложение больше не соответствует видимому оригиналу.", 409)



def in_cell_value(suggestion):
    """Never present a candidate as an ordinary completed/legal field value."""
    return "[НЕ ПРОВЕРЕНО] " + suggestion["value"]
