import asyncio
import math
from functools import lru_cache
from typing import Any

from sqlalchemy import pool, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from db.config import Settings, get_settings
from db.models import Document


@lru_cache(maxsize=2)
def _get_embedding_model(model_name: str) -> Any:
    # Lazy import keeps FastAPI startup and unit tests free of torch import overhead.
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name)


async def _query_documents(
    session: AsyncSession, query_vec: list[float], top_k: int
) -> list[dict[str, Any]]:
    distance = Document.embedding.cosine_distance(query_vec)
    stmt = (
        select(
            Document.id,
            Document.title,
            Document.content,
            (1.0 - distance).label("score"),
        )
        .order_by(distance, Document.id)
        .limit(top_k)
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "id": int(row.id),
            "title": str(row.title),
            "content": str(row.content),
            "score": float(row.score)
            if row.score is not None and math.isfinite(float(row.score))
            else 0.0,
        }
        for row in rows
    ]


class SearchTool:
    """Semantic retrieval tool backed by PostgreSQL + pgvector cosine similarity."""

    name = "search"
    description = "Search the knowledge corpus for relevant documents by semantic similarity."

    def __init__(self, *, settings: Settings | None = None, top_k: int | None = None) -> None:
        self._settings = settings
        self._top_k = top_k

    async def _search_db(
        self, query_vec: list[float], settings: Settings, top_k: int
    ) -> list[dict[str, Any]]:
        # Disposable NullPool engine avoids cross-loop pool reuse from worker threads.
        engine = create_async_engine(settings.database_url, poolclass=pool.NullPool)
        try:
            async with AsyncSession(engine) as session:
                return await _query_documents(session, query_vec, top_k)
        finally:
            await engine.dispose()

    def run(self, query: str) -> list[dict[str, Any]]:
        if not isinstance(query, str):
            raise ValueError("query must be a string")
        query = query.strip()
        if not query:
            return []

        settings = self._settings or get_settings()
        top_k = settings.retrieval_top_k if self._top_k is None else self._top_k
        if top_k < 1:
            raise ValueError("top_k must be >= 1")

        raw_vec = _get_embedding_model(settings.embedding_model).encode(
            query, show_progress_bar=False
        )
        query_vec = [float(x) for x in raw_vec]
        if len(query_vec) != settings.embedding_dim:
            raise ValueError(
                f"expected embedding dim {settings.embedding_dim}, got {len(query_vec)}"
            )
        return asyncio.run(self._search_db(query_vec, settings, top_k))
