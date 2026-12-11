import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from api.config import Settings
from llm.client import LLMClient, LLMError

API_KEY = "sk-test-secret-key"
MESSAGES = [{"role": "user", "content": "What is 2+2?"}]


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "llm_base_url": "https://llm.example/v1",
        "llm_api_key": SecretStr(API_KEY),
        "llm_model": "test-model",
        "llm_fallback_model": None,
        "llm_input_price_per_million": 1.0,
        "llm_output_price_per_million": 2.0,
    }
    values.update(overrides)
    return Settings(**values)


def ok(text: str = "ANSWER: 4") -> httpx.Response:
    body = {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
    }
    return httpx.Response(200, json=body)


def replies(
    *responses: httpx.Response,
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    requests: list[httpx.Request] = []
    queue = list(responses)

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return httpx.MockTransport(handle), requests


def client_for(
    tmp_path: Path, transport: httpx.BaseTransport, **overrides: Any
) -> LLMClient:
    return LLMClient(
        make_settings(**overrides),
        cache_dir=tmp_path / "cache",
        backoff=0,
        transport=transport,
    )


def test_completion_carries_tokens_and_cost(tmp_path: Path) -> None:
    transport, requests = replies(ok())

    completion = client_for(tmp_path, transport).complete(MESSAGES)

    assert completion.text == "ANSWER: 4"
    assert completion.input_tokens == 1000
    assert completion.output_tokens == 500
    assert completion.cost == pytest.approx(0.002)
    body = json.loads(requests[0].content)
    assert body["temperature"] == 0
    assert body["model"] == "test-model"
    assert requests[0].headers["Authorization"] == f"Bearer {API_KEY}"


def test_cache_hit_skips_the_network(tmp_path: Path) -> None:
    transport, requests = replies(ok())
    client = client_for(tmp_path, transport)

    first = client.complete(MESSAGES)
    second = client.complete(MESSAGES)

    assert second == first
    assert len(requests) == 1
    assert len(list((tmp_path / "cache").glob("*.json"))) == 1
    assert list((tmp_path / "cache").glob("*.tmp")) == []


def test_a_cache_write_failure_still_returns_the_answer(tmp_path: Path) -> None:
    transport, _ = replies(ok())
    (tmp_path / "cache").write_text("a file, not a folder")

    completion = client_for(tmp_path, transport).complete(MESSAGES)

    assert completion.text == "ANSWER: 4"


def test_offline_serves_cache_and_refuses_misses(tmp_path: Path) -> None:
    transport, _ = replies(ok())
    online = client_for(tmp_path, transport)
    expected = online.complete(MESSAGES)

    offline = LLMClient(
        make_settings(),
        cache_dir=tmp_path / "cache",
        offline=True,
        transport=httpx.MockTransport(lambda request: pytest.fail("network used")),
    )

    assert offline.complete(MESSAGES) == expected
    with pytest.raises(LLMError, match="offline"):
        offline.complete([{"role": "user", "content": "something new"}])


def test_retries_rate_limits_and_server_errors(tmp_path: Path) -> None:
    transport, requests = replies(httpx.Response(429), ok())

    completion = client_for(tmp_path, transport).complete(MESSAGES)

    assert completion.text == "ANSWER: 4"
    assert len(requests) == 2


def test_gives_up_after_the_retries(tmp_path: Path) -> None:
    transport, requests = replies(httpx.Response(500))

    with pytest.raises(LLMError, match="after 2 attempts: HTTP 500"):
        client_for(tmp_path, transport).complete(MESSAGES)
    assert len(requests) == 2


def test_client_errors_are_not_retried(tmp_path: Path) -> None:
    transport, requests = replies(httpx.Response(401))

    with pytest.raises(LLMError, match="HTTP 401"):
        client_for(tmp_path, transport).complete(MESSAGES)
    assert len(requests) == 1


def test_fallback_model_answers_when_the_main_one_fails(tmp_path: Path) -> None:
    transport, requests = replies(httpx.Response(404), ok("ANSWER: 5"))

    completion = client_for(
        tmp_path, transport, llm_fallback_model="backup-model"
    ).complete(MESSAGES)

    assert completion.text == "ANSWER: 5"
    models = [json.loads(request.content)["model"] for request in requests]
    assert models == ["test-model", "backup-model"]


def test_fallback_is_used_straight_away_once_the_main_model_failed(
    tmp_path: Path,
) -> None:
    transport, requests = replies(httpx.Response(404), ok("one"), ok("two"))
    client = client_for(tmp_path, transport, llm_fallback_model="backup-model")

    client.complete(MESSAGES)
    client.complete([{"role": "user", "content": "next step"}])

    models = [json.loads(request.content)["model"] for request in requests]
    assert models == ["test-model", "backup-model", "backup-model"]


def test_fallback_failure_is_reported(tmp_path: Path) -> None:
    transport, requests = replies(httpx.Response(404))

    with pytest.raises(LLMError, match="HTTP 404"):
        client_for(tmp_path, transport, llm_fallback_model="backup-model").complete(
            MESSAGES
        )
    assert len(requests) == 2


def test_unexpected_response_shape_is_an_error(tmp_path: Path) -> None:
    transport, _ = replies(httpx.Response(200, json={"error": "nope"}))

    with pytest.raises(LLMError, match="unexpected shape"):
        client_for(tmp_path, transport).complete(MESSAGES)


def test_api_key_never_reaches_errors_or_cache(tmp_path: Path) -> None:
    transport, _ = replies(httpx.Response(401), ok())
    client = client_for(tmp_path, transport)

    with pytest.raises(LLMError) as failure:
        client.complete(MESSAGES)
    assert API_KEY not in str(failure.value)

    client.complete([{"role": "user", "content": "another question"}])
    for path in (tmp_path / "cache").glob("*.json"):
        assert API_KEY not in path.read_text(encoding="utf-8")


def test_missing_settings_fail_before_any_request(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda request: pytest.fail("network used"))

    with pytest.raises(LLMError, match="LLM_BASE_URL"):
        client_for(tmp_path, transport, llm_base_url=None).complete(MESSAGES)
    with pytest.raises(LLMError, match="LLM_API_KEY"):
        client_for(tmp_path, transport, llm_api_key=None).complete(MESSAGES)
