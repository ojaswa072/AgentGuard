import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.schemas import EvaluationResponse
from db.models import Evaluation, Run
from db.session import get_db
from evaluation import (
    Evaluator,
    EvaluatorEngine,
    LatencyEvaluator,
    RetrievalEvaluator,
    TaskEvaluator,
    ToolEvaluator,
)

router = APIRouter()


def _default_evaluators() -> list[Evaluator]:
    return [TaskEvaluator(), RetrievalEvaluator(), ToolEvaluator(), LatencyEvaluator()]


def _to_response(row: Evaluation) -> EvaluationResponse:
    return EvaluationResponse(
        metric_name=row.metric_name,
        score=row.score,
        is_llm_judge=row.is_llm_judge,
        judge_model=row.judge_model,
        rationale=row.rationale,
    )


@router.post("/{run_id}/evaluate", response_model=list[EvaluationResponse])
async def evaluate_run(run_id: uuid.UUID) -> list[EvaluationResponse]:
    engine = EvaluatorEngine(_default_evaluators())
    try:
        rows = await engine.run_all(run_id)
    except LookupError as exc:
        detail = "run not found" if str(exc).startswith("Run ") else str(exc)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return [_to_response(row) for row in sorted(rows, key=lambda r: r.metric_name)]


@router.get("/{run_id}/evaluations", response_model=list[EvaluationResponse])
async def get_run_evaluations(
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> list[EvaluationResponse]:
    if await db.get(Run, run_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    rows = (
        await db.execute(
            select(Evaluation)
            .where(Evaluation.run_id == run_id)
            .order_by(Evaluation.metric_name.asc())
        )
    ).scalars().all()
    return [_to_response(row) for row in rows]
