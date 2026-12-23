"""A tiny, sandboxed expression language for business rules.

Only these constructs are allowed: field names, literals, lists/tuples, comparisons
(== != < <= > >= is, is not, in, not in), and/or/not, unary minus, and calls to the
whitelisted functions below. No attribute access, subscripts, lambdas or imports,
so a rules file can be edited by an analyst without becoming a code-execution risk.
"""
from __future__ import annotations

import ast
import operator
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

_CMP = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}
SAFE_FUNCS: dict[str, Callable[..., Any]] = {
    "now": lambda: datetime.now(UTC),
    "len": len,
    "lower": lambda s: s.lower() if isinstance(s, str) else s,
    "abs": abs,
}


class ExpressionError(ValueError):
    pass


def compile_expr(expr: str) -> ast.Expression:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"Invalid rule expression '{expr}': {exc.msg}") from exc
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
                             ast.Compare, ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple, ast.Call,
                             ast.keyword, *_CMP.keys())):
            if isinstance(node, ast.Call) and not isinstance(node.func, ast.Name):
                raise ExpressionError(f"Only direct calls to whitelisted functions are allowed in '{expr}'")
            continue
        raise ExpressionError(f"'{type(node).__name__}' is not allowed in rule expressions ('{expr}')")
    return tree


def evaluate(tree: ast.Expression, names: dict[str, Any], funcs: dict[str, Callable[..., Any]] | None = None) -> Any:
    funcs = {**SAFE_FUNCS, **(funcs or {})}

    def ev(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in ("None", "True", "False"):
                return {"None": None, "True": True, "False": False}[node.id]
            if node.id not in names:
                raise ExpressionError(f"Unknown field '{node.id}'")
            return names[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [ev(e) for e in node.elts]
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(ev(v) for v in node.values)
            return any(ev(v) for v in node.values)
        if isinstance(node, ast.UnaryOp):
            val = ev(node.operand)
            return (not val) if isinstance(node.op, ast.Not) else -val
        if isinstance(node, ast.Compare):
            left = ev(node.left)
            for op, comp in zip(node.ops, node.comparators, strict=False):
                right = ev(comp)
                if not _CMP[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Call):
            name = node.func.id  # type: ignore[attr-defined]
            if name not in funcs:
                raise ExpressionError(f"Function '{name}' is not whitelisted")
            return funcs[name](*[ev(a) for a in node.args], **{k.arg: ev(k.value) for k in node.keywords})
        raise ExpressionError(f"Unsupported node {type(node).__name__}")  # pragma: no cover

    return ev(tree)
