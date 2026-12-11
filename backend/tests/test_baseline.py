import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session

from api.config import Settings
from evals import baseline
from evals.baseline import parse_answer
from evals.schema import GoldFact, PageRef, Question
from llm.client import LLMClient
from retrieval.search import Passage

PASSAGE = Passage(
    chunk_id=1,
    company="AAA",
    kind="results",
    period="2026-06-30",
    source="AAA/results-2026-06-30.pdf",
    page=3,
    bbox=[0.0, 0.0, 1.0, 1.0],
    section=None,
    text='Revenue "rose"\nsharply',
    score=0.0,
)


@pytest.mark.parametrize(
    ("reply", "values", "abstained"),
    [
        ("Revenue was 1,23,456 crore.\nANSWER: 1,23,456", [123456], False),
        ("ANSWER: 100;50.5", [100, 50.5], False),
        ("ANSWER: NOT FOUND", [], True),
        ("Revenue was 100 crore.", [], False),
        ("ANSWER: about 5", [], False),
        ("ANSWER: 4\nMore text.\nANSWER: 7", [7], False),
    ],
)
def test_parse_answer(reply: str, values: list[float], abstained: bool) -> None:
    answer = parse_answer(reply)

    assert answer.values == [Decimal(str(value)) for value in values]
    assert answer.abstained is abstained
    assert answer.text == reply


def lookup_question() -> Question:
    return Question(
        id="q",
        type="lookup",
        question="What was revenue?",
        gold=Decimal("100"),
        unit="INR crore",
        gold_facts=[
            GoldFact(
                company="AAA",
                metric="revenue_from_operations",
                period_start=None,
                period_end=date(2026, 6, 30),
                basis="standalone",
            )
        ],
        companies=["AAA"],
        split="dev",
    )


def test_answer_quotes_passages_and_reports_their_pages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    searches: list[tuple[str, dict[str, Any]]] = []

    def fake_search(session: Session, query: str, **filters: Any) -> list[Passage]:
        searches.append((query, filters))
        return [PASSAGE]

    monkeypatch.setattr(baseline, "search", fake_search)
    prompts: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content)["messages"]
        prompts.append(messages[1]["content"])
        body = {
            "choices": [{"message": {"content": "ANSWER: 100"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }
        return httpx.Response(200, json=body)

    config = Settings(
        llm_base_url="https://llm.example/v1",
        llm_api_key=SecretStr("key"),
        llm_model="test-model",
        llm_input_price_per_million=1.0,
        llm_output_price_per_million=1.0,
    )
    client = LLMClient(
        config, cache_dir=tmp_path, transport=httpx.MockTransport(handle)
    )

    result = baseline.answer(Session(), client, lookup_question())

    assert searches == [("What was revenue?", {})]
    assert result.values == [Decimal("100")]
    assert result.retrieved_pages == [
        PageRef(source="AAA/results-2026-06-30.pdf", page=3)
    ]
    assert '"Revenue \\"rose\\"\\nsharply"' in prompts[0]
    assert "AAA/results-2026-06-30.pdf, page 3" in prompts[0]
    assert result.cost == pytest.approx(0.000012)
