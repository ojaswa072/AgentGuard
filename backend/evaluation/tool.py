import json
from datetime import UTC, datetime
from typing import Any

from db.models import BenchmarkItem, Run, Span

from .base import EvaluationResult, Evaluator

_MIN_UTC = datetime.min.replace(tzinfo=UTC)


def _span_sort_key(span: Span) -> tuple[int, int, int, datetime, str]:
    started_at = getattr(span, "started_at", None)
    if isinstance(started_at, datetime):
        if started_at.tzinfo is not None:
            ts_key = (0, started_at.astimezone(UTC))
        else:
            ts_key = (0, started_at.replace(tzinfo=UTC))
    else:
        ts_key = (1, _MIN_UTC)

    attrs = span.attributes if isinstance(span.attributes, dict) else {}
    raw_step = attrs.get("step")
    if isinstance(raw_step, int) and not isinstance(raw_step, bool):
        step_key = (0, raw_step)
    else:
        step_key = (1, 0)

    span_id = str(getattr(span, "id", "") or "")
    return (*step_key, *ts_key, span_id)


def _extract_tool_call(span: Span) -> tuple[str | None, Any]:
    attrs = span.attributes if isinstance(span.attributes, dict) else {}
    if span.span_type == "retrieval":
        if "arguments" in attrs:
            return "search", attrs["arguments"]
        # Fallback for older retrieval spans emitted before "arguments" was recorded.
        if "gen_ai.retrieval.query" not in attrs:
            return "search", None
        query = attrs["gen_ai.retrieval.query"]
        if query is None:
            return "search", None
        return "search", {"query": query}

    raw_name = attrs.get("gen_ai.tool.name")
    tool_name = raw_name if isinstance(raw_name, str) else None
    return tool_name, attrs.get("arguments")


def _score_arguments(raw_args: Any) -> tuple[float, str]:
    args = raw_args
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (json.JSONDecodeError, ValueError, TypeError, RecursionError):
            return 0.0, "arguments string is not valid JSON"

    if not isinstance(args, dict):
        return 0.0, "arguments missing or not a dict"

    try:
        json.dumps(args, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return 0.0, "arguments are not JSON-serializable"

    if not args:
        return 0.5, "arguments dict is empty"

    return 1.0, "arguments are a valid non-empty JSON object"


class ToolEvaluator(Evaluator):
    """Deterministic evaluator scoring first tool selection and argument validity."""

    metric_name = "tool_correctness"
    is_llm_judge = False

    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        if not isinstance(item.expected_tool, str) or not item.expected_tool.strip():
            return {
                "metric_name": self.metric_name,
                "score": None,
                "rationale": "No expected tool specified for this benchmark item",
                "is_llm_judge": self.is_llm_judge,
                "judge_model": None,
            }

        expected = item.expected_tool.strip().casefold()
        candidates = [
            span
            for span in (run.spans or [])
            if span.span_type in {"retrieval", "tool_call"}
        ]
        if not candidates:
            return {
                "metric_name": self.metric_name,
                "score": 0.0,
                "rationale": f"Expected tool {item.expected_tool!r}, but no tool span found",
                "is_llm_judge": self.is_llm_judge,
                "judge_model": None,
            }

        first_span = min(candidates, key=_span_sort_key)
        actual_name, raw_args = _extract_tool_call(first_span)

        normalized_actual = (
            actual_name.strip().casefold() if isinstance(actual_name, str) else ""
        )
        selection = 1.0 if normalized_actual == expected else 0.0
        argument, arg_reason = _score_arguments(raw_args)
        score = (selection + argument) / 2

        rationale = (
            f"expected={item.expected_tool!r}, actual={actual_name!r}, "
            f"selection={selection}, argument={argument} ({arg_reason})"
        )
        return {
            "metric_name": self.metric_name,
            "score": score,
            "rationale": rationale,
            "is_llm_judge": self.is_llm_judge,
            "judge_model": None,
        }
