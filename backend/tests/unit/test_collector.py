import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from agent.context import AgentContext
from agent.executor import ToolExecutor
from agent.runtime import AgentRuntime
from agent.tools import LookupTool
from db.models import Run, Span
from providers.base import LLMProvider, ProviderError
from tracing import TraceCollector


class _MockSession:
    def __init__(self, *, fail_commit_on: int | None = None) -> None:
        self.added: list[Any] = []
        self.commits: list[list[Any]] = []
        self.commit_count = 0
        self.rollback_count = 0
        self._fail_commit_on = fail_commit_on

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        self.added.extend(objs)

    async def commit(self) -> None:
        self.commit_count += 1
        if self._fail_commit_on == self.commit_count:
            raise RuntimeError("db commit failed")
        self.commits.append(list(self.added))
        self.added.clear()

    async def rollback(self) -> None:
        self.rollback_count += 1
        self.added.clear()


class _StubProvider(LLMProvider):
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)

    def complete(self, messages: list[dict[str, str]]) -> str:
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeSearchTool:
    name = "search"
    description = "Returns docs with full text to verify redaction in spans."

    def run(self, query: str) -> list[dict[str, Any]]:
        return [
            {"id": 4, "title": "Policy A", "content": "very long body text", "score": 0.91},
            {"id": 9, "title": "Policy B", "content": "another secret body", "score": 0.42},
        ]


def _make_context(run_id: str) -> AgentContext:
    return AgentContext(
        run_id=run_id,
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )


@pytest.mark.asyncio
async def test_start_run_creates_running_row_and_buffers_spans_until_close() -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]

    run = await collector.start_run(
        benchmark_item_id=12,
        provider="ollama",
        model_name="phi4-mini",
        trial_index=1,
        failure_config={"mode": "tool_failure"},
    )
    assert isinstance(run, Run)
    assert isinstance(run.id, uuid.UUID)
    assert run.status == "running"
    assert run.trial_index == 1
    assert run.failure_config == {"mode": "tool_failure"}
    assert session.commit_count == 1
    assert session.commits[0] == [run]
    assert collector.root_span_id is not None

    now = datetime.now(UTC)
    collector.add_span("llm_call", "llm_call", started_at=now, ended_at=now, attributes={"a": 1})
    collector.add_span("retrieval", "search", started_at=now, ended_at=now, attributes={"b": [2]})
    collector.add_span("tool_call", "lookup", started_at=now, ended_at=now, attributes={"c": True})
    # No per-step DB writes while the run is active.
    assert session.commit_count == 1
    assert session.added == []

    closed = await collector.close("completed")
    assert closed is run
    assert run.status == "completed"
    assert run.ended_at is not None
    assert session.commit_count == 2

    flushed_spans = session.commits[1]
    assert len(flushed_spans) == 4
    assert all(isinstance(s, Span) for s in flushed_spans)
    root = flushed_spans[0]
    assert root.span_type == "agent_run"
    assert root.parent_span_id is None
    assert root.ended_at == run.ended_at
    assert root.attributes == {"status": "completed"}
    assert [s.span_type for s in flushed_spans[1:]] == ["llm_call", "retrieval", "tool_call"]
    assert all(s.parent_span_id == root.id and s.run_id == run.id for s in flushed_spans[1:])


@pytest.mark.asyncio
async def test_crash_try_finally_persists_error_status_and_prior_spans() -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    run = await collector.start_run(
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )
    provider = _StubProvider(
        [
            json.dumps({"action": "tool", "tool": "lookup", "args": {"key": "late_fee"}}),
            RuntimeError("unexpected crash"),
        ]
    )
    executor = ToolExecutor({"lookup": LookupTool({"late_fee": "50 USD"})})
    runtime = AgentRuntime(provider, executor, max_steps=3, collector=collector)

    status = "error"
    with pytest.raises(RuntimeError, match="unexpected crash"):
        try:
            result = runtime.run("What is the late fee?", _make_context(str(run.id)))
            status = result.status
        finally:
            await collector.close(status)  # type: ignore[arg-type]

    assert run.status == "error"
    assert run.ended_at is not None
    assert session.commit_count == 2
    spans = session.commits[1]
    assert [s.span_type for s in spans] == ["agent_run", "llm_call", "tool_call", "llm_call"]
    assert spans[-1].attributes["error"] == "unexpected crash"
    assert spans[-1].attributes["gen_ai.completion.tokens"] == 0


@pytest.mark.asyncio
async def test_close_idempotent_and_lifecycle_validation() -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    now = datetime.now(UTC)

    with pytest.raises(RuntimeError, match="not active"):
        collector.add_span("llm_call", "llm_call", started_at=now)
    with pytest.raises(RuntimeError, match="not started"):
        await collector.close("completed")

    await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")
    with pytest.raises(RuntimeError, match="already started"):
        await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")
    with pytest.raises(ValueError, match="Invalid child span_type"):
        collector.add_span("agent_run", "nested", started_at=now)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Invalid terminal run status"):
        await collector.close("paused")  # type: ignore[arg-type]

    await collector.close("completed")
    await collector.close("error")
    assert session.commit_count == 2
    with pytest.raises(RuntimeError, match="not active"):
        collector.add_span("llm_call", "late", started_at=now)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_attrs",
    [
        {"obj": object()},
        {"nested": [{"bad": object()}]},
        {"nan": float("nan")},
        {"inf": float("inf")},
        {1: "non-string-key"},
    ],
)
async def test_add_span_rejects_non_json_serializable_attributes(bad_attrs: dict[str, Any]) -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")

    with pytest.raises(TypeError):
        collector.add_span(
            "tool_call",
            "bad",
            started_at=datetime.now(UTC),
            attributes=bad_attrs,
        )

    await collector.close("error")
    assert [s.span_type for s in session.commits[1]] == ["agent_run"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_attrs",
    [
        {"text": "bad\x00value"},
        {"nested": [{"text": "a\x00b"}]},
        {"bad\x00key": "value"},
    ],
)
async def test_add_span_rejects_nul_bytes_and_allows_error_close(bad_attrs: dict[str, Any]) -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    run = await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")

    with pytest.raises(ValueError, match="U\\+0000"):
        collector.add_span(
            "tool_call",
            "nul_attr",
            started_at=datetime.now(UTC),
            attributes=bad_attrs,
        )

    await collector.close("error")
    assert run.status == "error"
    assert [s.span_type for s in session.commits[1]] == ["agent_run"]


@pytest.mark.asyncio
async def test_add_span_copies_mutable_attributes() -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")
    payload: dict[str, Any] = {"items": [1, 2]}
    span = collector.add_span(
        "tool_call",
        "copy",
        started_at=datetime.now(UTC),
        attributes=payload,
    )
    payload["items"].append(3)
    assert span.attributes == {"items": [1, 2]}


@pytest.mark.asyncio
async def test_close_rolls_back_on_commit_failure() -> None:
    session = _MockSession(fail_commit_on=2)
    collector = TraceCollector(session)  # type: ignore[arg-type]
    await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")

    with pytest.raises(RuntimeError, match="db commit failed"):
        await collector.close("completed")

    assert session.rollback_count == 1
    assert not collector._closed


@pytest.mark.asyncio
async def test_runtime_emits_gen_ai_spans_parse_error_and_redacts_search_text() -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    run = await collector.start_run(benchmark_item_id=7, provider="ollama", model_name="phi4-mini")
    provider = _StubProvider(
        [
            "not valid json",
            json.dumps({"action": "tool", "tool": "search", "args": {"query": "policy"}}),
            json.dumps({"action": "tool", "tool": "lookup", "args": {"key": "late_fee"}}),
            json.dumps({"action": "answer", "answer": "Fee is 50 USD."}),
        ]
    )
    executor = ToolExecutor(
        {
            "search": _FakeSearchTool(),
            "lookup": LookupTool({"late_fee": "50 USD"}),
        }
    )
    runtime = AgentRuntime(provider, executor, max_steps=5, collector=collector)

    result = runtime.run("Find policy and late fee", _make_context(str(run.id)))
    await collector.close(result.status)  # type: ignore[arg-type]

    spans = session.commits[1]
    assert [s.span_type for s in spans] == [
        "agent_run",
        "llm_call",
        "llm_call",
        "retrieval",
        "llm_call",
        "tool_call",
        "llm_call",
    ]
    root = spans[0]
    assert root.attributes == {"final_answer": "Fee is 50 USD.", "status": "completed"}
    assert all(s.parent_span_id == root.id for s in spans[1:])

    parse_err_span = spans[1]
    assert parse_err_span.attributes["gen_ai.prompt.tokens"] > 0
    assert parse_err_span.attributes["gen_ai.completion.tokens"] > 0
    assert "parse_error" in parse_err_span.attributes

    retrieval_span = spans[3]
    assert retrieval_span.attributes["gen_ai.tool.name"] == "search"
    assert retrieval_span.attributes["gen_ai.retrieval.query"] == "policy"
    assert retrieval_span.attributes["gen_ai.retrieval.doc_ids"] == [4, 9]
    assert retrieval_span.attributes["gen_ai.retrieval.scores"] == [0.91, 0.42]
    assert retrieval_span.attributes["success"] is True

    tool_span = spans[5]
    assert tool_span.attributes["gen_ai.tool.name"] == "lookup"
    assert tool_span.attributes["arguments"] == {"key": "late_fee"}
    assert tool_span.attributes["output"] == "50 USD"
    assert tool_span.attributes["success"] is True

    all_attrs = json.dumps([s.attributes for s in spans])
    assert "very long body text" not in all_attrs
    assert "another secret body" not in all_attrs


@pytest.mark.asyncio
async def test_runtime_emits_error_llm_span_on_provider_error() -> None:
    session = _MockSession()
    collector = TraceCollector(session)  # type: ignore[arg-type]
    run = await collector.start_run(benchmark_item_id=1, provider="ollama", model_name="phi4-mini")
    runtime = AgentRuntime(
        _StubProvider([ProviderError("Ollama timeout")]),
        ToolExecutor({}),
        max_steps=3,
        collector=collector,
    )

    result = runtime.run("Timeout", _make_context(str(run.id)))
    await collector.close(result.status)  # type: ignore[arg-type]

    spans = session.commits[1]
    assert [s.span_type for s in spans] == ["agent_run", "llm_call"]
    assert spans[1].attributes["gen_ai.completion.tokens"] == 0
    assert spans[1].attributes["error"] == "Ollama timeout"
    assert run.status == "error"
