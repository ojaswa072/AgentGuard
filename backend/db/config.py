from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
        arbitrary_types_allowed=True,
    )

    database_url: str | URL
    postgres_user: str | None = None
    postgres_password: str | None = None
    postgres_db: str | None = None
    postgres_host: str | None = None
    postgres_port: int = 5432

    ollama_base_url: str
    ollama_model: str
    ollama_timeout_seconds: float = 30.0

    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384

    agent_max_steps: int = 6
    retrieval_top_k: int = 3

    backend_port: int = 8000
    log_level: str = "INFO"

    # Optional P1 provider (never required for P0)
    gemini_api_key: str | None = None
    gemini_model: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _build_database_url(cls, data: object) -> object:
        if not isinstance(data, dict) or data.get("database_url"):
            return data
        required = ("postgres_user", "postgres_password", "postgres_db", "postgres_host")
        if all(data.get(name) for name in required):
            return {
                **data,
                "database_url": URL.create(
                    drivername="postgresql+asyncpg",
                    username=data["postgres_user"],
                    password=data["postgres_password"],
                    host=data["postgres_host"],
                    port=int(data.get("postgres_port") or 5432),
                    database=data["postgres_db"],
                ),
            }
        return data


@lru_cache
def get_settings() -> Settings:
    return Settings()
