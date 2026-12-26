import inspect
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agent.context import AgentContext
from agent.executor import ToolExecutor
from agent.runtime import AgentRuntime
from db.models import BenchmarkItem, Run, Span
from evaluation import Evaluator, RetrievalEvaluator, ToolEvaluator
from providers.base import LLMProvider
from tracing.collector import TraceCollector


def _make_item(
    *,
    expected_tool: str | None = "calculator",
    relevant_doc_ids: list[int] | None = None,
) -> BenchmarkItem:
    return BenchmarkItem(
        id=1,
        question="Calculate 2 + 2",
        category="answerable",
        expected_tool=expected_tool,
        relevant_doc_ids=relevant_doc_ids,
    )


def _make_span(
    span_type: str = "tool_call",
    *,
    name: str = "calculator",
    attributes: Any = None,
    started_at: datetime | None = None,
) -> Span:
    return Span(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        span_type=span_type,
        name=name,
        started_at=started_at or datetime.now(UTC),
        attributes=attributes,
    )


def _make_run(spans: list[Span] | None) -> Run:
    return Run(
        id=uuid.uuid4(),
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
        status="completed",
        started_at=datetime.now(UTC),
        spans=spans if spans is not None else [],
    )


def test_tool_evaluator_contract() -> None:
    evaluator = ToolEvaluator()
    assert isinstance(evaluator, Evaluator)
    assert evaluator.metric_name == "tool_correctness"
    assert evaluator.is_llm_judge is False
    assert inspect.iscoroutinefunction(evaluator.evaluate)


@pytest.mark.asyncio
@pytest.mark.parametrize("expected_tool", [None, "", "   "])
async def test_no_expected_tool_returns_none(expected_tool: str | None) -> None:
    span = _make_span(
        span_type="tool_call",
        attributes={"gen_ai.tool.name": "calculator", "arguments": {"expression": "2+2"}},
    )
    result = await ToolEvaluator().evaluate(
        _make_run([span]),
        _make_item(expected_tool=expected_tool),
    )

    assert result["metric_name"] == "tool_correctness"
    assert result["score"] is None
    assert result["is_llm_judge"] is False
    assert result["judge_model"] is None
    assert "no expected tool" in (result["rationale"] or "").lower()


@pytest.mark.asyncio
async def test_no_tool_span_when_expected_scores_zero() -> None:
    spans = [
        _make_span(span_type="agent_run", name="agent_run", attributes={}),
        _make_span(span_type="llm_call", name="llm_call", attributes={}),
    ]
    result = await ToolEvaluator().evaluate(
        _make_run(spans),
        _make_item(expected_tool="search"),
    )

    assert result["score"] == 0.0
    assert result["judge_model"] is None


@pytest.mark.asyncio
async def test_search_via_retrieval_span() -> None:
    full_query = _make_span(
        span_type="retrieval",
        name="search",
        attributes={"step": 1, "gen_ai.retrieval.query": "refund policy"},
    )
    empty_args = _make_span(
        span_type="retrieval",
        name="search",
        attributes={"step": 1, "arguments": {}, "gen_ai.retrieval.query": ""},
    )
    empty_query_args = _make_span(
        span_type="retrieval",
        name="search",
        attributes={"step": 1, "arguments": {"query": ""}, "gen_ai.retrieval.query": ""},
    )
    empty_query = _make_span(
        span_type="retrieval",
        name="search",
        attributes={"step": 1, "gen_ai.retrieval.query": ""},
    )
    missing_query = _make_span(
        span_type="retrieval",
        name="search",
        attributes={"step": 1},
    )

    ev = ToolEvaluator()
    item = _make_item(expected_tool="  SEARCH ")
    assert (await ev.evaluate(_make_run([full_query]), item))["score"] == 1.0
    assert (await ev.evaluate(_make_run([empty_args]), item))["score"] == 0.75
    assert (await ev.evaluate(_make_run([empty_query_args]), item))["score"] == 1.0
    # Legacy retrieval span without "arguments" falls back to gen_ai.retrieval.query.
    assert (await ev.evaluate(_make_run([empty_query]), item))["score"] == 1.0
    assert (await ev.evaluate(_make_run([missing_query]), item))["score"] == 0.5


@pytest.mark.asyncio
async def test_calculator_and_lookup_via_tool_call_and_failed_call_counts() -> None:
    calc_span = _make_span(
        span_type="tool_call",
        name="calculator",
        attributes={
            "step": 1,
            "gen_ai.tool.name": "calculator",
            "arguments": {"expression": "1/0"},
            "success": False,
            "error": "division_by_zero",
        },
    )
    lookup_span = _make_span(
        span_type="tool_call",
        name="lookup",
        attributes={
            "step": 1,
            "gen_ai.tool.name": "lookup",
            "arguments": {"key": "fee_deadline"},
        },
    )

    ev = ToolEvaluator()
    calc_res = await ev.evaluate(_make_run([calc_span]), _make_item(expected_tool="calculator"))
    lookup_res = await ev.evaluate(_make_run([lookup_span]), _make_item(expected_tool="lookup"))

    assert calc_res["score"] == 1.0
    assert lookup_res["score"] == 1.0


@pytest.mark.asyncio
async def test_wrong_first_tool_and_out_of_order_spans() -> None:
    t0 = datetime.now(UTC)
    t1 = t0 + timedelta(seconds=1)
    later_correct = _make_span(
        span_type="tool_call",
        name="calculator",
        started_at=t1,
        attributes={
            "step": 2,
            "gen_ai.tool.name": "calculator",
            "arguments": {"expression": "2+2"},
        },
    )
    earlier_wrong = _make_span(
        span_type="tool_call",
        name="lookup",
        started_at=t0,
        attributes={
            "step": 1,
            "gen_ai.tool.name": "lookup",
            "arguments": {"key": "late_fee"},
        },
    )

    # Even though later_correct is first in the list, earlier_wrong has lower started_at.
    result = await ToolEvaluator().evaluate(
        _make_run([later_correct, earlier_wrong]),
        _make_item(expected_tool="calculator"),
    )
    # selection=0.0, argument=1.0 -> 0.5
    assert result["score"] == 0.5

    # Equal started_at tie-breaks on lowest attributes["step"].
    tie_step_2 = _make_span(
        span_type="tool_call",
        name="lookup",
        started_at=t0,
        attributes={
            "step": 2,
            "gen_ai.tool.name": "lookup",
            "arguments": {"key": "late_fee"},
        },
    )
    tie_step_1 = _make_span(
        span_type="tool_call",
        name="calculator",
        started_at=t0,
        attributes={
            "step": 1,
            "gen_ai.tool.name": "calculator",
            "arguments": {"expression": "2+2"},
        },
    )
    tie_result = await ToolEvaluator().evaluate(
        _make_run([tie_step_2, tie_step_1]),
        _make_item(expected_tool="calculator"),
    )
    assert tie_result["score"] == 1.0


@pytest.mark.asyncio
async def test_step_ordering_takes_precedence_over_started_at() -> None:
    step_1_later_ts = _make_span(
        span_type="retrieval",
        name="search",
        started_at=datetime(2026, 1, 1, 10, 0, 5, tzinfo=UTC),
        attributes={
            "step": 1,
            "arguments": {"query": "late fee"},
            "gen_ai.retrieval.query": "late fee",
        },
    )
    step_2_earlier_ts = _make_span(
        span_type="tool_call",
        name="lookup",
        started_at=datetime(2026, 1, 1, 10, 0, 3, tzinfo=UTC),
        attributes={
            "step": 2,
            "gen_ai.tool.name": "lookup",
            "arguments": {"key": "late_fee"},
        },
    )

    result = await ToolEvaluator().evaluate(
        _make_run([step_2_earlier_ts, step_1_later_ts]),
        _make_item(expected_tool="search"),
    )
    assert result["score"] == 1.0
    assert "actual='search'" in (result["rationale"] or "")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw_args", "expected_score"),
    [
        ({"expression": "2+2"}, 1.0),
        ({}, 0.75),
        (None, 0.5),
        (["2+2"], 0.5),
        (42, 0.5),
        ('{"expression": "2+2"}', 1.0),
        ("{}", 0.75),
        ("not-json", 0.5),
        ("[1, 2]", 0.5),
        ('{"x": NaN}', 0.5),
        ({"x": float("nan")}, 0.5),
        ({"x": float("inf")}, 0.5),
        ({"x": object()}, 0.5),
    ],
)
async def test_argument_scoring_variants(raw_args: Any, expected_score: float) -> None:
    span = _make_span(
        span_type="tool_call",
        name="calculator",
        attributes={"step": 1, "gen_ai.tool.name": "calculator", "arguments": raw_args},
    )
    result = await ToolEvaluator().evaluate(
        _make_run([span]),
        _make_item(expected_tool="calculator"),
    )
    assert result["score"] == expected_score


@pytest.mark.asyncio
async def test_attributes_none_does_not_crash() -> None:
    tool_span = _make_span(span_type="tool_call", name="calculator", attributes=None)
    result = await ToolEvaluator().evaluate(
        _make_run([tool_span]),
        _make_item(expected_tool="calculator"),
    )
    assert result["score"] == 0.0

    retrieval_span = _make_span(span_type="retrieval", name="search", attributes=None)
    search_result = await ToolEvaluator().evaluate(
        _make_run([retrieval_span]),
        _make_item(expected_tool="search"),
    )
    # selection=1.0 (retrieval span is "search"), missing query -> argument=0.0 -> 0.5
    assert search_result["score"] == 0.5


@pytest.mark.asyncio
async def test_runtime_emits_tool_call_and_retrieval_spans_for_evaluators() -> None:
    class _FakeSession:
        def __init__(self) -> None:
            self.added: list[Any] = []

        def add(self, obj: Any) -> None:
            self.added.append(obj)

        def add_all(self, objs: list[Any]) -> None:
            self.added.extend(objs)

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    class _FakeProvider(LLMProvider):
        def __init__(self, responses: list[str]) -> None:
            self._responses = list(responses)

        def complete(self, messages: list[dict[str, str]]) -> str:
            return self._responses.pop(0)

    class _FakeCalculatorTool:
        name = "calculator"
        description = "Evaluate math."

        def run(self, expression: str) -> float:
            return 4.0

    class _FakeSearchTool:
        name = "search"
        description = "Search docs."

        def run(self, query: str) -> list[dict[str, Any]]:
            return [{"id": 7, "title": "Math", "content": "2+2=4", "score": 0.99}]

    session = _FakeSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    run = await collector.start_run(
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )
    provider = _FakeProvider(
        [
            json.dumps({"action": "tool", "tool": "calculator", "args": {"expression": "2+2"}}),
            json.dumps({"action": "tool", "tool": "search", "args": {"query": "math"}}),
            json.dumps({"action": "answer", "answer": "4"}),
        ]
    )
    runtime = AgentRuntime(
        provider=provider,
        tool_executor=ToolExecutor(
            {"calculator": _FakeCalculatorTool(), "search": _FakeSearchTool()}
        ),
        collector=collector,
    )
    context = AgentContext(
        run_id=str(run.id),
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )
    runtime.run("What is 2+2?", context)
    closed_run = await collector.close("completed")
    closed_run.spans = [obj for obj in session.added if isinstance(obj, Span)]

    item = _make_item(expected_tool="calculator", relevant_doc_ids=[7])
    tool_res = await ToolEvaluator().evaluate(closed_run, item)
    retrieval_res = await RetrievalEvaluator().evaluate(closed_run, item)

    assert tool_res["score"] == 1.0
    assert retrieval_res["score"] == 1.0

    retrieval_span = next(s for s in closed_run.spans if s.span_type == "retrieval")
    assert retrieval_span.attributes["arguments"] == {"query": "math"}
    assert retrieval_span.attributes["gen_ai.retrieval.query"] == "math"
