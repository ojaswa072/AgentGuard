import math
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Run, Span

TerminalRunStatus = Literal["completed", "max_steps_exceeded", "error"]
ChildSpanType = Literal["llm_call", "retrieval", "tool_call"]

_VALID_TERMINAL_STATUSES = frozenset({"completed", "max_steps_exceeded", "error"})
_VALID_CHILD_SPAN_TYPES = frozenset({"llm_call", "retrieval", "tool_call"})


def _validate_json_value(value: Any, path: str) -> Any:
    """Validate and copy JSONB-safe primitives/lists/dicts; reject SDK/ORM/non-finite/NUL values."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError(f"Null byte U+0000 at {path} is not JSONB-serializable")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError(f"Non-finite float at {path} is not JSONB-serializable")
        return value
    if isinstance(value, list):
        return [_validate_json_value(item, f"{path}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"Non-string dict key {key!r} at {path} is not JSONB-serializable")
            if "\x00" in key:
                raise ValueError(f"Null byte U+0000 in dict key at {path} is not JSONB-serializable")
            clean[key] = _validate_json_value(item, f"{path}.{key}")
        return clean
    raise TypeError(
        f"Attribute value of type {type(value).__name__} at {path} is not JSON-serializable"
    )


def _sanitize_attributes(attributes: dict[str, Any] | None) -> dict[str, Any]:
    if attributes is None:
        return {}
    if not isinstance(attributes, dict):
        raise TypeError(f"Span attributes must be a dict, got {type(attributes).__name__}")
    return _validate_json_value(attributes, "attributes")


class TraceCollector:
    """Buffers span events in memory and flushes them in one transaction on close()."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._run: Run | None = None
        self._root_span: Span | None = None
        self._spans: list[Span] = []
        self._closed = False

    @property
    def run_id(self) -> uuid.UUID | None:
        return self._run.id if self._run is not None else None

    @property
    def root_span_id(self) -> uuid.UUID | None:
        return self._root_span.id if self._root_span is not None else None

    async def start_run(
        self,
        *,
        benchmark_item_id: int,
        provider: str,
        model_name: str,
        trial_index: int = 0,
        failure_config: dict[str, Any] | None = None,
    ) -> Run:
        if self._run is not None:
            raise RuntimeError("TraceCollector run has already started")
        clean_failure_config = (
            _sanitize_attributes(failure_config) if failure_config is not None else None
        )
        now = datetime.now(UTC)
        # Assign UUIDs client-side so run_id/root_span_id exist before any DB flush (and in mocks).
        run = Run(
            id=uuid.uuid4(),
            benchmark_item_id=benchmark_item_id,
            provider=provider,
            model_name=model_name,
            trial_index=trial_index,
            failure_config=clean_failure_config,
            status="running",
            started_at=now,
        )
        self._session.add(run)
        await self._session.commit()
        self.attach_run(run)
        return run

    def attach_run(self, run: Run) -> Span:
        """Bind an existing running Run to a fresh collector/session (e.g. background task)."""
        if self._run is not None:
            raise RuntimeError("TraceCollector run has already started")
        self._run = run
        self._root_span = Span(
            id=uuid.uuid4(),
            run_id=run.id,
            parent_span_id=None,
            span_type="agent_run",
            name="agent_run",
            started_at=run.started_at,
            attributes={},
        )
        self._spans = [self._root_span]
        return self._root_span

    def add_span(
        self,
        span_type: ChildSpanType,
        name: str,
        *,
        started_at: datetime,
        ended_at: datetime | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Span:
        if self._run is None or self._root_span is None or self._closed:
            raise RuntimeError("TraceCollector run is not active")
        if span_type not in _VALID_CHILD_SPAN_TYPES:
            raise ValueError(f"Invalid child span_type: {span_type!r}")
        span = Span(
            id=uuid.uuid4(),
            run_id=self._run.id,
            # Enforce one level of nesting structurally: every child points to agent_run.
            parent_span_id=self._root_span.id,
            span_type=span_type,
            name=name,
            started_at=started_at,
            ended_at=ended_at,
            attributes=_sanitize_attributes(attributes),
        )
        self._spans.append(span)
        return span

    def set_root_attributes(self, attributes: dict[str, Any]) -> None:
        if self._root_span is None or self._closed:
            raise RuntimeError("TraceCollector run is not active")
        self._root_span.attributes = {
            **self._root_span.attributes,
            **_sanitize_attributes(attributes),
        }

    async def close(self, status: TerminalRunStatus) -> Run:
        if self._run is None or self._root_span is None:
            raise RuntimeError("TraceCollector run has not started")
        if self._closed:
            return self._run
        if status not in _VALID_TERMINAL_STATUSES:
            raise ValueError(f"Invalid terminal run status: {status!r}")

        ended_at = datetime.now(UTC)
        self._run.status = status
        self._run.ended_at = ended_at
        self._root_span.ended_at = ended_at
        self._root_span.attributes = {**self._root_span.attributes, "status": status}

        self._session.add_all(self._spans)
        try:
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            raise
        self._closed = True
        return self._run
