import math
import uuid

import pytest
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import agent.tools.search as search_module
from agent.executor import ToolExecutor
from agent.tools.search import SearchTool, _get_embedding_model
from db.config import get_settings
from db.models import Base, Document

_DOCS = [
    (
        "Tuition Refund Policy",
        "Students withdrawing within 14 calendar days of the semester start receive a full tuition refund. Requests after day 14 are ineligible.",
    ),
    (
        "Campus Parking Permit",
        "Annual student parking permits cost 120 USD and must be displayed on the windshield in Lots A, B, and C.",
    ),
    (
        "Library Opening Hours",
        "The central library is open Monday through Saturday from 8:00 AM to 10:00 PM and closed on Sundays.",
    ),
    (
        "Hostel Quiet Hours",
        "Quiet hours in all residence halls begin at 10:30 PM and end at 6:30 AM every night.",
    ),
]


def _setup_schema(monkeypatch: pytest.MonkeyPatch) -> tuple[str, object]:
    """Create a disposable schema and redirect SearchTool's engine into it."""
    import asyncio

    schema = f"test_search_{uuid.uuid4().hex[:12]}"
    db_url = get_settings().database_url
    real_create_engine = create_async_engine

    async def _init() -> None:
        admin = real_create_engine(db_url, poolclass=pool.NullPool)
        try:
            async with admin.begin() as conn:
                await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        finally:
            await admin.dispose()

        scoped = real_create_engine(
            db_url,
            poolclass=pool.NullPool,
            execution_options={"schema_translate_map": {None: schema}},
        )
        try:
            async with scoped.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        finally:
            await scoped.dispose()

    asyncio.run(_init())

    def _scoped_create_engine(url, **kwargs):
        kwargs["execution_options"] = {"schema_translate_map": {None: schema}}
        return real_create_engine(url, **kwargs)

    monkeypatch.setattr(search_module, "create_async_engine", _scoped_create_engine)
    return schema, real_create_engine


def _teardown_schema(schema: str, real_create_engine) -> None:
    import asyncio

    async def _drop() -> None:
        admin = real_create_engine(get_settings().database_url, poolclass=pool.NullPool)
        try:
            async with admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        finally:
            await admin.dispose()

    asyncio.run(_drop())


def _seed_docs(schema: str, real_create_engine, docs: list[tuple[str, str, list[float]]]) -> None:
    import asyncio

    async def _insert() -> None:
        engine = real_create_engine(
            get_settings().database_url,
            poolclass=pool.NullPool,
            execution_options={"schema_translate_map": {None: schema}},
        )
        try:
            async with AsyncSession(engine) as session:
                session.add_all(
                    [Document(title=title, content=content, embedding=vec) for title, content, vec in docs]
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(_insert())


def test_search_tool_ranks_pgvector_results_and_caches_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema, real_create_engine = _setup_schema(monkeypatch)
    try:
        settings = get_settings()
        _get_embedding_model.cache_clear()
        model = _get_embedding_model(settings.embedding_model)
        embeddings = model.encode([f"{t}\n{c}" for t, c in _DOCS], show_progress_bar=False)
        seeded = [
            (title, content, [float(x) for x in vec])
            for (title, content), vec in zip(_DOCS, embeddings, strict=True)
        ]
        _seed_docs(schema, real_create_engine, seeded)

        tool = SearchTool(settings=settings)
        results = tool.run("When is the tuition refund deadline?")

        assert len(results) == settings.retrieval_top_k == 3
        assert [set(item.keys()) for item in results] == [
            {"id", "title", "content", "score"} for _ in range(3)
        ]
        assert results[0]["title"] == "Tuition Refund Policy"
        assert isinstance(results[0]["id"], int)
        assert isinstance(results[0]["score"], float)
        scores = [item["score"] for item in results]
        assert all(math.isfinite(s) and -1.0 <= s <= 1.0 for s in scores)
        assert scores == sorted(scores, reverse=True)

        # top_k override + ToolExecutor integration
        limited = ToolExecutor({"search": SearchTool(settings=settings, top_k=2)}).run(
            "search", {"query": "student parking permit cost"}
        )
        assert limited["success"] is True
        assert len(limited["output"]) == 2
        assert limited["output"][0]["title"] == "Campus Parking Permit"

        # Verify embedding model was loaded once and reused via lru_cache.
        info = _get_embedding_model.cache_info()
        assert info.misses == 1
        assert info.hits >= 2
    finally:
        _teardown_schema(schema, real_create_engine)


def test_search_tool_handles_empty_table_and_zero_vector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema, real_create_engine = _setup_schema(monkeypatch)
    try:
        settings = get_settings()
        tool = SearchTool(settings=settings)
        assert tool.run("anything") == []

        _seed_docs(
            schema,
            real_create_engine,
            [("Zero Vector Doc", "Degenerate embedding.", [0.0] * settings.embedding_dim)],
        )
        results = tool.run("tuition refund")
        assert len(results) == 1
        assert results[0]["title"] == "Zero Vector Doc"
        assert math.isfinite(results[0]["score"])
        assert results[0]["score"] == 0.0
    finally:
        _teardown_schema(schema, real_create_engine)
