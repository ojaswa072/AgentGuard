from typing import Any


class SearchTool:
    """Stub retrieval tool — replaced with pgvector similarity search in Phase 4 (Issue #17)."""

    name = "search"
    description = "Search the knowledge corpus for relevant documents (stub)."

    def run(self, query: str) -> list[dict[str, Any]]:
        # STUB: returns empty results until Phase 4 connects PostgreSQL + pgvector
        return []
