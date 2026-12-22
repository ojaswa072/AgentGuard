from collections.abc import Callable
from typing import Any, Protocol


class ToolError(Exception):
    """Raised when a tool cannot complete an invocation."""


class Tool(Protocol):
    name: str
    description: str

    # Gradual read-only callable lets concrete tools keep explicit parameter names (PEP 544).
    @property
    def run(self) -> Callable[..., Any]: ...
