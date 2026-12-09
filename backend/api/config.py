from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str | None = None
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_input_price_per_million: float | None = None
    llm_output_price_per_million: float | None = None
    data_dir: str = "data"
    rate_limit_per_minute: int = 10
    daily_spend_cap: float = 1.0


settings = Settings()
