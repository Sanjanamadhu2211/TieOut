from decimal import Decimal

import pytest

from checker.check import Claim, Draft, check
from checker.evidence import Evidence
from evals.mutations import make_mutants

EVIDENCE = {
    "e1": Evidence(
        id="e1",
        company="INFY",
        metric="revenue_from_operations",
        period="FY2026",
        basis="consolidated",
        value=Decimal("1234567800000"),
        unit="INR",
        tolerance=Decimal("0.5"),
        documents=("doc1",),
    )
}
DRAFT = Draft(
    text="INFY revenue_from_operations FY2026 was {c1}.",
    claims=[
        Claim(
            id="c1",
            value=Decimal("123456.78"),
            unit="INR",
            scale="crore",
            metric="revenue_from_operations",
            company="INFY",
            period="FY2026",
            basis="consolidated",
            source="e1",
        )
    ],
)
MUTANTS: dict[str, Draft] = {
    mutant.kind: mutant.draft for mutant in make_mutants(DRAFT, seed=1)
}
CAUGHT = [
    "wrong_value",
    "wrong_company",
    "wrong_metric",
    "wrong_period",
    "wrong_basis",
    "wrong_scale",
    "untraced",
]


def test_correct_draft_passes() -> None:
    assert check(DRAFT, EVIDENCE) == []


@pytest.mark.parametrize("kind", CAUGHT)
def test_mutant_fails_with_its_own_kind_only(kind: str) -> None:
    assert {failure.kind for failure in check(MUTANTS[kind], EVIDENCE)} == {kind}


def test_prose_mutant_names_another_company() -> None:
    text = MUTANTS["prose_company"].text
    assert "INFY" not in text
    assert "revenue_from_operations FY2026 was {c1}." in text


def test_every_mutant_differs_from_the_draft() -> None:
    assert all(draft != DRAFT for draft in MUTANTS.values())


def test_same_seed_gives_same_mutants() -> None:
    assert make_mutants(DRAFT, seed=7) == make_mutants(DRAFT, seed=7)


def test_draft_without_company_in_text_has_no_prose_mutant() -> None:
    draft = DRAFT.model_copy(update={"text": "Revenue was {c1}."})
    assert "prose_company" not in {mutant.kind for mutant in make_mutants(draft, 1)}
