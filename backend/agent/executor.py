from typing import Any, TypedDict

from .tools import Tool


class ToolResult(TypedDict):
    success: bool
    output: Any | None
    error: str | None


class ToolExecutor:
    """Dispatches tool calls by name and wraps errors into ToolResult."""

    def __init__(self, tools: dict[str, Tool]) -> None:
        self._tools: dict[str, Tool] = dict(tools)

    def run(self, tool_name: str, args: dict[str, Any]) -> ToolResult:
        tool = self._tools.get(tool_name)
        if tool is None:
            return {"success": False, "output": None, "error": "unknown_tool"}
        try:
            output = tool.run(**args)
        except Exception as exc:
            result: ToolResult = {"success": False, "output": None, "error": str(exc)}
        else:
            result = {"success": True, "output": output, "error": None}
        # Phase 6 (ADR-006): FailureInjector wraps `result` at this single boundary.
        return result
