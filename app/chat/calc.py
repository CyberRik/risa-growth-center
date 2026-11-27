"""Safe arithmetic evaluator for the copilot's `calculate` tool.

Parses the expression with `ast` and walks an allow-listed subset of nodes.
No `eval`, no names except a few math functions, no attribute access.
"""
from __future__ import annotations

import ast
import math
import operator

_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _round(x, nd=0):
    return round(x, int(nd))


_FUNCS = {
    "round": _round,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": lambda *xs: sum(xs[0]) if len(xs) == 1 and isinstance(xs[0], (list, tuple)) else sum(xs),
    "sqrt": math.sqrt,
    "log": math.log,
    "exp": math.exp,
    "ceil": math.ceil,
    "floor": math.floor,
    "avg": lambda *xs: (sum(xs[0]) / len(xs[0])) if len(xs) == 1 and isinstance(xs[0], (list, tuple)) else sum(xs) / len(xs),
}

MAX_LEN = 500
MAX_POW = 100
MAX_ABS = 1e15


class CalcError(ValueError):
    pass


def _check(v):
    if isinstance(v, bool):
        raise CalcError("booleans not allowed")
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            raise CalcError("result is not finite")
        if abs(v) > MAX_ABS:
            raise CalcError("number too large")
    return v


def _ev(node):
    if isinstance(node, ast.Expression):
        return _ev(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise CalcError(f"only numbers allowed, got {node.value!r}")
        return _check(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _ev(node.left), _ev(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > MAX_POW:
            raise CalcError("exponent too large")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0:
            raise CalcError("division by zero (the metric is undefined; report it as n/a)")
        return _check(_BIN[type(node.op)](a, b))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _check(_UNARY[type(node.op)](_ev(node.operand)))
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_ev(e) for e in node.elts]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        if node.keywords:
            raise CalcError("keyword arguments not allowed")
        args = [_ev(a) for a in node.args]
        try:
            return _check(_FUNCS[node.func.id](*args))
        except CalcError:
            raise
        except Exception as e:  # wrong arity etc.
            raise CalcError(f"bad call to {node.func.id}: {e}") from None
    raise CalcError(f"unsupported syntax: {type(node).__name__}")


def _preprocess(expr: str) -> str:
    # tolerate currency symbols and "x%" (no thousands separators: commas separate function args)
    s = expr.replace("₹", "").replace("INR", "").replace("×", "*").replace("÷", "/").strip()
    import re

    # "12.5%" -> (12.5/100) unless it is the modulo operator ("10 % 3")
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%(?!\s*[\d(.])", r"(\1/100)", s)
    return s


def calculate(expr: str):
    """Evaluate an arithmetic expression. Returns int/float (or list). Raises CalcError."""
    if not isinstance(expr, str) or not expr.strip():
        raise CalcError("empty expression")
    if len(expr) > MAX_LEN:
        raise CalcError("expression too long")
    s = _preprocess(expr)
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError as e:
        raise CalcError(f"syntax error: {e.msg}") from None
    v = _ev(tree)
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e12:
        return v  # keep float type; caller formats
    return v
