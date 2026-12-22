from collections.abc import Mapping


class LookupTool:
    name = "lookup"
    description = "Look up a structured value by exact key."

    def __init__(self, entries: Mapping[str, str] | None = None) -> None:
        self._entries: dict[str, str] = dict(entries) if entries is not None else {}

    def run(self, key: str) -> str | None:
        return self._entries.get(key)
