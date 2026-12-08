import logging
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from ingest.xbrl import Fact, parse_instance

INFY = (
    Path(__file__).parent
    / "fixtures"
    / "data"
    / "INFY"
    / "INTEGRATED_FILING_INDAS_1702930_28072026033426_WEB.xml"
)
Q1 = (date(2026, 4, 1), date(2026, 6, 30))


def find(facts: list[Fact], metric: str, period: tuple[date | None, date]) -> Fact:
    matches = [
        fact
        for fact in facts
        if fact.metric == metric and (fact.period_start, fact.period_end) == period
    ]
    assert len(matches) == 1
    return matches[0]


def test_reads_basis_and_current_quarter() -> None:
    instance = parse_instance(INFY.read_bytes())

    assert instance.basis == "consolidated"
    assert instance.period == "Q1FY2027"


def test_revenue_keeps_exact_rupees_and_decimals() -> None:
    facts = parse_instance(INFY.read_bytes()).facts

    revenue = find(facts, "revenue_from_operations", Q1)
    assert revenue.value == Decimal("8196860000")
    assert revenue.unit == "INR"
    assert revenue.decimals == "-4"
    assert revenue.xbrl_tag == "RevenueFromOperations"


def test_prior_year_comparative_is_kept_with_its_own_dates() -> None:
    facts = parse_instance(INFY.read_bytes()).facts

    prior = find(
        facts, "revenue_from_operations", (date(2025, 4, 1), date(2025, 6, 30))
    )
    assert prior.value == Decimal("7650120000")


def test_eps_uses_inr_per_share_and_infinite_decimals() -> None:
    facts = parse_instance(INFY.read_bytes()).facts

    basic = find(facts, "basic_eps", Q1)
    assert basic.value == Decimal("14.98")
    assert basic.unit == "INRPerShare"
    assert basic.decimals == "INF"
    assert find(facts, "diluted_eps", Q1).value == Decimal("14.90")
    assert find(facts, "basic_eps_continuing_operations", Q1).value == Decimal("14.98")


def test_balance_sheet_fact_has_no_start_date() -> None:
    facts = parse_instance(INFY.read_bytes()).facts

    assets = find(facts, "total_assets", (None, date(2026, 6, 30)))
    assert assets.value == Decimal("2100000000000")


def test_negative_value_is_kept() -> None:
    facts = parse_instance(INFY.read_bytes()).facts

    cash = find(facts, "cash_from_operations", Q1)
    assert cash.value == Decimal("-35000000")


def test_dimensional_nil_and_text_facts_are_skipped() -> None:
    facts = parse_instance(INFY.read_bytes()).facts

    revenue_facts = [fact for fact in facts if fact.metric == "revenue_from_operations"]
    assert {fact.value for fact in revenue_facts} == {
        Decimal("8196860000"),
        Decimal("7650120000"),
    }
    assert "total_income" not in {fact.metric for fact in facts}
    assert "other_income" not in {fact.metric for fact in facts}


def test_unknown_tag_is_logged_and_not_loaded(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="ingest.metrics"):
        facts = parse_instance(INFY.read_bytes()).facts

    assert "SomeCompanySpecificLine" in caplog.text
    assert all(fact.xbrl_tag != "SomeCompanySpecificLine" for fact in facts)


def test_dtd_is_refused() -> None:
    data = b'<?xml version="1.0"?><!DOCTYPE xbrl [<!ENTITY x "y">]><xbrl>&x;</xbrl>'

    with pytest.raises(ValueError, match="DTD"):
        parse_instance(data)


def test_missing_basis_is_refused() -> None:
    data = INFY.read_bytes().replace(b">Consolidated<", b">Other<")

    with pytest.raises(ValueError, match="unknown basis"):
        parse_instance(data)


def test_conflicting_duplicate_is_refused() -> None:
    extra = (
        b'<in-capmkt:RevenueFromOperations contextRef="OneD" unitRef="INR" '
        b'decimals="-4">1</in-capmkt:RevenueFromOperations>'
    )
    data = INFY.read_bytes().replace(b"</xbrli:xbrl>", extra + b"</xbrli:xbrl>")

    with pytest.raises(ValueError, match="conflicting values"):
        parse_instance(data)
