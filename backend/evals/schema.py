import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

QuestionType = Literal[
    "lookup", "growth", "ratio", "comparison", "trend", "text", "unanswerable"
]
SplitName = Literal["dev", "test"]
Basis = Literal["standalone", "consolidated"]

UNANSWERABLE = "unanswerable"
NUMERIC_TYPES = frozenset({"lookup", "growth", "ratio", "comparison", "trend"})
MIN_TREND_QUARTERS = 4
MAX_TREND_QUARTERS = 8


class GoldFact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    company: str
    metric: str
    period_start: date | None
    period_end: date
    basis: Basis


class PageRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    page: int


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    type: QuestionType
    question: str
    gold: Decimal | list[Decimal] | str
    unit: str
    tolerance: Decimal = Decimal("0.005")
    gold_facts: list[GoldFact] = []
    gold_pages: list[PageRef] = []
    companies: list[str]
    split: SplitName

    @model_validator(mode="before")
    @classmethod
    def _parse_numeric_gold(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("type") not in NUMERIC_TYPES:
            return data
        gold = data.get("gold")
        if isinstance(gold, list):
            return {**data, "gold": [_as_decimal(item) for item in gold]}
        return {**data, "gold": _as_decimal(gold)}

    @model_validator(mode="after")
    def _check_gold(self) -> Self:
        if self.tolerance < 0:
            raise ValueError(f"{self.id}: tolerance is negative")
        if len(set(self.companies)) != len(self.companies):
            raise ValueError(f"{self.id}: companies repeat")

        if self.type == "unanswerable":
            if self.gold != UNANSWERABLE or self.gold_facts or self.gold_pages:
                raise ValueError(f"{self.id}: unanswerable needs only the gold marker")
            return self

        if self.type == "text":
            if not isinstance(self.gold, str) or self.gold in ("", UNANSWERABLE):
                raise ValueError(f"{self.id}: text questions need a text answer")
            if not self.gold_pages or self.gold_facts:
                raise ValueError(f"{self.id}: text questions need pages, not facts")
            return self

        if isinstance(self.gold, str):
            raise ValueError(f"{self.id}: {self.type} questions need numeric gold")
        multi = self.type in ("comparison", "trend")
        if multi != isinstance(self.gold, list):
            shape = "a list" if multi else "a single value"
            raise ValueError(f"{self.id}: {self.type} gold must be {shape}")
        values = [self.gold] if isinstance(self.gold, Decimal) else self.gold
        if not all(value.is_finite() for value in values):
            raise ValueError(f"{self.id}: gold values must be finite")
        if self.gold_pages:
            raise ValueError(f"{self.id}: {self.type} questions have no gold pages")

        if self.type == "trend":
            if not MIN_TREND_QUARTERS <= len(values) <= MAX_TREND_QUARTERS:
                raise ValueError(f"{self.id}: trend needs 4 to 8 quarters")
            fact_count = len(values)
        elif self.type == "lookup":
            fact_count = 1
        else:
            fact_count = 2
        company_count = 2 if self.type == "comparison" else 1
        if len(self.gold_facts) != fact_count or len(self.companies) != company_count:
            raise ValueError(
                f"{self.id}: {self.type} needs {fact_count} gold facts"
                f" and {company_count} company"
            )
        if any(fact.company not in self.companies for fact in self.gold_facts):
            raise ValueError(f"{self.id}: gold fact company is not in companies")
        return self


class Splits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dev: list[str]
    test: list[str]


class Benchmark(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    split: Splits
    questions: list[Question]

    @model_validator(mode="after")
    def _check_questions(self) -> Self:
        if set(self.split.dev) & set(self.split.test):
            raise ValueError("a company is in both dev and test")
        seen: set[str] = set()
        for question in self.questions:
            if question.id in seen:
                raise ValueError(f"duplicate question id: {question.id}")
            seen.add(question.id)
            allowed = self.split.dev if question.split == "dev" else self.split.test
            for company in question.companies:
                if company not in allowed:
                    raise ValueError(
                        f"{question.id}: {company} is not in the {question.split} split"
                    )
        return self


def _as_decimal(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation:
            return value
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate benchmark files.")
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)

    failed = False
    for path in args.files:
        try:
            Benchmark.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValidationError) as error:
            failed = True
            print(f"{path}: {error}")
        else:
            print(f"{path}: ok")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
