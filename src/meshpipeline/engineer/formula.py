# Responsibility: A size formula as the engineer writes it (x, y, z in mm): read once, evaluated at points by code, said in the words gmsh's own reader takes, and measured on the part before anything is built.
# Boundaries: evaluates; never runs anything else (the formula is parsed, every node checked, then computed with numpy). A formula it cannot read says why. It judges no size: a formula that gives no size somewhere on the part is refused, the rest is told.
# Collaborates with: engineer/controls.py (check), engineer/gmsh_sizes.py (for_gmsh), engineer/session.py (on_part), engineer/routes/hexcore.py (sampled marks and boxes), engineer/numbers.py (a message's own arithmetic).
"""GMSH'S FORMULA READER ENDS THE PROCESS ON WHAT IT CANNOT READ, and only once meshing starts (roller race, 22 Dec: "Fmod" in
a formula, the mesher gone with no word, a whole build lost). Probed on gmsh 4.15.2: fmod, mod, pow, atan2, hypot, int, rint,
"**" and a minus straight after an operator ("2^-1", "0*-x") all do. So a formula is read here first, and gmsh gets the same
sum written only with what its reader takes: every step in brackets, a minus as (0-x), the rest from these functions."""
from __future__ import annotations

import ast
from collections.abc import Callable
from functools import reduce
from typing import Any

import numpy as np


class FormulaError(ValueError):
    pass


#: BOUNDS ON WHAT A FORMULA MAY COST (pen test A-06). A formula is a size field, a line or two long; one longer than this,
#: or with more nodes, is not one an engineer wrote. With every number a float these keep its reading, its evaluation and
#: its writing out for gmsh to a bounded amount of work.
MAX_FORMULA_CHARS = 2000
MAX_FORMULA_NODES = 400
#: a literal exponent larger than this is never a size field (mm**300 already overflows a double)
MAX_LITERAL_EXPONENT = 1000.0
#: ...and in gmsh's words, where some functions say what they are given more than once
MAX_GMSH_CHARS = 20 * MAX_FORMULA_CHARS
_COMPLEX = "the formula is too complex to evaluate"


def _number(n: ast.Constant) -> float:
    """A number of the formula, always a float: Python's whole numbers have no upper end, and what is worked out of them none either."""
    try:
        v = float(n.value)             # type: ignore[arg-type]
    except OverflowError as exc:
        raise FormulaError("a number in the formula is too large") from exc
    if not np.isfinite(v):
        raise FormulaError("a number in the formula is too large")
    return v


def _literal(node: ast.AST) -> float | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        inner = _literal(node.operand)
        return None if inner is None else (-inner if isinstance(node.op, ast.USub) else inner)
    return _number(node) if isinstance(node, ast.Constant) else None


def _exponent(node: ast.AST) -> None:
    value = _literal(node)
    if value is not None and abs(value) > MAX_LITERAL_EXPONENT:
        raise FormulaError(f"an exponent in the formula is too large (at most {MAX_LITERAL_EXPONENT:g})")


def _power(a: Any, b: Any) -> Any:
    """a^b; two plain numbers whose power no number holds are refused, not carried on as endless."""
    v = np.power(a, b)
    if np.ndim(v) == 0 and np.isinf(v) and np.isfinite(a) and np.isfinite(b) and a:
        raise FormulaError("the formula's value is too large to evaluate")
    return v


def _atan2_words(y: str, x: str) -> str:
    return f"((2*step({y})-1)*acos(max((0-1),min(1,({x}/max(sqrt((({x}*{x})+({y}*{y}))),1e-12))))))"


#: each function by name (any letter case): how many numbers it takes (0 = any), its worth, and how gmsh is told it
#: (None: by the same name)
FUNCTIONS: dict[str, tuple[int, Callable[..., Any], Callable[..., str] | None]] = {
    "fabs": (1, np.abs, None), "abs": (1, np.abs, None), "sqrt": (1, np.sqrt, None), "exp": (1, np.exp, None),
    "log": (1, np.log, None), "log10": (1, np.log10, None), "sin": (1, np.sin, None), "cos": (1, np.cos, None),
    "tan": (1, np.tan, None), "asin": (1, np.arcsin, None), "acos": (1, np.arccos, None), "atan": (1, np.arctan, None),
    "sinh": (1, np.sinh, None), "cosh": (1, np.cosh, None), "tanh": (1, np.tanh, None), "floor": (1, np.floor, None),
    "ceil": (1, np.ceil, None), "trunc": (1, np.trunc, None),
    "step": (1, lambda v: (np.asarray(v) >= 0) * 1.0, None),
    "int": (1, np.trunc, lambda a: f"trunc({a})"),
    "round": (1, lambda v: np.floor(np.asarray(v) + 0.5), lambda a: f"floor(({a}+0.5))"),
    "sign": (1, np.sign, lambda a: f"(step({a})-step((0-{a})))"),
    "min": (0, lambda *v: reduce(np.minimum, v), None), "max": (0, lambda *v: reduce(np.maximum, v), None),
    "sum": (0, lambda *v: reduce(np.add, v), lambda *a: f"({'+'.join(a)})"),
    "pow": (2, np.power, lambda a, b: f"({a}^{b})"),
    "hypot": (2, np.hypot, lambda a, b: f"sqrt((({a}*{a})+({b}*{b})))"),
    "mod": (2, np.mod, lambda a, b: f"({a}-({b}*floor(({a}/{b}))))"),
    "fmod": (2, np.fmod, lambda a, b: f"({a}-({b}*trunc(({a}/{b}))))"),
    "atan2": (2, np.arctan2, _atan2_words),
}
_NAMES = ("x", "y", "z", "pi")
#: each sign: its worth and how gmsh is told it
_BINARY: dict[type, tuple[Callable[[Any, Any], Any], Callable[[str, str], str]]] = {
    ast.Add: (np.add, lambda a, b: f"({a}+{b})"), ast.Sub: (np.subtract, lambda a, b: f"({a}-{b})"),
    ast.Mult: (np.multiply, lambda a, b: f"({a}*{b})"), ast.Div: (np.divide, lambda a, b: f"({a}/{b})"),
    ast.Pow: (_power, lambda a, b: f"({a}^{b})"), ast.Mod: (np.mod, lambda a, b: f"({a}-({b}*floor(({a}/{b}))))")}


def _known(expression: Any) -> ast.expr:
    """The formula, read and every node of it known; FormulaError with what is not."""
    text = str(expression or "").strip().replace("^", "**")
    if not text:
        raise FormulaError("the formula is empty")
    if len(text) > MAX_FORMULA_CHARS:
        raise FormulaError(f"the formula is too long (at most {MAX_FORMULA_CHARS} characters)")
    try:
        tree = ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise FormulaError(f"the formula does not read: {getattr(exc, 'msg', '') or exc}") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_FORMULA_NODES:
        raise FormulaError(_COMPLEX)

    def look(n: ast.AST) -> None:
        if isinstance(n, ast.Constant) and isinstance(n.value, int | float) and not isinstance(n.value, bool):
            _number(n)
            return
        if isinstance(n, ast.Name) and n.id.lower() in _NAMES:
            return
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub | ast.UAdd):
            return look(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in _BINARY:
            look(n.left)
            look(n.right)
            if isinstance(n.op, ast.Pow):
                _exponent(n.right)
            return
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            takes = FUNCTIONS.get(n.func.id.lower())
            if takes is None:
                raise FormulaError(f"there is no function {n.func.id} in a formula: use {', '.join(FUNCTIONS)}")
            if takes[0] and len(n.args) != takes[0] or not n.args:
                raise FormulaError(f"{n.func.id} takes {takes[0] or 'one or more'} number(s), not {len(n.args)}")
            for a in n.args:
                look(a)
            if n.func.id.lower() == "pow":
                _exponent(n.args[1])
            return
        raise FormulaError(f"the formula may use only x, y, z (mm), pi, numbers, + - * / ^ % and maths functions, not "
                           f"{ast.unparse(n)[:40]!r}")
    look(tree)
    return tree


def check(expression: Any) -> str:
    """"" for a formula that reads, here and in gmsh's words, else why not."""
    try:
        for_gmsh(expression)
    except FormulaError as exc:
        return str(exc)
    return ""


def evaluate(expression: str, points: Any) -> np.ndarray:
    """The formula's value (mm) at each point ([n, 3] in mm)."""
    tree = _known(expression)
    P = np.asarray(points, float).reshape(-1, 3)
    names = {"x": P[:, 0], "y": P[:, 1], "z": P[:, 2], "pi": np.pi}

    def worth(n: Any) -> Any:
        if isinstance(n, ast.Constant):
            return _number(n)
        if isinstance(n, ast.Name):
            return names[n.id.lower()]
        if isinstance(n, ast.UnaryOp):
            return -worth(n.operand) if isinstance(n.op, ast.USub) else worth(n.operand)
        if isinstance(n, ast.BinOp):
            return _BINARY[type(n.op)][0](worth(n.left), worth(n.right))
        return FUNCTIONS[n.func.id.lower()][1](*(worth(a) for a in n.args))
    with np.errstate(all="ignore"):
        v = worth(tree)
    return np.broadcast_to(np.asarray(v, float), (len(P),)).copy()


def for_gmsh(expression: str) -> str:
    """The same formula in the words gmsh's reader takes."""
    def told(n: Any) -> str:
        said = words(n)
        if len(said) > MAX_GMSH_CHARS:
            raise FormulaError(_COMPLEX)
        return said

    def words(n: Any) -> str:
        if isinstance(n, ast.Constant):
            return repr(_number(n))
        if isinstance(n, ast.Name):
            return n.id.lower()
        if isinstance(n, ast.UnaryOp):
            return f"(0-{told(n.operand)})" if isinstance(n.op, ast.USub) else told(n.operand)
        if isinstance(n, ast.BinOp):
            return _BINARY[type(n.op)][1](told(n.left), told(n.right))
        name = n.func.id.lower()
        said = FUNCTIONS[name][2]
        args = [told(a) for a in n.args]
        return said(*args) if said else f"{name}({','.join(args)})"
    return told(_known(expression))


def on_part(expression: str, points: Any) -> dict[str, Any]:
    """WHAT THE FORMULA ASKS ON THE PART ITSELF, before a build: the finest and coarsest size and where, the middle one, and
    the most it changes from one element to the next. FormulaError where it gives no size at all (zero, less, or not a
    number): no mesh can be built to that."""
    P = np.asarray(points, float).reshape(-1, 3)
    v = evaluate(expression, P)
    if not len(P):
        return {}

    def at(i: int) -> list[float]:
        return [round(float(c), 4) for c in P[i]]
    bad = np.flatnonzero(~(np.isfinite(v) & (v > 0)))
    if len(bad):
        i = int(bad[0])
        got = f"{v[i]:.4g} mm" if np.isfinite(v[i]) else "no number"
        raise FormulaError(f"the formula gives {got} at {at(i)} on the part ({len(bad)} of {len(P)} points looked at): a size "
                           "is above 0 everywhere (max(…, the finest size) keeps it there)")
    lo, hi = v.copy(), v.copy()
    for axis in range(3):
        for side in (-0.5, 0.5):
            Q = P.copy()
            Q[:, axis] += side * v
            w = evaluate(expression, Q)
            w = np.where(np.isfinite(w) & (w > 0), w, v)
            lo, hi = np.minimum(lo, w), np.maximum(hi, w)
    k = int(np.argmax(hi / lo))
    a, b = int(np.argmin(v)), int(np.argmax(v))
    return {"finest": {"mm": round(float(v[a]), 4), "at_mm": at(a)}, "middle_mm": round(float(np.median(v)), 4),
            "coarsest": {"mm": round(float(v[b]), 4), "at_mm": at(b)},
            "fastest_change": {"times_per_element": round(float(hi[k] / lo[k]), 3), "at_mm": at(k)}}
