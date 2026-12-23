from abc import ABC, abstractmethod
from typing import NotRequired, TypedDict

from db.models import BenchmarkItem, Run


class EvaluationResult(TypedDict):
    """Structured result returned by a single Evaluator."""

    metric_name: str
    score: float | None
    rationale: str | None
    is_llm_judge: bool
    judge_model: NotRequired[str | None]


class Evaluator(ABC):
    """Abstract base class shared by all deterministic and LLM-judge evaluators."""

    @abstractmethod
    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        """Evaluate a closed Run against its BenchmarkItem."""
        raise NotImplementedError
