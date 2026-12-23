import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import func, pool, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import selectinload

from db.config import get_settings
from db.models import EMBEDDING_DIM, BenchmarkItem, Document, Evaluation, Run, Span


@pytest_asyncio.fixture
async def db_session():
    # Use a per-test NullPool engine so asyncpg connections never cross pytest-asyncio loops.
    engine = create_async_engine(get_settings().database_url, poolclass=pool.NullPool)
    async with engine.connect() as conn:
        tx = await conn.begin()
        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )
        try:
            yield session
        finally:
            await session.close()
            await tx.rollback()
    await engine.dispose()


@pytest.mark.asyncio
async def test_schema_tables_indexes_and_score_nullability(db_session: AsyncSession) -> None:
    tables_res = await db_session.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    )
    tables = {row[0] for row in tables_res.fetchall()}
    assert {"documents", "benchmark_items", "runs", "spans", "evaluations"} <= tables
    assert "users" not in tables
    assert "agents" not in tables

    idx_res = await db_session.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
    )
    indexes = dict(idx_res.fetchall())
    assert "documents_embedding_idx" in indexes
    assert "USING ivfflat" in indexes["documents_embedding_idx"]
    assert "vector_cosine_ops" in indexes["documents_embedding_idx"]
    assert "runs_item_provider_idx" in indexes
    assert "spans_run_idx" in indexes
    assert "evaluations_run_idx" in indexes
    assert "uq_evaluations_run_metric" in indexes

    nullable_res = await db_session.execute(
        text(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'evaluations' AND column_name = 'score'"
        )
    )
    assert nullable_res.scalar_one() == "YES"


@pytest.mark.asyncio
async def test_all_five_models_round_trip(db_session: AsyncSession) -> None:
    embedding = [0.0] * EMBEDDING_DIM
    embedding[0] = 1.0
    doc = Document(title="Refund Policy", content="Refunds close on 30 September.", embedding=embedding)
    item = BenchmarkItem(
        question="When do refunds close?",
        category="answerable",
        expected_answer="30 September",
        expected_tool="search",
        expected_behavior="answer",
        relevant_doc_ids=[1],
    )
    db_session.add_all([doc, item])
    await db_session.flush()

    normal_run = Run(
        benchmark_item_id=item.id,
        provider="ollama",
        model_name="phi4-mini",
        status="running",
    )
    failed_run = Run(
        benchmark_item_id=item.id,
        provider="ollama",
        model_name="phi4-mini",
        trial_index=1,
        failure_config={"mode": "tool_failure"},
        status="completed",
    )
    db_session.add_all([normal_run, failed_run])
    await db_session.flush()

    now = datetime.now(UTC)
    root_span = Span(
        run_id=normal_run.id,
        span_type="agent_run",
        name="agent_run",
        started_at=now,
    )
    db_session.add(root_span)
    await db_session.flush()

    child_span = Span(
        run_id=normal_run.id,
        parent_span_id=root_span.id,
        span_type="tool_call",
        name="calculator",
        started_at=now,
        ended_at=now,
        attributes={"gen_ai.tool.name": "calculator", "success": True},
    )
    eval_scored = Evaluation(
        run_id=normal_run.id,
        metric_name="task_success",
        score=1.0,
        rationale="exact match",
    )
    eval_unscored = Evaluation(
        run_id=failed_run.id,
        metric_name="task_success",
        score=None,
        rationale="task_success not scored for ambiguous/conflicting items — use process metrics",
    )
    db_session.add_all([child_span, eval_scored, eval_unscored])
    await db_session.flush()

    fetched_doc = await db_session.get(Document, doc.id)
    assert fetched_doc is not None
    assert fetched_doc.doc_metadata == {}
    assert len(fetched_doc.embedding) == EMBEDDING_DIM
    assert float(fetched_doc.embedding[0]) == pytest.approx(1.0)

    fetched_item = await db_session.get(BenchmarkItem, item.id)
    assert fetched_item is not None
    assert fetched_item.relevant_doc_ids == [1]

    assert isinstance(normal_run.id, uuid.UUID)
    assert isinstance(root_span.id, uuid.UUID)
    assert normal_run.trial_index == 0
    assert normal_run.started_at is not None

    cond_res = await db_session.execute(
        select(
            Run.id,
            func.coalesce(Run.failure_config["mode"].astext, "normal"),
        ).where(Run.id.in_([normal_run.id, failed_run.id]))
    )
    conditions = dict(cond_res.fetchall())
    assert conditions == {normal_run.id: "normal", failed_run.id: "tool_failure"}

    fetched_child = await db_session.get(Span, child_span.id)
    assert fetched_child is not None
    assert fetched_child.parent_span_id == root_span.id
    assert fetched_child.attributes == {"gen_ai.tool.name": "calculator", "success": True}

    eval_rows = (
        await db_session.execute(
            select(Evaluation).where(Evaluation.run_id.in_([normal_run.id, failed_run.id]))
        )
    ).scalars().all()
    scores_by_run = {row.run_id: row.score for row in eval_rows}
    assert scores_by_run == {normal_run.id: 1.0, failed_run.id: None}
    assert all(row.is_llm_judge is False for row in eval_rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_target", ["category", "status", "span_type"])
async def test_check_constraints_reject_invalid_values(
    db_session: AsyncSession,
    bad_target: str,
) -> None:
    item = BenchmarkItem(question="Q", category="answerable")
    db_session.add(item)
    await db_session.flush()
    run = Run(benchmark_item_id=item.id, provider="ollama", model_name="phi4-mini", status="running")
    db_session.add(run)
    await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            if bad_target == "category":
                db_session.add(BenchmarkItem(question="Bad", category="invalid_category"))
            elif bad_target == "status":
                db_session.add(
                    Run(
                        benchmark_item_id=item.id,
                        provider="ollama",
                        model_name="phi4-mini",
                        status="paused",
                    )
                )
            else:
                db_session.add(
                    Span(
                        run_id=run.id,
                        span_type="unknown_type",
                        name="bad",
                        started_at=datetime.now(UTC),
                    )
                )
            await db_session.flush()


@pytest.mark.asyncio
async def test_delete_run_cascades_to_spans_and_evaluations(db_session: AsyncSession) -> None:
    item = BenchmarkItem(question="Cascade test", category="answerable")
    db_session.add(item)
    await db_session.flush()

    run = Run(benchmark_item_id=item.id, provider="ollama", model_name="phi4-mini", status="completed")
    db_session.add(run)
    await db_session.flush()

    now = datetime.now(UTC)
    root = Span(run_id=run.id, span_type="agent_run", name="agent_run", started_at=now)
    db_session.add(root)
    await db_session.flush()
    child = Span(
        run_id=run.id,
        parent_span_id=root.id,
        span_type="retrieval",
        name="search",
        started_at=now,
    )
    evaluation = Evaluation(run_id=run.id, metric_name="retrieval_relevance", score=0.5)
    db_session.add_all([child, evaluation])
    await db_session.flush()

    # Load both collections explicitly to verify passive_deletes="all" delegates to DB cascade.
    loaded_run = (
        await db_session.execute(
            select(Run)
            .where(Run.id == run.id)
            .options(selectinload(Run.spans), selectinload(Run.evaluations))
        )
    ).scalar_one()
    assert len(loaded_run.spans) == 2
    assert len(loaded_run.evaluations) == 1

    await db_session.delete(loaded_run)
    await db_session.flush()

    span_count = await db_session.scalar(
        select(func.count()).select_from(Span).where(Span.run_id == run.id)
    )
    eval_count = await db_session.scalar(
        select(func.count()).select_from(Evaluation).where(Evaluation.run_id == run.id)
    )
    item_count = await db_session.scalar(
        select(func.count()).select_from(BenchmarkItem).where(BenchmarkItem.id == item.id)
    )
    assert span_count == 0
    assert eval_count == 0
    assert item_count == 1


@pytest.mark.asyncio
async def test_evaluations_unique_constraint_rejects_duplicate_metric(
    db_session: AsyncSession,
) -> None:
    item = BenchmarkItem(question="Unique eval test", category="answerable")
    db_session.add(item)
    await db_session.flush()
    run = Run(benchmark_item_id=item.id, provider="ollama", model_name="phi4-mini", status="completed")
    db_session.add(run)
    await db_session.flush()

    db_session.add(Evaluation(run_id=run.id, metric_name="task_success", score=0.5))
    await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(Evaluation(run_id=run.id, metric_name="task_success", score=1.0))
            await db_session.flush()


@pytest.mark.asyncio
async def test_run_spans_ordered_by_started_at_then_id(db_session: AsyncSession) -> None:
    item = BenchmarkItem(question="Span ordering test", category="answerable")
    db_session.add(item)
    await db_session.flush()
    run = Run(benchmark_item_id=item.id, provider="ollama", model_name="phi4-mini", status="completed")
    db_session.add(run)
    await db_session.flush()

    t1 = datetime.now(UTC)
    t2 = t1 + timedelta(seconds=1)
    id_low = uuid.UUID("00000000-0000-0000-0000-000000000001")
    id_high = uuid.UUID("00000000-0000-0000-0000-000000000002")

    # Insert deliberately out of order, including a timestamp tie.
    db_session.add_all(
        [
            Span(run_id=run.id, span_type="llm_call", name="later", started_at=t2),
            Span(id=id_high, run_id=run.id, span_type="tool_call", name="tie_high", started_at=t1),
            Span(id=id_low, run_id=run.id, span_type="agent_run", name="tie_low", started_at=t1),
        ]
    )
    run_id = run.id
    await db_session.flush()
    db_session.expire_all()

    loaded = (
        await db_session.execute(
            select(Run).where(Run.id == run_id).options(selectinload(Run.spans))
        )
    ).scalar_one()
    assert [s.name for s in loaded.spans] == ["tie_low", "tie_high", "later"]
