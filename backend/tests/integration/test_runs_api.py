import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

import api.routers.runs as runs_module
from api.main import create_app
from db.config import get_settings
from db.models import BenchmarkItem, Run
from db.session import dispose_engine, get_session_factory
from providers.base import LLMProvider
from providers.ollama import OllamaProvider


class _StubProvider(LLMProvider):
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.closed = False

    def complete(self, messages: list[dict[str, str]]) -> str:
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


@pytest_asyncio.fixture
async def api_env():
    await dispose_engine()
    app = create_app()
    created_item_ids: list[int] = []

    async with get_session_factory()() as session:
        item = BenchmarkItem(question="What is 12 * 4?", category="answerable", expected_answer="48")
        session.add(item)
        await session.commit()
        created_item_ids.append(item.id)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, created_item_ids[0]
    finally:
        async with get_session_factory()() as session:
            await session.execute(delete(Run).where(Run.benchmark_item_id.in_(created_item_ids)))
            await session.execute(
                delete(BenchmarkItem).where(BenchmarkItem.id.in_(created_item_ids))
            )
            await session.commit()
        await dispose_engine()


@pytest.mark.asyncio
async def test_post_runs_missing_benchmark_item_returns_404(api_env) -> None:
    client, _ = api_env
    response = await client.post("/runs", json={"benchmark_item_id": 999999999})
    assert response.status_code == 404
    assert response.json() == {"detail": "benchmark item not found"}


@pytest.mark.asyncio
async def test_post_runs_executes_in_background_and_get_run_returns_ordered_spans(
    api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, item_id = api_env
    provider = _StubProvider(
        [
            json.dumps({"action": "tool", "tool": "calculator", "args": {"expression": "12*4"}}),
            json.dumps({"action": "answer", "answer": "48"}),
        ]
    )
    seen_models: list[str] = []
    to_thread_calls = 0
    real_to_thread = asyncio.to_thread

    def _fake_builder(settings):
        seen_models.append(settings.ollama_model)
        return provider

    async def _spy_to_thread(func, /, *args, **kwargs):
        nonlocal to_thread_calls
        to_thread_calls += 1
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(runs_module, "_build_provider", _fake_builder)
    monkeypatch.setattr(runs_module.asyncio, "to_thread", _spy_to_thread)

    post_resp = await client.post(
        "/runs",
        json={"benchmark_item_id": item_id, "provider": "ollama", "model_name": "phi4-mini"},
    )
    assert post_resp.status_code == 201
    post_body = post_resp.json()
    assert post_body["status"] == "running"
    run_id = post_body["run_id"]
    assert uuid.UUID(run_id)
    assert seen_models == ["phi4-mini"]
    assert to_thread_calls == 1
    assert provider.closed is True

    detail_resp = await client.get(f"/runs/{run_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["run_id"] == run_id
    assert detail["benchmark_item_id"] == item_id
    assert detail["status"] == "completed"
    assert detail["condition"] == "normal"
    assert detail["ended_at"] is not None

    spans = detail["spans"]
    assert [s["span_type"] for s in spans] == ["agent_run", "llm_call", "tool_call", "llm_call"]
    timestamps = [datetime.fromisoformat(s["started_at"]) for s in spans]
    assert timestamps == sorted(timestamps)
    root = spans[0]
    assert root["parent_span_id"] is None
    assert root["attributes"] == {"final_answer": "48", "status": "completed"}
    assert all(s["parent_span_id"] == root["span_id"] for s in spans[1:])
    assert spans[2]["attributes"]["gen_ai.tool.name"] == "calculator"
    assert spans[2]["attributes"]["output"] == 48.0


@pytest.mark.asyncio
async def test_post_runs_background_crash_persists_error_and_closes_provider(
    api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, item_id = api_env
    provider = _StubProvider([RuntimeError("simulated provider crash")])
    monkeypatch.setattr(runs_module, "_build_provider", lambda _: provider)

    post_resp = await client.post("/runs", json={"benchmark_item_id": item_id})
    assert post_resp.status_code == 201
    assert post_resp.json()["status"] == "running"
    assert provider.closed is True

    run_id = post_resp.json()["run_id"]
    detail_resp = await client.get(f"/runs/{run_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["status"] == "error"
    assert detail["ended_at"] is not None
    assert [s["span_type"] for s in detail["spans"]] == ["agent_run", "llm_call"]
    assert detail["spans"][1]["attributes"]["error"] == "simulated provider crash"


@pytest.mark.asyncio
async def test_get_runs_pagination_and_condition_status_filters(api_env) -> None:
    client, item_id = api_env
    base = datetime.now(UTC)
    async with get_session_factory()() as session:
        session.add_all(
            [
                Run(
                    benchmark_item_id=item_id,
                    provider="ollama",
                    model_name="phi4-mini",
                    failure_config=None,
                    status="completed",
                    started_at=base,
                ),
                Run(
                    benchmark_item_id=item_id,
                    provider="ollama",
                    model_name="phi4-mini",
                    failure_config={},
                    status="error",
                    started_at=base + timedelta(seconds=1),
                ),
                Run(
                    benchmark_item_id=item_id,
                    provider="ollama",
                    model_name="phi4-mini",
                    failure_config={"mode": "tool_failure"},
                    status="error",
                    started_at=base + timedelta(seconds=2),
                ),
                Run(
                    benchmark_item_id=item_id,
                    provider="ollama",
                    model_name="phi4-mini",
                    failure_config={"mode": "retrieval_failure"},
                    status="completed",
                    started_at=base + timedelta(seconds=3),
                ),
            ]
        )
        await session.commit()

    page1 = await client.get("/runs", params={"page": 1, "page_size": 2})
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 4
    assert body1["page"] == 1
    assert body1["page_size"] == 2
    assert len(body1["items"]) == 2
    assert [r["condition"] for r in body1["items"]] == ["retrieval_failure", "tool_failure"]

    normal = await client.get("/runs", params={"condition": "normal"})
    assert normal.status_code == 200
    assert normal.json()["total"] == 2
    assert all(r["condition"] == "normal" for r in normal.json()["items"])

    filtered = await client.get("/runs", params={"condition": "tool_failure", "status": "error"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["condition"] == "tool_failure"
    assert filtered.json()["items"][0]["status"] == "error"

    over_max = await client.get("/runs", params={"page_size": 101})
    assert over_max.status_code == 422


@pytest.mark.asyncio
async def test_get_run_missing_returns_404_and_invalid_uuid_returns_422(api_env) -> None:
    client, _ = api_env
    missing = await client.get(f"/runs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "run not found"}

    invalid = await client.get("/runs/not-a-uuid")
    assert invalid.status_code == 422


def test_build_provider_enables_ollama_json_mode() -> None:
    provider = runs_module._build_provider(get_settings())
    try:
        assert isinstance(provider, OllamaProvider)
        assert provider._json_mode is True
    finally:
        provider.close()
