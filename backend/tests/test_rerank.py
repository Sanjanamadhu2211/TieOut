import pytest

import retrieval.search as search_module
from api.config import settings
from retrieval.search import Passage, rerank_candidates


def passage(chunk_id: int, text: str) -> Passage:
    return Passage(
        chunk_id, "AAA", "results", "2026-06-30", "a.pdf", 1, [0.0] * 4, None, text, 0.0
    )


def length_scorer(query: str, texts: list[str]) -> list[float]:
    return [float(len(text)) for text in texts]


def test_rerank_orders_by_scorer_and_keeps_limit() -> None:
    candidates = [passage(1, "ab"), passage(2, "abcd"), passage(3, "abc")]

    found = rerank_candidates("q", candidates, length_scorer, limit=2)

    assert [item.chunk_id for item in found] == [2, 3]
    assert [item.score for item in found] == [4.0, 3.0]


def test_rerank_without_candidates_skips_the_scorer() -> None:
    def fail(query: str, texts: list[str]) -> list[float]:
        raise AssertionError("scorer should not run")

    assert rerank_candidates("q", [], fail, limit=5) == []


def test_default_scoring_uses_the_bundled_reranker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Bundled:
        def rerank(self, query: str, texts: list[str]) -> list[float]:
            return [0.5 for _ in texts]

    monkeypatch.setattr(settings, "reranker_model", None)
    monkeypatch.setattr(search_module, "_reranker", Bundled)

    assert search_module._score("q", ["a", "b"]) == [0.5, 0.5]


def test_configured_reranker_replaces_the_bundled_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Trained:
        def score(self, query: str, texts: list[str]) -> list[float]:
            return [1.0 for _ in texts]

    def fake_load(model_dir: str) -> Trained:
        assert model_dir == "models/rerank"
        return Trained()

    monkeypatch.setattr(settings, "reranker_model", "models/rerank")
    monkeypatch.setattr(search_module, "_onnx_reranker", fake_load)

    assert search_module._score("q", ["a"]) == [1.0]
