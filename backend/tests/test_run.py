import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from api.config import Settings
from evals import baseline, run
from evals.report import load_results
from llm.client import LLMClient
from retrieval.search import Passage


def question(question_id: str, text: str, split: str, company: str) -> dict[str, Any]:
    return {
        "id": question_id,
        "type": "lookup",
        "question": text,
        "gold": "100",
        "unit": "INR crore",
        "gold_facts": [
            {
                "company": company,
                "metric": "revenue_from_operations",
                "period_start": None,
                "period_end": "2026-06-30",
                "basis": "standalone",
            }
        ],
        "companies": [company],
        "split": split,
    }


def write_benchmark(path: Path) -> Path:
    benchmark = {
        "version": "test",
        "split": {"dev": ["AAA"], "test": ["BBB"]},
        "questions": [
            question("dev-ok", "What was AAA revenue?", "dev", "AAA"),
            question("dev-boom", "What was AAA profit? boom", "dev", "AAA"),
            question("test-ok", "What was BBB revenue?", "test", "BBB"),
        ],
    }
    path.write_text(json.dumps(benchmark), encoding="utf-8")
    return path


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake_search(session: Any, query: str, **filters: Any) -> list[Passage]:
        return [
            Passage(
                chunk_id=1,
                company="AAA",
                kind="results",
                period="2026-06-30",
                source="AAA/results-2026-06-30.pdf",
                page=3,
                bbox=[0.0, 0.0, 1.0, 1.0],
                section=None,
                text="Revenue was 100 crore.",
                score=1.0,
            )
        ]

    def handle(request: httpx.Request) -> httpx.Response:
        content = request.content.decode("utf-8")
        if "boom" in content:
            return httpx.Response(500)
        body = {
            "choices": [{"message": {"content": "ANSWER: 100"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }
        return httpx.Response(200, json=body)

    config = Settings(
        database_url="postgresql+psycopg://user:pass@localhost/tieout",
        llm_base_url="https://llm.example/v1",
        llm_api_key=SecretStr("sk-test-secret-key"),
        llm_model="test-model",
        llm_input_price_per_million=1.0,
        llm_output_price_per_million=1.0,
    )

    def make_client(_: Settings, *, offline: bool = False) -> LLMClient:
        return LLMClient(
            config,
            cache_dir=tmp_path / "cache",
            offline=offline,
            backoff=0,
            transport=httpx.MockTransport(handle),
        )

    monkeypatch.setattr(baseline, "search", fake_search)
    monkeypatch.setattr(run, "settings", config)
    monkeypatch.setattr(run, "LLMClient", make_client)


def test_one_failing_question_is_recorded_and_the_rest_kept(
    wired: None, tmp_path: Path
) -> None:
    benchmark = write_benchmark(tmp_path / "bench.json")
    out = tmp_path / "results" / "baseline-dev.json"

    code = run.main(
        [
            "--system",
            "baseline",
            "--benchmark",
            str(benchmark),
            "--split",
            "dev",
            "--out",
            str(out),
        ]
    )

    assert code == 1
    raw = json.loads(out.read_text(encoding="utf-8"))
    rows = {row["id"]: row for row in raw["answers"]}
    assert set(rows) == {"dev-ok", "dev-boom"}
    assert rows["dev-ok"]["values"] == ["100"]
    assert rows["dev-ok"]["pages"] == [
        {"source": "AAA/results-2026-06-30.pdf", "page": 3}
    ]
    assert "error" in rows["dev-boom"]
    assert "sk-test-secret-key" not in out.read_text(encoding="utf-8")
    assert "| overall | 2 | 50.0%" in out.with_suffix(".md").read_text(encoding="utf-8")
    assert len(load_results(out)) == 2


def test_clean_run_exits_zero(wired: None, tmp_path: Path) -> None:
    benchmark = write_benchmark(tmp_path / "bench.json")
    out = tmp_path / "test-split.json"

    code = run.main(
        [
            "--system",
            "baseline",
            "--benchmark",
            str(benchmark),
            "--split",
            "test",
            "--limit",
            "1",
            "--out",
            str(out),
        ]
    )

    assert code == 0
    assert [pair[0].id for pair in load_results(out)] == ["test-ok"]
