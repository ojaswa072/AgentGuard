import pytest
from pydantic import ValidationError
from sqlalchemy.engine import URL

from db.config import Settings, get_settings


def test_settings_raises_without_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DATABASE_URL",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "POSTGRES_HOST",
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    missing_fields = {err["loc"][0] for err in exc_info.value.errors()}
    assert {"database_url", "ollama_base_url", "ollama_model"} <= missing_fields


def test_settings_encodes_special_chars_in_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_USER", "agentguard")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:w/ord#%?")
    monkeypatch.setenv("POSTGRES_DB", "agentguard")
    monkeypatch.setenv("POSTGRES_HOST", "postgres")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "phi4-mini")

    settings = Settings(_env_file=None)
    db_url = settings.database_url

    assert isinstance(db_url, URL)
    assert db_url.username == "agentguard"
    assert db_url.password == "p@ss:w/ord#%?"
    assert db_url.host == "postgres"
    assert db_url.port == 5432
    assert db_url.database == "agentguard"
    rendered = db_url.render_as_string(hide_password=False)
    assert "p%40ss%3Aw%2Ford%23%25%3F@postgres:5432/agentguard" in rendered


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "phi4-mini")

    first = get_settings()
    second = get_settings()

    assert first is second
    assert first.ollama_model == "phi4-mini"
    get_settings.cache_clear()
