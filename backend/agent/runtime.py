import json
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from providers.base import LLMProvider, ProviderError

from .context import AgentContext, AgentState
from .executor import ToolExecutor, ToolResult

if TYPE_CHECKING:
    from tracing.collector import TraceCollector

logger = logging.getLogger(__name__)

_MAX_PARSE_RETRIES = 2
_MAX_PROMPT_TOKENS = 1024
_MESSAGE_OVERHEAD_TOKENS = 4
_TRUNCATION_SUFFIX = "...[truncated]"
_SYSTEM_PROMPT = (
    "You are AgentGuard's reference assistant. Use tools when needed. "
    "Respond with one raw JSON object only (no markdown fences, no extra text):\n"
    'Tool call: {"action": "tool", "tool": "<name>", "args": {...}}\n'
    'Final answer: {"action": "answer", "answer": "<final answer>"}\n'
    'The "action" field must ALWAYS be literally "tool" or "answer" (never a tool name).\n'
    "Available tools:\n"
    '- calculator: {"action": "tool", "tool": "calculator", "args": {"expression": "2+2"}}\n'
    '- lookup: {"action": "tool", "tool": "lookup", "args": {"key": "refund_deadline"}}\n'
    '- search: {"action": "tool", "tool": "search", "args": {"query": "parking"}}\n'
    "If a tool fails or returns empty results, adapt or answer honestly."
)
_RETRY_PROMPT = (
    'Invalid JSON. "action" must be literally "tool" or "answer" (not a tool name). '
    'Example: {"action":"tool","tool":"search","args":{"query":"..."}} '
    'or {"action":"answer","answer":"..."}.'
)


@dataclass
class AgentRunResult:
    """Output of one AgentRuntime execution (no persistence in Phase 1)."""

    status: AgentState
    final_answer: str | None
    context: AgentContext
    steps: list[dict[str, Any]]


def _parse_decision(raw: str) -> dict[str, Any]:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("decision must be a JSON object")

    action = parsed.get("action")
    if action == "tool":
        tool = parsed.get("tool")
        args = parsed.get("args")
        if not isinstance(tool, str) or not tool.strip():
            raise ValueError("tool action requires non-empty string 'tool'")
        if not isinstance(args, dict):
            raise ValueError("tool action requires object 'args'")
        return {"action": "tool", "tool": tool.strip(), "args": args}

    if action == "answer":
        answer = parsed.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("answer action requires non-empty string 'answer'")
        return {"action": "answer", "answer": answer.strip()}

    raise ValueError(f"invalid action: {action!r}")


def _extract_retrieval_refs(output: Any) -> list[tuple[int, float]]:
    if not isinstance(output, list):
        return []
    refs: list[tuple[int, float]] = []
    for item in output:
        if isinstance(item, dict) and "id" in item:
            doc_id = item["id"]
            raw_score = item.get("score", 0.0)
            score = (
                float(raw_score)
                if isinstance(raw_score, (int, float))
                and not isinstance(raw_score, bool)
                and math.isfinite(float(raw_score))
                else 0.0
            )
            if isinstance(doc_id, int) and not isinstance(doc_id, bool):
                refs.append((doc_id, score))
    return refs


def _has_non_finite_float(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, (list, tuple)):
        return any(_has_non_finite_float(item) for item in value)
    if isinstance(value, dict):
        return any(_has_non_finite_float(item) for item in value.values())
    return False


def _redact_for_record(tool_name: str, result: ToolResult, refs: list[tuple[int, float]]) -> ToolResult:
    if tool_name == "search" and result["success"]:
        return {
            "success": True,
            "output": [{"id": doc_id, "score": score} for doc_id, score in refs],
            "error": None,
        }
    return result


def _format_tool_message(tool_name: str, result: ToolResult) -> str:
    payload = json.dumps(result, default=str)
    if len(payload) > 800:
        payload = f"{payload[:800]}{_TRUNCATION_SUFFIX}"
    return f"Tool result ({tool_name}): {payload}"


def _estimate_tokens(text: str) -> int:
    """Conservative ~3 chars/token estimate safe for JSON and code without extra deps."""
    return (len(text) + 2) // 3


def _message_tokens(content: str) -> int:
    return _MESSAGE_OVERHEAD_TOKENS + _estimate_tokens(content)


def _truncate_to_tokens(text: str, max_tokens: int) -> str:
    if max_tokens <= 0:
        return ""
    if _estimate_tokens(text) <= max_tokens:
        return text
    max_chars = max_tokens * 3
    if max_chars <= len(_TRUNCATION_SUFFIX):
        return text[:max_chars]
    return f"{text[:max_chars - len(_TRUNCATION_SUFFIX)]}{_TRUNCATION_SUFFIX}"


def _build_messages(
    history: list[dict[str, str]],
    extra_user_prompt: str | None = None,
) -> list[dict[str, str]]:
    """Bound the full request (system + task + recent turns + retry hint) to 1024 tokens."""
    reserved = _message_tokens(_SYSTEM_PROMPT)
    if extra_user_prompt is not None:
        reserved += _message_tokens(extra_user_prompt)
    remaining = max(0, _MAX_PROMPT_TOKENS - reserved)

    messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
    if history:
        task = history[0]
        tail = history[1:]
        if not tail:
            task_content = _truncate_to_tokens(
                task["content"], max(0, remaining - _MESSAGE_OVERHEAD_TOKENS)
            )
            messages.append({"role": task["role"], "content": task_content})
        else:
            task_budget = min(
                _message_tokens(task["content"]),
                max(_MESSAGE_OVERHEAD_TOKENS + 1, remaining // 2),
            )
            task_content = _truncate_to_tokens(
                task["content"], max(0, task_budget - _MESSAGE_OVERHEAD_TOKENS)
            )
            tail_budget = max(0, remaining - _message_tokens(task_content))
            recent: list[dict[str, str]] = []
            for message in reversed(tail):
                size = _message_tokens(message["content"])
                if size <= tail_budget:
                    recent.append(message)
                    tail_budget -= size
                elif not recent and tail_budget > _MESSAGE_OVERHEAD_TOKENS:
                    recent.append(
                        {
                            "role": message["role"],
                            "content": _truncate_to_tokens(
                                message["content"], tail_budget - _MESSAGE_OVERHEAD_TOKENS
                            ),
                        }
                    )
                    break
                else:
                    break
            recent.reverse()
            messages.append({"role": task["role"], "content": task_content})
            messages.extend(recent)

    if extra_user_prompt is not None:
        messages.append({"role": "user", "content": extra_user_prompt})
    return messages


class AgentRuntime:
    """Hand-written, bounded ReAct loop (ADR-002)."""

    def __init__(
        self,
        provider: LLMProvider,
        tool_executor: ToolExecutor,
        max_steps: int = 6,
        collector: "TraceCollector | None" = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        self._provider = provider
        self._tool_executor = tool_executor
        self._max_steps = max_steps
        self._collector = collector

    def _emit_span(
        self,
        span_type: Any,
        name: str,
        started_at: datetime,
        ended_at: datetime,
        attributes: dict[str, Any],
    ) -> None:
        if self._collector is not None:
            self._collector.add_span(
                span_type,
                name,
                started_at=started_at,
                ended_at=ended_at,
                attributes=attributes,
            )

    def run(self, question: str, context: AgentContext) -> AgentRunResult:
        context.state = "running"
        task_message = {"role": "user", "content": question}
        context.messages.append(task_message)
        # Keep raw search text out of AgentContext/steps; use local prompt_history for LLM calls.
        prompt_history: list[dict[str, str]] = list(context.messages)
        steps: list[dict[str, Any]] = []

        for step in range(1, self._max_steps + 1):
            context.step_index = step
            decision, error_result = self._decide(step, context, prompt_history, steps)
            if error_result is not None:
                return error_result
            assert decision is not None

            if decision["action"] == "answer":
                answer = decision["answer"]
                answer_message = {"role": "assistant", "content": answer}
                context.messages.append(answer_message)
                prompt_history.append(answer_message)
                context.state = "completed"
                steps.append({"step": step, "type": "answer", "answer": answer})
                if self._collector is not None:
                    self._collector.set_root_attributes({"final_answer": answer})
                return AgentRunResult(
                    status="completed",
                    final_answer=answer,
                    context=context,
                    steps=steps,
                )

            tool_name = decision["tool"]
            args = decision["args"]
            tool_started = datetime.now(UTC)
            result = self._tool_executor.run(tool_name, args)
            tool_ended = datetime.now(UTC)
            if tool_name != "search" and result["success"] and _has_non_finite_float(result["output"]):
                result = {"success": False, "output": None, "error": "non_finite_result"}
            refs: list[tuple[int, float]] = []
            if tool_name == "search" and result["success"]:
                refs = _extract_retrieval_refs(result["output"])
                context.retrieved_doc_ids.extend(refs)
            recorded_result = _redact_for_record(tool_name, result, refs)
            if tool_name == "search":
                raw_query = args.get("query")
                self._emit_span(
                    "retrieval",
                    "search",
                    tool_started,
                    tool_ended,
                    {
                        "step": step,
                        "gen_ai.tool.name": tool_name,
                        "arguments": args,
                        "gen_ai.retrieval.query": raw_query if isinstance(raw_query, str) else "",
                        "gen_ai.retrieval.doc_ids": [doc_id for doc_id, _ in refs],
                        "gen_ai.retrieval.scores": [score for _, score in refs],
                        "success": recorded_result["success"],
                        "error": recorded_result["error"],
                    },
                )
            else:
                self._emit_span(
                    "tool_call",
                    tool_name,
                    tool_started,
                    tool_ended,
                    {
                        "step": step,
                        "gen_ai.tool.name": tool_name,
                        "arguments": args,
                        "success": recorded_result["success"],
                        "output": recorded_result["output"],
                        "error": recorded_result["error"],
                    },
                )
            context.tool_results.append(
                {
                    "step": step,
                    "tool": tool_name,
                    "args": args,
                    "result": recorded_result,
                }
            )
            decision_message = {"role": "assistant", "content": json.dumps(decision)}
            context.messages.append(decision_message)
            context.messages.append(
                {
                    "role": "user",
                    "content": _format_tool_message(tool_name, recorded_result),
                }
            )
            prompt_history.append(decision_message)
            prompt_history.append(
                {"role": "user", "content": _format_tool_message(tool_name, result)}
            )
            steps.append(
                {
                    "step": step,
                    "type": "tool_call",
                    "tool": tool_name,
                    "args": args,
                    "success": recorded_result["success"],
                    "output": recorded_result["output"],
                    "error": recorded_result["error"],
                }
            )

        context.state = "max_steps_exceeded"
        return AgentRunResult(
            status="max_steps_exceeded",
            final_answer=None,
            context=context,
            steps=steps,
        )

    def _decide(
        self,
        step: int,
        context: AgentContext,
        prompt_history: list[dict[str, str]],
        steps: list[dict[str, Any]],
    ) -> tuple[dict[str, Any] | None, AgentRunResult | None]:
        retry_hint: str | None = None
        for attempt in range(1, _MAX_PARSE_RETRIES + 2):
            messages = _build_messages(prompt_history, retry_hint)
            prompt_tokens = (
                sum(_message_tokens(message["content"]) for message in messages)
                if self._collector is not None
                else 0
            )
            llm_started = datetime.now(UTC)
            llm_attrs: dict[str, Any] = {
                "step": step,
                "attempt": attempt,
                "gen_ai.prompt.tokens": prompt_tokens,
                "gen_ai.completion.tokens": 0,
            }
            try:
                raw = self._provider.complete(messages)
            except ProviderError as exc:
                self._emit_span(
                    "llm_call", "llm_call", llm_started, datetime.now(UTC), {**llm_attrs, "error": str(exc)}
                )
                logger.warning("step=%d provider_error: %s", step, exc)
                context.state = "error"
                steps.append({"step": step, "type": "error", "error": str(exc)})
                return None, AgentRunResult(
                    status="error",
                    final_answer=None,
                    context=context,
                    steps=steps,
                )
            except Exception as exc:
                self._emit_span(
                    "llm_call", "llm_call", llm_started, datetime.now(UTC), {**llm_attrs, "error": str(exc)}
                )
                raise
            llm_ended = datetime.now(UTC)
            llm_attrs["gen_ai.completion.tokens"] = _estimate_tokens(raw)

            try:
                decision = _parse_decision(raw)
            except (json.JSONDecodeError, ValueError, RecursionError) as exc:
                self._emit_span(
                    "llm_call", "llm_call", llm_started, llm_ended, {**llm_attrs, "parse_error": str(exc)}
                )
                logger.warning(
                    "step=%d parse_error attempt=%d: %s", step, attempt, exc
                )
                steps.append(
                    {
                        "step": step,
                        "type": "parse_error",
                        "attempt": attempt,
                        "error": str(exc),
                    }
                )
                retry_hint = _RETRY_PROMPT
            else:
                self._emit_span("llm_call", "llm_call", llm_started, llm_ended, llm_attrs)
                return decision, None

        context.state = "error"
        return None, AgentRunResult(
            status="error",
            final_answer=None,
            context=context,
            steps=steps,
        )
