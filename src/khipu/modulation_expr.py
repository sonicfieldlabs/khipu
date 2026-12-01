"""A whitelisted arithmetic language for function modulators.

The expression is parsed with `ast.parse` and then *interpreted node by node*. Nothing is
compiled or evaluated by Python: unknown node types, names, attributes and calls are refused
before any arithmetic happens, so an operator expression cannot reach the interpreter, the
filesystem or an owner service.

Inputs are the read-only feedback dictionary the coordinator already knows at a step boundary
(`t`, `cycle`, `budget.used`, `relations.new_last_step`, …). Other sources are read through
`src("lfo-1")` rather than a dotted name, because source ids may contain characters that are not
Python identifiers.
"""

from __future__ import annotations

import ast
import math

MAX_CHARACTERS = 400
MAX_NODES = 200

#: Names available to an expression. `Engine` fills these from the program and the last run.
INPUT_NAMES = (
    "t",
    "cycle",
    "step",
    "cycles",
    "steps",
    "stagnant_cycles",
    "budget.used",
    "budget.max",
    "budget.elapsed",
    "budget.window",
    "relations.total",
    "relations.new_last_step",
    "last.duration_seconds",
    "last.listening_count",
    "last.absences",
    "last.record_age_seconds",
    "last.status_ok",
)


class ExpressionError(ValueError):
    """A refusal that names the offending text and its column."""

    def __init__(self, message, column=None):
        self.column = column
        super().__init__(message if column is None else f"{message} (column {column + 1})")


def _number(value):
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    raise ExpressionError("Expressions evaluate to finite numbers")


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _guarded(function, minimum=None):
    """Wrap a math function so a domain error becomes a refusal, not a crash."""

    def call(*values):
        try:
            if minimum is not None and values[0] <= minimum:
                raise ValueError()
            return function(*values)
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            raise ExpressionError(f"{function.__name__} is undefined for these inputs") from exc

    return call


FUNCTIONS = {
    "min": min,
    "max": max,
    "clamp": _clamp,
    "abs": abs,
    "sin": math.sin,
    "cos": math.cos,
    "exp": _guarded(math.exp),
    "log": _guarded(math.log, minimum=0.0),
    "sqrt": _guarded(math.sqrt, minimum=-1e-12),
    "pow": _guarded(math.pow),
    "floor": math.floor,
    "round": round,
    # `if`, `and`, `or` and `not` are Python keywords, so the operator forms are the primary
    # spelling (`a if c else b`, `c and d`). These aliases exist for readability.
    "iff": lambda condition, a, b: a if condition else b,
    "lt": lambda a, b: 1.0 if a < b else 0.0,
    "gt": lambda a, b: 1.0 if a > b else 0.0,
    "eq": lambda a, b: 1.0 if a == b else 0.0,
}
ARITY = {
    "min": (2, 8),
    "max": (2, 8),
    "clamp": (1, 3),
    "abs": (1, 1),
    "sin": (1, 1),
    "cos": (1, 1),
    "exp": (1, 1),
    "log": (1, 1),
    "sqrt": (1, 1),
    "pow": (2, 2),
    "floor": (1, 1),
    "round": (1, 2),
    "iff": (3, 3),
    "lt": (2, 2),
    "gt": (2, 2),
    "eq": (2, 2),
    "src": (1, 1),
}

_BINARY = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Mod: lambda a, b: math.fmod(a, b),
    ast.Pow: lambda a, b: math.pow(a, b),
}
_COMPARE = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
}


def parse(expression: str) -> ast.Expression:
    """Parse and validate; raises `ExpressionError` with a column on refusal."""
    if not isinstance(expression, str) or not expression.strip():
        raise ExpressionError("Write an expression")
    if len(expression) > MAX_CHARACTERS:
        raise ExpressionError(f"Expressions are at most {MAX_CHARACTERS} characters")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(exc.msg, (exc.offset or 1) - 1) from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        raise ExpressionError(f"Expressions are at most {MAX_NODES} elements")
    # A dotted input (`budget.used`) is one Attribute over a bare Name; the base name is
    # legal only as that exact base node, never as a standalone value.
    bases = {
        id(node.value)
        for node in nodes
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
    }
    for node in nodes:
        _check(node, bases)
    return tree


def names(expression: str) -> set[str]:
    """Input names and `src(...)` references an expression reads. Used by the UI and tests."""
    tree = expression if isinstance(expression, ast.Expression) else parse(expression)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in INPUT_NAMES:
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(_dotted(node))
        elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "src":
            found.add("src:" + node.args[0].value)
    return found


def evaluate(expression, inputs, sources=None):
    """Interpret a validated expression. The result is coerced to a finite number in 0…1."""
    tree = expression if isinstance(expression, ast.Expression) else parse(expression)
    value = _run(tree.body, inputs, sources or {})
    return _clamp(_number(value))


def _dotted(node: ast.Attribute) -> str:
    if not isinstance(node.value, ast.Name):
        raise ExpressionError("Only single-dot input names are available", node.col_offset)
    return f"{node.value.id}.{node.attr}"


def _check(node, bases=frozenset()):
    allowed = (
        ast.Expression,
        ast.BinOp,
        ast.UnaryOp,
        ast.BoolOp,
        ast.Compare,
        ast.IfExp,
        ast.Call,
        ast.Name,
        ast.Attribute,
        ast.Constant,
        ast.Load,
        ast.And,
        ast.Or,
        ast.Not,
        ast.USub,
        ast.UAdd,
        *_BINARY,
        *_COMPARE,
    )
    if not isinstance(node, allowed):
        raise ExpressionError(
            f"{type(node).__name__} is not available here", getattr(node, "col_offset", None)
        )
    if (
        isinstance(node, ast.Name)
        and id(node) not in bases
        and node.id not in INPUT_NAMES
        and node.id not in ARITY
    ):
        raise ExpressionError(f"Unknown name “{node.id}”", node.col_offset)
    if isinstance(node, ast.Attribute) and _dotted(node) not in INPUT_NAMES:
        raise ExpressionError(f"Unknown input “{_dotted(node)}”", node.col_offset)
    if isinstance(node, ast.Call):
        name = getattr(node.func, "id", None)
        if name not in ARITY:
            raise ExpressionError("Only the listed functions can be called", node.col_offset)
        if node.keywords:
            raise ExpressionError("Functions take positional arguments only", node.col_offset)
        low, high = ARITY[name]
        if not low <= len(node.args) <= high:
            raise ExpressionError(
                f"{name} takes {low}–{high} arguments, not {len(node.args)}", node.col_offset
            )
        if name == "src":
            reference = node.args[0]
            if not isinstance(reference, ast.Constant) or not isinstance(reference.value, str):
                raise ExpressionError("src takes a source id in quotes", node.col_offset)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            # Strings exist only as the src(...) argument, checked above.
            return
        if isinstance(node.value, bool) or not isinstance(node.value, int | float):
            raise ExpressionError("Only numbers and source ids are allowed", node.col_offset)
        if not math.isfinite(node.value):
            raise ExpressionError("Numbers must be finite", node.col_offset)


def _run(node, inputs, sources):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in inputs:
            raise ExpressionError(f"“{node.id}” is not available in this context", node.col_offset)
        return _number(inputs[node.id])
    if isinstance(node, ast.Attribute):
        name = _dotted(node)
        if name not in inputs:
            raise ExpressionError(f"“{name}” is not available in this context", node.col_offset)
        return _number(inputs[name])
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return 0.0 if _truth(_run(node.operand, inputs, sources)) else 1.0
        value = _number(_run(node.operand, inputs, sources))
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left = _number(_run(node.left, inputs, sources))
        right = _number(_run(node.right, inputs, sources))
        try:
            return _number(_BINARY[type(node.op)](left, right))
        except (ZeroDivisionError, ValueError, OverflowError) as exc:
            raise ExpressionError("This arithmetic is undefined for these inputs") from exc
    if isinstance(node, ast.BoolOp):
        results = [_truth(_run(v, inputs, sources)) for v in node.values]
        joined = all(results) if isinstance(node.op, ast.And) else any(results)
        return 1.0 if joined else 0.0
    if isinstance(node, ast.Compare):
        left = _number(_run(node.left, inputs, sources))
        for operator, comparator in zip(node.ops, node.comparators, strict=True):
            right = _number(_run(comparator, inputs, sources))
            if not _COMPARE[type(operator)](left, right):
                return 0.0
            left = right
        return 1.0
    if isinstance(node, ast.IfExp):
        chosen = node.body if _truth(_run(node.test, inputs, sources)) else node.orelse
        return _run(chosen, inputs, sources)
    if isinstance(node, ast.Call):
        name = node.func.id
        if name == "src":
            reference = node.args[0].value
            if reference not in sources:
                raise ExpressionError(f"No source “{reference}” in this modulation")
            return _number(sources[reference])
        values = [_number(_run(argument, inputs, sources)) for argument in node.args]
        return _number(FUNCTIONS[name](*values))
    raise ExpressionError(f"{type(node).__name__} is not available here")


def _truth(value):
    return _number(value) != 0.0
