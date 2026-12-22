import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import api.routers.runs as runs_module
import db.session as session_module
from api.main import create_app
from db.config import get_settings
from db.models import Base, BenchmarkItem, Run
from providers.base import LLMProvider
from providers.ollama import OllamaProvider
from tracing.collector import TraceCollector


class _StubProvider(LLMProvider):
    def __init__(
        self,
        responses: list[str | Exception],
        *,
        fail_close: bool = False,
    ) -> None:
        self._responses = list(responses)
        self._fail_close = fail_close
        self.closed = False

    def complete(self, messages: list[dict[str, str]]) -> str:
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True
        if self._fail_close:
            raise RuntimeError("provider close boom")


@pytest_asyncio.fixture
async def api_env():
    # Isolate both request-scoped and background sessions in a disposable Postgres schema.
    schema = f"test_runs_{uuid.uuid4().hex[:12]}"
    db_url = get_settings().database_url
    admin_engine = create_async_engine(db_url, poolclass=pool.NullPool)
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    test_engine = create_async_engine(
        db_url,
        poolclass=pool.NullPool,
        execution_options={"schema_translate_map": {None: schema}},
    )
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    prev_engine = session_module._engine
    prev_factory = session_module._session_factory
    test_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    session_module._engine = test_engine
    session_module._session_factory = test_factory
    runs_module._active_runs = 0
    runs_module.reset_reconciliation_state()

    async with test_factory() as session:
        item = BenchmarkItem(question="What is 12 * 4?", category="answerable", expected_answer="48")
        session.add(item)
        await session.commit()
        item_id = item.id

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, item_id
    finally:
        runs_module._active_runs = 0
        runs_module.reset_reconciliation_state()
        session_module._engine = prev_engine
        session_module._session_factory = prev_factory
        await test_engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_post_runs_missing_benchmark_item_returns_404(api_env) -> None:
    client, _ = api_env
    response = await client.post("/runs", json={"benchmark_item_id": 999999999})
    assert response.status_code == 404
    assert response.json() == {"detail": "benchmark item not found"}
    assert runs_module._active_runs == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"benchmark_item_id": 2_147_483_648},
        {"benchmark_item_id": -2_147_483_649},
        {"benchmark_item_id": 1, "trial_index": 2_147_483_648},
        {"benchmark_item_id": 1, "trial_index": -1},
    ],
)
async def test_post_runs_rejects_out_of_range_integers(api_env, payload: dict) -> None:
    client, _ = api_env
    response = await client.post("/runs", json=payload)
    assert response.status_code == 422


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
    in_tx_during_inference: list[bool] = []
    real_to_thread = asyncio.to_thread
    real_attach_run = TraceCollector.attach_run
    captured_sessions: list[AsyncSession] = []

    def _fake_builder(settings):
        seen_models.append(settings.ollama_model)
        return provider

    def _spy_attach_run(self, run):
        captured_sessions.append(self._session)
        return real_attach_run(self, run)

    async def _spy_to_thread(func, /, *args, **kwargs):
        nonlocal to_thread_calls
        to_thread_calls += 1
        in_tx_during_inference.append(captured_sessions[-1].in_transaction())
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(runs_module, "_build_provider", _fake_builder)
    monkeypatch.setattr(TraceCollector, "attach_run", _spy_attach_run)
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
    assert in_tx_during_inference == [False]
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
async def test_post_runs_background_crash_and_provider_close_error_still_persist_error(
    api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, item_id = api_env
    provider = _StubProvider([RuntimeError("simulated provider crash")], fail_close=True)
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
async def test_post_runs_fallback_marks_error_when_collector_close_fails(
    api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, item_id = api_env
    provider = _StubProvider([json.dumps({"action": "answer", "answer": "48"})])

    async def _boom_close(self, status):
        raise RuntimeError("collector flush boom")

    monkeypatch.setattr(runs_module, "_build_provider", lambda _: provider)
    monkeypatch.setattr(TraceCollector, "close", _boom_close)

    post_resp = await client.post("/runs", json={"benchmark_item_id": item_id})
    assert post_resp.status_code == 201
    run_id = post_resp.json()["run_id"]
    assert provider.closed is True

    detail_resp = await client.get(f"/runs/{run_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["status"] == "error"
    assert detail_resp.json()["ended_at"] is not None


@pytest.mark.asyncio
async def test_post_runs_rejects_concurrent_submission_with_429(api_env) -> None:
    client, item_id = api_env
    runs_module._active_runs = runs_module._MAX_CONCURRENT_RUNS
    response = await client.post("/runs", json={"benchmark_item_id": item_id})
    assert response.status_code == 429
    assert response.json() == {"detail": "another run is already in progress"}


@pytest.mark.asyncio
async def test_reconcile_stale_runs_marks_only_running_rows_error(api_env) -> None:
    _, item_id = api_env
    async with session_module.get_session_factory()() as session:
        stale = Run(
            benchmark_item_id=item_id,
            provider="ollama",
            model_name="phi4-mini",
            status="running",
        )
        done = Run(
            benchmark_item_id=item_id,
            provider="ollama",
            model_name="phi4-mini",
            status="completed",
            ended_at=datetime.now(UTC),
        )
        session.add_all([stale, done])
        await session.commit()
        stale_id, done_id = stale.id, done.id

    recovered = await runs_module.reconcile_stale_runs()
    assert recovered == 1

    async with session_module.get_session_factory()() as session:
        refreshed_stale = await session.get(Run, stale_id)
        refreshed_done = await session.get(Run, done_id)
        assert refreshed_stale is not None and refreshed_stale.status == "error"
        assert refreshed_stale.ended_at is not None
        assert refreshed_done is not None and refreshed_done.status == "completed"


@pytest.mark.asyncio
async def test_reconcile_stale_runs_retries_on_request_after_failure(
    api_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import OperationalError

    client, item_id = api_env
    async with session_module.get_session_factory()() as session:
        stale = Run(
            benchmark_item_id=item_id,
            provider="ollama",
            model_name="phi4-mini",
            status="running",
        )
        session.add(stale)
        await session.commit()
        stale_id = stale.id

    real_reconcile = runs_module.reconcile_stale_runs
    attempts = 0

    async def _flaky_reconcile() -> int:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OperationalError("UPDATE runs", {}, Exception("db down"))
        return await real_reconcile()

    monkeypatch.setattr(runs_module, "reconcile_stale_runs", _flaky_reconcile)
    runs_module.reset_reconciliation_state()

    # First request defers reconciliation (DB unavailable); second retries and recovers the row.
    first = await client.get(f"/runs/{stale_id}")
    assert first.status_code == 200
    assert first.json()["status"] == "running"
    assert runs_module._stale_runs_reconciled is False

    second = await client.get(f"/runs/{stale_id}")
    assert second.status_code == 200
    assert second.json()["status"] == "error"
    assert second.json()["ended_at"] is not None
    assert runs_module._stale_runs_reconciled is True
    assert attempts == 2


@pytest.mark.asyncio
async def test_get_runs_pagination_and_condition_status_filters(api_env) -> None:
    client, item_id = api_env
    base = datetime.now(UTC)
    async with session_module.get_session_factory()() as session:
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
