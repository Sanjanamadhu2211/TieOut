from datetime import UTC, date, datetime
from decimal import Decimal

from evals.generate import CRORE, FactRecord, build_benchmark
from evals.schema import Basis

QUARTERS = [
    (date(2025, 4, 1), date(2025, 6, 30)),
    (date(2025, 7, 1), date(2025, 9, 30)),
    (date(2025, 10, 1), date(2025, 12, 31)),
    (date(2026, 1, 1), date(2026, 3, 31)),
    (date(2026, 4, 1), date(2026, 6, 30)),
]
FY26_END = date(2026, 3, 31)
FILED = datetime(2026, 8, 1, tzinfo=UTC)


def _record(
    symbol: str,
    metric: str,
    start: date | None,
    end: date,
    crore: str,
    basis: Basis = "standalone",
    filed_at: datetime = FILED,
    revised: bool = False,
) -> FactRecord:
    return FactRecord(
        symbol=symbol,
        name=f"{symbol} Ltd",
        metric=metric,
        period_start=start,
        period_end=end,
        basis=basis,
        value=Decimal(crore) * CRORE,
        filed_at=filed_at,
        revised=revised,
    )


def _quarterly(symbol: str, metric: str, values: list[str | None]) -> list[FactRecord]:
    return [
        _record(symbol, metric, start, end, value)
        for (start, end), value in zip(QUARTERS, values, strict=True)
        if value is not None
    ]


def _dataset() -> list[FactRecord]:
    return [
        *_quarterly(
            "AAA", "revenue_from_operations", ["1000", "1100", "1200", "1300", "1500"]
        ),
        *_quarterly("AAA", "profit_after_tax", ["100", "30", "120", "130", "150"]),
        *_quarterly(
            "BBB", "revenue_from_operations", ["200", "210", "220", "230", "240"]
        ),
        *_quarterly("CCC", "revenue_from_operations", ["0", "50", "60", "70", "80"]),
        *_quarterly("CCC", "profit_after_tax", ["-5", "10", "12", "14", "16"]),
        *_quarterly(
            "DDD", "revenue_from_operations", ["300", "310", None, "330", "340"]
        ),
        _record("AAA", "total_assets", None, FY26_END, "5000"),
    ]


def _questions_by_id(records: list[FactRecord]) -> dict[str, dict[str, object]]:
    benchmark = build_benchmark(records, "0.1", seed=0)
    return {question.id: question.model_dump() for question in benchmark.questions}


def test_lookup_is_rupees_in_crore() -> None:
    benchmark = build_benchmark(_dataset(), "0.1", seed=0)
    question = next(
        q
        for q in benchmark.questions
        if q.id == "lookup-AAA-revenue_from_operations-standalone-Q1FY2026"
    )

    assert question.gold == Decimal("1000")
    assert question.unit == "INR crore"
    assert "Q1 FY2026" in question.question
    assert "standalone basis" in question.question
    assert "rupees crore" in question.question


def test_balance_sheet_lookup_is_as_at_year_end() -> None:
    benchmark = build_benchmark(_dataset(), "0.1", seed=0)
    question = next(
        q
        for q in benchmark.questions
        if q.id == "lookup-AAA-total_assets-standalone-FY2026"
    )

    assert question.gold == Decimal("5000")
    assert "as at the end of FY2026" in question.question


def test_qoq_growth_is_percent_of_the_previous_quarter() -> None:
    growth = _questions_by_id(_dataset())[
        "growth-qoq-AAA-revenue_from_operations-standalone-Q2FY2026"
    ]

    assert growth["gold"] == Decimal("10")
    assert growth["unit"] == "percent"


def test_yoy_growth_compares_the_same_quarter_last_year() -> None:
    growth = _questions_by_id(_dataset())[
        "growth-yoy-AAA-revenue_from_operations-standalone-Q1FY2027"
    ]

    assert growth["gold"] == Decimal("50")


def test_growth_is_skipped_from_a_negative_base() -> None:
    ids = _questions_by_id(_dataset())

    assert "growth-qoq-CCC-profit_after_tax-standalone-Q2FY2026" not in ids
    assert "growth-qoq-CCC-profit_after_tax-standalone-Q3FY2026" in ids


def test_growth_is_skipped_from_a_zero_base() -> None:
    ids = _questions_by_id(_dataset())

    assert "growth-qoq-CCC-revenue_from_operations-standalone-Q2FY2026" not in ids


def test_margin_is_percent_of_revenue() -> None:
    margin = _questions_by_id(_dataset())[
        "ratio-AAA-profit_after_tax-standalone-Q1FY2026"
    ]

    assert margin["gold"] == Decimal("10")
    assert margin["unit"] == "percent"


def test_margin_is_skipped_when_revenue_is_zero() -> None:
    ids = _questions_by_id(_dataset())

    assert "ratio-CCC-profit_after_tax-standalone-Q1FY2026" not in ids
    assert "ratio-CCC-profit_after_tax-standalone-Q2FY2026" in ids


def test_trend_lists_consecutive_quarters_in_order() -> None:
    ids = _questions_by_id(_dataset())

    trend = ids["trend-4-AAA-revenue_from_operations-standalone-Q1FY2026"]
    assert trend["gold"] == [
        Decimal("1000"),
        Decimal("1100"),
        Decimal("1200"),
        Decimal("1300"),
    ]
    assert "trend-4-AAA-revenue_from_operations-standalone-Q2FY2026" in ids


def test_trend_stops_at_a_missing_quarter() -> None:
    ids = _questions_by_id(_dataset())

    assert not [key for key in ids if key.startswith("trend-") and "-DDD-" in key]


def test_every_gold_matches_its_formula() -> None:
    records = _dataset()
    values = {record.key: record.value / CRORE for record in records}
    benchmark = build_benchmark(records, "0.1", seed=0)

    assert {q.type for q in benchmark.questions} == {
        "lookup",
        "growth",
        "ratio",
        "comparison",
        "trend",
    }
    for question in benchmark.questions:
        facts = [
            values[(f.company, f.metric, f.basis, f.period_start, f.period_end)]
            for f in question.gold_facts
        ]
        if question.type == "lookup":
            assert question.gold == facts[0]
        elif question.type == "growth":
            base, current = facts
            assert base > 0
            assert question.gold == (current - base) / base * 100
        elif question.type == "ratio":
            numerator, revenue = facts
            assert revenue > 0
            assert question.gold == numerator / revenue * 100
        else:
            assert question.gold == facts


def test_latest_unrevised_filing_wins() -> None:
    records = [
        _record(
            "AAA",
            "revenue_from_operations",
            QUARTERS[0][0],
            QUARTERS[0][1],
            "1000",
            filed_at=datetime(2025, 8, 1, tzinfo=UTC),
            revised=True,
        ),
        _record(
            "AAA",
            "revenue_from_operations",
            QUARTERS[0][0],
            QUARTERS[0][1],
            "1010",
            filed_at=datetime(2025, 11, 1, tzinfo=UTC),
        ),
        _record(
            "AAA",
            "revenue_from_operations",
            QUARTERS[0][0],
            QUARTERS[0][1],
            "1020",
            filed_at=datetime(2026, 1, 1, tzinfo=UTC),
            revised=True,
        ),
    ]

    lookup = _questions_by_id(records)[
        "lookup-AAA-revenue_from_operations-standalone-Q1FY2026"
    ]

    assert lookup["gold"] == Decimal("1010")


def test_periods_other_than_quarters_and_years_are_skipped() -> None:
    records = [
        _record(
            "AAA", "revenue_from_operations", date(2025, 4, 1), date(2025, 5, 31), "50"
        )
    ]

    benchmark = build_benchmark(records, "0.1", seed=0)

    assert benchmark.questions == []


def test_same_facts_and_seed_give_the_same_benchmark() -> None:
    first = build_benchmark(_dataset(), "0.1", seed=3)
    second = build_benchmark(_dataset(), "0.1", seed=3)

    assert first.model_dump_json() == second.model_dump_json()


def test_comparisons_pair_companies_in_the_same_split() -> None:
    benchmark = build_benchmark(_dataset(), "0.1", seed=0)
    comparisons = [q for q in benchmark.questions if q.type == "comparison"]

    assert comparisons
    dev = set(benchmark.split.dev)
    for question in comparisons:
        assert len({company in dev for company in question.companies}) == 1


def test_split_is_by_company_about_seventy_thirty() -> None:
    records = [
        _record(
            f"S{index:02d}",
            "revenue_from_operations",
            QUARTERS[0][0],
            QUARTERS[0][1],
            "100",
        )
        for index in range(10)
    ]

    benchmark = build_benchmark(records, "0.1", seed=0)

    assert len(benchmark.split.dev) == 7
    assert len(benchmark.split.test) == 3
    assert not set(benchmark.split.dev) & set(benchmark.split.test)
