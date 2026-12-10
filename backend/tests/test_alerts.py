from datetime import date
from decimal import Decimal

from alerts.diff import FactRow, TextPassage, metric_jumps, new_risk_text

FY25 = (date(2024, 4, 1), date(2025, 3, 31))
FY26 = (date(2025, 4, 1), date(2026, 3, 31))
Q4_FY26 = (date(2026, 1, 1), date(2026, 3, 31))


def fact(
    fact_id: int,
    value: str,
    period: tuple[date, date] = FY26,
    metric: str = "revenue_from_operations",
    basis: str = "consolidated",
    revised: bool = False,
) -> FactRow:
    return FactRow(
        id=fact_id,
        document_id=fact_id * 10,
        metric=metric,
        basis=basis,
        period_start=period[0],
        period_end=period[1],
        value=Decimal(value),
        revised=revised,
    )


def test_rise_above_threshold_cites_both_facts() -> None:
    findings = metric_jumps([fact(2, "150"), fact(1, "100", FY25)], 25)

    assert len(findings) == 1
    finding = findings[0]
    assert finding.kind == "metric_jump"
    assert finding.metric == "revenue_from_operations"
    assert finding.period == "2026-03-31"
    assert finding.document_id == 20
    assert finding.payload["percent_change"] == 50.0
    assert finding.payload["old"]["fact_id"] == 1
    assert finding.payload["new"]["fact_id"] == 2


def test_fall_above_threshold_is_flagged() -> None:
    findings = metric_jumps(
        [
            fact(2, "100", metric="profit_after_tax"),
            fact(1, "200", FY25, "profit_after_tax"),
        ],
        25,
    )

    assert [finding.payload["percent_change"] for finding in findings] == [-50.0]


def test_change_at_threshold_is_not_a_jump() -> None:
    assert metric_jumps([fact(2, "125"), fact(1, "100", FY25)], 25) == []
    assert metric_jumps([fact(2, "126"), fact(1, "100", FY25)], 25) != []


def test_revised_facts_are_ignored() -> None:
    facts = [
        fact(3, "300", revised=True),
        fact(2, "110"),
        fact(1, "100", FY25),
    ]

    assert metric_jumps(facts, 25) == []


def test_different_basis_is_never_compared() -> None:
    facts = [
        fact(2, "200", basis="standalone"),
        fact(1, "100", FY25, basis="consolidated"),
    ]

    assert metric_jumps(facts, 25) == []


def test_different_period_length_is_never_compared() -> None:
    facts = [fact(2, "300", Q4_FY26), fact(1, "100", FY25)]

    assert metric_jumps(facts, 25) == []


def test_zero_base_is_skipped() -> None:
    assert metric_jumps([fact(2, "50"), fact(1, "0", FY25)], 25) == []


OLD_RISK = "Litigation is pending before the High Court. The company will defend it."


def passage(passage_id: int, text: str) -> TextPassage:
    return TextPassage(
        id=passage_id,
        document_id=5,
        source="tcs/annual-report-2026-03-31.pdf",
        page=12,
        text=text,
    )


def test_new_risk_text_skips_near_duplicates_and_non_risk_text() -> None:
    current = [
        passage(
            1, "litigation is pending before the high court! The company will defend it"
        ),
        passage(
            2,
            "A penalty of 2 crore was levied. Management is appealing.",
        ),
        passage(3, "Revenue grew across all segments."),
    ]

    findings = new_risk_text(current, [OLD_RISK], "FY2026")

    assert [finding.key for finding in findings] == ["new_risk_text|2"]
    assert findings[0].payload["page"] == 12
    assert findings[0].document_id == 5


def test_risk_text_with_no_previous_filing_is_new() -> None:
    current = [passage(1, OLD_RISK)]

    findings = new_risk_text(current, [], "FY2026")

    assert [finding.key for finding in findings] == ["new_risk_text|1"]


def test_changed_risk_wording_is_new() -> None:
    current = [
        passage(
            1,
            "Litigation is pending before the High Court. The company will vigorously "
            "defend it. The hearing is set for May. The outcome is uncertain.",
        )
    ]

    findings = new_risk_text(current, [OLD_RISK], "FY2026")

    assert len(findings) == 1
