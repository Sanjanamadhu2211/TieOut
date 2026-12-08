from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from ingest.normalize import Filing, period_label, superseded, to_rupees


@pytest.mark.parametrize(
    ("value", "scale", "expected"),
    [
        ("1.5", "crore", "15000000.0"),
        ("2", "lakh", "200000"),
        ("3", "million", "3000000"),
        ("4", "thousand", "4000"),
        ("5", "actual", "5"),
        ("12.34", " Crore ", "123400000.0"),
    ],
)
def test_to_rupees(value: str, scale: str, expected: str) -> None:
    assert to_rupees(Decimal(value), scale) == Decimal(expected)


def test_to_rupees_keeps_exact_decimals() -> None:
    assert to_rupees(Decimal("0.1"), "lakh") == Decimal("10000")


def test_unknown_scale_raises() -> None:
    with pytest.raises(ValueError, match="unknown scale"):
        to_rupees(Decimal("1"), "billion")


def test_fy2026_is_april_2025_to_march_2026() -> None:
    assert period_label(date(2025, 4, 1), date(2026, 3, 31)) == "FY2026"


def test_quarters_follow_indian_financial_year() -> None:
    assert period_label(date(2025, 4, 1), date(2025, 6, 30)) == "Q1FY2026"
    assert period_label(date(2025, 7, 1), date(2025, 9, 30)) == "Q2FY2026"
    assert period_label(date(2025, 10, 1), date(2025, 12, 31)) == "Q3FY2026"
    assert period_label(date(2026, 1, 1), date(2026, 3, 31)) == "Q4FY2026"


def test_balance_sheet_date_is_its_financial_year() -> None:
    assert period_label(None, date(2026, 3, 31)) == "FY2026"


def test_balance_sheet_mid_year_date_raises() -> None:
    with pytest.raises(ValueError):
        period_label(None, date(2025, 9, 30))


def test_unsupported_period_length_raises() -> None:
    with pytest.raises(ValueError, match="unsupported period length"):
        period_label(date(2025, 4, 1), date(2025, 12, 31))


def test_latest_filing_wins() -> None:
    first = Filing("a" * 64, datetime(2025, 5, 1, tzinfo=UTC))
    second = Filing("b" * 64, first.filed_at + timedelta(days=10))
    third = Filing("c" * 64, first.filed_at + timedelta(days=20))

    assert superseded([second, third, first]) == {"a" * 64, "b" * 64}


def test_single_filing_is_not_revised() -> None:
    only = Filing("a" * 64, datetime(2025, 5, 1, tzinfo=UTC))

    assert superseded([only]) == set()
