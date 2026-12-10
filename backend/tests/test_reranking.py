import pytest
from sqlalchemy.orm import Session

from api.config import settings
from evals import reranking
from evals.schema import Question
from retrieval.search import Passage


def text_question() -> Question:
    return Question.model_validate(
        {
            "id": "dev-1",
            "type": "text",
            "question": "What did the company say about margins?",
            "gold": "Margins improved.",
            "unit": "text",
            "gold_pages": [{"source": "a.pdf", "page": 2}],
            "companies": ["AAA"],
            "split": "dev",
        }
    )


def passage(source: str, page: int) -> Passage:
    return Passage(
        1, "AAA", "results", "2026-06-30", source, page, [0.0] * 4, None, "text", 0.0
    )


def fake_search(
    session: Session, query: str, *, limit: int = 5, rerank: bool = True
) -> list[Passage]:
    if rerank:
        return [passage("a.pdf", 2)]
    return [passage("c.pdf", 1)]


@pytest.fixture
def searches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reranking, "search", fake_search)


def test_without_a_configured_reranker_only_the_plain_column_is_reported(
    monkeypatch: pytest.MonkeyPatch, searches: None
) -> None:
    monkeypatch.setattr(settings, "reranker_model", None)

    report = reranking.compare(Session(), [text_question()])

    assert "without re-ranker" in report
    assert "with re-ranker" not in report
    assert "0.0%" in report


def test_a_configured_reranker_adds_its_column(
    monkeypatch: pytest.MonkeyPatch, searches: None
) -> None:
    monkeypatch.setattr(settings, "reranker_model", "models/rerank-int8")

    report = reranking.compare(Session(), [text_question()])

    assert "| dev-1 | 0.0% |" in report
    assert "100.0%" in report
    assert "with re-ranker" in report


def test_questions_without_gold_pages_are_skipped(
    monkeypatch: pytest.MonkeyPatch, searches: None
) -> None:
    monkeypatch.setattr(settings, "reranker_model", None)

    report = reranking.compare(Session(), [])

    assert "No questions with gold pages." in report
