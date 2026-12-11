from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

Unit = Literal["INR", "INR_per_share", "percent", "times"]


@dataclass(frozen=True)
class Evidence:
    """A figure the agent was actually shown, from a filing or a calculation."""

    id: str
    company: str
    metric: str
    period: str
    basis: str
    value: Decimal  # rupees, rupees per share, percent or times, as unit says
    unit: Unit
    tolerance: Decimal
    documents: tuple[str, ...]
    formula: str | None = None
