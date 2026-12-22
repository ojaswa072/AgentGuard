import pytest

from agent.tools import CalculatorTool, LookupTool, SearchTool, ToolError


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


def test_search_stub_returns_empty_list() -> None:
    assert SearchTool().run(query="refund deadline") == []


def test_tools_expose_protocol_attributes() -> None:
    for tool, expected_name in (
        (CalculatorTool(), "calculator"),
        (LookupTool(), "lookup"),
        (SearchTool(), "search"),
    ):
        assert tool.name == expected_name
        assert isinstance(tool.description, str) and tool.description
        assert callable(tool.run)
