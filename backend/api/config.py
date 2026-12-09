from pydantic import SecretStr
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
    llm_input_price_per_million: float | None = None
    llm_output_price_per_million: float | None = None
    # tracing turns on with OTEL_EXPORTER_OTLP_ENDPOINT and
    # OTEL_EXPORTER_OTLP_HEADERS; unset means nothing is exported
    data_dir: str = "data"
    rate_limit_per_minute: int = 10
    daily_spend_cap: float = 1.0


settings = Settings()
