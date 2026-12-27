from types import SimpleNamespace
from typing import Any

import pytest

import agent.tools.search as search_module
from agent.tools import CalculatorTool, LookupTool, SearchTool, ToolError
from db.config import Settings


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 3 * 4", 14.0),
        ("(2 + 3) * 4", 20.0),
        ("10 - 3 / 2", 8.5),
        ("2 ** 3", 8.0),
        ("-5 + 2", -3.0),
        ("-(2 + 3)", -5.0),
    ],
)
def test_calculator_evaluates_supported_expressions(expression: str, expected: float) -> None:
    assert CalculatorTool().run(expression=expression) == expected


def test_calculator_division_by_zero_raises_tool_error() -> None:
    with pytest.raises(ToolError, match="division_by_zero"):
        CalculatorTool().run(expression="10 / 0")


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "   ",
        "2 +",
        "__import__('os').system('echo hi')",
        "1 + True",
        "2 % 1",
        "2 ** 1001",
        "(-2) ** 0.5",
        "0 ** -1",
        "x + 1",
    ],
)
def test_calculator_rejects_invalid_or_unsafe_expressions(expression: str) -> None:
    with pytest.raises(ToolError):
        CalculatorTool().run(expression=expression)


def test_lookup_returns_value_or_none_and_copies_input() -> None:
    source = {"refund_deadline": "30 September"}
    tool = LookupTool(source)
    source["refund_deadline"] = "changed"

    assert tool.run(key="refund_deadline") == "30 September"
    assert tool.run(key="missing_key") is None


def test_search_tool_validates_inputs_and_uses_cached_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    settings = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
        ollama_base_url="http://localhost:11434",
        ollama_model="phi4-mini",
        embedding_dim=3,
        retrieval_top_k=2,
    )

    def _fake_load(model_name: str) -> Any:
        calls.append(model_name)
        return SimpleNamespace(encode=lambda text, show_progress_bar=False: [0.1, 0.2, 0.3])

    captured: list[tuple[list[float], int]] = []

    async def _fake_search_db(self, query_vec: list[float], cfg: Settings, top_k: int):
        captured.append((query_vec, top_k))
        return [{"id": 1, "title": "T", "content": "C", "score": 0.9}]

    monkeypatch.setattr(search_module, "_get_embedding_model", _fake_load)
    monkeypatch.setattr(SearchTool, "_search_db", _fake_search_db)

    tool = SearchTool(settings=settings)
    assert tool.run(query="   ") == []
    assert calls == []

    with pytest.raises(ValueError, match="query must be a string"):
        tool.run(query=123)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="top_k must be >= 1"):
        SearchTool(settings=settings, top_k=0).run(query="refund")

    assert tool.run(query="refund") == [{"id": 1, "title": "T", "content": "C", "score": 0.9}]
    assert captured == [([0.1, 0.2, 0.3], 2)]
    assert calls == [settings.embedding_model]

    # Dim mismatch fails loudly before querying DB.
    bad_settings = settings.model_copy(update={"embedding_dim": 4})
    with pytest.raises(ValueError, match="expected embedding dim 4, got 3"):
        SearchTool(settings=bad_settings).run(query="refund")


def test_tools_expose_protocol_attributes() -> None:
    for tool, expected_name in (
        (CalculatorTool(), "calculator"),
        (LookupTool(), "lookup"),
        (SearchTool(), "search"),
    ):
        assert tool.name == expected_name
        assert isinstance(tool.description, str) and tool.description
        assert callable(tool.run)
