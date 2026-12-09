from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_domain: str = "localhost"
    cors_origins: str = "http://localhost:5173"

    database_url: str = "sqlite:///./taxmirror.db"

    anthropic_api_key: str = ""
    llm_model_understand: str = "claude-haiku-5-5"
    llm_model_answer: str = "claude-sonnet-5-5"

    stt_provider: str = "groq"
    stt_api_key: str = ""

    embedding_model: str = "BAAI/bge-m3"

    jwt_secret: str = "dev-only-secret"
    admin_email: str = "admin@example.com"
    admin_password: str = ""

    rules_dir: str = "rules_data"
    load_sample_rules: bool = True

    @property
    def rules_path(self) -> Path:
        p = Path(self.rules_dir)
        return p if p.is_absolute() else BACKEND_DIR / p

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
