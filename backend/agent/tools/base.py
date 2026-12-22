from typing import Any, Protocol


class ToolError(Exception):
    """Raised when a tool cannot complete an invocation."""


class Tool(Protocol):
    name: str
    description: str

    def run(self, **kwargs: Any) -> Any: ...
