"""Run one question through the Phase 1 Reference Agent (no DB persistence)."""

import argparse
import json
import sys
import uuid
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from agent.context import AgentContext  # noqa: E402
from agent.executor import ToolExecutor  # noqa: E402
from agent.runtime import AgentRuntime  # noqa: E402
from agent.tools import CalculatorTool, LookupTool, SearchTool  # noqa: E402
from db.config import get_settings  # noqa: E402
from providers import GeminiProvider, OllamaProvider  # noqa: E402

_SAMPLE_LOOKUP = {
    "refund_deadline": "30 September",
    "late_fee": "50 USD",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one question via AgentRuntime.")
    parser.add_argument("--question", required=True, help="Question to ask the agent.")
    parser.add_argument(
        "--provider",
        choices=("ollama", "gemini"),
        default="ollama",
        help="LLM provider backend.",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="Override AGENT_MAX_STEPS.",
    )
    args = parser.parse_args()

    settings = get_settings()
    max_steps = args.max_steps if args.max_steps is not None else settings.agent_max_steps
    model_name = settings.ollama_model if args.provider == "ollama" else (settings.gemini_model or "gemini")

    provider = (
        OllamaProvider(settings, json_mode=True)
        if args.provider == "ollama"
        else GeminiProvider()
    )
    executor = ToolExecutor(
        {
            "calculator": CalculatorTool(),
            "lookup": LookupTool(_SAMPLE_LOOKUP),
            "search": SearchTool(),
        }
    )
    runtime = AgentRuntime(provider=provider, tool_executor=executor, max_steps=max_steps)
    context = AgentContext(
        run_id=str(uuid.uuid4()),
        benchmark_item_id=0,
        provider=args.provider,
        model_name=model_name,
    )

    try:
        result = runtime.run(args.question, context)
    except NotImplementedError as exc:
        print(f"status: error\nerror: {exc}")
        return 1
    finally:
        if isinstance(provider, OllamaProvider):
            provider.close()

    for event in result.steps:
        safe_event = json.dumps(event, ensure_ascii=True, default=str)
        print(f"[step {event['step']}] {event['type']}: {safe_event}")
    print(f"status: {result.status}")
    print(f"steps_used: {result.context.step_index}")
    print(f"final_answer: {json.dumps(result.final_answer, ensure_ascii=True)}")
    return 1 if result.status == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
