import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import db.session as session_module
from api.main import create_app
from db.config import get_settings
from db.models import Base, BenchmarkItem, Run, Span


@pytest_asyncio.fixture
async def eval_api_env():
    schema = f"test_evals_{uuid.uuid4().hex[:12]}"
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

    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    completed_run_id = uuid.uuid4()
    running_run_id = uuid.uuid4()
    recovered_run_id = uuid.uuid4()
    async with test_factory() as session:
        item = BenchmarkItem(
            question="2+2?",
            category="answerable",
            expected_answer="4",
            expected_tool="search",
            relevant_doc_ids=[4, 9],
        )
        session.add(item)
        await session.flush()
        session.add_all(
            [
                Run(
                    id=completed_run_id,
                    benchmark_item_id=item.id,
                    provider="ollama",
                    model_name="phi4-mini",
                    status="completed",
                    started_at=t0,
                    ended_at=t0 + timedelta(milliseconds=1620),
                ),
                Run(
                    id=running_run_id,
                    benchmark_item_id=item.id,
                    provider="ollama",
                    model_name="phi4-mini",
                    status="running",
                    started_at=t0,
                    ended_at=None,
                ),
                Run(
                    id=recovered_run_id,
                    benchmark_item_id=item.id,
                    provider="ollama",
                    model_name="phi4-mini",
                    status="error",
                    started_at=t0,
                    ended_at=t0 + timedelta(hours=3),
                ),
            ]
        )
        await session.flush()
        root_id = uuid.uuid4()
        session.add_all(
            [
                Span(
                    id=root_id,
                    run_id=completed_run_id,
                    parent_span_id=None,
                    span_type="agent_run",
                    name="agent_run",
                    started_at=t0,
                    ended_at=t0 + timedelta(milliseconds=1620),
                    attributes={"status": "completed", "final_answer": "4!"},
                ),
                Span(
                    run_id=completed_run_id,
                    parent_span_id=root_id,
                    span_type="llm_call",
                    name="llm_call",
                    started_at=t0,
                    ended_at=t0 + timedelta(milliseconds=1200),
                    attributes={},
                ),
                Span(
                    run_id=completed_run_id,
                    parent_span_id=root_id,
                    span_type="retrieval",
                    name="search",
                    started_at=t0,
                    ended_at=t0 + timedelta(milliseconds=340),
                    attributes={
                        "step": 1,
                        "gen_ai.tool.name": "search",
                        "arguments": {"query": "2+2"},
                        "gen_ai.retrieval.doc_ids": [4, 12],
                    },
                ),
                Span(
                    run_id=completed_run_id,
                    parent_span_id=root_id,
                    span_type="tool_call",
                    name="calculator",
                    started_at=t0,
                    ended_at=t0 + timedelta(milliseconds=80),
                    attributes={
                        "step": 2,
                        "gen_ai.tool.name": "calculator",
                        "arguments": {"expression": "2+2"},
                    },
                ),
            ]
        )
        await session.commit()

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, completed_run_id, running_run_id, recovered_run_id
    finally:
        session_module._engine = prev_engine
        session_module._session_factory = prev_factory
        await test_engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_evaluate_and_get_evaluations_are_idempotent(eval_api_env) -> None:
    client, run_id, _, _ = eval_api_env

    before = await client.get(f"/runs/{run_id}/evaluations")
    assert before.status_code == 200
    assert before.json() == []

    first = await client.post(f"/runs/{run_id}/evaluate")
    assert first.status_code == 200
    by_metric = {row["metric_name"]: row for row in first.json()}
    assert set(by_metric) == {
        "latency_ms",
        "retrieval_relevance",
        "task_success",
        "tool_correctness",
    }
    assert by_metric["task_success"]["score"] == 1.0
    assert by_metric["task_success"]["is_llm_judge"] is False
    # relevant={4,9}, retrieved={4,12} -> precision=0.5, recall=0.5 -> 0.5
    assert by_metric["retrieval_relevance"]["score"] == 0.5
    # step 1 retrieval ('search') matches expected_tool with non-empty args -> 1.0
    assert by_metric["tool_correctness"]["score"] == 1.0
    assert by_metric["latency_ms"]["score"] == 1620.0
    assert json.loads(by_metric["latency_ms"]["rationale"]) == {
        "llm_ms": 1200.0,
        "retrieval_ms": 340.0,
        "tool_ms": 80.0,
    }

    second = await client.post(f"/runs/{run_id}/evaluate")
    assert second.status_code == 200
    fetched = await client.get(f"/runs/{run_id}/evaluations")
    assert fetched.status_code == 200
    assert len(fetched.json()) == 4
    assert fetched.json() == first.json()


@pytest.mark.asyncio
async def test_evaluate_recovered_error_run_marks_latency_unavailable(eval_api_env) -> None:
    client, _, _, recovered_run_id = eval_api_env

    resp = await client.post(f"/runs/{recovered_run_id}/evaluate")
    assert resp.status_code == 200
    by_metric = {row["metric_name"]: row for row in resp.json()}
    assert by_metric["latency_ms"]["score"] is None
    assert "recovery" in by_metric["latency_ms"]["rationale"]

    fetched = await client.get(f"/runs/{recovered_run_id}/evaluations")
    assert fetched.status_code == 200
    fetched_by_metric = {row["metric_name"]: row for row in fetched.json()}
    assert fetched_by_metric["latency_ms"]["score"] is None
    assert "recovery" in fetched_by_metric["latency_ms"]["rationale"]


@pytest.mark.asyncio
async def test_evaluate_running_missing_and_invalid_uuid(eval_api_env) -> None:
    client, _, running_run_id, _ = eval_api_env
    missing_id = uuid.uuid4()

    conflict = await client.post(f"/runs/{running_run_id}/evaluate")
    assert conflict.status_code == 409
    assert "still running" in conflict.json()["detail"]

    missing_post = await client.post(f"/runs/{missing_id}/evaluate")
    assert missing_post.status_code == 404
    assert missing_post.json() == {"detail": "run not found"}

    missing_get = await client.get(f"/runs/{missing_id}/evaluations")
    assert missing_get.status_code == 404
    assert missing_get.json() == {"detail": "run not found"}

    invalid_get = await client.get("/runs/not-a-uuid/evaluations")
    assert invalid_get.status_code == 422
