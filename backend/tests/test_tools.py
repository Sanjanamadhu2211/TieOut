import os
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agent.tools import Toolbox, ToolError
from checker.evidence import Evidence, Unit
from db.models import Company, Document, Fact

BACKEND = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

needs_database = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not set"
)


def figure(
    evidence_id: str,
    value: str,
    *,
    metric: str = "revenue_from_operations",
    period: str = "FY2026",
    unit: Unit = "INR",
    tolerance: str = "0",
    company: str = "TCS",
    documents: tuple[str, ...] = ("tcs-2026.pdf",),
) -> Evidence:
    return Evidence(
        id=evidence_id,
        company=company,
        metric=metric,
        period=period,
        basis="consolidated",
        value=Decimal(value),
        unit=unit,
        tolerance=Decimal(tolerance),
        documents=documents,
    )


def store(toolbox: Toolbox, *figures: Evidence) -> None:
    toolbox.evidence.update((item.id, item) for item in figures)


@pytest.fixture
def toolbox() -> Toolbox:
    return Toolbox(Session())


def test_percent_change_compares_new_with_old(toolbox: Toolbox) -> None:
    old = figure("f1", "100", period="FY2025", documents=("tcs-2025.pdf",))
    new = figure("f2", "150")
    store(toolbox, old, new)

    result = toolbox.calculate("percent_change", ["f1", "f2"])

    assert result == Evidence(
        id="k1",
        company="TCS",
        metric="revenue_from_operations",
        period="FY2026",
        basis="consolidated",
        value=Decimal(50),
        unit="percent",
        tolerance=Decimal("0.05"),
        documents=("tcs-2025.pdf", "tcs-2026.pdf"),
        formula="percent_change(f1, f2)",
    )
    assert toolbox.evidence["k1"] == result


def test_percent_change_needs_a_positive_old_value(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "0", period="FY2025"), figure("f2", "150"))

    with pytest.raises(ToolError, match="positive"):
        toolbox.calculate("percent_change", ["f1", "f2"])


@pytest.mark.parametrize(
    ("first", "second"),
    [("FY2026", "FY2025"), ("FY2026", "FY2026"), ("Q4FY2025", "FY2026")],
)
def test_changes_need_the_earlier_period_first(
    toolbox: Toolbox, first: str, second: str
) -> None:
    store(
        toolbox,
        figure("f1", "100", period=first),
        figure("f2", "150", period=second),
    )

    with pytest.raises(ToolError, match="earlier period first"):
        toolbox.calculate("percent_change", ["f1", "f2"])


def test_sum_rejects_a_repeated_figure(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "100"))

    with pytest.raises(ToolError, match="different"):
        toolbox.calculate("sum", ["f1", "f1"])


def test_difference_adds_tolerances(toolbox: Toolbox) -> None:
    store(
        toolbox,
        figure("f1", "100", period="FY2025", tolerance="0.5"),
        figure("f2", "130", tolerance="0.25"),
    )

    result = toolbox.calculate("difference", ["f1", "f2"])

    assert result.value == Decimal(30)
    assert result.unit == "INR"
    assert result.tolerance == Decimal("0.75")
    assert result.period == "FY2026"


def test_percent_of_takes_metric_and_period_from_part(toolbox: Toolbox) -> None:
    store(
        toolbox,
        figure("f1", "25", metric="profit_after_tax"),
        figure("f2", "200"),
    )

    result = toolbox.calculate("percent_of", ["f1", "f2"])

    assert result.value == Decimal("12.5")
    assert result.unit == "percent"
    assert result.metric == "profit_after_tax"
    assert result.tolerance == Decimal("0.05")


def test_percent_of_zero_is_rejected(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "25"), figure("f2", "0"))

    with pytest.raises(ToolError, match="zero"):
        toolbox.calculate("percent_of", ["f1", "f2"])


def test_ratio_gives_times(toolbox: Toolbox) -> None:
    store(
        toolbox,
        figure("f1", "300", metric="profit_after_tax"),
        figure("f2", "150", metric="total_assets"),
    )

    result = toolbox.calculate("ratio", ["f1", "f2"])

    assert result.value == Decimal(2)
    assert result.unit == "times"
    assert result.metric == "profit_after_tax"
    assert result.formula == "ratio(f1, f2)"


def test_ratio_by_zero_is_rejected(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "300"), figure("f2", "0"))

    with pytest.raises(ToolError, match="zero"):
        toolbox.calculate("ratio", ["f1", "f2"])


def test_sum_joins_metrics_and_tolerances(toolbox: Toolbox) -> None:
    store(
        toolbox,
        figure("f1", "1", tolerance="0.5"),
        figure("f2", "2", metric="other_income", tolerance="0.5"),
        figure("f3", "3", metric="finance_costs", tolerance="1"),
    )

    result = toolbox.calculate("sum", ["f1", "f2", "f3"])

    assert result.value == Decimal(6)
    assert result.metric == ("revenue_from_operations+other_income+finance_costs")
    assert result.tolerance == Decimal(2)


def test_result_can_feed_another_calculation(toolbox: Toolbox) -> None:
    store(
        toolbox,
        figure("f1", "100"),
        figure("f2", "50"),
        figure("f3", "5", metric="total_assets"),
    )

    toolbox.calculate("sum", ["f1", "f2"])
    result = toolbox.calculate("ratio", ["k1", "f3"])

    assert result.id == "k2"
    assert result.value == Decimal(30)
    assert result.formula == "ratio(k1, f3)"
    assert result.documents == ("tcs-2026.pdf",)


@pytest.mark.parametrize(
    ("op", "second", "field"),
    [
        ("difference", figure("f2", "5", company="INFY"), "company"),
        ("difference", figure("f2", "5", unit="percent"), "unit"),
        ("difference", figure("f2", "5", metric="other_income"), "metric"),
        ("ratio", figure("f2", "5", period="FY2025"), "period"),
        ("sum", figure("f2", "5", metric="other_income", unit="percent"), "unit"),
    ],
)
def test_inputs_must_match(
    toolbox: Toolbox, op: str, second: Evidence, field: str
) -> None:
    store(toolbox, figure("f1", "1"), second)

    with pytest.raises(ToolError, match=field):
        toolbox.calculate(op, ["f1", "f2"])


def test_unknown_evidence_id_is_rejected(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "1"))

    with pytest.raises(ToolError, match="f99"):
        toolbox.calculate("sum", ["f1", "f99"])


def test_wrong_number_of_inputs_is_rejected(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "1"), figure("f2", "2"), figure("f3", "3"))

    with pytest.raises(ToolError, match="exactly two"):
        toolbox.calculate("difference", ["f1", "f2", "f3"])
    with pytest.raises(ToolError, match="at least two"):
        toolbox.calculate("sum", ["f1"])


def test_unknown_operation_is_rejected(toolbox: Toolbox) -> None:
    store(toolbox, figure("f1", "1"), figure("f2", "2"))

    with pytest.raises(ToolError, match="median"):
        toolbox.calculate("median", ["f1", "f2"])


@pytest.fixture
def engine() -> Iterator[Engine]:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "db" / "migrations"))
    config.set_main_option("sqlalchemy.url", DATABASE_URL)

    command.upgrade(config, "head")
    db = create_engine(DATABASE_URL)
    try:
        yield db
    finally:
        db.dispose()
        command.downgrade(config, "base")


def add_filing(
    session: Session,
    company: Company,
    digest: str,
    filed_at: datetime,
    revised: bool = False,
) -> Document:
    document = Document(
        company_id=company.id,
        kind="annual-report",
        period="2026-03-31",
        basis="consolidated",
        filed_at=filed_at,
        source_url=f"{digest}.pdf",
        sha256=digest * 64,
        revised=revised,
    )
    session.add(document)
    session.flush()
    return document


def add_fact(
    session: Session,
    company: Company,
    filing: Document,
    metric: str,
    period_start: date | None,
    period_end: date,
    value: str,
    decimals: str | None = "-7",
) -> None:
    session.add(
        Fact(
            company_id=company.id,
            metric=metric,
            period_start=period_start,
            period_end=period_end,
            basis="consolidated",
            value_inr=Decimal(value),
            unit_raw="INR",
            scale="crore",
            document_id=filing.id,
            decimals=decimals,
        )
    )


@needs_database
def test_revised_filings_are_left_out(engine: Engine) -> None:
    with Session(engine) as session:
        tcs = Company(symbol="TCS", name="Tata Consultancy Services")
        session.add(tcs)
        session.flush()
        kept = add_filing(session, tcs, "a", datetime(2026, 5, 1, tzinfo=UTC))
        replaced = add_filing(
            session, tcs, "b", datetime(2026, 7, 1, tzinfo=UTC), revised=True
        )
        fy2026 = (date(2025, 4, 1), date(2026, 3, 31))
        add_fact(session, tcs, kept, "revenue_from_operations", *fy2026, "1000")
        add_fact(session, tcs, replaced, "revenue_from_operations", *fy2026, "1100")
        session.commit()

    with Session(engine) as session:
        facts = Toolbox(session).get_facts(["TCS"], ["revenue_from_operations"])

    assert [fact.value for fact in facts] == [Decimal(1000)]
    assert facts[0].documents == ("a.pdf",)


@needs_database
def test_latest_filing_wins(engine: Engine) -> None:
    with Session(engine) as session:
        tcs = Company(symbol="TCS", name="Tata Consultancy Services")
        session.add(tcs)
        session.flush()
        older = add_filing(session, tcs, "a", datetime(2026, 5, 1, tzinfo=UTC))
        newer = add_filing(session, tcs, "b", datetime(2026, 7, 1, tzinfo=UTC))
        fy2026 = (date(2025, 4, 1), date(2026, 3, 31))
        add_fact(session, tcs, older, "revenue_from_operations", *fy2026, "1000")
        add_fact(session, tcs, newer, "revenue_from_operations", *fy2026, "1100")
        session.commit()

    with Session(engine) as session:
        facts = Toolbox(session).get_facts(["TCS"], ["revenue_from_operations"])

    assert [fact.value for fact in facts] == [Decimal(1100)]
    assert facts[0].documents == ("b.pdf",)


@needs_database
def test_periods_are_labelled_and_filtered(engine: Engine) -> None:
    with Session(engine) as session:
        tcs = Company(symbol="TCS", name="Tata Consultancy Services")
        session.add(tcs)
        session.flush()
        filing = add_filing(session, tcs, "a", datetime(2026, 7, 1, tzinfo=UTC))
        add_fact(
            session,
            tcs,
            filing,
            "revenue_from_operations",
            date(2025, 4, 1),
            date(2026, 3, 31),
            "1000",
        )
        add_fact(
            session,
            tcs,
            filing,
            "revenue_from_operations",
            date(2026, 4, 1),
            date(2026, 6, 30),
            "300",
        )
        add_fact(
            session,
            tcs,
            filing,
            "revenue_from_operations",
            date(2026, 1, 1),
            date(2026, 6, 30),
            "150",
        )
        session.commit()

    with Session(engine) as session:
        toolbox = Toolbox(session)
        everything = toolbox.get_facts(["TCS"], ["revenue_from_operations"])
        quarter = toolbox.get_facts(
            ["TCS"], ["revenue_from_operations"], periods=["Q1FY2027"]
        )

    assert sorted(fact.period for fact in everything) == ["FY2026", "Q1FY2027"]
    assert [(fact.period, fact.value) for fact in quarter] == [
        ("Q1FY2027", Decimal(300))
    ]


@needs_database
def test_tolerance_comes_from_decimals(engine: Engine) -> None:
    with Session(engine) as session:
        tcs = Company(symbol="TCS", name="Tata Consultancy Services")
        session.add(tcs)
        session.flush()
        filing = add_filing(session, tcs, "a", datetime(2026, 7, 1, tzinfo=UTC))
        fy2026 = (date(2025, 4, 1), date(2026, 3, 31))
        add_fact(session, tcs, filing, "revenue_from_operations", *fy2026, "1000", "-7")
        add_fact(session, tcs, filing, "basic_eps", *fy2026, "45.5", "2")
        add_fact(
            session, tcs, filing, "total_assets", None, date(2026, 3, 31), "9", None
        )
        session.commit()

    with Session(engine) as session:
        facts = Toolbox(session).get_facts(
            ["TCS"], ["revenue_from_operations", "basic_eps", "total_assets"]
        )

    by_metric = {fact.metric: fact for fact in facts}
    assert by_metric["revenue_from_operations"].tolerance == Decimal(5_000_000)
    assert by_metric["basic_eps"].tolerance == Decimal("0.005")
    assert by_metric["basic_eps"].unit == "INR_per_share"
    assert by_metric["total_assets"].tolerance == Decimal(0)
    assert by_metric["total_assets"].period == "FY2026"


@needs_database
def test_unknown_company_is_named(engine: Engine) -> None:
    with Session(engine) as session:
        with pytest.raises(ToolError, match="NOPE"):
            Toolbox(session).get_facts(["NOPE"], ["revenue_from_operations"])
