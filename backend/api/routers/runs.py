import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from agent.context import AgentContext
from agent.executor import ToolExecutor
from agent.runtime import AgentRuntime
from agent.tools import CalculatorTool, LookupTool, SearchTool
from api.schemas import (
    CreateRunRequest,
    CreateRunResponse,
    RunCondition,
    RunDetailResponse,
    RunListResponse,
    RunStatus,
    RunSummaryResponse,
    SpanResponse,
)
from db.config import Settings, get_settings
from db.models import BenchmarkItem, Run, Span
from db.session import get_db, get_session_factory
from providers import LLMProvider, OllamaProvider
from tracing.collector import TerminalRunStatus, TraceCollector

logger = logging.getLogger(__name__)

router = APIRouter()

# Single local Ollama GPU (4 GB VRAM), single uvicorn worker (ADR-004/ADR-010).
_MAX_CONCURRENT_RUNS = 1
_active_runs = 0
_stale_runs_reconciled = False


def reset_reconciliation_state() -> None:
    global _stale_runs_reconciled
    _stale_runs_reconciled = False


async def reconcile_stale_runs() -> int:
    """Mark any runs left in 'running' status from a prior process lifetime as 'error'."""
    global _stale_runs_reconciled
    async with get_session_factory()() as session:
        result = await session.execute(
            update(Run)
            .where(Run.status == "running", Run.ended_at.is_(None))
            .values(status="error", ended_at=datetime.now(UTC))
        )
        await session.commit()
        _stale_runs_reconciled = True
        return int(result.rowcount or 0)


async def _ensure_reconciled(*, max_active: int = 0) -> None:
    if _stale_runs_reconciled or _active_runs > max_active:
        return
    try:
        recovered = await reconcile_stale_runs()
        if recovered:
            logger.warning("Reconciled %d abandoned running run(s) to error", recovered)
    except (SQLAlchemyError, OSError) as exc:
        logger.warning("Deferred stale run reconciliation: %s", exc)


def _condition_expr():
    # ADR-011: derive condition from failure_config JSONB rather than storing a duplicate column.
    return func.coalesce(Run.failure_config["mode"].astext, "normal")


def _build_provider(settings: Settings) -> LLMProvider:
    return OllamaProvider(settings, json_mode=True)


def _build_executor() -> ToolExecutor:
    return ToolExecutor(
        {
            "calculator": CalculatorTool(),
            "lookup": LookupTool({}),
            "search": SearchTool(),
        }
    )


def _to_run_summary(run: Run, condition: str) -> RunSummaryResponse:
    return RunSummaryResponse(
        run_id=run.id,
        benchmark_item_id=run.benchmark_item_id,
        provider=run.provider,
        model_name=run.model_name,
        trial_index=run.trial_index,
        condition=condition,
        failure_config=run.failure_config,
        status=run.status,  # type: ignore[arg-type]
        started_at=run.started_at,
        ended_at=run.ended_at,
    )


async def _execute_run(
    *,
    run_id: uuid.UUID,
    benchmark_item_id: int,
    question: str,
    provider_name: str,
    model_name: str,
    failure_config: dict[str, Any] | None,
    settings: Settings,
) -> None:
    global _active_runs
    # Open a fresh DB session inside the background task; never reuse request-scoped get_db().
    try:
        async with get_session_factory()() as session:
            run = await session.get(Run, run_id)
            if run is None:
                logger.warning("Background run %s not found before execution", run_id)
                return

            collector = TraceCollector(session)
            collector.attach_run(run)
            # End the read transaction opened by session.get() before slow off-thread inference;
            # expire_on_commit=False keeps loaded fields intact while avoiding idle-in-tx locks.
            await session.commit()

            provider: LLMProvider | None = None
            final_status: TerminalRunStatus = "error"
            run_settings = settings.model_copy(update={"ollama_model": model_name})

            try:
                try:
                    provider = _build_provider(run_settings)
                    runtime = AgentRuntime(
                        provider=provider,
                        tool_executor=_build_executor(),
                        max_steps=run_settings.agent_max_steps,
                        collector=collector,
                    )
                    context = AgentContext(
                        run_id=str(run_id),
                        benchmark_item_id=benchmark_item_id,
                        provider=provider_name,
                        model_name=model_name,
                        failure_config=failure_config,
                    )
                    # AgentRuntime and OllamaProvider are synchronous; offload to keep event loop responsive.
                    result = await asyncio.to_thread(runtime.run, question, context)
                    final_status = result.status if result.status != "running" else "error"
                except Exception:
                    logger.exception("Background execution failed for run %s", run_id)
                    final_status = "error"
                finally:
                    if provider is not None:
                        close = getattr(provider, "close", None)
                        if callable(close):
                            try:
                                close()
                            except Exception:
                                logger.exception("Failed to close provider for run %s", run_id)
            finally:
                try:
                    await collector.close(final_status)
                except Exception:
                    logger.exception(
                        "Failed to close TraceCollector for run %s; forcing status=error",
                        run_id,
                    )
                    try:
                        await session.execute(
                            update(Run)
                            .where(Run.id == run_id, Run.status == "running")
                            .values(status="error", ended_at=datetime.now(UTC))
                        )
                        await session.commit()
                    except Exception:
                        logger.exception("Failed fallback error update for run %s", run_id)
    finally:
        _active_runs = max(0, _active_runs - 1)


@router.post("", response_model=CreateRunResponse, status_code=status.HTTP_201_CREATED)
async def create_run(
    payload: CreateRunRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CreateRunResponse:
    global _active_runs
    # Reserve admission synchronously before any await so concurrent requests cannot race.
    if _active_runs >= _MAX_CONCURRENT_RUNS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="another run is already in progress",
        )
    _active_runs += 1
    scheduled = False
    try:
        # No Run row has been created for this request yet, so active_runs == 1 means none are live.
        await _ensure_reconciled(max_active=1)
        item = await db.get(BenchmarkItem, payload.benchmark_item_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="benchmark item not found",
            )

        model_name = payload.model_name or settings.ollama_model
        collector = TraceCollector(db)
        run = await collector.start_run(
            benchmark_item_id=item.id,
            provider=payload.provider,
            model_name=model_name,
            trial_index=payload.trial_index,
            failure_config=payload.failure_config,
        )
        background_tasks.add_task(
            _execute_run,
            run_id=run.id,
            benchmark_item_id=item.id,
            question=item.question,
            provider_name=payload.provider,
            model_name=model_name,
            failure_config=run.failure_config,
            settings=settings,
        )
        scheduled = True
        return CreateRunResponse(run_id=run.id, status="running")
    finally:
        if not scheduled:
            _active_runs = max(0, _active_runs - 1)


@router.get("", response_model=RunListResponse)
async def list_runs(
    condition: RunCondition | None = None,
    run_status: RunStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> RunListResponse:
    await _ensure_reconciled()
    condition_col = _condition_expr()
    filters = []
    if condition is not None:
        filters.append(condition_col == condition)
    if run_status is not None:
        filters.append(Run.status == run_status)

    total = await db.scalar(select(func.count()).select_from(Run).where(*filters)) or 0
    rows = (
        await db.execute(
            select(Run, condition_col.label("condition"))
            .where(*filters)
            .order_by(Run.started_at.desc(), Run.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    return RunListResponse(
        items=[_to_run_summary(run, cond) for run, cond in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{run_id}", response_model=RunDetailResponse)
async def get_run(
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RunDetailResponse:
    await _ensure_reconciled()
    row = (
        await db.execute(
            select(Run, _condition_expr().label("condition")).where(Run.id == run_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")

    run, condition = row
    spans = (
        await db.execute(
            select(Span)
            .where(Span.run_id == run_id)
            .order_by(Span.started_at.asc(), Span.id.asc())
        )
    ).scalars().all()

    summary = _to_run_summary(run, condition)
    return RunDetailResponse(
        **summary.model_dump(),
        spans=[
            SpanResponse(
                span_id=span.id,
                parent_span_id=span.parent_span_id,
                span_type=span.span_type,
                name=span.name,
                started_at=span.started_at,
                ended_at=span.ended_at,
                attributes=span.attributes,
            )
            for span in spans
        ],
    )
