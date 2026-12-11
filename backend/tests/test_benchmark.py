import copy
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from evals.schema import Benchmark, main

GOLD_FACT = {
    "company": "AAA",
    "metric": "revenue_from_operations",
    "period_start": "2025-04-01",
    "period_end": "2025-06-30",
    "basis": "standalone",
}
PAGE = {"source": "AAA/results-2025-06-30.pdf", "page": 4}


def _question(**changes: Any) -> dict[str, Any]:
    question: dict[str, Any] = {
        "id": "lookup-AAA-1",
        "type": "lookup",
        "question": "What was AAA revenue for Q1 FY2026, standalone, in rupees crore?",
        "gold": "1000",
        "unit": "INR crore",
        "tolerance": "0.005",
        "gold_facts": [GOLD_FACT],
        "companies": ["AAA"],
        "split": "dev",
    }
    question.update(changes)
    return question


def _benchmark(*questions: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": "0.1",
        "split": {"dev": ["AAA", "CCC"], "test": ["BBB"]},
        "questions": list(questions),
    }


def _check(data: dict[str, Any]) -> None:
    Benchmark.model_validate(data)


def test_valid_benchmark_is_accepted() -> None:
    _check(_benchmark(_question()))


def test_numeric_gold_comes_back_as_decimal() -> None:
    dumped = Benchmark.model_validate(_benchmark(_question())).model_dump_json()
    benchmark = Benchmark.model_validate_json(dumped)

    assert benchmark.questions[0].gold == Decimal("1000")
    assert benchmark.questions[0].tolerance == Decimal("0.005")


def test_duplicate_ids_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate question id"):
        _check(_benchmark(_question(), _question()))


def test_company_in_other_split_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not in the test split"):
        _check(_benchmark(_question(split="test")))


def test_company_missing_from_split_lists_is_rejected() -> None:
    data = _benchmark(
        _question(companies=["ZZZ"], gold_facts=[{**GOLD_FACT, "company": "ZZZ"}])
    )

    with pytest.raises(ValidationError, match="ZZZ is not in the dev split"):
        _check(data)


def test_company_in_both_splits_is_rejected() -> None:
    data = _benchmark(_question())
    data["split"]["test"] = ["AAA"]

    with pytest.raises(ValidationError, match="both dev and test"):
        _check(data)


def test_lookup_with_two_gold_facts_is_rejected() -> None:
    with pytest.raises(ValidationError, match="needs 1 gold facts"):
        _check(_benchmark(_question(gold_facts=[GOLD_FACT, GOLD_FACT])))


def test_lookup_with_list_gold_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must be a single value"):
        _check(_benchmark(_question(gold=["1000"])))


def test_comparison_needs_two_values_and_two_companies() -> None:
    comparison = _question(
        id="comparison-1",
        type="comparison",
        gold=["1000", "900"],
        companies=["AAA"],
        gold_facts=[GOLD_FACT, GOLD_FACT],
    )

    with pytest.raises(ValidationError, match="needs 2 gold facts and 2 company"):
        _check(_benchmark(comparison))


def test_trend_needs_between_four_and_eight_quarters() -> None:
    trend = _question(
        id="trend-1",
        type="trend",
        gold=["1", "2", "3"],
        gold_facts=[GOLD_FACT] * 3,
    )

    with pytest.raises(ValidationError, match="4 to 8 quarters"):
        _check(_benchmark(trend))


def test_trend_with_four_quarters_is_accepted() -> None:
    trend = _question(
        id="trend-1",
        type="trend",
        gold=["1", "2", "3", "4"],
        gold_facts=[GOLD_FACT] * 4,
    )

    _check(_benchmark(trend))


def test_numeric_question_with_text_gold_is_rejected() -> None:
    with pytest.raises(ValidationError, match="need numeric gold"):
        _check(_benchmark(_question(gold="about 1000 crore")))


def test_unanswerable_needs_the_marker() -> None:
    unanswerable = _question(
        id="unanswerable-1",
        type="unanswerable",
        gold="1000",
        gold_facts=[],
    )

    with pytest.raises(ValidationError, match="only the gold marker"):
        _check(_benchmark(unanswerable))


def test_unanswerable_without_facts_is_accepted() -> None:
    unanswerable = _question(
        id="unanswerable-1",
        type="unanswerable",
        gold="unanswerable",
        gold_facts=[],
    )

    _check(_benchmark(unanswerable))


def test_text_question_needs_pages() -> None:
    text = _question(
        id="text-1",
        type="text",
        gold="Revenue rose in the quarter.",
        gold_facts=[],
    )

    with pytest.raises(ValidationError, match="need pages"):
        _check(_benchmark(text))


def test_text_question_with_pages_is_accepted() -> None:
    text = _question(
        id="text-1",
        type="text",
        gold="Revenue rose in the quarter.",
        gold_facts=[],
        gold_pages=[PAGE],
    )

    _check(_benchmark(text))


def test_non_finite_gold_is_rejected() -> None:
    with pytest.raises(ValidationError, match="finite"):
        _check(_benchmark(_question(gold="NaN")))


def test_negative_tolerance_is_rejected() -> None:
    with pytest.raises(ValidationError, match="tolerance is negative"):
        _check(_benchmark(_question(tolerance="-0.1")))


def test_unknown_field_is_rejected() -> None:
    data = copy.deepcopy(_benchmark(_question()))
    data["questions"][0]["extra"] = 1

    with pytest.raises(ValidationError, match="Extra inputs"):
        _check(data)


def test_cli_passes_valid_file_and_fails_bad_one(tmp_path: Path) -> None:
    good = tmp_path / "good.json"
    bad = tmp_path / "bad.json"
    good.write_text(Benchmark.model_validate(_benchmark(_question())).model_dump_json())
    bad.write_text("{not json")

    assert main([str(good)]) == 0
    assert main([str(good), str(bad)]) == 1
