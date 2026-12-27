import json
from typing import Any

import pytest

from agent.context import AgentContext
from agent.executor import ToolExecutor
from agent.runtime import AgentRuntime, _MAX_PROMPT_TOKENS, _message_tokens
from agent.tools import CalculatorTool, LookupTool
from providers.base import LLMProvider, ProviderError


class _StubProvider(LLMProvider):
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        if not self._responses:
            raise AssertionError("provider called more times than expected")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeSearchTool:
    name = "search"
    description = "Returns fake docs with full content to test ID-only tracking."

    def run(self, query: str) -> list[dict[str, Any]]:
        return [
            {"id": 4, "title": "Policy A", "content": "very long body text", "score": 0.91},
            {"id": 9, "title": "Policy B", "content": "another long body", "score": "bad"},
        ]


def _make_context() -> AgentContext:
    return AgentContext(
        run_id="run-1",
        benchmark_item_id=1,
        provider="mock",
        model_name="mock-model",
    )


class _EmptySearchTool:
    name = "search"
    description = "Returns empty list for unit tests without Postgres."

    def run(self, query: str) -> list[dict[str, Any]]:
        return []


def _make_executor(search_tool: Any = None) -> ToolExecutor:
    return ToolExecutor(
        {
            "calculator": CalculatorTool(),
            "lookup": LookupTool({"refund_deadline": "30 September"}),
            "search": search_tool or _EmptySearchTool(),
        }
    )


def test_runtime_completes_after_tool_call_and_answer() -> None:
    provider = _StubProvider(
        [
            json.dumps({"action": "tool", "tool": "calculator", "args": {"expression": "12*4"}}),
            json.dumps({"action": "answer", "answer": "The answer is 48."}),
        ]
    )
    runtime = AgentRuntime(provider, _make_executor(), max_steps=6)
    ctx = _make_context()

    result = runtime.run("What is 12 * 4?", ctx)

    assert result.status == "completed"
    assert ctx.state == "completed"
    assert ctx.step_index == 2
    assert result.final_answer == "The answer is 48."
    assert len(ctx.tool_results) == 1
    assert ctx.tool_results[0]["result"] == {"success": True, "output": 48.0, "error": None}
    assert [s["type"] for s in result.steps] == ["tool_call", "answer"]


def test_runtime_enforces_max_steps_limit() -> None:
    tool_call = json.dumps({"action": "tool", "tool": "search", "args": {"query": "loop"}})
    provider = _StubProvider([tool_call, tool_call, tool_call])
    runtime = AgentRuntime(provider, _make_executor(), max_steps=3)
    ctx = _make_context()

    result = runtime.run("Keep searching", ctx)

    assert result.status == "max_steps_exceeded"
    assert ctx.state == "max_steps_exceeded"
    assert ctx.step_index == 3
    assert result.final_answer is None
    assert len(provider.calls) == 3


def test_runtime_continues_after_tool_error() -> None:
    provider = _StubProvider(
        [
            json.dumps({"action": "tool", "tool": "calculator", "args": {"expression": "1/0"}}),
            json.dumps({"action": "tool", "tool": "unknown_tool", "args": {}}),
            json.dumps({"action": "answer", "answer": "Could not compute."}),
        ]
    )
    runtime = AgentRuntime(provider, _make_executor(), max_steps=5)
    ctx = _make_context()

    result = runtime.run("Divide by zero", ctx)

    assert result.status == "completed"
    assert ctx.step_index == 3
    assert ctx.tool_results[0]["result"]["error"] == "division_by_zero"
    assert ctx.tool_results[1]["result"]["error"] == "unknown_tool"
    assert "division_by_zero" in ctx.messages[2]["content"]
    assert "unknown_tool" in ctx.messages[4]["content"]


def test_runtime_retries_parse_error_up_to_two_times_and_recovers() -> None:
    provider = _StubProvider(
        [
            "not json",
            json.dumps({"action": "tool", "tool": "calculator", "args": "bad-args"}),
            json.dumps({"action": "answer", "answer": "Recovered."}),
        ]
    )
    runtime = AgentRuntime(provider, _make_executor(), max_steps=4)
    ctx = _make_context()

    result = runtime.run("Recover test", ctx)

    assert result.status == "completed"
    assert ctx.step_index == 1
    assert result.final_answer == "Recovered."
    assert [s["type"] for s in result.steps] == ["parse_error", "parse_error", "answer"]


def test_runtime_errors_after_exhausting_parse_retries() -> None:
    provider = _StubProvider(["bad 1", "bad 2", '{"action": "answer", "answer": "   "}'])
    runtime = AgentRuntime(provider, _make_executor(), max_steps=4)
    ctx = _make_context()

    result = runtime.run("Always bad JSON", ctx)

    assert result.status == "error"
    assert ctx.state == "error"
    assert result.final_answer is None
    assert [s["type"] for s in result.steps] == ["parse_error", "parse_error", "parse_error"]


def test_runtime_handles_provider_error_without_crashing() -> None:
    provider = _StubProvider([ProviderError("Ollama timeout")])
    runtime = AgentRuntime(provider, _make_executor(), max_steps=3)
    ctx = _make_context()

    result = runtime.run("Timeout test", ctx)

    assert result.status == "error"
    assert ctx.state == "error"
    assert result.final_answer is None
    assert result.steps == [{"step": 1, "type": "error", "error": "Ollama timeout"}]


def test_runtime_records_only_doc_ids_and_scores_for_search() -> None:
    provider = _StubProvider(
        [
            json.dumps({"action": "tool", "tool": "search", "args": {"query": "policy"}}),
            json.dumps({"action": "answer", "answer": "Done."}),
        ]
    )
    runtime = AgentRuntime(provider, _make_executor(_FakeSearchTool()), max_steps=3)
    ctx = _make_context()

    result = runtime.run("Find policy", ctx)

    assert result.status == "completed"
    assert ctx.retrieved_doc_ids == [(4, 0.91), (9, 0.0)]
    # Full document text must reach the model prompt, never AgentContext or steps.
    assert "very long body text" in provider.calls[1][-1]["content"]
    assert ctx.tool_results[0]["result"] == {
        "success": True,
        "output": [{"id": 4, "score": 0.91}, {"id": 9, "score": 0.0}],
        "error": None,
    }
    assert result.steps[0]["output"] == [{"id": 4, "score": 0.91}, {"id": 9, "score": 0.0}]
    assert "very long body text" not in json.dumps(ctx.messages)
    assert "very long body text" not in json.dumps(ctx.tool_results)
    assert "very long body text" not in json.dumps(result.steps)


def test_runtime_handles_deeply_nested_json_as_parse_error() -> None:
    deep = "[" * 2000 + "]" * 2000
    provider = _StubProvider([deep, deep, deep])
    runtime = AgentRuntime(provider, _make_executor(), max_steps=3)
    ctx = _make_context()

    result = runtime.run("Nested JSON", ctx)

    assert result.status == "error"
    assert ctx.state == "error"
    assert [s["type"] for s in result.steps] == ["parse_error", "parse_error", "parse_error"]


def test_runtime_rejects_non_positive_max_steps() -> None:
    with pytest.raises(ValueError, match="max_steps must be >= 1"):
        AgentRuntime(_StubProvider([]), _make_executor(), max_steps=0)


def test_runtime_keeps_prompt_within_token_budget_and_preserves_task() -> None:
    huge = "x" * 5000
    provider = _StubProvider(
        [
            "not json",
            json.dumps({"action": "tool", "tool": "lookup", "args": {"key": "refund_deadline"}}),
            json.dumps({"action": "answer", "answer": "30 September"}),
        ]
    )
    runtime = AgentRuntime(provider, _make_executor(), max_steps=3)
    ctx = _make_context()
    ctx.messages.extend(
        [
            {"role": "user", "content": "Original policy question"},
            {"role": "assistant", "content": huge},
            {"role": "user", "content": huge},
        ]
    )

    result = runtime.run("Follow-up deadline?", ctx)

    assert result.status == "completed"
    for call in provider.calls:
        total_tokens = sum(_message_tokens(m["content"]) for m in call)
        assert total_tokens <= _MAX_PROMPT_TOKENS
        assert call[1]["content"] == "Original policy question"


def test_runtime_truncates_oversized_single_question_to_token_budget() -> None:
    provider = _StubProvider(
        [
            "not json",
            json.dumps({"action": "answer", "answer": "Handled."}),
        ]
    )
    runtime = AgentRuntime(provider, _make_executor(), max_steps=3)
    ctx = _make_context()

    result = runtime.run("Q" * 6000, ctx)

    assert result.status == "completed"
    for call in provider.calls:
        total_tokens = sum(_message_tokens(m["content"]) for m in call)
        assert total_tokens <= _MAX_PROMPT_TOKENS


def test_runtime_converts_non_finite_tool_output_to_failure() -> None:
    class _InfTool:
        name = "calc_bad"
        description = "Returns a nested non-finite float."

        def run(self, **kwargs: Any) -> dict[str, float]:
            return {"value": float("inf")}

    provider = _StubProvider(
        [
            json.dumps({"action": "tool", "tool": "calc_bad", "args": {}}),
            json.dumps({"action": "answer", "answer": "Overflow handled."}),
        ]
    )
    executor = ToolExecutor({"calc_bad": _InfTool()})
    runtime = AgentRuntime(provider, executor, max_steps=3)
    ctx = _make_context()

    result = runtime.run("Overflow test", ctx)

    assert result.status == "completed"
    assert result.final_answer == "Overflow handled."
    assert ctx.tool_results[0]["result"] == {
        "success": False,
        "output": None,
        "error": "non_finite_result",
    }
    assert "non_finite_result" in provider.calls[1][-1]["content"]
