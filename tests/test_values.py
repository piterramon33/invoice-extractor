from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from invox.values import decimal_comma_used, parse_amount, parse_date


@pytest.mark.parametrize("text, comma, expected", [
    ("1,234.56", None, "1234.56"),
    ("1.234,56 €", None, "1234.56"),
    ("$1,586.64", None, "1586.64"),
    ("1 234,56", None, "1234.56"),
    ("5 100,20", None, "5100.20"),
    ("1.234.567", None, "1234567"),
    ("12", None, "12"),
    ("0,5", None, "0.5"),
    ("-14.00", None, "-14.00"),
    ("(14.00)", None, "-14.00"),
    ("1.234", True, "1234"),
    ("1.234", False, "1.234"),
    ("1,234", False, "1234"),
])
def test_amounts_in_both_conventions(text, comma, expected):
    assert parse_amount(text, comma) == Decimal(expected)


@pytest.mark.parametrize("text", ["1.234", "", "n/a", "8.25%", "10 x 20", "1.23.456", "12,34,56", "51 00,20"])
def test_amounts_that_are_not_clear_are_not_guessed(text):
    assert parse_amount(text) is None


def test_the_document_decides_what_a_lone_separator_means():
    assert decimal_comma_used("Total 1.234,56 and 10,00") is True
    assert decimal_comma_used("Total 1,234.56 and 10.00") is False
    assert decimal_comma_used("Total 12") is None


@pytest.mark.parametrize("text, expected", [
    ("2026-03-04", date(2026, 3, 4)),
    ("25/04/2026", date(2026, 4, 25)),
    ("04/25/2026", date(2026, 4, 25)),
    ("March 4, 2026", date(2026, 3, 4)),
    ("4 Mar 2026", date(2026, 3, 4)),
    ("4 de marzo de 2026", date(2026, 3, 4)),
])
def test_dates(text, expected):
    assert parse_date(text) == expected


def test_a_date_with_two_readings_needs_a_hint():
    assert parse_date("03/04/2026") is None
    assert parse_date("03/04/2026", day_first=True) == date(2026, 4, 3)
    assert parse_date("03/04/2026", day_first=False) == date(2026, 3, 4)
    assert parse_date("31/02/2026") is None and parse_date("soon") is None
