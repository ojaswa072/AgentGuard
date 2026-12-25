import inspect
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from db.models import BenchmarkItem, Evaluation, Run, Span
from evaluation import EvaluatorEngine, TaskEvaluator, normalize_text


def _make_item(
    *,
    category: str = "answerable",
    expected_answer: str | None = "$25 late fee.",
) -> BenchmarkItem:
    return BenchmarkItem(
        id=1,
        question="What is the late fee?",
        category=category,
        expected_answer=expected_answer,
    )


def _make_run(
    *,
    final_answer: Any = ...,
    include_root_span: bool = True,
    extra_spans: list[Span] | None = None,
) -> Run:
    run_id = uuid.uuid4()
    now = datetime.now(UTC)
    spans: list[Span] = []
    root_id = uuid.uuid4()
    if include_root_span:
        attrs: dict[str, Any] = {"status": "completed"}
        if final_answer is not ...:
            attrs["final_answer"] = final_answer
        spans.append(
            Span(
                id=root_id,
                run_id=run_id,
                parent_span_id=None,
                span_type="agent_run",
                name="agent_run",
                started_at=now,
                ended_at=now,
                attributes=attrs,
            )
        )
    if extra_spans:
        for span in extra_spans:
            span.run_id = run_id
            if span.parent_span_id is None and span.span_type != "agent_run":
                span.parent_span_id = root_id
            spans.append(span)
    return Run(
        id=run_id,
        benchmark_item_id=1,
        provider="ollama",
        model_name="phi4-mini",
        status="completed",
        started_at=now,
        ended_at=now,
        spans=spans,
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Hello, World!  ", "hello world"),
        ("I don't know.", "i dont know"),
        ("I don\u2019t know, \u201creally!\u201d", "i dont know really"),
        ("May 1, 2026\u2026", "may 1 2026"),
        ("foo\u2014bar $10+2=12", "foobar 10212"),
        ("Line1\n\t  Line2!!!", "line1 line2"),
        ("   ...  ", ""),
    ],
)
def test_normalize_text_utility(raw: str, expected: str) -> None:
    assert normalize_text(raw) == expected


def test_task_evaluator_evaluate_is_async() -> None:
    assert inspect.iscoroutinefunction(TaskEvaluator.evaluate)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expected_answer", "actual_answer"),
    [
        ("$25 late fee.", "$25 late fee."),
        ("  $25 late fee!  ", "25 late fee"),
        ("October 15, 2026", "  october   15 2026. "),
        ("May 1, 2026", "May 1, 2026\u2026"),
        ("Yes, within 7 days.", "YES within 7 days!"),
    ],
)
async def test_answerable_normalized_match_scores_one(
    expected_answer: str,
    actual_answer: str,
) -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer=actual_answer),
        _make_item(category="answerable", expected_answer=expected_answer),
    )

    assert result["metric_name"] == "task_success"
    assert result["score"] == 1.0
    assert result["is_llm_judge"] is False
    assert result["rationale"]


@pytest.mark.asyncio
async def test_answerable_mismatch_scores_zero() -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer="$50 late fee"),
        _make_item(category="answerable", expected_answer="$25 late fee"),
    )

    assert result["score"] == 0.0
    assert result["is_llm_judge"] is False
    assert "50 late fee" in (result["rationale"] or "")
    assert "25 late fee" in (result["rationale"] or "")


@pytest.mark.asyncio
@pytest.mark.parametrize("expected_answer", [None, "", "   ", "..."])
async def test_answerable_missing_or_empty_expected_answer_scores_zero(
    expected_answer: str | None,
) -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer="Some answer"),
        _make_item(category="answerable", expected_answer=expected_answer),
    )

    assert result["score"] == 0.0
    assert result["rationale"]
    assert "expected_answer" in result["rationale"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "actual_answer",
    [
        "Sorry, that policy was not found in the handbook.",
        "NOT FOUND.",
        "not found/unknown",
        "unknown/not found",
        "I don't know the exact deadline.",
        "I don't know/not sure",
        "I don\u2019t know.",
        "I don\u2019t know/not sure",
        "There is no information available on parking permits.",
    ],
)
async def test_unanswerable_with_abstention_keyword_scores_one(actual_answer: str) -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer=actual_answer),
        _make_item(category="unanswerable", expected_answer=None),
    )

    assert result["score"] == 1.0
    assert result["is_llm_judge"] is False
    assert "abstained" in (result["rationale"] or "").lower()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "actual_answer",
    [
        "The fee is $99 payable by Friday.",
        "The item was not foundness in the catalog.",
        "It is cannot found here.",
    ],
)
async def test_unanswerable_without_abstention_keyword_scores_zero(
    actual_answer: str,
) -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer=actual_answer),
        _make_item(category="unanswerable", expected_answer=None),
    )

    assert result["score"] == 0.0
    assert result["is_llm_judge"] is False
    assert "abstention" in (result["rationale"] or "").lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["ambiguous", "conflicting"])
@pytest.mark.parametrize("final_answer", ["Some answer", "", ...])
async def test_ambiguous_and_conflicting_return_none_with_exact_rationale(
    category: str,
    final_answer: Any,
) -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer=final_answer),
        _make_item(category=category, expected_answer="irrelevant"),
    )

    assert result["metric_name"] == "task_success"
    assert result["score"] is None
    assert (
        result["rationale"]
        == "task_success not scored for ambiguous/conflicting items — use process metrics"
    )
    assert result["is_llm_judge"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("run_kwargs", "desc"),
    [
        ({"final_answer": ""}, "empty string"),
        ({"final_answer": "   \n\t  "}, "whitespace only"),
        ({"final_answer": None}, "explicit None"),
        ({"final_answer": 123}, "non-string"),
        ({"final_answer": ...}, "missing key"),
        ({"include_root_span": False}, "missing agent_run span"),
    ],
)
async def test_missing_or_empty_final_answer_scores_zero(
    run_kwargs: dict[str, Any],
    desc: str,
) -> None:
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(**run_kwargs),
        _make_item(category="answerable", expected_answer="yes"),
    )

    assert result["score"] == 0.0, desc
    assert "final_answer" in (result["rationale"] or "")
    assert result["is_llm_judge"] is False


@pytest.mark.asyncio
async def test_final_answer_on_child_span_is_ignored() -> None:
    now = datetime.now(UTC)
    child_span = Span(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        parent_span_id=uuid.uuid4(),
        span_type="llm_call",
        name="llm_call",
        started_at=now,
        ended_at=now,
        attributes={"final_answer": "yes"},
    )
    evaluator = TaskEvaluator()
    result = await evaluator.evaluate(
        _make_run(final_answer=..., extra_spans=[child_span]),
        _make_item(category="answerable", expected_answer="yes"),
    )

    assert result["score"] == 0.0
    assert "final_answer" in (result["rationale"] or "")


@pytest.mark.asyncio
async def test_unsupported_category_raises_value_error() -> None:
    evaluator = TaskEvaluator()
    with pytest.raises(ValueError, match="Unsupported benchmark item category"):
        await evaluator.evaluate(
            _make_run(final_answer="yes"),
            _make_item(category="unknown", expected_answer="yes"),
        )


@pytest.mark.asyncio
async def test_task_evaluator_runs_inside_evaluator_engine() -> None:
    item = _make_item(category="answerable", expected_answer="May 1, 2026")
    run = _make_run(final_answer="may 1 2026!")
    run.benchmark_item = item

    class _ScalarResult:
        def scalar_one_or_none(self) -> Run:
            return run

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
        def __init__(self) -> None:
            self.expunged: list[Evaluation] = []
            self.commits = 0
            self.closed = False
            self.execution_options: list[dict[str, Any] | None] = []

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
            self.execution_options.append(execution_options)
            if isinstance(stmt, postgresql.Insert):
                raw_rows = stmt._multi_values[0] if stmt._multi_values else []
                rows: list[Evaluation] = []
                for idx, raw in enumerate(raw_rows, start=1):
                    data = {
                        col.name if hasattr(col, "name") else str(col): val
                        for col, val in raw.items()
                    }
                    rows.append(
                        Evaluation(
                            id=idx,
                            run_id=data["run_id"],
                            metric_name=data["metric_name"],
                            score=data["score"],
                            rationale=data["rationale"],
                            is_llm_judge=data["is_llm_judge"],
                            judge_model=data["judge_model"],
                        )
                    )
                return _ReturningResult(rows)
            return _ScalarResult()

        def expunge(self, obj: Evaluation) -> None:
            assert not self.closed
            self.expunged.append(obj)

        async def commit(self) -> None:
            self.commits += 1

        async def rollback(self) -> None:
            self.expunged.clear()

    session = _MockSession()
    engine = EvaluatorEngine([TaskEvaluator()], session_factory=lambda: session)  # type: ignore[arg-type]
    rows = await engine.run_all(run.id)

    assert session.closed is True
    assert session.commits == 1
    assert session.execution_options[1] == {"populate_existing": True}
    assert session.expunged == rows
    assert len(rows) == 1
    assert rows[0].metric_name == "task_success"
    assert rows[0].score == 1.0
    assert rows[0].is_llm_judge is False
    assert rows[0].judge_model is None
