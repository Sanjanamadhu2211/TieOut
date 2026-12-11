from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

SCALES: dict[str, Decimal] = {
    "actual": Decimal(1),
    "thousand": Decimal(1_000),
    "lakh": Decimal(100_000),
    "million": Decimal(1_000_000),
    "crore": Decimal(10_000_000),
}


@dataclass(frozen=True)
class Filing:
    sha256: str
    filed_at: datetime


def to_rupees(value: Decimal, scale: str) -> Decimal:
    key = scale.strip().lower()
    if key not in SCALES:
        raise ValueError(f"unknown scale: {scale!r}")
    return value * SCALES[key]


def fiscal_year(day: date) -> int:
    return day.year + 1 if day.month >= 4 else day.year


def fiscal_quarter(day: date) -> int:
    return (day.month - 4) % 12 // 3 + 1


def period_label(period_start: date | None, period_end: date) -> str:
    if period_start is None:
        if (period_end.month, period_end.day) != (3, 31):
            raise ValueError(f"point-in-time date is not a year end: {period_end}")
        return f"FY{fiscal_year(period_end)}"

    months = (
        (period_end.year - period_start.year) * 12
        + period_end.month
        - period_start.month
        + 1
    )
    if months == 12:
        return f"FY{fiscal_year(period_end)}"
    if months == 3:
        return f"Q{fiscal_quarter(period_start)}FY{fiscal_year(period_end)}"
    raise ValueError(f"unsupported period length: {months} months")


def superseded(filings: Iterable[Filing]) -> set[str]:
    ordered = sorted(filings, key=lambda filing: filing.filed_at)
    return {filing.sha256 for filing in ordered[:-1]}
