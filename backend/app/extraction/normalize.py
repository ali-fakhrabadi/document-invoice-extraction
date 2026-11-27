"""Turn printed or model-written values into canonical ones.

Canonical forms: dates as ``date`` (ISO 8601 in JSON), amounts as ``Decimal`` with two places,
quantities and rates as ``Decimal``, VAT IDs and IBANs upper-case without separators. Every
parser accepts the forms the supported locales print (``1,234.56``, ``1.234,56 €``,
``04/03/2026``, ``4. März 2026``, ``Mar 4, 2026``) and returns ``None`` for anything else.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

CENT = Decimal("0.01")
DayOrder = Literal["dmy", "mdy"]

_MONTHS = {
    # English
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4,
    "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
    # German
    "januar": 1, "jänner": 1, "februar": 2, "märz": 3, "maerz": 3, "mai": 5, "juni": 6,
    "juli": 7, "oktober": 10, "okt": 10, "dezember": 12, "dez": 12,
}  # fmt: skip

_NUMBER = re.compile(r"[-\u2212\u2013]?\s*\d[\d\s.,'\u2019]*")
_DATE_NUMERIC = re.compile(r"\b(\d{1,4})[./-](\d{1,2})[./-](\d{2,4})\b")
_DATE_LONG_DMY = re.compile(r"\b(\d{1,2})\.?\s+([A-Za-zÄÖÜäöü]{3,10})\.?,?\s+(\d{4})\b")
_DATE_LONG_MDY = re.compile(r"\b([A-Za-z]{3,10})\.?\s+(\d{1,2}),?\s+(\d{4})\b")


def text(value: object) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned or None


def _readings(digits: str) -> list[Decimal]:
    """Possible values of a digit string with ``.``/``,`` separators, preferred reading first.

    Both separators: the last one is the decimal separator. One separator repeated: thousands.
    One separator followed by exactly three digits is ambiguous: ``1,234`` is read as
    thousands first, ``8.875`` as a decimal first (rates and model output use a decimal point).
    """
    seps = [c for c in digits if c in ".,"]
    try:
        if not seps:
            return [Decimal(digits)]
        last = max(digits.rfind("."), digits.rfind(","))
        tail = len(digits) - last - 1
        if len(set(seps)) == 2:
            whole = digits[:last].replace(".", "").replace(",", "")
            return [Decimal(f"{whole or '0'}.{digits[last + 1 :]}")]
        sep = seps[0]
        if len(seps) > 1:
            return [Decimal(digits.replace(sep, ""))]
        as_decimal = Decimal(digits.replace(sep, ".")) if tail else Decimal(digits[:-1] or "0")
        if tail != 3:
            return [as_decimal]
        as_thousands = Decimal(digits.replace(sep, ""))
        return [as_thousands, as_decimal] if sep == "," else [as_decimal, as_thousands]
    except InvalidOperation:
        return []


def decimal(value: object) -> Decimal | None:
    """A number in any of the supported printed forms, or a JSON number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int | float):
        return Decimal(str(value))
    raw = unicodedata.normalize("NFKC", str(value)).strip()
    match = _NUMBER.search(raw)
    if match is None:
        return None
    negative = raw.startswith(("-", "\u2212", "\u2013", "(")) or raw.endswith("-")
    digits = re.sub(r"[\s'\u2019]", "", match.group(0)).lstrip("-\u2212\u2013").rstrip(".,")
    readings = _readings(digits)
    if not readings:
        return None
    number = readings[0]
    return -number if negative and number > 0 else number


def money(value: object) -> Decimal | None:
    number = decimal(value)
    return None if number is None else number.quantize(CENT, rounding=ROUND_HALF_UP)


def _year(raw: str) -> int:
    year = int(raw)
    return year + 2000 if year < 100 else year


def _make(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(value: object, order: DayOrder = "dmy") -> date | None:
    """ISO, numeric (day/month order from the locale) or written-out dates."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    raw = unicodedata.normalize("NFKC", str(value)).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:T.*)?", raw)
    if m:
        return _make(int(m[1]), int(m[2]), int(m[3]))
    dates = dates_in(raw, order)
    return dates[0] if dates else None


def dates_in(raw: str, order: DayOrder = "dmy") -> list[date]:
    """Every date written in a piece of text, in order of appearance."""
    found: list[tuple[int, date]] = []
    for m in _DATE_NUMERIC.finditer(raw):
        a, b, c = m.groups()
        if len(a) == 4:
            parsed = _make(int(a), int(b), int(c))
        elif order == "mdy":
            parsed = _make(_year(c), int(a), int(b))
        else:
            parsed = _make(_year(c), int(b), int(a))
        if parsed:
            found.append((m.start(), parsed))
    for m in _DATE_LONG_DMY.finditer(raw):
        month = _MONTHS.get(m[2].lower().rstrip("."))
        if month and (parsed := _make(int(m[3]), month, int(m[1]))):
            found.append((m.start(), parsed))
    for m in _DATE_LONG_MDY.finditer(raw):
        month = _MONTHS.get(m[1].lower().rstrip("."))
        if month and (parsed := _make(int(m[3]), month, int(m[2]))):
            found.append((m.start(), parsed))
    return [d for _, d in sorted(found, key=lambda x: x[0])]


_TOKEN = re.compile(
    r"(?<![\w/.,])[-\u2212]?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d{1,3})?(?![\w/]|[.,]\d)"
)


def numbers_in(raw: str) -> set[Decimal]:
    """Every number a line of text could mean (amounts, quantities, rates); ambiguous tokens
    such as ``1.250`` give both readings. Dates are not split into numbers."""
    values: set[Decimal] = set()
    for m in _TOKEN.finditer(unicodedata.normalize("NFKC", raw)):
        token = m.group(0)
        negative = token.startswith(("-", "\u2212"))
        for number in _readings(token.lstrip("-\u2212")):
            values.add(-number if negative else number)
    return values


def compact(value: object) -> str | None:
    """Identifiers: upper case without spaces, dots, dashes or slashes.

    ``DE 123.456.789`` -> ``DE123456789``.
    """
    if value is None:
        return None
    raw = unicodedata.normalize("NFKC", str(value)).upper()
    cleaned = re.sub(r"[\s.\-/]", "", raw)
    return cleaned or None


def identifier(value: object) -> str | None:
    """Document numbers as printed, trimmed; OCR often puts spaces around dashes and slashes
    (``HMI -930608-C``), which are removed."""
    cleaned = text(value)
    return None if cleaned is None else re.sub(r"\s*([-/])\s*", r"\1", cleaned)


def last4(value: object) -> str | None:
    """The last four digits of a masked card number (``************5503`` -> ``5503``)."""
    digits = re.findall(r"\d", str(value)) if value is not None else []
    return "".join(digits[-4:]) if len(digits) >= 4 else None


# Characters OCR confuses between letters and digits, in both directions.
_TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2",
             "G": "6"}  # fmt: skip
_TO_LETTER = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G"}
# Formats after the country prefix: 9 = digit, A = letter.
_VAT_FORMATS = {"GB": ("999999999",), "DE": ("999999999",), "IE": ("9999999A", "9999999AA")}
_IBAN_FORMATS = {"GB": "99AAAA99999999999999", "IE": "99AAAA99999999999999",
                 "DE": "99999999999999999999"}  # fmt: skip


def _coerce(body: str, pattern: str) -> str | None:
    """Fit an identifier to its country format by mapping only look-alike characters (a
    letter where a digit belongs, or the reverse). A wrong digit is never changed, so a real
    typo stays a typo and fails its checksum later."""
    if len(body) != len(pattern):
        return None
    out = []
    for char, kind in zip(body, pattern, strict=True):
        if kind == "9":
            char = char if char.isdigit() else _TO_DIGIT.get(char, "")
        else:
            char = char if char.isalpha() else _TO_LETTER.get(char, "")
        if not char:
            return None
        out.append(char)
    return "".join(out)


# A label copied with the value: "EIN: 12-3456789", "VAT No. GB 123 4567 89", "USt-IdNr. DE…".
_TAX_ID_LABEL = re.compile(
    r"^(?:(?:VAT|TAX|EIN|TIN|UST|MWST|IDNR|ID|NO|NR|NUMBER|REG)\b[\s.#\-/]*)+(?=[A-Z0-9])"
)


def tax_id(value: object) -> str | None:
    """EU VAT IDs compacted and fitted to their country format; US EINs keep ``12-3456789``.

    A label in front of the number (``EIN: 12-3456789``) is dropped first."""
    if value is None:
        return None
    raw = unicodedata.normalize("NFKC", str(value)).strip().upper()
    raw = _TAX_ID_LABEL.sub("", raw.rsplit(":", 1)[-1].strip())
    if re.fullmatch(r"\d{2}\s?-\s?\d{7}", raw):
        return re.sub(r"\s", "", raw)
    cleaned = compact(raw)
    if cleaned and cleaned[:2] in _VAT_FORMATS:
        for pattern in _VAT_FORMATS[cleaned[:2]]:
            if (fitted := _coerce(cleaned[2:], pattern)) is not None:
                return cleaned[:2] + fitted
    return cleaned


def iban(value: object) -> str | None:
    """Compacted and fitted to the country's IBAN format; the checksum is checked by the
    validation rules, not here."""
    cleaned = compact(value)
    if cleaned and cleaned[:2] in _IBAN_FORMATS:
        fitted = _coerce(cleaned[2:], _IBAN_FORMATS[cleaned[:2]])
        if fitted is not None:
            return cleaned[:2] + fitted
    return cleaned


def time_of_day(value: object) -> str | None:
    if value is None:
        return None
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", str(value))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return None
    return f"{int(m[1]):02d}:{m[2]}"


def currency(value: object) -> str | None:
    if value is None:
        return None
    raw = str(value).strip().upper()
    symbols = {"£": "GBP", "€": "EUR", "$": "USD", "US$": "USD", "EURO": "EUR"}
    if raw in symbols:
        return symbols[raw]
    return raw if re.fullmatch(r"[A-Z]{3}", raw) else None


def boolean(value: object) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in ("true", "yes", "1", "x", "signed"):
        return True
    if raw in ("false", "no", "0", ""):
        return False
    return None


def day_order(currency_code: str | None, locale_hint: str | None = None) -> DayOrder:
    """US documents write month first; everything else in the dataset writes day first."""
    if locale_hint == "en-US" or currency_code == "USD":
        return "mdy"
    return "dmy"
