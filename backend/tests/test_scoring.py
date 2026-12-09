from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from evals.report import render
from evals.schema import GoldFact, PageRef, Question
from evals.scoring import (
    Answer,
    Pair,
    numeric_match,
    p95,
    recall_at_5,
    score,
    summarize,
)

GOLD_FACT = GoldFact(
    company="AAA",
    metric="revenue_from_operations",
    period_start=None,
    period_end=date(2026, 6, 30),
    basis="standalone",
)


def _question(**changes: Any) -> Question:
    fields: dict[str, Any] = {
        "id": "q",
        "type": "lookup",
        "question": "?",
        "gold": Decimal("100"),
        "unit": "INR crore",
        "tolerance": Decimal("0.01"),
        "gold_facts": [GOLD_FACT],
        "companies": ["AAA"],
        "split": "dev",
    }
    fields.update(changes)
    return Question.model_validate(fields)


def _pair(question: Question, **changes: Any) -> Pair:
    return question, Answer(**changes)


PAGE_1 = PageRef(source="AAA/results.pdf", page=1)
PAGE_2 = PageRef(source="AAA/results.pdf", page=2)


@pytest.mark.parametrize(
    ("value", "matches"),
    [
        ("99", True),
        ("101", True),
        ("98.99", False),
        ("101.01", False),
        ("100", True),
    ],
)
def test_tolerance_edges_are_inclusive(value: str, matches: bool) -> None:
    answer = Answer(values=[Decimal(value)])

    assert numeric_match(_question(), answer) is matches


def test_zero_gold_needs_an_exact_zero() -> None:
    question = _question(gold=Decimal("0"))

    assert numeric_match(question, Answer(values=[Decimal("0")]))
    assert not numeric_match(question, Answer(values=[Decimal("0.0001")]))


def test_missing_or_extra_values_are_wrong() -> None:
    question = _question()

    assert not numeric_match(question, Answer())
    assert not numeric_match(question, Answer(values=[Decimal("100"), Decimal("100")]))


def test_abstention_is_never_numerically_correct() -> None:
    answer = Answer(values=[Decimal("100")], abstained=True)

    assert not numeric_match(_question(), answer)


def test_comparison_accepts_either_order() -> None:
    question = _question(
        id="c",
        type="comparison",
        gold=[Decimal("100"), Decimal("50")],
        gold_facts=[GOLD_FACT, GOLD_FACT],
        companies=["AAA", "BBB"],
    )

    assert numeric_match(question, Answer(values=[Decimal("50"), Decimal("100")]))


def test_trend_needs_the_right_order() -> None:
    question = _question(
        id="t",
        type="trend",
        gold=[Decimal("1"), Decimal("2"), Decimal("3"), Decimal("4")],
        gold_facts=[GOLD_FACT] * 4,
    )

    assert numeric_match(
        question,
        Answer(values=[Decimal("1"), Decimal("2"), Decimal("3"), Decimal("4")]),
    )
    assert not numeric_match(
        question,
        Answer(values=[Decimal("4"), Decimal("3"), Decimal("2"), Decimal("1")]),
    )


def test_recall_counts_only_the_top_five_pages() -> None:
    question = _question(
        id="text",
        type="text",
        gold="revenue rose",
        gold_facts=[],
        gold_pages=[PAGE_1, PAGE_2],
    )
    answer = Answer(
        retrieved_pages=[PageRef(source="AAA/results.pdf", page=p) for p in range(3, 8)]
        + [PAGE_1]
    )

    assert recall_at_5(question, answer) == 0.0
    assert recall_at_5(question, Answer(retrieved_pages=[PAGE_2, PAGE_1])) == 1.0
    assert recall_at_5(question, Answer(retrieved_pages=[PAGE_2])) == 0.5


def test_p95_uses_nearest_rank() -> None:
    assert p95([float(value) for value in range(1, 21)]) == 19.0
    assert p95([]) is None


def test_summary_reports_each_metric() -> None:
    lookup = _question()
    unanswerable = _question(
        id="u",
        type="unanswerable",
        gold="unanswerable",
        gold_facts=[],
    )
    text = _question(
        id="t",
        type="text",
        gold="revenue rose",
        gold_facts=[],
        gold_pages=[PAGE_1],
    )
    pairs = [
        _pair(lookup, values=[Decimal("100")], latency_ms=10, cost=0.02),
        _pair(lookup, values=[Decimal("500")], latency_ms=30, cost=0.04),
        _pair(unanswerable, abstained=True, latency_ms=20, cost=0.0),
        _pair(unanswerable, values=[Decimal("1")], latency_ms=40, cost=0.0),
        _pair(
            text, text="revenue rose", retrieved_pages=[PAGE_1], latency_ms=50, cost=0.1
        ),
    ]

    overall = summarize(pairs)

    assert overall.count == 5
    assert overall.numeric_accuracy == 0.5
    assert overall.coverage == 0.8
    assert overall.abstention_accuracy == 0.5
    assert overall.recall_at_5 == 1.0
    assert overall.p95_latency_ms == 50
    assert overall.mean_cost == pytest.approx(0.032)


def test_score_breaks_down_by_type() -> None:
    lookup = _question()
    pairs = [
        _pair(lookup, values=[Decimal("100")], latency_ms=10, cost=0.01),
        _pair(lookup, abstained=True, latency_ms=10, cost=0.01),
    ]

    scores = score(pairs)

    assert set(scores) == {"overall", "lookup"}
    assert scores["lookup"] == scores["overall"]
    assert scores["lookup"].numeric_accuracy == 0.5


def test_render_has_a_row_per_type() -> None:
    lookup = _question()
    scores = score([_pair(lookup, values=[Decimal("100")], latency_ms=12.5, cost=0.5)])

    table = render(scores)

    assert "| overall | 1 | 100.0% | 100.0%" in table
    assert "| lookup | 1 | 100.0% | 100.0%" in table


def test_render_counts_checker_failures_only_when_present() -> None:
    lookup = _question()
    scores = score([_pair(lookup, values=[Decimal("100")])])

    assert "Checker failures" not in render(scores)

    table = render(scores, ["wrong_value", "untraced", "wrong_value"])

    assert "| wrong_value | 2 |" in table
    assert "| untraced | 1 |" in table
