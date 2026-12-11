from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from checker.check import Claim, Draft, check, render
from checker.evidence import Evidence, Unit
from ingest.normalize import SCALES

EVIDENCE = Evidence(
    id="e1",
    company="Acme Ltd",
    metric="Revenue from operations",
    period="FY2026",
    basis="consolidated",
    value=Decimal("1234567800000"),
    unit="INR",
    tolerance=Decimal("0.5"),
    documents=("doc1",),
)
PERCENT = replace(
    EVIDENCE,
    id="e2",
    value=Decimal("12.35"),
    unit="percent",
    tolerance=Decimal("0.01"),
)
SOURCES = {"e1": EVIDENCE, "e2": PERCENT}

CLAIM_FIELDS: dict[str, Any] = {
    "id": "c1",
    "value": Decimal("123456.78"),
    "unit": "INR",
    "scale": "crore",
    "metric": "Revenue from operations",
    "company": "Acme Ltd",
    "period": "FY2026",
    "basis": "consolidated",
    "source": "e1",
}


def make_claim(**changes: Any) -> Claim:
    return Claim(**(CLAIM_FIELDS | changes))


def kinds_for(**changes: Any) -> list[str]:
    draft = Draft(text="Revenue was {c1}.", claims=[make_claim(**changes)])
    return [failure.kind for failure in check(draft, SOURCES)]


def test_matching_claim_passes() -> None:
    assert kinds_for() == []


def test_untraced_source() -> None:
    assert kinds_for(source="e9") == ["untraced"]


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("company", "Acme Ltd", []),
        ("company", "Acme Ltd ", ["wrong_company"]),
        ("metric", "Revenue from operations", []),
        ("metric", "Other income", ["wrong_metric"]),
        ("period", "FY2026", []),
        ("period", "FY2025", ["wrong_period"]),
        ("basis", "consolidated", []),
        ("basis", "standalone", ["wrong_basis"]),
    ],
)
def test_label_fields_must_match_exactly(
    field: str, value: str, expected: list[str]
) -> None:
    assert kinds_for(**{field: value}) == expected


def test_unit_mismatch_is_wrong_scale() -> None:
    assert kinds_for(source="e2") == ["wrong_scale"]


def test_unknown_scale_for_inr_is_wrong_scale() -> None:
    assert kinds_for(scale="billion") == ["wrong_scale"]


def test_scale_other_than_actual_is_wrong_scale_for_percent() -> None:
    assert kinds_for(
        source="e2", unit="percent", scale="crore", value=Decimal("0.00000123")
    ) == ["wrong_scale"]


def test_percent_with_actual_scale_passes() -> None:
    assert (
        kinds_for(source="e2", unit="percent", scale="actual", value=Decimal("12.35"))
        == []
    )


def test_lakh_scale_that_matches_is_ok() -> None:
    assert kinds_for(scale="lakh", value=Decimal("12345678")) == []


def test_wrong_scale_when_another_scale_matches() -> None:
    assert kinds_for(scale="lakh", value=Decimal("123456.78")) == ["wrong_scale"]


def test_wrong_value_when_no_scale_matches() -> None:
    assert kinds_for(value=Decimal("123456.79")) == ["wrong_value"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12.34", []),
        ("12.36", []),
        ("12.339", ["wrong_value"]),
        ("12.361", ["wrong_value"]),
    ],
)
def test_tolerance_edge(value: str, expected: list[str]) -> None:
    assert (
        kinds_for(source="e2", unit="percent", scale="actual", value=Decimal(value))
        == expected
    )


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_claim_rejects_non_finite_value(value: str) -> None:
    with pytest.raises(ValidationError):
        make_claim(value=value)


def test_claim_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        make_claim(extra="x")


def test_duplicate_claim_id_is_untraced() -> None:
    draft = Draft(text="Revenue was {c1}.", claims=[make_claim(), make_claim()])
    assert [failure.kind for failure in check(draft, SOURCES)] == ["untraced"]


def test_unknown_placeholder_is_untraced() -> None:
    draft = Draft(text="Revenue was {c2}.", claims=[make_claim()])
    assert [failure.kind for failure in check(draft, SOURCES)] == ["untraced"]


def test_unknown_answer_claim_is_untraced() -> None:
    draft = Draft(text="Revenue was {c1}.", claims=[make_claim()], answer_claims=["c2"])
    assert [failure.kind for failure in check(draft, SOURCES)] == ["untraced"]


def test_known_answer_claim_passes() -> None:
    draft = Draft(text="Revenue was {c1}.", claims=[make_claim()], answer_claims=["c1"])
    assert check(draft, SOURCES) == []


@pytest.mark.parametrize(
    "label",
    [
        "Q1",
        "Q1FY2026",
        "Q1 FY26",
        "Q1 FY2025-26",
        "H1FY26",
        "9M FY26",
        "FY2026",
        "FY26",
        "FY 2025-26",
        "2026-06-30",
        "30 June 2026",
        "30 Jun 2026",
        "June 30, 2026",
        "March 2026",
    ],
)
def test_leak_check_allows_period_labels_and_dates(label: str) -> None:
    draft = Draft(text=f"{label}: {{c1}}", claims=[make_claim()])
    assert check(draft, SOURCES) == []


@pytest.mark.parametrize(
    ("text", "token"),
    [
        ("Sales in 2026 {c1}", "2026"),
        ("Sales in FY2026500 {c1}", "FY2026500"),
        ("Sales in Q15000 {c1}", "Q15000"),
        ("Sales in Q1FY20265 {c1}", "Q1FY20265"),
        ("Sales in 9M FY265 {c1}", "FY265"),
        ("Sales in June 20261 {c1}", "20261"),
        ("Sales in 30 June 20265 {c1}", "20265"),
        ("Sales in Q1 2026 {c1}", "2026"),
        ("Sales grew 1.5 {c1}", "1.5"),
        ("Sales in May 4500 {c1}", "4500"),
        ("Sales in FY 4500 {c1}", "4500"),
    ],
)
def test_leak_check_rejects_stray_numbers(text: str, token: str) -> None:
    [failure] = check(Draft(text=text, claims=[make_claim()]), SOURCES)
    assert failure.kind == "untraced"
    assert token in failure.detail


@pytest.mark.parametrize(
    ("value", "unit", "scale", "text"),
    [
        ("1234567800000", "INR", "crore", "₹1,23,456.78 crore"),
        ("1234567800", "INR", "lakh", "₹12,345.68 lakh"),
        ("15000000", "INR", "crore", "₹1.5 crore"),
        ("5000000", "INR", "actual", "₹50,00,000"),
        ("1000", "INR", "thousand", "₹1 thousand"),
        ("1234567800000", "INR", "actual", "₹12,34,56,78,00,000"),
        ("-1234567800000", "INR", "crore", "-₹1,23,456.78 crore"),
        ("14.9", "INR_per_share", "actual", "₹14.90 per share"),
        ("-14.98", "INR_per_share", "actual", "-₹14.98 per share"),
        ("12.345", "percent", "actual", "12.35%"),
        ("12", "percent", "actual", "12.00%"),
        ("1.25", "times", "actual", "1.25x"),
        ("2.345", "times", "actual", "2.35x"),
    ],
)
def test_render_formats(value: str, unit: Unit, scale: str, text: str) -> None:
    source = replace(
        EVIDENCE, id="e9", value=Decimal(value), unit=unit, tolerance=Decimal(0)
    )
    claim = make_claim(
        source="e9", unit=unit, scale=scale, value=Decimal(value) / SCALES[scale]
    )
    draft = Draft(text="Figure: {c1}", claims=[claim])
    sources = {"e9": source}
    assert check(draft, sources) == []
    assert render(draft, sources) == f"Figure: {text}"


def test_render_uses_the_source_value_not_the_claim() -> None:
    source = replace(PERCENT, value=Decimal("12.356"))
    draft = Draft(
        text="Margin {c1}.",
        claims=[
            make_claim(
                source="e2", unit="percent", scale="actual", value=Decimal("12.35")
            )
        ],
    )
    sources = {"e2": source}
    assert check(draft, sources) == []
    assert render(draft, sources) == "Margin 12.36%."
