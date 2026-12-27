from typing import Any

from agent.executor import ToolExecutor
from agent.tools import CalculatorTool, LookupTool, ToolError


class _FailingTool:
    name = "boom"
    description = "Always raises ToolError."

    def run(self, **kwargs: Any) -> Any:
        raise ToolError("tool_exploded")


class _StubSearchTool:
    name = "search"
    description = "Returns empty list for unit tests without Postgres."

    def run(self, query: str) -> list[dict[str, Any]]:
        return []


def test_executor_returns_success_result_for_valid_tool_call() -> None:
    executor = ToolExecutor(
        {
            "calculator": CalculatorTool(),
            "lookup": LookupTool({"deadline": "30 September"}),
            "search": _StubSearchTool(),
        }
    )

    calc = executor.run("calculator", {"expression": "12 * 4"})
    lookup = executor.run("lookup", {"key": "deadline"})
    search = executor.run("search", {"query": "deadline"})

    assert calc == {"success": True, "output": 48.0, "error": None}
    assert lookup == {"success": True, "output": "30 September", "error": None}
    assert search == {"success": True, "output": [], "error": None}


def test_executor_returns_unknown_tool_error() -> None:
    executor = ToolExecutor({"calculator": CalculatorTool()})

    assert executor.run("nonexistent", {"x": 1}) == {
        "success": False,
        "output": None,
        "error": "unknown_tool",
    }


def test_executor_wraps_tool_and_argument_errors() -> None:
    executor = ToolExecutor({"boom": _FailingTool(), "calculator": CalculatorTool()})

    boom_result = executor.run("boom", {})
    bad_args_result = executor.run("calculator", {"wrong_arg": "1+1"})
    div_zero_result = executor.run("calculator", {"expression": "1 / 0"})

    assert boom_result == {"success": False, "output": None, "error": "tool_exploded"}
    assert bad_args_result["success"] is False
    assert bad_args_result["output"] is None
    assert "wrong_arg" in (bad_args_result["error"] or "")
    assert div_zero_result == {"success": False, "output": None, "error": "division_by_zero"}


def test_executor_copies_tool_registry_at_construction() -> None:
    registry = {"search": _StubSearchTool()}
    executor = ToolExecutor(registry)
    registry.clear()

    assert executor.run("search", {"query": "policy"}) == {
        "success": True,
        "output": [],
        "error": None,
    }
