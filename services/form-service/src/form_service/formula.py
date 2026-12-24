"""AST-validated safe formula expression sandbox for dynamic form computed fields (no eval/exec)."""

from __future__ import annotations

import ast
import operator
from typing import Any


class FormulaSecurityError(ValueError):
    """Raised when a dynamic form formula contains disallowed AST nodes or operations."""


_BIN_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

_CMP_OPS: dict[type[ast.cmpop], Any] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}

_SAFE_FUNCS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "len": len,
    "int": int,
    "float": float,
    "str": str,
    "upper": lambda s: str(s).upper(),
    "lower": lambda s: str(s).lower(),
    "coalesce": lambda *vals: next((v for v in vals if v is not None and v != ""), None),
}


def evaluate_safe_formula(expression: str, variables: dict[str, Any]) -> Any:
    """Safely evaluate a tenant-defined formula expression using an allowlisted AST interpreter."""
    if len(expression) > 512:
        raise FormulaSecurityError("Formula expression exceeds 512 character safety limit.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise FormulaSecurityError(f"Invalid formula syntax: {exc}") from exc

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)) or node.value is None:
                return node.value
            raise FormulaSecurityError(f"Disallowed constant type: {type(node.value).__name__}")
        if isinstance(node, ast.Name):
            if node.id.startswith("_"):
                raise FormulaSecurityError(f"Access to private identifier {node.id!r} is forbidden.")
            return variables.get(node.id)
        if isinstance(node, ast.BinOp):
            op = _BIN_OPS.get(type(node.op))
            if op is None:
                raise FormulaSecurityError(f"Unsupported binary operator: {type(node.op).__name__}")
            return op(_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp):
            op = _UNARY_OPS.get(type(node.op))
            if op is None:
                raise FormulaSecurityError(f"Unsupported unary operator: {type(node.op).__name__}")
            return op(_eval(node.operand))
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                res: Any = True
                for v in node.values:
                    res = _eval(v)
                    if not res:
                        return res
                return res
            if isinstance(node.op, ast.Or):
                res = False
                for v in node.values:
                    res = _eval(v)
                    if res:
                        return res
                return res
        if isinstance(node, ast.Compare):
            left = _eval(node.left)
            for op_node, comp in zip(node.ops, node.comparators, strict=True):
                op = _CMP_OPS.get(type(op_node))
                if op is None:
                    raise FormulaSecurityError(f"Unsupported comparison: {type(op_node).__name__}")
                right = _eval(comp)
                if not op(left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return _eval(node.body) if _eval(node.test) else _eval(node.orelse)
        if isinstance(node, ast.List):
            return [_eval(elt) for elt in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(_eval(elt) for elt in node.elts)
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise FormulaSecurityError("Only direct calls to allowlisted functions are permitted.")
            fn = _SAFE_FUNCS.get(node.func.id)
            if fn is None:
                raise FormulaSecurityError(f"Function {node.func.id!r} is not allowlisted.")
            if node.keywords:
                raise FormulaSecurityError("Keyword arguments are not supported in formulas.")
            args = [_eval(a) for a in node.args]
            return fn(*args)
        raise FormulaSecurityError(f"Disallowed AST node: {type(node).__name__}")

    return _eval(tree)
