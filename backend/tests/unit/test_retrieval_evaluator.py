import inspect
import json
import uuid
from datetime import UTC, datetime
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
    category: str = "answerable",
    relevant_doc_ids: list[int] | None = None,
    expected_tool: str | None = None,
) -> BenchmarkItem:
    return BenchmarkItem(
        id=1,
        question="What is the parking policy?",
        category=category,
        relevant_doc_ids=relevant_doc_ids,
        expected_tool=expected_tool,
    )


def _make_span(
    span_type: str = "retrieval",
    *,
    name: str = "search",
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


def test_retrieval_evaluator_contract() -> None:
    evaluator = RetrievalEvaluator()
    assert isinstance(evaluator, Evaluator)
    assert evaluator.metric_name == "retrieval_relevance"
    assert evaluator.is_llm_judge is False
    assert inspect.iscoroutinefunction(evaluator.evaluate)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("relevant", "spans", "expected_score"),
    [
        ([], [], 1.0),
        (None, [], 1.0),
        ([], [_make_span(attributes={"gen_ai.retrieval.doc_ids": [1, 2]})], 0.0),
        (None, [_make_span(attributes={"gen_ai.retrieval.doc_ids": [1]})], 0.0),
        ([1, 2], [], 0.0),
        ([1, 2], [_make_span(attributes={"gen_ai.retrieval.doc_ids": []})], 0.0),
        ([1, 2], [_make_span(attributes={"gen_ai.retrieval.doc_ids": [1, 2]})], 1.0),
    ],
)
async def test_retrieval_evaluator_empty_and_perfect_cases(
    relevant: list[int] | None,
    spans: list[Span],
    expected_score: float,
) -> None:
    result = await RetrievalEvaluator().evaluate(
        _make_run(spans),
        _make_item(relevant_doc_ids=relevant),
    )

    assert result["metric_name"] == "retrieval_relevance"
    assert result["score"] == expected_score
    assert result["is_llm_judge"] is False
    assert result["judge_model"] is None
    assert result["rationale"]


@pytest.mark.asyncio
async def test_retrieval_evaluator_partial_overlap_and_deduplication() -> None:
    # retrieved={1, 2, 3, 4}, relevant={2, 4, 6}
    # overlap=2, precision=2/4=0.5, recall=2/3, avg=(0.5 + 2/3)/2 = 7/12
    spans = [
        _make_span(attributes={"gen_ai.retrieval.doc_ids": [1, 2, 2]}),
        _make_span(attributes={"gen_ai.retrieval.doc_ids": [3, 4, 1]}),
    ]
    result = await RetrievalEvaluator().evaluate(
        _make_run(spans),
        _make_item(relevant_doc_ids=[2, 4, 6, 6]),
    )

    assert result["score"] == pytest.approx(7 / 12)
    assert result["is_llm_judge"] is False
    assert result["judge_model"] is None
    assert "overlap=2" in (result["rationale"] or "")


@pytest.mark.asyncio
async def test_retrieval_evaluator_ignores_non_ints_bad_attrs_and_other_spans() -> None:
    spans = [
        _make_span(
            span_type="retrieval",
            attributes={"gen_ai.retrieval.doc_ids": [True, False, "1", 2.5, None, 4]},
        ),
        _make_span(span_type="retrieval", attributes=None),
        _make_span(span_type="retrieval", attributes={}),
        _make_span(span_type="retrieval", attributes={"gen_ai.retrieval.doc_ids": "123"}),
        _make_span(span_type="retrieval", attributes={"gen_ai.retrieval.doc_ids": {4: 1}}),
        _make_span(span_type="retrieval", attributes="bad"),
        _make_span(
            span_type="tool_call",
            name="lookup",
            attributes={"gen_ai.retrieval.doc_ids": [99]},
        ),
        _make_span(
            span_type="llm_call",
            name="llm_call",
            attributes={"gen_ai.retrieval.doc_ids": [100]},
        ),
        _make_span(
            span_type="agent_run",
            name="agent_run",
            attributes={"gen_ai.retrieval.doc_ids": [101]},
        ),
    ]
    result = await RetrievalEvaluator().evaluate(
        _make_run(spans),
        _make_item(relevant_doc_ids=[4]),
    )

    assert result["score"] == 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["answerable", "unanswerable", "ambiguous", "conflicting"])
async def test_retrieval_evaluator_applies_to_every_category(category: str) -> None:
    span = _make_span(attributes={"gen_ai.retrieval.doc_ids": [5]})
    result = await RetrievalEvaluator().evaluate(
        _make_run([span]),
        _make_item(category=category, relevant_doc_ids=[5]),
    )
    assert result["score"] == 1.0


@pytest.mark.asyncio
async def test_runtime_emits_real_spans_scored_by_both_evaluators() -> None:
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

    class _FakeSearchTool:
        name = "search"
        description = "Search handbook docs."

        def run(self, query: str) -> list[dict[str, Any]]:
            return [
                {"id": 4, "title": "Parking", "content": "Permit costs $50.", "score": 0.91},
                {"id": 9, "title": "Fees", "content": "Late fee is $25.", "score": 0.63},
            ]

    session = _FakeSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    run = await collector.start_run(
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )
    provider = _FakeProvider(
        [
            json.dumps({"action": "tool", "tool": "search", "args": {"query": "parking"}}),
            json.dumps({"action": "answer", "answer": "Permit costs $50."}),
        ]
    )
    runtime = AgentRuntime(
        provider=provider,
        tool_executor=ToolExecutor({"search": _FakeSearchTool()}),
        collector=collector,
    )
    context = AgentContext(
        run_id=str(run.id),
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )
    runtime.run("What is the parking permit fee?", context)
    closed_run = await collector.close("completed")
    closed_run.spans = [obj for obj in session.added if isinstance(obj, Span)]

    item = _make_item(relevant_doc_ids=[4, 9], expected_tool="search")
    retrieval_res = await RetrievalEvaluator().evaluate(closed_run, item)
    tool_res = await ToolEvaluator().evaluate(closed_run, item)

    assert retrieval_res["score"] == 1.0
    assert tool_res["score"] == 1.0
