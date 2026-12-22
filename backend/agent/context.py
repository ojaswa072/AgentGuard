from dataclasses import dataclass, field
from typing import Any, Literal

AgentState = Literal["running", "completed", "max_steps_exceeded", "error"]


@dataclass
class AgentContext:
    """Mutable per-run state container for a single agent execution."""

    run_id: str
    benchmark_item_id: int
    provider: str
    model_name: str
    step_index: int = 0
    messages: list[dict[str, str]] = field(default_factory=list)
    retrieved_doc_ids: list[tuple[int, float]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    state: AgentState = "running"
    failure_config: dict[str, Any] | None = None
