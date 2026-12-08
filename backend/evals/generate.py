import argparse
import calendar
import random
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from api.config import settings
from db.models import Company, Document, Fact
from evals.schema import (
    Basis,
    Benchmark,
    GoldFact,
    Question,
    SplitName,
    Splits,
)
from ingest.normalize import period_label

CRORE = Decimal(10_000_000)
TOLERANCE = Decimal("0.005")
DEV_SHARE = 0.7
TREND_LENGTHS = (4, 8)

FLOW_METRICS = {
    "revenue_from_operations": "revenue from operations",
    "total_income": "total income",
    "total_expenses": "total expenses",
    "finance_costs": "finance costs",
    "profit_before_tax": "profit before tax",
    "profit_after_tax": "profit after tax",
}
STOCK_METRICS = {
    "total_assets": "total assets",
    "equity": "total equity",
    "cash_and_cash_equivalents": "cash and cash equivalents",
}
MARGIN_METRICS = {
    "profit_before_tax": "profit before tax margin",
    "profit_after_tax": "profit after tax margin",
}
MARGIN_BASE = "revenue_from_operations"

Key = tuple[str, str, str, date | None, date]


@dataclass(frozen=True)
class FactRecord:
    symbol: str
    name: str
    metric: str
    period_start: date | None
    period_end: date
    basis: Basis
    value: Decimal
    filed_at: datetime
    revised: bool

    @property
    def key(self) -> Key:
        return (
            self.symbol,
            self.metric,
            self.basis,
            self.period_start,
            self.period_end,
        )

    @property
    def label(self) -> str:
        return period_label(self.period_start, self.period_end)

    @property
    def is_quarter(self) -> bool:
        return self.label.startswith("Q")


def period_text(label: str) -> str:
    if label.startswith("Q"):
        return f"{label[:2]} {label[2:]}"
    return label


def shift_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    if day.day == calendar.monthrange(day.year, day.month)[1]:
        return date(year, month, last)
    return date(year, month, min(day.day, last))


def shifted_key(record: FactRecord, months: int) -> Key | None:
    if record.period_start is None:
        return None
    start = shift_months(record.period_start, months)
    end = shift_months(record.period_end, months)
    return (record.symbol, record.metric, record.basis, start, end)


def load_records(database_url: str) -> list[FactRecord]:
    engine = create_engine(database_url)
    statement = (
        select(
            Company.symbol,
            Company.name,
            Fact.metric,
            Fact.period_start,
            Fact.period_end,
            Fact.basis,
            Fact.value_inr,
            Document.filed_at,
            Document.revised,
        )
        .select_from(Fact)
        .join(Company, Company.id == Fact.company_id)
        .join(Document, Document.id == Fact.document_id)
    )
    with Session(engine) as session:
        rows = session.execute(statement).all()
    engine.dispose()
    return [
        FactRecord(
            symbol=row.symbol,
            name=row.name,
            metric=row.metric,
            period_start=row.period_start,
            period_end=row.period_end,
            basis=_basis(row.basis),
            value=row.value_inr,
            filed_at=row.filed_at,
            revised=row.revised,
        )
        for row in rows
    ]


def supported(record: FactRecord) -> bool:
    try:
        period_label(record.period_start, record.period_end)
    except ValueError:
        return False
    return True


def latest_facts(records: Iterable[FactRecord]) -> dict[Key, FactRecord]:
    latest: dict[Key, FactRecord] = {}
    for record in records:
        if record.revised:
            continue
        current = latest.get(record.key)
        if current is None or record.filed_at > current.filed_at:
            latest[record.key] = record
    return latest


def split_companies(symbols: Iterable[str], seed: int) -> dict[str, SplitName]:
    ordered = sorted(symbols)
    random.Random(seed).shuffle(ordered)
    dev_count = round(len(ordered) * DEV_SHARE)
    return {
        symbol: "dev" if index < dev_count else "test"
        for index, symbol in enumerate(ordered)
    }


def gold_fact(record: FactRecord) -> GoldFact:
    return GoldFact(
        company=record.symbol,
        metric=record.metric,
        period_start=record.period_start,
        period_end=record.period_end,
        basis=record.basis,
    )


def _basis(value: str) -> Basis:
    if value == "standalone":
        return "standalone"
    if value == "consolidated":
        return "consolidated"
    raise ValueError(f"unknown basis: {value}")


def lookup_questions(
    ordered: list[FactRecord], splits: dict[str, SplitName]
) -> list[Question]:
    questions = []
    for record in ordered:
        if record.period_start is None:
            metric = STOCK_METRICS.get(record.metric)
            when = f"as at the end of {period_text(record.label)}"
        else:
            metric = FLOW_METRICS.get(record.metric)
            when = f"for {period_text(record.label)}"
        if metric is None:
            continue
        questions.append(
            Question(
                id=f"lookup-{record.symbol}-{record.metric}-{record.basis}-{record.label}",
                type="lookup",
                question=(
                    f"What was {record.name} ({record.symbol}) {metric} {when}, "
                    f"{record.basis} basis, in rupees crore?"
                ),
                gold=record.value / CRORE,
                unit="INR crore",
                tolerance=TOLERANCE,
                gold_facts=[gold_fact(record)],
                companies=[record.symbol],
                split=splits[record.symbol],
            )
        )
    return questions


def growth_questions(
    ordered: list[FactRecord],
    facts: dict[Key, FactRecord],
    splits: dict[str, SplitName],
) -> list[Question]:
    questions = []
    for record in ordered:
        metric = FLOW_METRICS.get(record.metric)
        if metric is None or record.period_start is None:
            continue
        offsets = [(-12, "yoy", "year on year")]
        if record.is_quarter:
            offsets.insert(0, (-3, "qoq", "quarter on quarter"))
        for months, kind, words in offsets:
            base_key = shifted_key(record, months)
            base = facts.get(base_key) if base_key is not None else None
            if base is None or base.value <= 0:
                continue
            change = (record.value - base.value) / base.value * 100
            questions.append(
                Question(
                    id=f"growth-{kind}-{record.symbol}-{record.metric}-{record.basis}-{record.label}",
                    type="growth",
                    question=(
                        f"What was the percent change in {record.name}"
                        f" ({record.symbol}) {metric} from {period_text(base.label)} to"
                        f" {period_text(record.label)}, {record.basis} basis, {words}?"
                    ),
                    gold=change,
                    unit="percent",
                    tolerance=TOLERANCE,
                    gold_facts=[gold_fact(base), gold_fact(record)],
                    companies=[record.symbol],
                    split=splits[record.symbol],
                )
            )
    return questions


def ratio_questions(
    ordered: list[FactRecord],
    facts: dict[Key, FactRecord],
    splits: dict[str, SplitName],
) -> list[Question]:
    questions = []
    for record in ordered:
        margin = MARGIN_METRICS.get(record.metric)
        if margin is None or record.period_start is None:
            continue
        revenue = facts.get(
            (
                record.symbol,
                MARGIN_BASE,
                record.basis,
                record.period_start,
                record.period_end,
            )
        )
        if revenue is None or revenue.value <= 0:
            continue
        questions.append(
            Question(
                id=f"ratio-{record.symbol}-{record.metric}-{record.basis}-{record.label}",
                type="ratio",
                question=(
                    f"What was {record.name} ({record.symbol}) {margin} for"
                    f" {period_text(record.label)}, {record.basis} basis, as a percent"
                    " of revenue from operations?"
                ),
                gold=record.value / revenue.value * 100,
                unit="percent",
                tolerance=TOLERANCE,
                gold_facts=[gold_fact(record), gold_fact(revenue)],
                companies=[record.symbol],
                split=splits[record.symbol],
            )
        )
    return questions


def comparison_questions(
    ordered: list[FactRecord], splits: dict[str, SplitName], seed: int
) -> list[Question]:
    rng = random.Random(f"{seed}-pairs")
    groups: dict[tuple[str, Basis, date | None, date, SplitName], list[FactRecord]] = {}
    for record in ordered:
        if record.metric not in FLOW_METRICS or record.period_start is None:
            continue
        group_key = (
            record.metric,
            record.basis,
            record.period_start,
            record.period_end,
            splits[record.symbol],
        )
        groups.setdefault(group_key, []).append(record)

    questions = []
    for group in sorted(groups, key=str):
        members = groups[group]
        rng.shuffle(members)
        for first, second in zip(members[::2], members[1::2], strict=False):
            metric = FLOW_METRICS[first.metric]
            questions.append(
                Question(
                    id=(
                        f"comparison-{first.metric}-{first.basis}-{first.label}"
                        f"-{first.symbol}-{second.symbol}"
                    ),
                    type="comparison",
                    question=(
                        f"For {period_text(first.label)}, {first.basis} basis,"
                        f" what were the {metric} of {first.name} ({first.symbol})"
                        f" and {second.name} ({second.symbol}), in rupees crore?"
                        " Give both figures."
                    ),
                    gold=[first.value / CRORE, second.value / CRORE],
                    unit="INR crore",
                    tolerance=TOLERANCE,
                    gold_facts=[gold_fact(first), gold_fact(second)],
                    companies=[first.symbol, second.symbol],
                    split=splits[first.symbol],
                )
            )
    return questions


def trend_questions(
    ordered: list[FactRecord],
    facts: dict[Key, FactRecord],
    splits: dict[str, SplitName],
) -> list[Question]:
    questions = []
    for record in ordered:
        metric = FLOW_METRICS.get(record.metric)
        if metric is None or not record.is_quarter:
            continue
        run = [record]
        while len(run) < max(TREND_LENGTHS):
            following = shifted_key(run[-1], 3)
            nxt = facts.get(following) if following is not None else None
            if nxt is None:
                break
            run.append(nxt)
        for length in TREND_LENGTHS:
            if len(run) < length:
                continue
            window = run[:length]
            first, last = window[0], window[-1]
            questions.append(
                Question(
                    id=(
                        f"trend-{length}-{record.symbol}-{record.metric}-{record.basis}"
                        f"-{first.label}"
                    ),
                    type="trend",
                    question=(
                        f"List {record.name} ({record.symbol}) {metric}"
                        " for each quarter from"
                        f" {period_text(first.label)} to {period_text(last.label)},"
                        f" {record.basis} basis, oldest first, in rupees crore."
                    ),
                    gold=[item.value / CRORE for item in window],
                    unit="INR crore",
                    tolerance=TOLERANCE,
                    gold_facts=[gold_fact(item) for item in window],
                    companies=[record.symbol],
                    split=splits[record.symbol],
                )
            )
    return questions


def build_benchmark(
    records: Iterable[FactRecord], version: str, seed: int
) -> Benchmark:
    facts = latest_facts(record for record in records if supported(record))
    ordered = sorted(
        facts.values(),
        key=lambda item: (
            item.symbol,
            item.metric,
            item.basis,
            item.period_end,
            item.period_start or item.period_end,
        ),
    )
    splits = split_companies({record.symbol for record in ordered}, seed)
    questions = [
        *lookup_questions(ordered, splits),
        *growth_questions(ordered, facts, splits),
        *ratio_questions(ordered, facts, splits),
        *comparison_questions(ordered, splits, seed),
        *trend_questions(ordered, facts, splits),
    ]
    dev = sorted(symbol for symbol, split in splits.items() if split == "dev")
    test = sorted(symbol for symbol, split in splits.items() if split == "test")
    return Benchmark(
        version=version,
        split=Splits(dev=dev, test=test),
        questions=questions,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate IndiaFinQA questions.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    if settings.database_url is None:
        parser.error("DATABASE_URL is not set")

    benchmark = build_benchmark(
        load_records(settings.database_url), args.version, args.seed
    )
    args.out.write_text(benchmark.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(benchmark.questions)} questions to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
