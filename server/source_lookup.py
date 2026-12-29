"""Narrow document lookups. Type and dimensional notation rank literal excerpts.

A document category is a routing hint, never an extracted fact. Do not change
the general work/mark matcher or transfer an identifier from a filename.
"""
import re
from dataclasses import dataclass
from functools import cached_property

from . import matching
from .evidence import norm

# A request to retrieve a document, as opposed to asking a question *about*
# the work, its requirements or an incidental document reference in a clause.
_REQUEST = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:(?:найди(?:те)?|покажи(?:те)?|отыщи(?:те)?|"
    r"выведи(?:те)?|ищу)\s+)?(?:документ\s+)?"
)
_TYPES = (
    (r"сертификат(?:ы)?\b|паспорт(?:а)?\s+качества\b|удостоверени(?:е|я)\s+качества\b",
     {"certificate"}),
    (r"протокол(?:ы)?\s+испытаний\b", {"protocol"}),
    (r"приказ(?:ы)?\b|доверенност(?:ь|и)\b", {"authority"}),
    (r"договор(?:ы)?\s+субподряд\w*\b", {"subcontract"}),
    (r"договор(?:ы)?\b", {"contract", "subcontract"}),
    (r"дополнительн(?:ое|ые)\s+соглашени(?:е|я)\b", {"amendment"}),
    (r"чертеж(?:и)?\b|(?:рабочую|рабочая|проектную|проектная)\s+документаци(?:я|ю)\b", {"design"}),
    (r"исполнительн(?:ая|ую|ые)\s+схем(?:а|у|ы)\b", {"scheme"}),
    (r"смет(?:а|у|ы)\b|ведомост(?:ь|и)\b", {"estimate"}),
    (r"журнал(?:ы)?\s+(?:выполнения\s+)?работ\b", {"journal"}),
)
_PATTERNS = tuple((re.compile(r"^(?:" + pattern + ")"), frozenset(kinds)) for pattern, kinds in _TYPES)
# Numeric normalization applies only in an explicit document search with
# engineering wording. Never loosen the normal structural/serial mark matcher.
_TECHNICAL = re.compile(r"\b(?:труб\w*|диаметр\w*|толщин\w*|размер\w*|профил\w*)\b")
_DIAMETER_WORD = re.compile(r"\bдиаметр\w*\s*:?\s*(?P<number>\d+(?:[.,]\d+)?)(?:\s*мм\b)?(?![\w/\-]|[.,]\d|\s*[xх×])")
# Recognized diameter glyphs only. Exclude an identifier attachment, a prefix
# of a larger mark (including three dimensions), and a decimal prefix.
_PAIR = re.compile(
    r"(?<![\w/.,\-‑–])(?P<prefix>[фφø⌀]\s*)?"
    r"(?P<a>\d+(?:[.,]\d+)?)\s*[xх×]\s*(?P<b>\d+(?:[.,]\d+)?)(?:\s*мм\b)?"
    r"(?![\w/\-‑–]|[.,]\d|\s*[xх×])"
)
# A physical diameter may also be printed separately beside its glyph.
_SINGLE_DIAMETER = re.compile(
    r"(?<![\w/.,\-‑–])[фφø⌀]\s*(?P<number>\d+(?:[.,]\d+)?)"
    r"(?:\s*мм\b)?(?![\w/\-‑–]|[.,]\d|\s*[xх×])"
)
_NUMBER_LABEL = re.compile(
    r"(?:№|\b(?:номер|марк[аи]|модел[ьи]|артикул|обозначение|шифр|парти[яи]|сери[яи]))\s*[:№]?\s*$"
)


def _number(value):
    integer, _, decimal = value.replace(",", ".").partition(".")
    decimal = decimal.rstrip("0")
    return integer + ("." + decimal if decimal else "")


def _pairs(text):
    return [m for m in _PAIR.finditer(text) if not _NUMBER_LABEL.search(text[:m.start()])]


def _pair_key(match):
    return "dim:" + _number(match["a"]) + "×" + _number(match["b"])


def _diameter_key(number):
    return "diam:" + _number(number)


def _requested_types(query):
    tail = _REQUEST.sub("", norm(query), count=1)
    for pattern, kinds in _PATTERNS:
        found = pattern.match(tail)
        if found:
            # Multi-document requests should keep their general search path.
            remainder = tail[found.end():].strip()
            if any(p.match(m[1]) for m in re.finditer(r"(?:\bи\b|\bили\b|[,;])\s+(.+)", remainder)
                   for p, _ in _PATTERNS):
                return frozenset()
            return kinds
    return frozenset()


@dataclass(frozen=True)
class Lookup:
    kinds: frozenset
    query: str
    dimensions: frozenset

    @cached_property
    def identifiers(self):
        return frozenset(w for w in matching.terms(self.query) | self.dimensions if any(c.isdigit() for c in w))

    def accepts(self, doc):
        return not self.kinds or doc["kind"] in self.kinds

    def aliases(self, excerpt):
        if not self.dimensions:
            return set()
        text = norm(excerpt)
        pairs = _pairs(text)
        result = {_pair_key(m) for m in pairs}
        for m in pairs:
            if m["prefix"] or _TECHNICAL.search(text):
                result.add(_diameter_key(m["a"]))
        for pattern in (_DIAMETER_WORD, _SINGLE_DIAMETER):
            result.update(_diameter_key(m["number"]) for m in pattern.finditer(text)
                          if not _NUMBER_LABEL.search(text[:m.start()]))
        return result & self.dimensions

    def contains_identifiers(self, excerpt):
        return self.identifiers <= matching.terms(excerpt) | self.aliases(excerpt)


def parse(query):
    kinds = _requested_types(query)
    text = norm(query)
    if not kinds or not _TECHNICAL.search(text):
        return Lookup(kinds, query, frozenset())
    # Replace only explicit dimensional spans, not the rest of the request or
    # arbitrary serial numbers. Whatever was not parsed remains an exact ID.
    spans = [(m.span(), _pair_key(m)) for m in _pairs(text)]
    spans.extend((m.span("number"), _diameter_key(m["number"])) for m in _DIAMETER_WORD.finditer(text)
                 if not any(a <= m.start("number") < b for (a, b), _ in spans))
    if not spans:
        return Lookup(kinds, query, frozenset())
    for (a, b), _ in sorted(spans, reverse=True):
        text = text[:a] + " " + text[b:]
    return Lookup(kinds, text, frozenset(key for _, key in spans))
