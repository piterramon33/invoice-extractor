"""Turn printed amounts and dates into values, or None when they are ambiguous.

"1.234" is one thousand in Madrid and one and a bit in Dublin; "03/04/2026" is
April or March. Guessing produces a wrong number that looks right, so anything
the document does not settle comes back as None and ends up with a person.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

_AMOUNT = re.compile(r"\d[\d.,'\u00a0\u202f ]*\d|\d")
_GROUPED = re.compile(r"\d+|\d{1,3}([.,' ])\d{3}(?:\1\d{3})*")
_CURRENCY_SIGNS = re.compile(r"[€£$¥]|\b(?:EUR|USD|GBP|MXN|ARS|PEN|COP|CLP)\b", re.I)

_MONTHS = {
    name: number
    for number, names in enumerate(
        [("jan", "ene"), ("feb",), ("mar",), ("apr", "abr"), ("may",), ("jun",), ("jul",),
         ("aug", "ago"), ("sep", "set"), ("oct",), ("nov",), ("dec", "dic")], start=1)
    for name in names
}


def decimal_comma_used(text: str) -> bool | None:
    """Whether the document writes 1.234,56 (True) or 1,234.56 (False)."""
    commas = len(re.findall(r"\d,\d{2}(?![\d,.])", text))
    points = len(re.findall(r"\d\.\d{2}(?![\d,.])", text))
    return None if commas == points else commas > points


def parse_amount(text: str, decimal_comma: bool | None = None) -> Decimal | None:
    """Parse one amount. None if there is not exactly one number in `text`."""
    cleaned = _CURRENCY_SIGNS.sub(" ", text).strip()
    negative = cleaned.startswith(("-", "\u2212")) or (cleaned.startswith("(") and cleaned.endswith(")"))
    found = _AMOUNT.findall(cleaned)
    if len(found) != 1 or re.search(r"[A-Za-z%/]", cleaned):
        return None
    number = re.sub(r"[\u00a0\u202f ]", " ", found[0])
    separators = re.findall(r"[.,]", number)
    if separators:
        last = separators[-1]
        if len(set(separators)) == 2:
            is_decimal = True
        elif len(separators) > 1:
            is_decimal = False  # 1.234.567
        elif len(number) - number.rindex(last) - 1 != 3:
            is_decimal = True  # one separator not followed by three digits
        elif decimal_comma is None:
            return None  # "1.234": the document has to say which
        else:
            is_decimal = (last == ",") == decimal_comma
        head, tail = number.rsplit(last, 1) if is_decimal else (number, "")
    else:
        head, tail = number, ""
    if not _GROUPED.fullmatch(head):  # "51 00,20" or "1.23.456" is not one number
        return None
    number = re.sub(r"\D", "", head) + (f".{tail}" if tail else "")
    try:
        value = Decimal(number)
    except InvalidOperation:
        return None
    return -value if negative else value


def parse_date(text: str, day_first: bool | None = None) -> date | None:
    """Parse one date. 03/04/2026 needs `day_first`; 25/04/2026 does not."""
    text = text.strip().rstrip(".,")
    try:
        if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text):
            first, second, year = int(m[1]), int(m[2]), int(m[3])
            if first == second or first > 12:
                return date(year, second, first)
            if second > 12:
                return date(year, first, second)
            if day_first is None:
                return None
            return date(year, second, first) if day_first else date(year, first, second)
        if m := re.fullmatch(r"([A-Za-z]{3,10})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})", text):
            return date(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]))
        if m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[ -](?:de )?([A-Za-z]{3,10})\.?,?[ -](?:de )?(\d{4})", text):
            return date(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1]))
    except (ValueError, KeyError):
        return None
    return None
