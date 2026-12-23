import asyncio
import inspect
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects import postgresql

from db.models import BenchmarkItem, Evaluation, Run, Span
from evaluation import EvaluationResult, Evaluator, EvaluatorEngine


class _ScalarResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value


class _ScalarsWrapper:
    def __init__(self, rows: list[Evaluation]) -> None:
        self._rows = rows

    def all(self) -> list[Evaluation]:
        return self._rows


class _ReturningResult:
    def __init__(self, rows: list[Evaluation]) -> None:
        self._rows = rows

    def scalars(self) -> _ScalarsWrapper:
        return _ScalarsWrapper(self._rows)


class _MockSession:
    def __init__(
        self,
        run: Run | None,
        *,
        store: dict[tuple[uuid.UUID, str], Evaluation] | None = None,
        fail_commit: bool = False,
        expire_on_commit: bool = False,
        id_counter: list[int] | None = None,
    ) -> None:
        self._run = run
        self._store = store if store is not None else {}
        self._fail_commit = fail_commit
        self._expire_on_commit = expire_on_commit
        self._id_counter = id_counter if id_counter is not None else [1]
        self.executed: list[tuple[Any, dict[str, Any] | None]] = []
        self.expunged: list[Evaluation] = []
        self.closed = False
        self.commit_count = 0
        self.rollback_count = 0
        self._returned: list[Evaluation] = []
        self._pending_keys: list[tuple[uuid.UUID, str]] = []
        self._previous_rows: dict[tuple[uuid.UUID, str], Evaluation | None] = {}

    async def __aenter__(self) -> "_MockSession":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.closed = True
        return None

    async def execute(
        self,
        stmt: Any,
        execution_options: dict[str, Any] | None = None,
    ) -> Any:
        self.executed.append((stmt, execution_options))
        if isinstance(stmt, postgresql.Insert):
            # Extract multi-row values inserted via insert(Evaluation).values([...]).
            compiled = stmt.compile(dialect=postgresql.dialect())
            assert "ON CONFLICT ON CONSTRAINT uq_evaluations_run_metric DO UPDATE SET" in str(
                compiled
            )
            assert "RETURNING" in str(compiled)

            raw_rows = stmt._multi_values[0] if stmt._multi_values else []
            returned: list[Evaluation] = []
            for raw in raw_rows:
                row_data = {
                    col.name if hasattr(col, "name") else str(col): val
                    for col, val in raw.items()
                }
                key = (row_data["run_id"], row_data["metric_name"])
                self._pending_keys.append(key)
                existing = self._store.get(key)
                self._previous_rows[key] = existing
                if existing is None:
                    ev = Evaluation(
                        id=self._id_counter[0],
                        run_id=row_data["run_id"],
                        metric_name=row_data["metric_name"],
                        score=row_data["score"],
                        rationale=row_data["rationale"],
                        is_llm_judge=row_data["is_llm_judge"],
                        judge_model=row_data["judge_model"],
                    )
                    self._id_counter[0] += 1
                    self._store[key] = ev
                else:
                    # Simulate ON CONFLICT DO UPDATE updating all evaluator result columns.
                    existing.score = row_data["score"]
                    existing.rationale = row_data["rationale"]
                    existing.is_llm_judge = row_data["is_llm_judge"]
                    existing.judge_model = row_data["judge_model"]
                    ev = existing
                returned.append(ev)
            self._returned = returned
            return _ReturningResult(returned)
        return _ScalarResult(self._run)

    def expunge(self, obj: Evaluation) -> None:
        assert not self.closed
        self.expunged.append(obj)

    async def commit(self) -> None:
        self.commit_count += 1
        if self._fail_commit:
            raise RuntimeError("db commit failed")
        if self._expire_on_commit:
            expunged_ids = {id(obj) for obj in self.expunged}
            for obj in self._returned:
                if id(obj) not in expunged_ids:
                    obj.metric_name = "<expired>"  # type: ignore[assignment]

    async def rollback(self) -> None:
        self.rollback_count += 1
        for key in self._pending_keys:
            prev = self._previous_rows[key]
            if prev is None:
                self._store.pop(key, None)
            else:
                self._store[key] = prev
        self._pending_keys.clear()
        self._returned.clear()


def _make_session_factory(session: _MockSession) -> Any:
    return lambda: session


def _make_closed_run(*, status: str = "completed") -> Run:
    item = BenchmarkItem(
        id=7,
        question="What is the late fee?",
        category="answerable",
        expected_answer="$25",
    )
    run_id = uuid.uuid4()
    now = datetime.now(UTC)
    span = Span(
        id=uuid.uuid4(),
        run_id=run_id,
        parent_span_id=None,
        span_type="agent_run",
        name="agent_run",
        started_at=now,
        ended_at=now,
        attributes={"status": status},
    )
    return Run(
        id=run_id,
        benchmark_item_id=item.id,
        provider="ollama",
        model_name="phi4-mini",
        status=status,
        started_at=now,
        ended_at=None if status == "running" else now,
        benchmark_item=item,
        spans=[span],
    )


class _StaticEvaluator(Evaluator):
    def __init__(self, result: EvaluationResult) -> None:
        self._result = result
        self.seen: list[tuple[uuid.UUID, int, int]] = []

    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        self.seen.append((run.id, item.id, len(run.spans)))
        return self._result


class _ExplodingEvaluator(Evaluator):
    def __init__(self, message: str, metric_name: str | None = None) -> None:
        self._message = message
        if metric_name is not None:
            self.metric_name = metric_name

    async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        raise RuntimeError(self._message)


def test_evaluator_abc_is_async_and_cannot_be_instantiated_without_evaluate() -> None:
    with pytest.raises(TypeError):
        Evaluator()  # type: ignore[abstract]

    class _Incomplete(Evaluator):
        pass

    with pytest.raises(TypeError):
        _Incomplete()  # type: ignore[abstract]

    assert Evaluator.__abstractmethods__ == frozenset({"evaluate"})
    assert inspect.iscoroutinefunction(Evaluator.evaluate)


def test_evaluation_model_constraints_and_run_spans_ordering() -> None:
    table = Evaluation.__table__
    index_names = {idx.name for idx in table.indexes}
    assert "evaluations_run_idx" in index_names

    unique_constraints = {
        c.name: tuple(col.name for col in c.columns)
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert unique_constraints["uq_evaluations_run_metric"] == ("run_id", "metric_name")

    spans_rel = Run.__mapper__.relationships["spans"]
    order_by_sql = [str(expr) for expr in spans_rel.order_by]
    assert order_by_sql == ["spans.started_at", "spans.id"]


@pytest.mark.asyncio
async def test_run_all_upserts_evaluators_and_expunges_before_commit() -> None:
    run = _make_closed_run()
    session = _MockSession(run, expire_on_commit=True)
    first = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "Exact match",
            "is_llm_judge": False,
        }
    )
    second = _StaticEvaluator(
        {
            "metric_name": "groundedness",
            "score": None,
            "rationale": "Not scored for this item",
            "is_llm_judge": True,
            "judge_model": "phi4-mini",
        }
    )

    engine = EvaluatorEngine([first, second], session_factory=_make_session_factory(session))
    rows = await engine.run_all(str(run.id))

    assert len(session.executed) == 2
    assert session.executed[1][1] == {"populate_existing": True}
    assert session.closed is True
    assert session.commit_count == 1
    assert session.rollback_count == 0
    assert session.expunged == rows
    assert len(rows) == 2

    assert first.seen == [(run.id, run.benchmark_item_id, 1)]
    assert second.seen == [(run.id, run.benchmark_item_id, 1)]

    assert rows[0].run_id == run.id
    assert rows[0].metric_name == "task_success"
    assert rows[0].score == 1.0
    assert rows[0].rationale == "Exact match"
    assert rows[0].is_llm_judge is False
    assert rows[0].judge_model is None

    assert rows[1].run_id == run.id
    assert rows[1].metric_name == "groundedness"
    assert rows[1].score is None
    assert rows[1].rationale == "Not scored for this item"
    assert rows[1].is_llm_judge is True
    assert rows[1].judge_model == "phi4-mini"


@pytest.mark.asyncio
async def test_run_all_repeated_and_concurrent_calls_are_idempotent() -> None:
    run = _make_closed_run()
    store: dict[tuple[uuid.UUID, str], Evaluation] = {}
    id_counter = [1]

    def factory() -> _MockSession:
        return _MockSession(
            run,
            store=store,
            expire_on_commit=True,
            id_counter=id_counter,
        )

    v1 = _StaticEvaluator(
        {
            "metric_name": "groundedness",
            "score": 0.5,
            "rationale": "partial",
            "is_llm_judge": False,
            "judge_model": None,
        }
    )
    first_rows = await EvaluatorEngine([v1], session_factory=factory).run_all(run.id)
    assert len(store) == 1
    assert first_rows[0].score == 0.5

    v2 = _StaticEvaluator(
        {
            "metric_name": "groundedness",
            "score": 1.0,
            "rationale": "updated",
            "is_llm_judge": True,
            "judge_model": "phi4-mini",
        }
    )
    second_rows = await EvaluatorEngine([v2], session_factory=factory).run_all(run.id)
    assert len(store) == 1
    assert second_rows[0].id == first_rows[0].id
    assert second_rows[0].score == 1.0
    assert second_rows[0].rationale == "updated"
    assert second_rows[0].is_llm_judge is True
    assert second_rows[0].judge_model == "phi4-mini"

    # Simulate concurrent run_all calls against the same run and metric.
    engine = EvaluatorEngine([v2], session_factory=factory)
    concurrent_a, concurrent_b = await asyncio.gather(
        engine.run_all(run.id),
        engine.run_all(run.id),
    )
    assert len(store) == 1
    assert concurrent_a[0].id == concurrent_b[0].id == first_rows[0].id


@pytest.mark.asyncio
async def test_run_all_deduplicates_duplicate_metric_name_last_write_wins_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    run = _make_closed_run()
    session = _MockSession(run, expire_on_commit=True)
    first = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 0.0,
            "rationale": "first",
            "is_llm_judge": False,
        }
    )
    second = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "latest",
            "is_llm_judge": False,
        }
    )

    with caplog.at_level(logging.WARNING, logger="evaluation.engine"):
        rows = await EvaluatorEngine(
            [first, second],
            session_factory=_make_session_factory(session),
        ).run_all(run.id)

    assert len(rows) == 1
    assert rows[0].metric_name == "task_success"
    assert rows[0].score == 1.0
    assert rows[0].rationale == "latest"
    assert any("task_success" in rec.message and "Duplicate" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_run_all_catches_evaluator_exception_and_continues() -> None:
    run = _make_closed_run()
    session = _MockSession(run)
    before = _StaticEvaluator(
        {
            "metric_name": "retrieval_relevance",
            "score": 0.5,
            "rationale": "Half relevant",
            "is_llm_judge": False,
        }
    )
    broken_named = _ExplodingEvaluator("boom", metric_name="tool_correctness")
    broken_unnamed = _ExplodingEvaluator("bad parse")
    after = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "Passed",
            "is_llm_judge": False,
        }
    )

    engine = EvaluatorEngine(
        [before, broken_named, broken_unnamed, after],
        session_factory=_make_session_factory(session),
    )
    rows = await engine.run_all(run.id)

    assert session.commit_count == 1
    assert [r.metric_name for r in rows] == [
        "retrieval_relevance",
        "tool_correctness",
        "_ExplodingEvaluator",
        "task_success",
    ]
    assert rows[1].score == 0.0
    assert rows[1].rationale == "evaluator_error: boom"
    assert rows[1].is_llm_judge is False
    assert rows[1].judge_model is None

    assert rows[2].score == 0.0
    assert rows[2].rationale == "evaluator_error: bad parse"
    assert rows[2].is_llm_judge is False

    assert rows[3].score == 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_score",
    [float("nan"), float("inf"), float("-inf"), True, "1.0"],
)
async def test_run_all_falls_back_on_non_finite_or_invalid_score(bad_score: Any) -> None:
    run = _make_closed_run()
    session = _MockSession(run)

    class _BadScoreEvaluator(Evaluator):
        metric_name = "bad_metric"

        async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
            return {
                "metric_name": "bad_metric",
                "score": bad_score,
                "rationale": "invalid score",
                "is_llm_judge": False,
            }

    rows = await EvaluatorEngine(
        [_BadScoreEvaluator()],
        session_factory=_make_session_factory(session),
    ).run_all(run.id)

    assert len(rows) == 1
    assert rows[0].metric_name == "bad_metric"
    assert rows[0].score == 0.0
    assert (rows[0].rationale or "").startswith("evaluator_error:")


@pytest.mark.asyncio
async def test_run_all_sanitizes_nul_bytes_in_normal_outcome() -> None:
    run = _make_closed_run()
    session = _MockSession(run)
    evaluator = _StaticEvaluator(
        {
            "metric_name": "task\x00_success",
            "score": 1,
            "rationale": "ok\x00done",
            "is_llm_judge": True,
            "judge_model": "phi4\x00-mini",
        }
    )

    rows = await EvaluatorEngine(
        [evaluator],
        session_factory=_make_session_factory(session),
    ).run_all(run.id)

    assert len(rows) == 1
    assert rows[0].metric_name == "task_success"
    assert rows[0].score == 1.0
    assert rows[0].rationale == "okdone"
    assert rows[0].judge_model == "phi4-mini"


@pytest.mark.asyncio
async def test_run_all_rejects_missing_or_running_run() -> None:
    missing_session = _MockSession(None)
    missing_engine = EvaluatorEngine([], session_factory=_make_session_factory(missing_session))
    with pytest.raises(LookupError, match="not found"):
        await missing_engine.run_all(uuid.uuid4())

    running = _make_closed_run(status="running")
    running_session = _MockSession(running)
    running_engine = EvaluatorEngine([], session_factory=_make_session_factory(running_session))
    with pytest.raises(ValueError, match="still running"):
        await running_engine.run_all(running.id)


@pytest.mark.asyncio
async def test_run_all_with_no_evaluators_skips_upsert_and_commit() -> None:
    run = _make_closed_run()
    session = _MockSession(run)
    engine = EvaluatorEngine([], session_factory=_make_session_factory(session))

    rows = await engine.run_all(run.id)

    assert rows == []
    assert len(session.executed) == 1
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_run_all_rolls_back_when_commit_fails() -> None:
    run = _make_closed_run()
    store: dict[tuple[uuid.UUID, str], Evaluation] = {}
    session = _MockSession(run, store=store, fail_commit=True)
    evaluator = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "ok",
            "is_llm_judge": False,
        }
    )
    engine = EvaluatorEngine([evaluator], session_factory=_make_session_factory(session))

    with pytest.raises(RuntimeError, match="db commit failed"):
        await engine.run_all(run.id)

    assert session.commit_count == 1
    assert session.rollback_count == 1
    assert store == {}


@pytest.mark.asyncio
async def test_run_all_uses_default_session_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _make_closed_run()
    session = _MockSession(run)
    monkeypatch.setattr(
        "evaluation.engine.get_session_factory",
        lambda: _make_session_factory(session),
    )

    evaluator = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "ok",
            "is_llm_judge": False,
        }
    )
    engine = EvaluatorEngine([evaluator])
    rows = await engine.run_all(run.id)

    assert len(rows) == 1
    assert session.commit_count == 1
    assert session.expunged == rows


@pytest.mark.asyncio
async def test_run_all_survives_raising_metadata_properties_and_nul_bytes() -> None:
    class _HostileBool:
        def __bool__(self) -> bool:
            raise RuntimeError("broken __bool__")

    class _HostileMetadataEvaluator(Evaluator):
        @property
        def metric_name(self) -> str:
            raise RuntimeError("broken metric_name property")

        @property
        def is_llm_judge(self) -> bool:
            raise RuntimeError("broken is_llm_judge property")

        async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
            raise RuntimeError("bad\x00message")

    class _NulNameHostileBoolEvaluator(Evaluator):
        metric_name = "\x00   "
        name = "fallback_name\x00"
        is_llm_judge = _HostileBool()

        async def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
            raise RuntimeError("boom")

    run = _make_closed_run()
    session = _MockSession(run)
    after = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "Passed",
            "is_llm_judge": False,
        }
    )

    engine = EvaluatorEngine(
        [_HostileMetadataEvaluator(), _NulNameHostileBoolEvaluator(), after],
        session_factory=_make_session_factory(session),
    )
    rows = await engine.run_all(run.id)

    assert session.commit_count == 1
    assert len(rows) == 3
    assert rows[0].metric_name == "_HostileMetadataEvaluator"
    assert rows[0].score == 0.0
    assert rows[0].rationale == "evaluator_error: badmessage"
    assert "\x00" not in (rows[0].rationale or "")
    assert rows[0].is_llm_judge is False
    assert rows[1].metric_name == "fallback_name"
    assert rows[1].is_llm_judge is False
    assert rows[2].metric_name == "task_success"
    assert rows[2].score == 1.0
