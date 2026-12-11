import hashlib
import json
import logging
import os
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from api.config import Settings
from api.config import settings as app_settings

logger = logging.getLogger(__name__)

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRIES = 1
FALLBACK_STICKS_SECONDS = 120.0
TIMEOUT_SECONDS = 60.0
TOKENS_PER_PRICE_UNIT = 1_000_000


class LLMError(Exception):
    pass


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    cost: float
    latency_ms: float


class LLMClient:
    def __init__(
        self,
        config: Settings = app_settings,
        *,
        cache_dir: Path | None = None,
        offline: bool = False,
        backoff: float = 1.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config = config
        self.cache_dir = cache_dir or Path(config.llm_cache_dir)
        self.offline = offline
        self.backoff = backoff
        self.transport = transport
        self._main_down_until = 0.0

    def complete(self, messages: list[dict[str, str]]) -> Completion:
        base_url = self.config.llm_base_url
        model = self.config.llm_model
        if base_url is None or model is None:
            raise LLMError("set LLM_BASE_URL and LLM_MODEL to call the model")

        fallback = self.config.llm_fallback_model
        if fallback is None:
            return self._complete_with(base_url, model, messages)
        if time.monotonic() < self._main_down_until:
            return self._complete_with(base_url, fallback, messages)
        try:
            return self._complete_with(base_url, model, messages)
        except LLMError as error:
            logger.warning("%s failed (%s), trying %s", model, error, fallback)
            self._main_down_until = time.monotonic() + FALLBACK_STICKS_SECONDS
            return self._complete_with(base_url, fallback, messages)

    def _complete_with(
        self, base_url: str, model: str, messages: list[dict[str, str]]
    ) -> Completion:
        key = _cache_key(base_url, model, messages)
        cached = self._load(key)
        if cached is not None:
            return cached
        if self.offline:
            raise LLMError(f"offline and no cached answer for {key[:12]}")

        api_key = self.config.llm_api_key
        input_price = self.config.llm_input_price_per_million
        output_price = self.config.llm_output_price_per_million
        if api_key is None or input_price is None or output_price is None:
            raise LLMError(
                "set LLM_API_KEY, LLM_INPUT_PRICE_PER_MILLION and"
                " LLM_OUTPUT_PRICE_PER_MILLION to call the model"
            )

        body = {"model": model, "messages": messages, "temperature": 0}
        started = time.perf_counter()
        data = self._post(
            f"{base_url.rstrip('/')}/chat/completions", body, api_key.get_secret_value()
        )
        latency_ms = (time.perf_counter() - started) * 1000
        text, input_tokens, output_tokens = _parse(data)
        cost = (
            input_tokens * input_price + output_tokens * output_price
        ) / TOKENS_PER_PRICE_UNIT
        completion = Completion(text, input_tokens, output_tokens, cost, latency_ms)
        try:
            self._store(key, completion)
        except OSError:
            logger.exception("could not cache the LLM answer")
        return completion

    def _post(self, url: str, body: dict[str, Any], api_key: str) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {api_key}"}
        reason = "no attempt made"
        for attempt in range(RETRIES + 1):
            if attempt:
                time.sleep(self.backoff * 2 ** (attempt - 1))
            try:
                with httpx.Client(
                    timeout=TIMEOUT_SECONDS, transport=self.transport
                ) as http:
                    response = http.post(url, json=body, headers=headers)
            except httpx.TransportError as error:
                reason = type(error).__name__
                continue
            if response.is_success:
                try:
                    data: dict[str, Any] = response.json()
                except ValueError:
                    raise LLMError("LLM response was not JSON") from None
                return data
            if response.status_code not in RETRY_STATUSES:
                raise LLMError(f"LLM endpoint returned HTTP {response.status_code}")
            reason = f"HTTP {response.status_code}"
        raise LLMError(f"LLM request failed after {RETRIES + 1} attempts: {reason}")

    def _load(self, key: str) -> Completion | None:
        path = self.cache_dir / f"{key}.json"
        if not path.exists():
            return None
        return Completion(**json.loads(path.read_text(encoding="utf-8")))

    def _store(self, key: str, completion: Completion) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        descriptor, temp = tempfile.mkstemp(dir=self.cache_dir, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                json.dump(asdict(completion), file)
            os.replace(temp, self.cache_dir / f"{key}.json")
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise


def _cache_key(base_url: str, model: str, messages: list[dict[str, str]]) -> str:
    identity = json.dumps(
        {"base_url": base_url, "model": model, "messages": messages},
        sort_keys=True,
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _parse(data: dict[str, Any]) -> tuple[str, int, int]:
    try:
        text = data["choices"][0]["message"]["content"]
        usage = data["usage"]
        input_tokens = int(usage["prompt_tokens"])
        output_tokens = int(usage["completion_tokens"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise LLMError("LLM response had an unexpected shape") from None
    if not isinstance(text, str):
        raise LLMError("LLM response had no text")
    return text, input_tokens, output_tokens
