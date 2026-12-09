import pytest

from api.config import Settings


def test_blank_variables_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_INPUT_PRICE_PER_MILLION", "")
    monkeypatch.setenv("DAILY_SPEND_CAP", "")

    settings = Settings()

    assert settings.llm_input_price_per_million is None
    assert settings.daily_spend_cap == 1.0
