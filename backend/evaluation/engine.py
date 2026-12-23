import logging
import uuid
from collections.abc import Sequence

from sqlalchemy import select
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


def _fallback_metric_name(evaluator: Evaluator) -> str:
    for attr in ("metric_name", "name"):
        value = _safe_getattr(evaluator, attr)
        if isinstance(value, str):
            cleaned = _sanitize_text(value)
            if cleaned.strip():
                return cleaned
    return type(evaluator).__name__


class EvaluatorEngine:
    """Runs registered evaluators on a closed run and persists rows in one transaction."""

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

            evaluations: list[Evaluation] = []
            for evaluator in self._evaluators:
                try:
                    outcome = evaluator.evaluate(run, item)
                    evaluation = Evaluation(
                        run_id=run.id,
                        metric_name=outcome["metric_name"],
                        score=outcome["score"],
                        rationale=outcome["rationale"],
                        is_llm_judge=outcome["is_llm_judge"],
                    )
                except Exception as exc:
                    metric_name = _fallback_metric_name(evaluator)
                    logger.warning(
                        "Evaluator %s failed for run %s: %s",
                        metric_name,
                        run.id,
                        exc,
                    )
                    evaluation = Evaluation(
                        run_id=run.id,
                        metric_name=metric_name,
                        score=0.0,
                        rationale=f"evaluator_error: {_sanitize_text(str(exc))}",
                        is_llm_judge=_safe_bool_attr(evaluator, "is_llm_judge", False),
                    )
                evaluations.append(evaluation)

            if not evaluations:
                return evaluations

            session.add_all(evaluations)
            try:
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            # Ensure returned rows stay readable even if session_factory uses expire_on_commit=True.
            for evaluation in evaluations:
                await session.refresh(evaluation)
            return evaluations
