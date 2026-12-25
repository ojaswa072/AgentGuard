import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

RunCondition = Literal["normal", "tool_failure", "retrieval_failure"]
RunStatus = Literal["running", "completed", "max_steps_exceeded", "error"]


_PG_INT32_MIN = -2_147_483_648
_PG_INT32_MAX = 2_147_483_647


class CreateRunRequest(BaseModel):
    benchmark_item_id: int = Field(ge=_PG_INT32_MIN, le=_PG_INT32_MAX)
    provider: Literal["ollama"] = "ollama"
    model_name: str | None = Field(default=None, min_length=1)
    trial_index: int = Field(default=0, ge=0, le=_PG_INT32_MAX)
    failure_config: dict[str, Any] | None = None


class CreateRunResponse(BaseModel):
    run_id: uuid.UUID
    status: RunStatus


class SpanResponse(BaseModel):
    span_id: uuid.UUID
    parent_span_id: uuid.UUID | None
    span_type: str
    name: str
    started_at: datetime
    ended_at: datetime | None
    attributes: dict[str, Any]


class RunSummaryResponse(BaseModel):
    run_id: uuid.UUID
    benchmark_item_id: int
    provider: str
    model_name: str
    trial_index: int
    condition: str
    failure_config: dict[str, Any] | None
    status: RunStatus
    started_at: datetime
    ended_at: datetime | None


class RunListResponse(BaseModel):
    items: list[RunSummaryResponse]
    total: int
    page: int
    page_size: int


class RunDetailResponse(RunSummaryResponse):
    spans: list[SpanResponse]


class EvaluationResponse(BaseModel):
    metric_name: str
    score: float | None
    is_llm_judge: bool
    judge_model: str | None = None
    rationale: str | None = None
