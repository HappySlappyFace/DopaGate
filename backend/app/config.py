"""Application configuration via environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    dopagate_host: str = "0.0.0.0"
    dopagate_port: int = 8420
    dopagate_db_path: str = "/data/dopagate.db"

    dopagate_jwt_secret: str = "dev-secret-change-me"
    dopagate_jwt_ttl_hours: int = 24 * 30  # 30 days for seamless mobile/desktop auth
    dopagate_admin_user: str = "hsf003"
    dopagate_admin_pass: str = "dopagate-local"

    # Optional, strictly capped AI card generator
    llm_enabled: bool = False
    llm_base_url: str = "http://host.docker.internal:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen2.5:7b"
    max_ai_cards_per_day: int = 10


settings = Settings()
