import pytest

from api.config import Settings


def test_blank_variables_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_INPUT_PRICE_PER_MILLION", "")
    monkeypatch.setenv("DAILY_SPEND_CAP", "")

    settings = Settings()

    assert settings.llm_input_price_per_million is None
    assert settings.daily_spend_cap == 1.0


@pytest.mark.parametrize(
    "given",
    [
        "postgres://user:pw@host/db?sslmode=require",
        "postgresql://user:pw@host/db?sslmode=require",
    ],
)
def test_marketplace_urls_use_psycopg(
    monkeypatch: pytest.MonkeyPatch, given: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", given)

    settings = Settings()

    assert (
        settings.database_url == "postgresql+psycopg://user:pw@host/db?sslmode=require"
    )


def test_psycopg_url_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:pw@db:5432/tieout")

    assert Settings().database_url == "postgresql+psycopg://user:pw@db:5432/tieout"


def test_reranker_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RERANKER_MODEL", raising=False)

    assert Settings().reranker_model is None
