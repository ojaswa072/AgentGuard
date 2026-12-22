import json
import logging
from dataclasses import dataclass
from typing import Any

from providers.base import LLMProvider, ProviderError

from .context import AgentContext, AgentState
from .executor import ToolExecutor, ToolResult

logger = logging.getLogger(__name__)

_MAX_PARSE_RETRIES = 2
_MAX_MESSAGE_CHARS = 2400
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


def _record_retrieval_refs(context: AgentContext, output: Any) -> None:
    if not isinstance(output, list):
        return
    for item in output:
        if isinstance(item, dict) and "id" in item:
            doc_id = item["id"]
            raw_score = item.get("score", 0.0)
            score = (
                float(raw_score)
                if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool)
                else 0.0
            )
            if isinstance(doc_id, int) and not isinstance(doc_id, bool):
                context.retrieved_doc_ids.append((doc_id, score))


def _format_tool_message(tool_name: str, result: ToolResult) -> str:
    payload = json.dumps(result, default=str)
    if len(payload) > 800:
        payload = f"{payload[:800]}...[truncated]"
    return f"Tool result ({tool_name}): {payload}"


def _build_messages(
    history: list[dict[str, str]],
    extra_user_prompt: str | None = None,
) -> list[dict[str, str]]:
    """Keep prompt history compact (safely under 1024 tokens)."""
    selected: list[dict[str, str]] = []
    budget = _MAX_MESSAGE_CHARS - (len(extra_user_prompt) if extra_user_prompt else 0)
    for message in reversed(history):
        size = len(message["content"])
        if selected and size > budget:
            break
        selected.append(message)
        budget -= size
    selected.reverse()
    messages = [{"role": "system", "content": _SYSTEM_PROMPT}, *selected]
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
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be >= 1")
        self._provider = provider
        self._tool_executor = tool_executor
        self._max_steps = max_steps

    def run(self, question: str, context: AgentContext) -> AgentRunResult:
        context.state = "running"
        context.messages.append({"role": "user", "content": question})
        steps: list[dict[str, Any]] = []

        for step in range(1, self._max_steps + 1):
            context.step_index = step
            decision, error_result = self._decide(step, context, steps)
            if error_result is not None:
                return error_result
            assert decision is not None

            if decision["action"] == "answer":
                answer = decision["answer"]
                context.messages.append({"role": "assistant", "content": answer})
                context.state = "completed"
                steps.append({"step": step, "type": "answer", "answer": answer})
                return AgentRunResult(
                    status="completed",
                    final_answer=answer,
                    context=context,
                    steps=steps,
                )

            tool_name = decision["tool"]
            args = decision["args"]
            result = self._tool_executor.run(tool_name, args)
            if tool_name == "search" and result["success"]:
                _record_retrieval_refs(context, result["output"])
            context.tool_results.append(
                {"step": step, "tool": tool_name, "args": args, "result": result}
            )
            context.messages.append(
                {"role": "assistant", "content": json.dumps(decision)}
            )
            context.messages.append(
                {"role": "user", "content": _format_tool_message(tool_name, result)}
            )
            steps.append(
                {
                    "step": step,
                    "type": "tool_call",
                    "tool": tool_name,
                    "args": args,
                    "success": result["success"],
                    "output": result["output"],
                    "error": result["error"],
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
        steps: list[dict[str, Any]],
    ) -> tuple[dict[str, Any] | None, AgentRunResult | None]:
        retry_hint: str | None = None
        for attempt in range(1, _MAX_PARSE_RETRIES + 2):
            try:
                raw = self._provider.complete(
                    _build_messages(context.messages, retry_hint)
                )
            except ProviderError as exc:
                logger.warning("step=%d provider_error: %s", step, exc)
                context.state = "error"
                steps.append({"step": step, "type": "error", "error": str(exc)})
                return None, AgentRunResult(
                    status="error",
                    final_answer=None,
                    context=context,
                    steps=steps,
                )

            try:
                return _parse_decision(raw), None
            except (json.JSONDecodeError, ValueError) as exc:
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

        context.state = "error"
        return None, AgentRunResult(
            status="error",
            final_answer=None,
            context=context,
            steps=steps,
        )
