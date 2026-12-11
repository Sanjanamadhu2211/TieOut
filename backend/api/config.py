from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Compose passes unset variables through as empty strings.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", env_ignore_empty=True
    )

    database_url: str | None = None
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    # tried when the main model errors out, e.g. a free model that went away
    llm_fallback_model: str | None = None
    llm_input_price_per_million: float | None = None
    llm_output_price_per_million: float | None = None
    # tracing turns on with OTEL_EXPORTER_OTLP_ENDPOINT and
    # OTEL_EXPORTER_OTLP_HEADERS; unset means nothing is exported
    data_dir: str = "data"
    # The function filesystem is read-only on Vercel; point this at /tmp there.
    llm_cache_dir: str = ".cache/llm"
    rate_limit_per_minute: int = 10
    daily_spend_cap: float = 1.0
    # free models report no cost, so the spend cap alone would never trip
    daily_question_cap: int = 200
    router_enabled: bool = False
    semantic_cache_enabled: bool = False
    # cosine similarity a question needs to reuse a stored verified answer
    semantic_cache_threshold: float = 0.95
    # Directory with model.onnx and tokenizer.json; unset keeps the bundled re-ranker.
    reranker_model: str | None = None
    # Bearer token Vercel Cron sends to /internal/ingest-and-alert.
    cron_secret: SecretStr | None = None
    # A metric moving more than this percent between comparable periods raises an alert.
    alert_jump_percent: float = 25.0
    # Companies the alert job processes per cron call, to fit the function time limit.
    alert_batch_size: int = 5

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, value: str | None) -> str | None:
        # Marketplace providers such as Neon inject postgres:// or postgresql://
        scheme, separator, rest = (value or "").partition("://")
        if scheme in ("postgres", "postgresql"):
            return f"postgresql+psycopg{separator}{rest}"
        return value


settings = Settings()
