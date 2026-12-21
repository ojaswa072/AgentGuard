import time
from unittest.mock import AsyncMock, MagicMock

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

import api.main as main_module
import db.session as session_module
from db.config import get_settings


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "phi4-mini")
    yield main_module.create_app()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_health_ok(app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "check_db_connection", AsyncMock(return_value=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert body["ollama_model"] == "phi4-mini"


@pytest.mark.asyncio
async def test_health_db_failure_returns_503(app, monkeypatch: pytest.MonkeyPatch) -> None:
    db_err = OperationalError("SELECT 1", {}, Exception("connection refused"))
    monkeypatch.setattr(main_module, "check_db_connection", AsyncMock(side_effect=db_err))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "disconnected"


@pytest.mark.asyncio
async def test_health_asyncpg_auth_error_returns_503(app, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_connect_cm = MagicMock()
    mock_connect_cm.__aenter__ = AsyncMock(
        side_effect=asyncpg.InvalidPasswordError("password authentication failed")
    )
    mock_connect_cm.__aexit__ = AsyncMock(return_value=False)
    mock_engine = MagicMock()
    mock_engine.connect.return_value = mock_connect_cm
    monkeypatch.setattr(session_module, "get_engine", lambda: mock_engine)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "disconnected"


@pytest.mark.asyncio
async def test_cors_allows_vite_origin(app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "check_db_connection", AsyncMock(return_value=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/health",
            headers={"Origin": "http://localhost:5173"},
        )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"


@pytest.mark.asyncio
async def test_docs_endpoint_serves_swagger_ui(app) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/docs")

    assert response.status_code == 200
    assert "Swagger UI" in response.text


def test_app_factory_starts_under_three_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/db")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "phi4-mini")

    start = time.monotonic()
    main_module.create_app()
    elapsed = time.monotonic() - start

    assert elapsed < 3.0
    get_settings.cache_clear()
