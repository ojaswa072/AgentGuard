from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ROOT_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = ""
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "phi4-mini"

    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384

    agent_max_steps: int = 6
    retrieval_top_k: int = 3

    backend_port: int = 8000
    log_level: str = "INFO"

    # Optional P1 provider (never required for P0)
    gemini_api_key: str | None = None
    gemini_model: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
