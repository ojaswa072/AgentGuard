import json
from datetime import datetime

from db.models import BenchmarkItem, Run

from .base import EvaluationResult, Evaluator

_SPAN_PHASE_KEYS = {
    "llm_call": "llm_ms",
    "retrieval": "retrieval_ms",
    "tool_call": "tool_ms",
}


def _duration_ms(started_at: datetime, ended_at: datetime) -> float:
    return max(0.0, (ended_at - started_at).total_seconds() * 1000.0)


class LatencyEvaluator(Evaluator):
    """Records total run duration and per-phase span durations in milliseconds."""

    metric_name = "latency_ms"
    is_llm_judge = False

    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        if run.ended_at is None:
            return {
                "metric_name": self.metric_name,
                "score": 0.0,
                "rationale": "run still in progress",
                "is_llm_judge": self.is_llm_judge,
            }

        # Startup reconciliation and fallback error updates set ended_at without a root span,
        # so subtracting started_at would include downtime rather than execution time.
        has_completed_root = any(
            span.span_type == "agent_run"
            and span.parent_span_id is None
            and span.ended_at is not None
            for span in run.spans
        )
        if run.status == "error" and not has_completed_root:
            return {
                "metric_name": self.metric_name,
                "score": None,
                "rationale": (
                    "latency unavailable: run ended via recovery without completed agent_run span"
                ),
                "is_llm_judge": self.is_llm_judge,
            }

        breakdown = {"llm_ms": 0.0, "retrieval_ms": 0.0, "tool_ms": 0.0}
        for span in run.spans:
            key = _SPAN_PHASE_KEYS.get(span.span_type)
            if key is not None and span.ended_at is not None:
                breakdown[key] += _duration_ms(span.started_at, span.ended_at)

        return {
            "metric_name": self.metric_name,
            "score": _duration_ms(run.started_at, run.ended_at),
            "rationale": json.dumps(breakdown),
            "is_llm_judge": self.is_llm_judge,
        }
