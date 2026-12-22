from dataclasses import MISSING, fields, is_dataclass
from typing import get_args, get_type_hints

import pytest

from agent.context import AgentContext, AgentState


def test_agent_context_is_dataclass_with_expected_fields() -> None:
    assert is_dataclass(AgentContext)

    field_names = [f.name for f in fields(AgentContext)]
    assert field_names == [
        "run_id",
        "benchmark_item_id",
        "provider",
        "model_name",
        "step_index",
        "messages",
        "retrieved_doc_ids",
        "tool_results",
        "state",
        "failure_config",
    ]


def test_agent_context_defaults_and_type_hints() -> None:
    ctx = AgentContext(
        run_id="run-1",
        benchmark_item_id=12,
        provider="ollama",
        model_name="phi4-mini",
    )

    assert ctx.step_index == 0
    assert ctx.messages == []
    assert ctx.retrieved_doc_ids == []
    assert ctx.tool_results == []
    assert ctx.state == "running"
    assert ctx.failure_config is None

    hints = get_type_hints(AgentContext)
    assert hints["retrieved_doc_ids"] == list[tuple[int, float]]
    assert set(get_args(hints["state"])) == {
        "running",
        "completed",
        "max_steps_exceeded",
        "error",
    }
    assert hints["state"] == AgentState


def test_agent_context_has_no_shared_mutable_defaults() -> None:
    for f in fields(AgentContext):
        if f.name in {"messages", "retrieved_doc_ids", "tool_results"}:
            assert f.default is MISSING
            assert f.default_factory is list

    first = AgentContext(
        run_id="run-1",
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
    )
    second = AgentContext(
        run_id="run-2",
        benchmark_item_id=2,
        provider="ollama",
        model_name="phi4-mini",
    )

    first.messages.append({"role": "user", "content": "hello"})
    first.retrieved_doc_ids.append((4, 0.81))
    first.tool_results.append({"tool": "calculator", "output": 42})
    first.step_index = 2
    first.state = "completed"

    assert second.messages == []
    assert second.retrieved_doc_ids == []
    assert second.tool_results == []
    assert second.step_index == 0
    assert second.state == "running"


@pytest.mark.parametrize(
    "state",
    ["running", "completed", "max_steps_exceeded", "error"],
)
def test_agent_context_accepts_valid_states_and_failure_config(
    state: AgentState,
) -> None:
    failure_cfg = {"mode": "tool_failure", "target": "calculator"}
    ctx = AgentContext(
        run_id="run-3",
        benchmark_item_id=7,
        provider="ollama",
        model_name="phi4-mini",
        state=state,
        failure_config=failure_cfg,
    )

    assert ctx.state == state
    assert ctx.failure_config == failure_cfg
