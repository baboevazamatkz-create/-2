"""Explicitly unverified, visible draft suggestions for unique physical slots.

Never add an Evidence fact, change source status or imply signing/performance.
The same strict native pair verifier used by advisory appendices rechecks
source bytes at materialisation and download.
"""
import re

from . import draft_suggestions, mapped_fields, matching, provisional
from .evidence import norm

JOURNAL = {"Работы", "Материал", "Партия", "Участок", "Конструкция", "Оси", "Отметка"}
OTHER = {
    **{k: "design" for k in mapped_fields.DESIGN},
    "Исполнительная схема": "scheme", "Протокол": "protocol", "Требуется": "standard",
}
LOCATIONS = ("Участок", "Конструкция", "Опора", "Материал", "Партия")
NOISE = matching.terms("работы работа")


def terms(value):
    return matching.terms(value) - NOISE


def pair_values(pairs):
    vals = {}
    for f in pairs:
        vals.setdefault(f["key"], set()).add(f["value"])
    return {k: next(iter(v)) for k, v in vals.items() if len(v) == 1}


def matches_subject(vals, wanted):
    work = vals.get("Работы", "")
    name = work + " " + vals.get("Конструкция", "")
    extra = " ".join(vals.get(k, "") for k in ("Участок", "Партия", "Опора"))
    return (
        bool(wanted and work and not re.search(r"\b(?:не|отменен\w*|отменён\w*|неприступ\w*)\b", norm(work)))
        and terms(name) <= wanted <= terms(name + " " + extra)
    )


def fits(hint, suggestion, metrics):
    """One conservative-line budget; unknown width or low exact row stays manual."""
    text=draft_suggestions.in_cell_value(suggestion)
    size=metrics.get("fontHalfPoints",22)
    if metrics.get("flow"):
        return len(text)<=100
    width=metrics.get("widthTwips",0)
    exact=metrics.get("exactHeightTwips")
    if not width or size<=0 or (exact is not None and exact<max(360,size*14)):
        return False
    occupied=len(hint["label"])+3 if hint["placement"] in {"inline","caption_inline"} else 0
    return (len(text)+occupied)*max(135,int(size*6.5))+260<=width


def resolve(graph, template, job, links, fields):
    if graph.blocked or graph.conflicts:
        return {}
    eligible = {h["canonical"]: h for h in mapped_fields.eligible(template)
                if not fields.get(h["field"])}
    if not eligible:
        return {}
    wanted = mapped_fields.work_subject(graph.query, template["tableDerived"]["title"])
    # No presumed relation between two different journals, even if their
    # activity names coincide. Include non-native potential competitors in
    # uniqueness checks instead of simply ignoring an inconvenient scan.
    docs = {d["id"]: d for d in provisional.candidates(graph)
            if d["id"] != template["id"]}
    pending_journals = [
        d for d in docs.values()
        if d["kind"] == "journal" and d["scope"] == "project"
        and graph.site and graph.site in d["blocks"]
        and matches_subject(pair_values(d["facts"]), wanted)
    ]
    pending_job = pending_journals[0] if not job and len(pending_journals) == 1 else None
    anchor = {k: job.one(k) for k in ("Работы", *LOCATIONS)} if job and all(
        f.get("original") and f.get("confidence")=="text" for f in job.get("Работы")
    ) else {}
    if pending_job and draft_suggestions.native(pending_job) and not any(
        pending_job.get(k) for k in ("warnings", "ocr", "uncertain")
    ):
        anchor = pair_values(list(draft_suggestions.original_pairs(pending_job)))
        if not matches_subject(anchor, wanted):
            anchor = {}
    # Never replace or hide an existing confirmed candidate that was
    # rejected for ambiguity, provenance, or a mismatch of legal parties.
    opts = {k: graph.contractual(k) if k in mapped_fields.IDENTITY else links.get(k, [])
            for k in eligible}

    def candidate(doc, fact, pairs):
        key = fact["key"]
        if key in mapped_fields.IDENTITY:
            return doc["kind"] in {"contract", "card"}
        if not wanted or not anchor.get("Работы"):
            return False
        vals = pair_values(pairs)
        if not vals.get("Работы") or norm(vals["Работы"]) != norm(anchor["Работы"]):
            return False
        if key in JOURNAL:
            return bool(pending_job and doc["id"] == pending_job["id"] and doc["kind"] == "journal")
        # An unrelated pending journal must not establish linkage for
        # a separate design/regulation. Require an approved actual anchor
        # for those cross-document suggestions.
        if not job or doc["kind"] != OTHER.get(key):
            return False
        return all(not vals.get(k) or (anchor.get(k) and norm(vals[k]) == norm(anchor[k]))
                   for k in LOCATIONS)

    canonical = draft_suggestions.suggestions(
        graph, eligible, opts, excluded={template["id"]}, candidate_filter=candidate
    )
    return {
        eligible[key]["field"]: dict(value, sourceDigest=docs[value["doc"]]["digest"],
                                     valueCoordinate=eligible[key]["valueCoordinate"],
                                     outputSlot=eligible[key]["outputSlot"],
                                     inCell=fits(eligible[key],value,template["tableDerived"].get("fieldFit",{}).get(eligible[key]["field"],{})))
        for key, value in canonical.items() if key in eligible and value["doc"] in docs
    } if not graph.conflicts else {}
