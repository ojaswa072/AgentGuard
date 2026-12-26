import inspect
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from db.models import BenchmarkItem, Run, Span
from evaluation import LatencyEvaluator


def _item() -> BenchmarkItem:
    return BenchmarkItem(id=1, question="Q?", category="answerable", expected_answer="A")


def _span(
    run_id: uuid.UUID,
    span_type: str,
    started_at: datetime,
    duration_ms: float | None,
) -> Span:
    return Span(
        id=uuid.uuid4(),
        run_id=run_id,
        span_type=span_type,
        name=span_type,
        started_at=started_at,
        ended_at=None if duration_ms is None else started_at + timedelta(milliseconds=duration_ms),
        attributes={},
    )


def test_latency_evaluator_is_async() -> None:
    assert inspect.iscoroutinefunction(LatencyEvaluator.evaluate)


@pytest.mark.asyncio
async def test_latency_computes_total_and_per_phase_breakdown() -> None:
    run_id = uuid.uuid4()
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    run = Run(
        id=run_id,
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
        status="completed",
        started_at=t0,
        ended_at=t0 + timedelta(milliseconds=1620),
        spans=[
            _span(run_id, "agent_run", t0, 1620),
            _span(run_id, "llm_call", t0, 800),
            _span(run_id, "retrieval", t0, 340),
            _span(run_id, "tool_call", t0, 80),
            _span(run_id, "llm_call", t0, 400),
            _span(run_id, "tool_call", t0, None),
        ],
    )

    result = await LatencyEvaluator().evaluate(run, _item())

    assert result["metric_name"] == "latency_ms"
    assert result["score"] == 1620.0
    assert result["is_llm_judge"] is False
    assert json.loads(result["rationale"] or "") == {
        "llm_ms": 1200.0,
        "retrieval_ms": 340.0,
        "tool_ms": 80.0,
    }


@pytest.mark.asyncio
async def test_latency_in_progress_run_returns_zero() -> None:
    t0 = datetime.now(UTC)
    run = Run(
        id=uuid.uuid4(),
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
        status="running",
        started_at=t0,
        ended_at=None,
        spans=[],
    )

    result = await LatencyEvaluator().evaluate(run, _item())

    assert result == {
        "metric_name": "latency_ms",
        "score": 0.0,
        "rationale": "run still in progress",
        "is_llm_judge": False,
    }


@pytest.mark.asyncio
async def test_latency_reconciled_error_run_without_root_span_returns_none() -> None:
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    run = Run(
        id=uuid.uuid4(),
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
        status="error",
        started_at=t0,
        ended_at=t0 + timedelta(hours=2),
        spans=[],
    )

    result = await LatencyEvaluator().evaluate(run, _item())

    assert result["metric_name"] == "latency_ms"
    assert result["score"] is None
    assert "recovery" in (result["rationale"] or "")
    assert result["is_llm_judge"] is False


@pytest.mark.asyncio
async def test_latency_empty_spans_and_negative_delta_clamped() -> None:
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    run_id = uuid.uuid4()
    run = Run(
        id=run_id,
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
        status="max_steps_exceeded",
        started_at=t0,
        ended_at=t0 - timedelta(milliseconds=50),
        spans=[_span(run_id, "llm_call", t0, -10)],
    )

    result = await LatencyEvaluator().evaluate(run, _item())

    assert result["score"] == 0.0
    assert json.loads(result["rationale"] or "") == {
        "llm_ms": 0.0,
        "retrieval_ms": 0.0,
        "tool_ms": 0.0,
    }
