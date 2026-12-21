import pytest
from pydantic import ValidationError

from db.config import Settings, get_settings


def test_settings_raises_without_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("DATABASE_URL", "OLLAMA_BASE_URL", "OLLAMA_MODEL"):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    missing_fields = {err["loc"][0] for err in exc_info.value.errors()}
    assert {"database_url", "ollama_base_url", "ollama_model"} <= missing_fields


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
