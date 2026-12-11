import json
import os
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agent import loop
from agent.loop import MAX_TOKENS, Result, record, run
from agent.tools import Toolbox, ToolError
from checker.check import Failure
from checker.evidence import Evidence
from db.models import Answer
from evals import agent as eval_agent
from evals.schema import GoldFact, PageRef, Question
from llm.client import Completion, LLMClient
from retrieval.search import Passage

BACKEND = Path(__file__).resolve().parent.parent
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

needs_database = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not set"
)

FY2025 = Evidence(
    id="f1",
    company="TCS",
    metric="revenue_from_operations",
    period="FY2025",
    basis="consolidated",
    value=Decimal("1234567800000"),
    unit="INR",
    tolerance=Decimal("5000000"),
    documents=("tcs-2025.pdf",),
)
FY2026 = Evidence(
    id="f2",
    company="TCS",
    metric="revenue_from_operations",
    period="FY2026",
    basis="consolidated",
    value=Decimal("1500000000000"),
    unit="INR",
    tolerance=Decimal("5000000"),
    documents=("tcs-2026.pdf",),
)
PASSAGE = Passage(
    chunk_id=1,
    company="TCS",
    kind="annual-report",
    period="2026-03-31",
    source="tcs-2026.pdf",
    page=3,
    bbox=[0.0, 0.0, 1.0, 1.0],
    section=None,
    text="Revenue from operations was reported in the consolidated statement.",
    score=1.0,
)
SEARCH = json.dumps(
    {"tool": "search_docs", "args": {"query": "revenue", "company": None}}
)
FACTS = json.dumps(
    {
        "tool": "get_facts",
        "args": {
            "companies": ["TCS"],
            "metrics": ["revenue_from_operations"],
            "periods": None,
            "basis": "consolidated",
        },
    }
)
NOT_FOUND = json.dumps({"not_found": "No revenue figures for that company."})
QUESTION = Question(
    id="q",
    type="lookup",
    question="What was TCS revenue?",
    gold=Decimal("123456.78"),
    unit="INR crore",
    gold_facts=[
        GoldFact(
            company="TCS",
            metric="revenue_from_operations",
            period_start=None,
            period_end=date(2025, 3, 31),
            basis="consolidated",
        )
    ],
    companies=["TCS"],
    split="dev",
)


class FakeToolbox(Toolbox):
    def search_docs(self, query: str, company: str | None = None) -> list[Passage]:
        self.passages[PASSAGE.chunk_id] = PASSAGE
        return [PASSAGE]

    def get_facts(
        self,
        companies: list[str],
        metrics: list[str],
        periods: list[str] | None = None,
        basis: str = "consolidated",
    ) -> list[Evidence]:
        if "NOPE" in companies:
            raise ToolError("Unknown company 'NOPE'.")
        self.evidence.update((item.id, item) for item in (FY2025, FY2026))
        return [FY2025, FY2026]


class RecordingSession:
    def __init__(self) -> None:
        self.rolled_back = False

    def rollback(self) -> None:
        self.rolled_back = True


class FlakyToolbox(FakeToolbox):
    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.failures_left = 1

    def search_docs(self, query: str, company: str | None = None) -> list[Passage]:
        if self.failures_left:
            self.failures_left -= 1
            raise RuntimeError("db exploded")
        return super().search_docs(query, company)


class HugePercentToolbox(FakeToolbox):
    def get_facts(
        self,
        companies: list[str],
        metrics: list[str],
        periods: list[str] | None = None,
        basis: str = "consolidated",
    ) -> list[Evidence]:
        item = Evidence(
            id="k1",
            company="TCS",
            metric="revenue_from_operations",
            period="FY2026",
            basis="consolidated",
            value=Decimal("1e30"),
            unit="percent",
            tolerance=Decimal("0.05"),
            documents=("tcs-2026.pdf",),
        )
        self.evidence[item.id] = item
        return [item]


class Scripted:
    def __init__(self, *replies: str, tokens: int = 1) -> None:
        self.replies = iter(replies)
        self.tokens = tokens
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> Completion:
        self.calls.append(list(messages))
        return Completion(next(self.replies), self.tokens, 0, 0.01, 5.0)


def claim(
    claim_id: str, source: str, value: str, period: str, unit: str = "INR"
) -> dict[str, Any]:
    scale = "crore" if unit == "INR" else "actual"
    return {
        "id": claim_id,
        "value": value,
        "unit": unit,
        "scale": scale,
        "metric": "revenue_from_operations",
        "company": "TCS",
        "period": period,
        "basis": "consolidated",
        "source": source,
    }


def answer(
    text: str,
    claims: list[dict[str, Any]] | None = None,
    answer_claims: list[str] | None = None,
    passages: list[int] | None = None,
) -> str:
    body = {
        "text": text,
        "claims": claims or [],
        "answer_claims": answer_claims or [],
        "passages": passages or [],
    }
    return json.dumps({"answer": body})


def test_lookup_is_answered() -> None:
    model = Scripted(
        FACTS,
        answer(
            "Revenue was {c1}.",
            [claim("c1", "f1", "123456.78", "FY2025")],
            ["c1"],
        ),
    )

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "answered"
    assert result.text == "Revenue was ₹1,23,456.78 crore."
    assert result.failures == []
    assert [call["tool"] for call in result.tool_calls] == ["get_facts"]


def test_on_step_reports_each_tool_call() -> None:
    steps: list[str] = []
    model = Scripted(FACTS, SEARCH, NOT_FOUND)

    result = run(
        Session(),
        model,
        "What was TCS revenue?",
        FakeToolbox(Session()),
        on_step=steps.append,
    )

    assert result.verdict == "not_found"
    assert steps == ["get_facts", "search_docs"]


def test_calculation_is_answered() -> None:
    model = Scripted(
        FACTS,
        json.dumps(
            {
                "tool": "calculate",
                "args": {"op": "percent_change", "inputs": ["f1", "f2"]},
            }
        ),
        answer(
            "Revenue grew {c1}.",
            [claim("c1", "k1", "21.50", "FY2026", unit="percent")],
            ["c1"],
        ),
    )

    result = run(Session(), model, "How much did revenue grow?", FakeToolbox(Session()))

    assert result.verdict == "answered"
    assert result.text == "Revenue grew 21.50%."
    assert result.evidence["k1"].formula == "percent_change(f1, f2)"


def test_rejected_draft_is_fixed_on_retry() -> None:
    model = Scripted(
        FACTS,
        answer(
            "Revenue was {c1}.",
            [claim("c1", "f1", "99", "FY2025")],
            ["c1"],
        ),
        answer(
            "Revenue was {c1}.",
            [claim("c1", "f1", "123456.78", "FY2025")],
            ["c1"],
        ),
    )

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "answered"
    assert [failure.kind for failure in result.failures] == ["wrong_value"]
    assert "rejected" in model.calls[2][-1]["content"]


def test_rejected_twice_is_unverified_with_figures_listed() -> None:
    wrong = answer("Revenue was {c1}.", [claim("c1", "f1", "99", "FY2025")], ["c1"])
    model = Scripted(FACTS, wrong, wrong)

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "unverified"
    assert len(result.failures) == 2
    assert result.text == (
        "I could not verify this figure.\n"
        "TCS revenue_from_operations FY2025 consolidated: ₹1,23,456.78 crore\n"
        "TCS revenue_from_operations FY2026 consolidated: ₹1,50,000 crore"
    )


def test_not_found_is_taken_from_a_fenced_reply() -> None:
    model = Scripted(f"```json\n{NOT_FOUND}\n```")

    result = run(Session(), model, "What was TCS profit?", FakeToolbox(Session()))

    assert result.verdict == "not_found"
    assert result.text == "I could not find this in the filings."


def test_invalid_replies_are_fed_back_and_count_as_steps() -> None:
    bad_shape = '{"tool": "search_docs", "args": {"query": "x", "extra": 1}}'
    model = Scripted("Sorry, here it is.", bad_shape, NOT_FOUND)

    result = run(Session(), model, "What was TCS profit?", FakeToolbox(Session()))

    assert result.verdict == "not_found"
    assert len(model.calls) == 3
    assert "JSON" in model.calls[1][-1]["content"]
    assert "JSON" in model.calls[2][-1]["content"]


def test_huge_claim_value_is_rejected() -> None:
    huge = answer(
        "Revenue was {c1}.",
        [claim("c1", "f1", "1e999999", "FY2025")],
        ["c1"],
    )
    model = Scripted(FACTS, huge, NOT_FOUND)

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "not_found"
    assert [failure.kind for failure in result.failures] == ["wrong_value"]
    assert "rejected" in model.calls[2][-1]["content"]


def test_duplicate_keys_are_fed_back() -> None:
    model = Scripted('{"not_found": "a", "not_found": "b"}', NOT_FOUND)

    result = run(Session(), model, "What was TCS profit?", FakeToolbox(Session()))

    assert result.verdict == "not_found"
    assert len(model.calls) == 2
    assert "JSON" in model.calls[1][-1]["content"]


def test_tool_error_is_sent_back() -> None:
    nope = json.dumps(
        {
            "tool": "get_facts",
            "args": {"companies": ["NOPE"], "metrics": [], "basis": "consolidated"},
        }
    )
    model = Scripted(nope, NOT_FOUND)

    result = run(Session(), model, "What was NOPE revenue?", FakeToolbox(Session()))

    assert result.tool_calls[0]["error"] == "Unknown company 'NOPE'."
    assert model.calls[1][-1]["content"] == "Error: Unknown company 'NOPE'."


def test_tool_failure_rolls_back_and_is_sent_back() -> None:
    recording = RecordingSession()
    toolbox = FlakyToolbox(cast(Session, recording))
    model = Scripted(SEARCH, SEARCH, NOT_FOUND)

    result = run(Session(), model, "What was TCS revenue?", toolbox)

    assert result.verdict == "not_found"
    assert recording.rolled_back
    assert result.tool_calls[0]["error"] == "db exploded"
    assert "error" not in result.tool_calls[1]
    assert model.calls[1][-1]["content"] == "Error: db exploded"


def test_huge_percent_is_answered() -> None:
    model = Scripted(
        FACTS,
        answer(
            "Grew {c1}.",
            [claim("c1", "k1", "1e30", "FY2026", unit="percent")],
            ["c1"],
        ),
    )

    result = run(
        Session(), model, "How much did revenue grow?", HugePercentToolbox(Session())
    )

    assert result.verdict == "answered"
    assert result.text == f"Grew {Decimal('1e30'):f}.00%."


def test_step_limit_is_unverified() -> None:
    model = Scripted(*[SEARCH] * loop.MAX_STEPS)

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "unverified"
    assert len(model.calls) == loop.MAX_STEPS


def test_token_budget_stops_the_loop() -> None:
    model = Scripted(SEARCH, SEARCH, SEARCH, tokens=MAX_TOKENS // 2 + 1)

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "unverified"
    assert len(model.calls) == 2


def test_unknown_passage_id_is_rejected() -> None:
    model = Scripted(
        SEARCH,
        answer("See the filing.", passages=[99]),
        NOT_FOUND,
    )

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert [failure.kind for failure in result.failures] == ["untraced"]
    assert result.verdict == "not_found"


def test_draft_with_nothing_sourced_is_rejected() -> None:
    model = Scripted(
        SEARCH,
        answer("Revenue is known."),
        answer("The filing says so.", passages=[1]),
    )

    result = run(Session(), model, "What was TCS revenue?", FakeToolbox(Session()))

    assert result.verdict == "answered"
    assert [failure.kind for failure in result.failures] == ["untraced"]
    assert result.cited == [PASSAGE]
    assert result.retrieved == [PASSAGE]


def test_eval_adapter_converts_to_crore_in_claim_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(loop, "Toolbox", FakeToolbox)
    monkeypatch.setattr(loop, "record", lambda session, question, result: None)
    model = Scripted(
        SEARCH,
        FACTS,
        answer(
            "{c2} then {c1}.",
            [
                claim("c1", "f2", "150000", "FY2026"),
                claim("c2", "f1", "123456.78", "FY2025"),
            ],
            ["c2", "c1"],
            passages=[1],
        ),
    )
    result = eval_agent.answer(Session(), cast(LLMClient, model), QUESTION)

    assert result.values == [Decimal("123456.78"), Decimal("150000")]
    assert result.abstained is False
    assert result.failures == []
    assert result.retrieved_pages == [PageRef(source="tcs-2026.pdf", page=3)]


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


@needs_database
def test_record_saves_the_verdict_and_failures(engine: Engine) -> None:
    result = Result(
        verdict="unverified",
        text="I could not verify this figure.",
        draft=None,
        evidence={},
        cited=[],
        retrieved=[],
        failures=[Failure("wrong_value", "c1 value 99 crore is off.")],
        tool_calls=[{"tool": "search_docs", "args": {"query": "revenue"}}],
        cost=0.5,
        latency_ms=12.0,
    )

    with Session(engine) as session:
        record(session, "What was TCS revenue?", result)

    with Session(engine) as session:
        row = session.scalars(select(Answer)).one()
        assert row.verdict == "unverified"
        assert row.failure_types == ["wrong_value"]
        assert row.claims == []
        assert row.tool_calls == [{"tool": "search_docs", "args": {"query": "revenue"}}]
