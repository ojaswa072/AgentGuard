import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from db.models import BenchmarkItem, Evaluation, Run, Span
from evaluation import EvaluationResult, Evaluator, EvaluatorEngine


class _ScalarResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one_or_none(self) -> Any:
        return self._value


class _MockSession:
    def __init__(
        self,
        run: Run | None,
        *,
        fail_commit: bool = False,
        expire_on_commit: bool = False,
    ) -> None:
        self._run = run
        self._fail_commit = fail_commit
        self._expire_on_commit = expire_on_commit
        self.executed: list[Any] = []
        self.added: list[Evaluation] = []
        self.refreshed: list[Evaluation] = []
        self.closed = False
        self.commit_count = 0
        self.rollback_count = 0
        self._expired: dict[int, dict[str, Any]] = {}

    async def __aenter__(self) -> "_MockSession":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.closed = True
        return None

    async def execute(self, stmt: Any) -> _ScalarResult:
        self.executed.append(stmt)
        return _ScalarResult(self._run)

    def add_all(self, objs: list[Evaluation]) -> None:
        self.added.extend(objs)

    async def commit(self) -> None:
        self.commit_count += 1
        if self._fail_commit:
            raise RuntimeError("db commit failed")
        if self._expire_on_commit:
            for obj in self.added:
                self._expired[id(obj)] = {
                    "run_id": obj.run_id,
                    "metric_name": obj.metric_name,
                    "score": obj.score,
                    "rationale": obj.rationale,
                    "is_llm_judge": obj.is_llm_judge,
                }
                obj.metric_name = "<expired>"  # type: ignore[assignment]

    async def refresh(self, obj: Evaluation) -> None:
        assert not self.closed
        self.refreshed.append(obj)
        saved = self._expired.pop(id(obj), None)
        if saved is not None:
            for key, value in saved.items():
                setattr(obj, key, value)

    async def rollback(self) -> None:
        self.rollback_count += 1
        self.added.clear()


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

    def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        self.seen.append((run.id, item.id, len(run.spans)))
        return self._result


class _ExplodingEvaluator(Evaluator):
    def __init__(self, message: str, metric_name: str | None = None) -> None:
        self._message = message
        if metric_name is not None:
            self.metric_name = metric_name

    def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
        raise RuntimeError(self._message)


def test_evaluator_abc_cannot_be_instantiated_without_evaluate() -> None:
    with pytest.raises(TypeError):
        Evaluator()  # type: ignore[abstract]

    class _Incomplete(Evaluator):
        pass

    with pytest.raises(TypeError):
        _Incomplete()  # type: ignore[abstract]

    assert Evaluator.__abstractmethods__ == frozenset({"evaluate"})


@pytest.mark.asyncio
async def test_run_all_executes_evaluators_and_commits_in_one_transaction() -> None:
    run = _make_closed_run()
    session = _MockSession(run)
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
        }
    )

    engine = EvaluatorEngine([first, second], session_factory=_make_session_factory(session))
    rows = await engine.run_all(str(run.id))

    assert len(session.executed) == 1
    assert session.commit_count == 1
    assert session.rollback_count == 0
    assert len(rows) == 2
    assert session.added == rows

    assert first.seen == [(run.id, run.benchmark_item_id, 1)]
    assert second.seen == [(run.id, run.benchmark_item_id, 1)]

    assert rows[0].run_id == run.id
    assert rows[0].metric_name == "task_success"
    assert rows[0].score == 1.0
    assert rows[0].rationale == "Exact match"
    assert rows[0].is_llm_judge is False

    assert rows[1].run_id == run.id
    assert rows[1].metric_name == "groundedness"
    assert rows[1].score is None
    assert rows[1].rationale == "Not scored for this item"
    assert rows[1].is_llm_judge is True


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

    assert rows[2].score == 0.0
    assert rows[2].rationale == "evaluator_error: bad parse"
    assert rows[2].is_llm_judge is False

    assert rows[3].score == 1.0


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
async def test_run_all_with_no_evaluators_skips_commit() -> None:
    run = _make_closed_run()
    session = _MockSession(run)
    engine = EvaluatorEngine([], session_factory=_make_session_factory(session))

    rows = await engine.run_all(run.id)

    assert rows == []
    assert session.added == []
    assert session.commit_count == 0


@pytest.mark.asyncio
async def test_run_all_rolls_back_when_commit_fails() -> None:
    run = _make_closed_run()
    session = _MockSession(run, fail_commit=True)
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
    assert session.added == []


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
    assert session.refreshed == rows


@pytest.mark.asyncio
async def test_run_all_refreshes_rows_before_session_close_when_expire_on_commit() -> None:
    run = _make_closed_run()
    session = _MockSession(run, expire_on_commit=True)
    evaluator = _StaticEvaluator(
        {
            "metric_name": "task_success",
            "score": 1.0,
            "rationale": "Exact match",
            "is_llm_judge": False,
        }
    )

    engine = EvaluatorEngine([evaluator], session_factory=_make_session_factory(session))
    rows = await engine.run_all(run.id)

    assert session.closed is True
    assert session.commit_count == 1
    assert session.refreshed == rows
    assert rows[0].metric_name == "task_success"
    assert rows[0].score == 1.0
    assert rows[0].rationale == "Exact match"
    assert rows[0].is_llm_judge is False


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

        def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
            raise RuntimeError("bad\x00message")

    class _NulNameHostileBoolEvaluator(Evaluator):
        metric_name = "\x00   "
        name = "fallback_name\x00"
        is_llm_judge = _HostileBool()

        def evaluate(self, run: Run, item: BenchmarkItem) -> EvaluationResult:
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
