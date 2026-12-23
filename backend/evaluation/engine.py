import logging
import math
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import joinedload, selectinload

from db.models import Evaluation, Run
from db.session import get_session_factory

from .base import Evaluator

logger = logging.getLogger(__name__)


def _safe_getattr(obj: object, attr: str, default: object = None) -> object:
    try:
        return getattr(obj, attr, default)
    except Exception:
        return default


def _safe_bool_attr(obj: object, attr: str, default: bool = False) -> bool:
    try:
        return bool(getattr(obj, attr, default))
    except Exception:
        return default


def _sanitize_text(value: str) -> str:
    # PostgreSQL TEXT columns reject NUL bytes, which would roll back the whole batch.
    return value.replace("\x00", "")


def _normalize_optional_text(value: object, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be str or None")
    return _sanitize_text(value)


def _validate_score(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"score must be a finite number or None, got {value!r}")
    score = float(value)
    if not math.isfinite(score):
        raise ValueError(f"score must be finite, got {value!r}")
    return score


def _fallback_metric_name(evaluator: Evaluator) -> str:
    for attr in ("metric_name", "name"):
        value = _safe_getattr(evaluator, attr)
        if isinstance(value, str):
            cleaned = _sanitize_text(value)
            if cleaned.strip():
                return cleaned
    return type(evaluator).__name__


class EvaluatorEngine:
    """Runs registered evaluators on a closed run and upserts rows in one transaction."""

    def __init__(
        self,
        evaluators: Sequence[Evaluator],
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._evaluators: list[Evaluator] = list(evaluators)
        self._session_factory = session_factory

    async def run_all(self, run_id: uuid.UUID | str) -> list[Evaluation]:
        run_uuid = uuid.UUID(run_id) if isinstance(run_id, str) else run_id
        factory = self._session_factory or get_session_factory()

        async with factory() as session:
            stmt = (
                select(Run)
                .options(
                    selectinload(Run.spans),
                    joinedload(Run.benchmark_item),
                )
                .where(Run.id == run_uuid)
            )
            result = await session.execute(stmt)
            run = result.scalar_one_or_none()
            if run is None:
                raise LookupError(f"Run {run_uuid} not found")
            if run.status == "running":
                raise ValueError(f"Run {run_uuid} is still running and cannot be evaluated")

            item = run.benchmark_item
            if item is None:
                raise LookupError(f"BenchmarkItem for run {run_uuid} not found")

            rows_by_metric: dict[str, dict[str, Any]] = {}
            for evaluator in self._evaluators:
                try:
                    outcome = await evaluator.evaluate(run, item)
                    raw_metric_name = outcome["metric_name"]
                    if not isinstance(raw_metric_name, str):
                        raise ValueError("metric_name must be a non-empty string")
                    metric_name = _sanitize_text(raw_metric_name)
                    if not metric_name.strip():
                        raise ValueError("metric_name must be a non-empty string")
                    score = _validate_score(outcome["score"])
                    rationale = _normalize_optional_text(outcome["rationale"], "rationale")
                    is_llm_judge = outcome["is_llm_judge"]
                    if not isinstance(is_llm_judge, bool):
                        raise ValueError("is_llm_judge must be a bool")
                    judge_model = _normalize_optional_text(
                        outcome.get("judge_model"),
                        "judge_model",
                    )
                    row: dict[str, Any] = {
                        "run_id": run.id,
                        "metric_name": metric_name,
                        "score": score,
                        "rationale": rationale,
                        "is_llm_judge": is_llm_judge,
                        "judge_model": judge_model,
                    }
                except Exception as exc:
                    metric_name = _fallback_metric_name(evaluator)
                    logger.warning(
                        "Evaluator %s failed for run %s: %s",
                        metric_name,
                        run.id,
                        exc,
                    )
                    row = {
                        "run_id": run.id,
                        "metric_name": metric_name,
                        "score": 0.0,
                        "rationale": f"evaluator_error: {_sanitize_text(str(exc))}",
                        "is_llm_judge": _safe_bool_attr(evaluator, "is_llm_judge", False),
                        "judge_model": None,
                    }

                if row["metric_name"] in rows_by_metric:
                    logger.warning(
                        "Duplicate metric_name %r in evaluation batch for run %s; "
                        "keeping latest result",
                        row["metric_name"],
                        run.id,
                    )
                rows_by_metric[row["metric_name"]] = row

            if not rows_by_metric:
                return []

            insert_stmt = insert(Evaluation).values(list(rows_by_metric.values()))
            upsert_stmt = insert_stmt.on_conflict_do_update(
                constraint="uq_evaluations_run_metric",
                set_={
                    "score": insert_stmt.excluded.score,
                    "rationale": insert_stmt.excluded.rationale,
                    "is_llm_judge": insert_stmt.excluded.is_llm_judge,
                    "judge_model": insert_stmt.excluded.judge_model,
                },
            ).returning(Evaluation)

            try:
                upsert_result = await session.execute(
                    upsert_stmt,
                    execution_options={"populate_existing": True},
                )
                evaluations = list(upsert_result.scalars().all())
                # Expunge before commit so returned rows remain readable with expire_on_commit=True.
                for evaluation in evaluations:
                    session.expunge(evaluation)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            return evaluations
