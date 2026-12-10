from datetime import date
from decimal import Decimal

import pytest

from checker.evidence import Evidence
from evals.judge import UNPARSEABLE, Judge, Verdict, parse_verdict
from evals.judge_compare import Outcome, Row, markdown, run, summarize, to_json
from evals.schema import Benchmark, GoldFact, Question, Splits
from llm.client import Completion


class FakeModel:
    def __init__(self, text: str) -> None:
        self.text = text
        self.messages: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> Completion:
        self.messages.append(messages)
        return Completion(self.text, 0, 0, 0.0, 0.0)


EVIDENCE = Evidence(
    id="e1",
    company="INFY",
    metric="revenue_from_operations",
    period="FY2026",
    basis="consolidated",
    value=Decimal("1234567800000"),
    unit="INR",
    tolerance=Decimal("0.5"),
    documents=(),
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            '{"supported": true, "reason": "all figures match"}',
            Verdict(True, "all figures match"),
        ),
        ('{"reason": "x", "supported": false}', Verdict(False, "x")),
    ],
)
def test_strict_json_is_parsed(text: str, expected: Verdict) -> None:
    assert parse_verdict(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "yes",
        "```json\n" + '{"supported": true, "reason": "ok"}' + "\n```",
        '{"supported": "true", "reason": "ok"}',
        '{"supported": 1, "reason": "ok"}',
        '{"supported": true}',
        '{"supported": true, "reason": 3}',
        '{"supported": true, "reason": "ok", "confidence": 0.9}',
        '[true, "ok"]',
    ],
)
def test_anything_else_is_rejected(text: str) -> None:
    assert parse_verdict(text) == UNPARSEABLE
    assert not UNPARSEABLE.supported


def test_judge_sends_question_answer_and_rows() -> None:
    model = FakeModel('{"supported": true, "reason": "ok"}')
    judge = Judge(model)

    verdict = judge.check("What was revenue?", "It was 12 crore.", [EVIDENCE])

    assert verdict.supported
    assert judge.calls == 1
    user = model.messages[0][1]["content"]
    assert "What was revenue?" in user
    assert "It was 12 crore." in user
    assert "e1: INFY, revenue_from_operations, FY2026, consolidated" in user


def test_judge_reads_garbage_as_reject() -> None:
    assert not Judge(FakeModel("I think so")).check("q", "a", [EVIDENCE]).supported


def test_rows_give_false_accept_and_false_reject_rates() -> None:
    outcomes = [
        Outcome("correct", True, True),
        Outcome("correct", False, True),
        Outcome("wrong_value", True, False),
        Outcome("wrong_value", False, False),
        Outcome("wrong_value", True, True),
        Outcome("wrong_value", False, False),
    ]
    rows = {row.kind: row for row in summarize(outcomes)}

    assert rows["correct"] == Row("correct", 2, 1, 2)
    assert rows["correct"].checker_rate == 0.5
    assert rows["correct"].judge_rate == 0.0
    assert rows["wrong_value"].checker_rate == 0.5
    assert rows["wrong_value"].judge_rate == 0.25


def test_empty_kind_has_no_rate() -> None:
    assert Row("wrong_value", 0, 0, 0).checker_rate is None


def test_markdown_and_json_report() -> None:
    rows = [Row("correct", 4, 4, 3), Row("wrong_value", 4, 0, 2)]

    table = markdown(rows, judge_calls=8)

    assert "| correct answers (false rejects) | 4 | 0.0% | 25.0% |" in table
    assert "| wrong_value | 4 | 0.0% | 50.0% |" in table
    assert "LLM calls: checker 0, judge 8." in table
    assert to_json(rows, 8, seed=3)["llm_calls"] == {"checker": 0, "judge": 8}
    assert to_json(rows, 8, seed=3)["rows"][1]["judge_rate"] == 0.5


def test_run_builds_correct_and_mutated_cases_from_gold_facts() -> None:
    question = Question(
        id="lookup-1",
        type="lookup",
        question="What was INFY revenue for FY2026, consolidated, in rupees crore?",
        gold=Decimal("123456.78"),
        unit="INR crore",
        gold_facts=[
            GoldFact(
                company="INFY",
                metric="revenue_from_operations",
                period_start=date(2025, 4, 1),
                period_end=date(2026, 3, 31),
                basis="consolidated",
            )
        ],
        companies=["INFY"],
        split="dev",
    )
    benchmark = Benchmark(
        version="test",
        split=Splits(dev=["INFY"], test=[]),
        questions=[question],
    )
    model = FakeModel('{"supported": true, "reason": "ok"}')
    judge = Judge(model)

    outcomes = run(benchmark, judge, seed=1)

    kinds = [outcome.kind for outcome in outcomes]
    assert kinds[0] == "correct"
    assert "wrong_value" in kinds
    assert judge.calls == len(outcomes)
    assert all(
        outcome.checker_accepts for outcome in outcomes if outcome.kind == "correct"
    )
    assert all(
        not outcome.checker_accepts
        for outcome in outcomes
        if outcome.kind in ("wrong_company", "wrong_scale", "untraced")
    )
    assert all(outcome.judge_accepts for outcome in outcomes)
    rendered = model.messages[0][1]["content"]
    assert "INFY revenue_from_operations FY2026 was ₹1,23,456.78 crore." in rendered
