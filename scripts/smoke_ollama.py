"""Smoke-test Ollama /api/chat with a plain prompt and a strict JSON prompt."""

import argparse
import json
import sys
from pathlib import Path

import httpx

_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
_REQUIRED_KEYS = {"action", "tool", "args", "answer"}


def _load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _chat(client: httpx.Client, base_url: str, model: str, messages: list[dict], *, json_mode: bool = False) -> str:
    payload: dict = {"model": model, "messages": messages, "stream": False}
    if json_mode:
        payload["format"] = "json"
    response = client.post(f"{base_url.rstrip('/')}/api/chat", json=payload)
    response.raise_for_status()
    return response.json()["message"]["content"]


def _validate_agent_json(raw: str) -> dict:
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object, got {type(parsed).__name__}")
    missing = _REQUIRED_KEYS - parsed.keys()
    if missing:
        raise ValueError(f"missing keys: {sorted(missing)}")
    if parsed["action"] not in {"tool", "answer"}:
        raise ValueError(f"invalid action: {parsed['action']!r}")
    if not isinstance(parsed["tool"], str):
        raise ValueError(f"expected 'tool' to be string, got {type(parsed['tool']).__name__}")
    if not isinstance(parsed["args"], dict):
        raise ValueError(f"expected 'args' to be object, got {type(parsed['args']).__name__}")
    if not isinstance(parsed["answer"], str):
        raise ValueError(f"expected 'answer' to be string, got {type(parsed['answer']).__name__}")
    return parsed


def _validate_calculator_dispatch(parsed: dict) -> None:
    if parsed["action"] != "tool":
        raise ValueError(f"expected action='tool', got {parsed['action']!r}")
    if parsed["tool"] != "calculator":
        raise ValueError(f"expected tool='calculator', got {parsed['tool']!r}")
    expression = parsed["args"].get("expression")
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError("expected non-empty string args.expression for calculator tool")


def run_smoke_test(base_url: str, model: str, timeout: float = 60.0) -> int:
    with httpx.Client(timeout=timeout) as client:
        try:
            plain = _chat(
                client,
                base_url,
                model,
                [{"role": "user", "content": "Reply with one short sentence confirming you are online."}],
            )
            if not plain.strip():
                raise ValueError("empty response")
            print("[PASS] plain prompt")
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            print(f"[FAIL] plain prompt — {exc}")
            return 1

        try:
            raw_json = _chat(
                client,
                base_url,
                model,
                [
                    {
                        "role": "system",
                        "content": (
                            "Respond with a single JSON object matching this exact schema: "
                            '{"action": "tool|answer", "tool": "...", "args": {"expression": "..."}, "answer": "..."}. '
                            "Use string values for tool and answer (empty string if unused)."
                        ),
                    },
                    {
                        "role": "user",
                        "content": "What is 12 * 4? Choose the calculator tool and put the math expression in args.expression.",
                    },
                ],
                json_mode=True,
            )
            parsed = _validate_agent_json(raw_json)
            _validate_calculator_dispatch(parsed)
            print("[PASS] JSON prompt")
        except (httpx.HTTPError, KeyError, json.JSONDecodeError, ValueError) as exc:
            print(f"[FAIL] JSON prompt — {exc}")
            return 1

    return 0


def main() -> int:
    env = _load_env_file(_ENV_PATH)
    parser = argparse.ArgumentParser(description="Smoke-test Ollama plain and JSON /api/chat responses.")
    parser.add_argument("--model", default=env.get("OLLAMA_MODEL", "phi4-mini"), help="Ollama model name")
    parser.add_argument("--base-url", default=env.get("OLLAMA_BASE_URL", "http://localhost:11434"), help="Ollama base URL")
    args = parser.parse_args()
    return run_smoke_test(args.base_url, args.model)


if __name__ == "__main__":
    sys.exit(main())
