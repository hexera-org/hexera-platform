# Responsibility: A size formula as the engineer writes it for gmsh (x, y, z in mm, gmsh's function names), evaluated at points by code for an engine that takes no formula (the hex core samples it): only arithmetic, x y z, pi, and named maths functions.
# Boundaries: evaluates; never runs anything else (the formula is parsed, every node checked, then computed with numpy). A formula it cannot read says why.
# Collaborates with: engineer/routes/hexcore.py (formula sizes as sampled marks and boxes).
from __future__ import annotations

import ast
from typing import Any

import numpy as np

#: gmsh's MathEval names (any letter case) and numpy's own
FUNCTIONS = {"fabs": np.abs, "abs": np.abs, "sqrt": np.sqrt, "exp": np.exp, "log": np.log, "log10": np.log10,
             "sin": np.sin, "cos": np.cos, "tan": np.tan, "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan,
             "atan2": np.arctan2, "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "floor": np.floor,
             "ceil": np.ceil, "min": np.minimum, "max": np.maximum, "pow": np.power, "step": lambda v: (v >= 0) * 1.0}
_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd)


class FormulaError(ValueError):
    pass


#: BOUNDS ON EVALUATION COST (pen test A-06). A formula is a size field, a line or two long; one
#: longer than this, or with more nodes, is not one an engineer wrote. Together with the float
#: constants below, these keep every formula's evaluation to a bounded amount of work.
MAX_FORMULA_CHARS = 2000
MAX_FORMULA_NODES = 400
#: A literal exponent larger than this is never a size field (mm**300 already overflows a double).
MAX_LITERAL_EXPONENT = 1000.0


class _FloatConstants(ast.NodeTransformer):
    # EVERY NUMBER IS A FLOAT. Python integers are unbounded, so `9**9**9**9` on ints runs for
    # ever while growing memory; on floats the same expression raises OverflowError at once.
    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        if isinstance(node.value, int) and not isinstance(node.value, bool):
            try:
                return ast.copy_location(ast.Constant(value=float(node.value)), node)
            except OverflowError as exc:
                raise FormulaError("a number in the formula is too large") from exc
        return node


def _literal(node: ast.AST) -> float | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        inner = _literal(node.operand)
        return None if inner is None else (-inner if isinstance(node.op, ast.USub) else inner)
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
        return float(node.value)
    return None


def _check_exponents(tree: ast.AST) -> None:
    for n in ast.walk(tree):
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow):
            exponent = n.right
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id.lower() == "pow"
              and len(n.args) == 2):
            exponent = n.args[1]
        else:
            continue
        value = _literal(exponent)
        if value is not None and not abs(value) <= MAX_LITERAL_EXPONENT:
            raise FormulaError(f"an exponent in the formula is too large (at most {MAX_LITERAL_EXPONENT:g})")


def _check(node: ast.AST) -> None:
    for n in ast.walk(node):
        if isinstance(n, (ast.Expression, ast.Load, ast.BinOp, ast.UnaryOp, ast.Call, *_OPS)):
            continue
        if isinstance(n, ast.Constant) and isinstance(n.value, int | float) and not isinstance(n.value, bool):
            continue
        if isinstance(n, ast.Name) and (n.id in ("x", "y", "z", "pi") or n.id.lower() in FUNCTIONS):
            continue
        raise FormulaError(f"the formula may use only x, y, z (mm), numbers, + - * / ^ and maths functions, not "
                           f"{ast.dump(n)[:40]}")
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id.lower() in FUNCTIONS):
            raise FormulaError("only named maths functions can be called in a formula")


def evaluate(expression: str, points: Any) -> np.ndarray:
    """The formula's value (mm) at each point ([n, 3] in mm)."""
    text = str(expression or "").strip().replace("^", "**")
    if not text:
        raise FormulaError("the formula is empty")
    if len(text) > MAX_FORMULA_CHARS:
        raise FormulaError(f"the formula is too long (at most {MAX_FORMULA_CHARS} characters)")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"the formula does not read: {exc.msg}") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_FORMULA_NODES:
        raise FormulaError("the formula is too complex to evaluate")
    _check(tree)
    _check_exponents(tree)
    tree = ast.fix_missing_locations(_FloatConstants().visit(tree))
    P = np.asarray(points, float).reshape(-1, 3)
    names = {"x": P[:, 0], "y": P[:, 1], "z": P[:, 2], "pi": np.pi}
    names.update(FUNCTIONS)

    def lookup(name: str) -> Any:
        return names[name] if name in names else names[name.lower()]
    env = {n.id: lookup(n.id) for n in ast.walk(tree) if isinstance(n, ast.Name)}
    try:
        with np.errstate(all="ignore"):
            v = eval(compile(tree, "<formula>", "eval"), {"__builtins__": {}}, env)  # noqa: S307 - every node checked
    except OverflowError as exc:
        raise FormulaError("the formula's value is too large to evaluate") from exc
    return np.broadcast_to(np.asarray(v, float), (len(P),)).copy()
