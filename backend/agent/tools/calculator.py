import ast
import operator
from typing import Any

from .base import ToolError

_BINARY_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.USub: operator.neg,
}
_MAX_EXPONENT = 1000


class _SafeEval(ast.NodeVisitor):
    def visit_Expression(self, node: ast.Expression) -> float:
        return self.visit(node.body)

    def visit_Constant(self, node: ast.Constant) -> float:
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ToolError("invalid_expression")
        return float(node.value)

    def visit_BinOp(self, node: ast.BinOp) -> float:
        op = _BINARY_OPS.get(type(node.op))
        if op is None:
            raise ToolError("invalid_expression")
        left = self.visit(node.left)
        right = self.visit(node.right)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ToolError("division_by_zero")
        if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
            raise ToolError("exponent_too_large")
        try:
            result = op(left, right)
        except ZeroDivisionError as exc:
            raise ToolError("division_by_zero") from exc
        except OverflowError as exc:
            raise ToolError("overflow") from exc
        if isinstance(result, complex):
            raise ToolError("invalid_expression")
        return float(result)

    def visit_UnaryOp(self, node: ast.UnaryOp) -> float:
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise ToolError("invalid_expression")
        return float(op(self.visit(node.operand)))

    def generic_visit(self, node: ast.AST) -> float:
        raise ToolError("invalid_expression")


class CalculatorTool:
    name = "calculator"
    description = "Evaluate a safe arithmetic expression (+, -, *, /, **, unary -)."

    def run(self, expression: str) -> float:
        if not isinstance(expression, str) or not expression.strip():
            raise ToolError("invalid_expression")
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            raise ToolError("invalid_expression") from exc
        return _SafeEval().visit(tree)
