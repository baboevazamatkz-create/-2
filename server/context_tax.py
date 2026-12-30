"""Bounded price clarification, not a tax adviser or a broad source search."""

import re
from decimal import ROUND_HALF_UP, Decimal

from . import contract_clause
from .evidence import norm

# Standalone, unambiguous short questions. Explicit new contract identities
# and longer instructions are handled by the normal command path.
_MODES = (
    (
        "included",
        (
            r"(?:входит|включ[её]н|учт[её]н|есть)(?:\s+ли)?\s+ндс(?:\s+в\s+(?:эту\s+)?(?:цену|сумму|стоимость))?"
            r"|ндс\s+(?:входит|включ[её]н|учт[её]н)(?:\s+ли)?(?:\s+в\s+(?:эту\s+)?(?:цену|сумму|стоимость))?(?:\s+или\s+нет)?"
            r"|(?:цена|сумма|стоимость)\s+(?:уже\s+)?с\s+ндс"
            r"|ндс|с\s+ндс\s+или\s+без(?:\s+ндс)?"
        ),
    ),
    (
        "with_tax",
        (
            r"(?:сколько|какая\s+сумма|какая\s+цена|какая\s+стоимость)\s+(?:(?:будет|получится)\s+)?(?:итого\s+)?с\s+(?:уч[её]том\s+)?ндс"
            r"|с\s+(?:уч[её]том\s+)?ндс\s+(?:сколько|какая\s+сумма|какая\s+цена|какая\s+стоимость)(?:\s+(?:будет|получится))?"
        ),
    ),
    (
        "without_tax",
        (
            r"(?:сколько|какая\s+сумма|какая\s+цена|какая\s+стоимость)\s+(?:(?:будет|получится)\s+)?без\s+(?:уч[её]та\s+)?ндс"
            r"|без\s+(?:уч[её]та\s+)?ндс\s+(?:сколько|какая\s+сумма|какая\s+цена|какая\s+стоимость)(?:\s+(?:будет|получится))?"
        ),
    ),
    (
        "rate",
        r"(?:какая\s+ставка\s+ндс|ставка\s+ндс\s+какая|ндс\s+сколько\s+процентов|сколько\s+процентов\s+ндс)",
    ),
    (
        "tax_amount",
        r"(?:сколько\s+ндс|ндс\s+сколько|какая\s+сумма\s+ндс|сумма\s+ндс\s+какая)",
    ),
)


def requested(query):
    text = norm(query).strip(" .?!")
    text = re.sub(r"^(?:(?:а|и|ну)[, ]+){1,2}", "", text)
    return next(
        (
            mode
            for mode, pattern in _MODES
            if re.fullmatch(pattern, text, re.IGNORECASE)
        ),
        "",
    )


INCLUDED = re.compile(
    r"\b(?:включая\s+ндс|в\s+том\s+числе\s+ндс|с\s+уч[её]том\s+ндс"
    r"|ндс\s+(?:входит|включ[её]н|учт[её]н)(?:\s+в\s+(?:цену|сумму))?)\b",
    re.IGNORECASE,
)
EXCLUDED = re.compile(
    r"\b(?:без\s+уч[её]та\s+ндс|ндс\s+не\s+(?:включ[её]н|входит|учт[её]н))\b",
    re.IGNORECASE,
)
BARE = re.compile(r"\bбез\s+ндс\b", re.IGNORECASE)
ADDITIONAL = re.compile(
    r"\bндс\s+(?:начисляется|исчисляется|уплачивается|оплачивается)\s+(?:отдельно|дополнительно|сверх\s+(?:указанной\s+)?цены)\b",
    re.IGNORECASE,
)
EXEMPT = re.compile(
    r"\b(?:ндс\s+не\s+начисляется|не\s+облагается\s+ндс)\b", re.IGNORECASE
)
RATE = re.compile(
    r"\b(?:ставка\s+ндс|ндс)(?:\s+(?:начисляется|исчисляется|уплачивается|оплачивается))?"
    r"(?:\s+(?:дополнительно|отдельно|сверх\s+(?:указанной\s+)?цены))?(?:\s+(?:по\s+ставке|в\s+размере))?\s*[:=]?\s*\(?"
    r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%\)?",
    re.IGNORECASE,
)
CONDITIONAL = re.compile(
    r"\b(?:если|в\s+случае|при\s+условии|при\s+изменении|только|кроме|за\s+исключением|либо|или|аванс\w*|пен[ия]\w*|неустойк\w*|штраф\w*)\b",
    re.IGNORECASE,
)
_START = re.compile(
    r"^(?:без\b|включая\b|с\s+уч[её]том\b|в\s+том\s+числе\b|ндс\b|ставка\s+ндс\b|не\s+облагается\b)",
    re.IGNORECASE,
)
_NEXT = re.compile(
    r"^(?:ндс\b|ставка\s+ндс\b|сумма\s+ндс\b|не\s+облагается\b)", re.IGNORECASE
)


def _money(match, *, allow_zero=False):
    value = Decimal(
        re.sub(r"\s+", "", match["amount"]) + (match["dec"] or "").replace(",", ".")
    )
    return value if 0 <= value <= 10**15 and (allow_zero or value) else None


def _currency(value):
    value = norm(value).rstrip(".")
    if value.startswith("руб") or value in {"rub", "₽"}:
        return "RUB"
    if value.startswith("тенге") or value in {"тг", "kzt", "₸"}:
        return "KZT"
    if value.startswith("доллар") or value == "usd":
        return "USD"
    return value


def _fmt(value):
    rounded = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{rounded:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00")


def _tax_window(suffix):
    text = suffix.strip().strip(" ,.;:–—-").strip()
    # A literal zero kopeks suffix does not change the anchored amount.
    text = re.sub(
        r"^00?\s+коп(?:еек|ейки|ейка|\.)?\s*[,.;]?\s*", "", text, flags=re.IGNORECASE
    )
    if not _START.match(text):
        return ""
    # Only the immediate tax condition(s) adjacent to the anchored amount;
    # do not inspect subsequent non-tax sentences, annexes or unrelated rates.
    parts = re.split(r"(?<=[.!?])\s+", text)
    window = parts[0]
    consumed = 1
    for part in parts[1:]:
        if not _NEXT.match(part):
            break
        window += " " + part
        consumed += 1
    # Additional nonadjacent tax language could qualify the immediate
    # condition. Never take a nearby favorable rate and ignore another one.
    if any(re.search(r"\bндс\b", part, re.IGNORECASE) for part in parts[consumed:]):
        return ""
    return window if len(window) <= 320 and not CONDITIONAL.search(window) else ""


def clarify(mode, fresh):
    """Use only the current, uniquely scoped price result and its own cited rows."""
    answer, sources = fresh
    amount = contract_clause._AMOUNT.search(answer.split("\n", 1)[0])
    text = " ".join(s.get("text", "") for s in sources)
    source_amount = contract_clause._AMOUNT.search(text)
    if (
        not amount
        or not source_amount
        or _money(amount) is None
        or _money(amount) != _money(source_amount)
        or norm(amount["currency"]).rstrip(".")
        != norm(source_amount["currency"]).rstrip(".")
    ):
        return "В ранее найденной цене нет однозначного условия о НДС."
    value, currency = _money(amount), amount["currency"].rstrip(".")
    literal_price = _fmt(value) + " " + currency
    window = _tax_window(text[source_amount.end() :])
    inclusive, exclusive, bare, additional, exempt = (
        rx.search(window) for rx in (INCLUDED, EXCLUDED, BARE, ADDITIONAL, EXEMPT)
    )
    if (
        inclusive
        and (exclusive or bare or additional or exempt)
        or exempt
        and (exclusive or additional)
    ):
        return "Условия НДС в найденном положении противоречат друг другу. Итог определить нельзя."
    if not window or not any((inclusive, exclusive, bare, additional, exempt)):
        return "В найденном положении о цене не указано однозначно, входит ли НДС. Итог с НДС определить нельзя."
    rates = {Decimal(m[1].replace(",", ".")) for m in RATE.finditer(window)}
    all_rates = {
        Decimal(m.replace(",", "."))
        for m in re.findall(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%", window)
    }
    rate = next(iter(rates)) if rates == all_rates and len(rates) == 1 else None
    if rate is not None and (not 0 <= rate <= 100 or exempt):
        rate = None

    # A separately stated tax sum is stronger than arithmetic, but only
    # with an exact tax label and the same currency. Competing extra amounts
    # or inconsistency with an explicit rate block calculation.
    stated_tax = None
    tax_amounts = list(contract_clause._AMOUNT.finditer(window))
    if len(tax_amounts) == 1:
        tax_match = tax_amounts[0]
        tax_prefix = window[: tax_match.start()]
        if re.search(
            (
                r"\b(?:сумма\s+ндс|ндс)\s*(?:(?:по\s+ставке|в\s+размере)\s*)?"
                r"(?:\(?\d{1,3}(?:[.,]\d{1,2})?\s*%\)?\s*)?"
                r"(?:(?:составляет|равна?|в\s+размере)\s*)?[:=–—-]?\s*$"
            ),
            tax_prefix,
            flags=re.IGNORECASE,
        ) and _currency(tax_match["currency"]) == _currency(currency):
            stated_tax = _money(tax_match, allow_zero=True)
    calculated_tax = (
        (value * rate / (100 + rate) if inclusive else value * rate / 100)
        if rate is not None
        else None
    )
    conflict_amount = bool(
        tax_amounts
        and stated_tax is None
        or stated_tax is not None
        and (stated_tax > value or exempt and stated_tax != 0)
        or stated_tax is not None
        and calculated_tax is not None
        and stated_tax
        != calculated_tax.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )
    prevailing = inclusive or exclusive or additional or exempt or bare
    condition = "В договоре: «" + prevailing[0] + "»."
    if mode == "included":
        if inclusive:
            return "Да, НДС включён в " + literal_price + ". " + condition
        if exclusive or additional:
            return "Нет, цена " + literal_price + " указана без НДС. " + condition
        return (
            condition
            if exempt
            else condition
            + " Из этой формулировки не следует, начисляется ли НДС дополнительно."
        )
    if mode == "rate":
        return (
            (
                f"В этом положении указана ставка НДС {_fmt(rate)} %."
                if rate is not None
                else "В найденном положении ставка НДС однозначно не указана."
            )
            + " "
            + condition
        )
    if mode == "without_tax":
        if conflict_amount:
            return (
                condition
                + " Дополнительные суммы или ставка не согласуются однозначно; цену без НДС не рассчитываю."
            )
        if exclusive or additional or bare or exempt:
            return literal_price + ". " + condition
        if inclusive and stated_tax is not None:
            return (
                _fmt(value - stated_tax)
                + " "
                + currency
                + f" — расчёт: {literal_price} минус {_fmt(stated_tax)} {currency} НДС."
            )
        if inclusive and calculated_tax is not None:
            return (
                _fmt(value - calculated_tax)
                + " "
                + currency
                + f" — расчёт цены без НДС по указанной ставке {_fmt(rate)} %."
            )
        return (
            condition
            + " Сумма НДС или ставка не установлены однозначно; цену без НДС не рассчитываю."
        )
    if mode == "with_tax":
        if conflict_amount:
            return (
                condition
                + " Дополнительные суммы или ставка не согласуются однозначно; итог не рассчитываю."
            )
        if inclusive:
            return literal_price + " уже включает НДС. " + condition
        if exempt:
            return literal_price + ". " + condition
        if (exclusive or additional) and stated_tax is not None:
            return (
                _fmt(value + stated_tax)
                + " "
                + currency
                + f" — расчёт: {literal_price} + {_fmt(stated_tax)} {currency} НДС по прямо указанным суммам."
            )
        if (exclusive or additional) and rate is not None:
            # Arithmetic from an explicit clause only, never a looked-up or
            # assumed current statutory rate. Print formula and distinguish calculation.
            return (
                _fmt(value * (1 + rate / 100))
                + " "
                + currency
                + f" — расчёт: {literal_price} + {_fmt(rate)} % НДС. Итог отдельно в цитате не указан."
            )
        return (
            condition
            + " Ставка НДС не установлена однозначно; сумму с НДС не рассчитываю."
        )
    # Tax component, not a legally authoritative invoice calculation.
    if conflict_amount:
        return (
            condition
            + " Дополнительные суммы или ставка не согласуются однозначно; НДС не рассчитываю."
        )
    if stated_tax is not None:
        return (
            _fmt(stated_tax)
            + " "
            + currency
            + " — сумма НДС прямо указана в этом положении договора."
        )
    if rate is not None and (inclusive or exclusive or additional):
        tax = value * rate / (100 + rate) if inclusive else value * rate / 100
        return (
            _fmt(tax)
            + " "
            + currency
            + f" — расчёт НДС по явно указанной ставке {_fmt(rate)} %."
        )
    return condition + " Отдельная сумма НДС и однозначная ставка не установлены."
