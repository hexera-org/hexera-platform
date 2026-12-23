# Responsibility: Every number the engineer says is true: the numbers in a message it writes, and whether each one is in the job record (a measured mesh, a setting, a checklist bar, the part's measured facts, or the user's own words).
# Boundaries: provenance of OUR text only - it reads digits, never the meaning of anyone's words. No pattern library.
# Collaborates with: engineer/session.py (checks the plan line, every reply and the report before the user reads them).
from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

import numpy as np

#: a number right after a digit run that scales it ("111k", "1.2M")
_SCALE = {"k": 1e3, "K": 1e3, "M": 1e6}
#: the space that may stand between a number and its scale letter (plain, no-break, thin, narrow no-break)
_GAP = (" ", "\u00a0", "\u2009", "\u202f")
#: a scale written as a word after the number ("0.1 million", "63 thousand")
_SCALE_WORDS = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
#: small whole numbers are counts ("2 elements through", "5 holes", "12 round a circle", "3 times"), allowed - unless
#: a unit follows: "8 mm", "5 %", "2x" are sizes and ratios, checked like any other number
SMALL_COUNT = 12
#: what makes a small whole number a measure rather than a count (the text right after it)
_UNITS = ("mm", "cm", "um", "µm", "μm", "m", "%", "×", "x", "°", "degrees", "deg")
#: a unit the record does not keep its numbers in, and what one of it is there (lengths in mm, shares as a part of 1): "0.08 m"
#: is the record's 80, "12%" its 0.12
_IN_RECORD = {"cm": 10.0, "um": 1e-3, "µm": 1e-3, "μm": 1e-3, "m": 1e3, "%": 1e-2}


def _unit_after(s: str, j: int) -> str:
    """The unit written right after a number; "" when none is."""
    k = j
    while k < len(s) and s[k] == " ":
        k += 1
    for u in _UNITS:
        if s.startswith(u, k):
            e = k + len(u)
            if e >= len(s) or not (s[e].isalpha() or s[e].isdigit()) or u in ("%", "×", "°"):
                return u
    return ""


def numbers_in(text: str) -> list[tuple[str, float, float]]:
    """(as written, value, the tolerance the writing implies) for each number in a message: 1.93 -> +-0.005,
    16,960 -> +-0.5, 17,000 -> +-500 (at most 5%), 111k -> +-500, 0.1 million -> +-5,000 (a scale is at most 5%)."""
    return [(raw, v, tol) for raw, v, tol, _unit in _scan(text)]


def _scan(text: str) -> list[tuple[str, float, float, str]]:
    out: list[tuple[str, float, float, str]] = []
    s = str(text or "")
    if s.isascii() and (s.isidentifier() or not any(d in s for d in "0123456789")):
        return out                          # (a name, "F12", or words: most of what the record of a big part holds)
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        starts = ch.isdigit() or (ch == "." and i + 1 < n and s[i + 1].isdigit()
                                  and not (i > 0 and s[i - 1].isalnum()))
        if not starts or (i > 0 and (s[i - 1].isalpha() or s[i - 1] == "_")):
            # a digit inside a name (F12, E7, b3, P1) is an id, not a number
            if ch.isdigit() or ch == ".":
                while i < n and (s[i].isalnum() or s[i] in "._"):
                    i += 1
            else:
                i += 1
            continue
        j = i
        while j < n and (s[j].isdigit() or s[j] in ".,"):
            j += 1
        raw = s[i:j].rstrip(".,")
        i = j if j > i else i + 1
        groups = raw.split(",")
        if len(groups) > 1 and all(len(g) == 3 and g.isdigit() for g in groups[1:-1]) \
                and len(groups[-1].split(".")[0]) == 3 and groups[0].isdigit() and len(groups[0]) <= 3:
            body = "".join(groups)
        else:
            body = groups[0]
        if body.count(".") > 1 or not body.strip("."):
            continue
        try:
            value = float(body)
        except ValueError:
            continue
        decimals = len(body.split(".")[1]) if "." in body else 0
        whole = body.split(".")[0]
        zeros = len(whole) - len(whole.rstrip("0")) if decimals == 0 and whole.strip("0") else 0
        tol = 0.5 * 10.0 ** (-decimals) if decimals else min(0.5 * 10.0 ** zeros, max(0.05 * value, 0.5))
        k = j
        scale, word = None, ""
        # (one space may stand between the number and its scale: "83.8 k", "1.2 M" - the chat's own way of writing them;
        # live 18 Dec: "83.8 k cells" was read as 83.8 and refused)
        g = k + 1 if k + 1 < n and s[k] in _GAP and s[k + 1] in _SCALE else k
        if g < n and s[g] in _SCALE and (g + 1 >= n or not s[g + 1].isalpha()):
            scale, word = _SCALE[s[g]], s[k:g + 1]
        else:
            m = k
            while m < n and s[m] == " ":
                m += 1
            for w, f in _SCALE_WORDS.items():
                e = m + len(w)
                if s[m:e].lower() == w and (e >= n or not s[e].isalpha()):
                    scale, word = f, s[k:e]
                    break
        if scale:
            value *= scale
            # the scale says how many figures were meant, never more slack than 5% ("0.1 million" is not 67,000)
            tol = max(min(tol * scale, 0.05 * value), 0.005 * value)
            raw += word
        out.append((raw, value, tol, _unit_after(s, j)))
    return out


def values(obj: Any) -> Iterable[float]:
    """Every number in a record piece (dicts, lists, numbers; booleans are not numbers), as they stand in it."""
    todo = [obj]                            # (one list and no call a value: the facts of 1,000 parts hold 200,000)
    while todo:
        o = todo.pop()
        if isinstance(o, dict):
            todo.extend(reversed(o.values()))
        elif isinstance(o, list | tuple):
            todo.extend(reversed(o))
        elif isinstance(o, str):
            for _raw, v, _tol in numbers_in(o):
                yield v
        elif isinstance(o, int | float) and not isinstance(o, bool) and math.isfinite(o):
            yield float(o)


def named(obj: Any, name: str = "") -> Iterable[tuple[str, float]]:
    """Every number in a record piece with where it stands in it ("wall_layers > first_layer_mm > built")."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from named(v, f"{name} > {k}" if name else str(k))
    elif isinstance(obj, list | tuple):
        for v in obj:
            yield from named(v, name)
    else:
        for v in values(obj):
            yield name, v


def nearest(number: str, record: Any, most: int = 2) -> str:
    """The record's own numbers nearest one that is not in it, each with where it stands: what a refusal says it has."""
    got = numbers_in(number)
    if not got or got[0][1] <= 0:
        return ""
    want = got[0][1]
    rows = sorted({(round(abs(float(np.log(abs(v) / want))), 6), f"{abs(v):.6g} ({name})") for name, v in named(record) if v})
    return ", ".join(text for _off, text in rows[:most])


def derived(pairs: Iterable[tuple[float, float]]) -> list[float]:
    """Numbers worked out from a before/after pair: the ratio both ways and the change in percent."""
    out: list[float] = []
    for a, b in pairs:
        if a and b and a > 0 and b > 0:
            out += [a / b, b / a, 100.0 * a / b, 100.0 * b / a, 100.0 * abs(1 - a / b), 100.0 * abs(1 - b / a)]
    return out


def _side(text: str) -> tuple[float, bool] | None:
    """(what one side of a line of arithmetic comes to, whether it works anything out: "6.32" alone does not); None when it
    is not arithmetic the code can read (words in it, a sign it does not know)."""
    from meshpipeline.engineer.formula import FormulaError, evaluate
    # (units and the commas of "1,200" are writing, not arithmetic; a comma between two values of a function stays)
    spans = [(i, i + len(raw)) for raw, i in _places(text)]
    bare, at = "", 0
    for i, j in spans:
        bare += text[at:i] + text[i:j].replace(",", "")
        unit = _unit_after(text, j)
        at = j if unit in ("", "x", "×") else text.index(unit, j) + len(unit)
    bare = (bare + text[at:]).strip()
    try:
        got = evaluate(bare, [[0.0, 0.0, 0.0], [1.0, 2.0, 3.0]])
    except (TypeError, ValueError, ArithmeticError, FormulaError):
        return None
    if not np.isfinite(got).all() or got[0] != got[1]:
        return None                    # (an "x" between two sizes is a place's name to a formula, never a number)
    return abs(float(got[0])), any(ch in bare.lstrip("+-") for ch in "+-*/^(")


def _places(text: str) -> list[tuple[str, int]]:
    """Each number of a line of arithmetic, as written, and where it starts: "1,200" is one number, "max(1.2,3)" holds two."""
    out, at = [], 0
    for raw, *_rest in _scan(text):
        grouped = "," in raw and raw.replace(",", "").replace(".", "").isdigit() and all(
            len(g.split(".")[0]) == 3 for g in raw.split(",")[1:])
        for piece in ([raw] if grouped else raw.split(",")):
            i = text.find(piece, at)
            if piece and i >= 0:
                out.append((piece, i))
                at = i + len(piece)
    return out


def worked(rows: Any, allowed: Iterable[float]) -> tuple[list[float], dict[float, str]]:
    """THE NUMBERS OPUS WORKED OUT ITSELF, each with how it did ([{"number": "2.37 mm", "how":
    "0.04*(1.2^14-1)/(1.2-1) = 0.04*11.84/0.2"}]): (those that stand, {one that does not: what its own arithmetic
    gives}). ONLY ARITHMETIC THE CODE CAN READ AND THAT COMES TO SOMETHING ELSE IS WRONG. A step between two "=", a unit, a
    constant, words ("249.7 mm, rounded") are how a person writes it down, and what the code cannot follow is not wrong for
    that (three right numbers were once refused, and the whole answer thrown away, for the "=" in their
    lines). One whose line holds no number of the record at all is in neither: it says nothing about where it comes from."""
    known, wrong = [abs(float(v)) for v in allowed], {}
    stand: list[float] = []
    waiting = [r for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict)]
    while waiting:                     # (a line may use what another line gives, whichever is written first)
        later = []
        for r in waiting:
            said, how = str(r.get("number") or ""), str(r.get("how") or "")
            # (a small count is in the record only as itself: "4" is no 3.6)
            if not any(_near(v, 0.0 if v <= SMALL_COUNT and v.is_integer() else tol, known) for _raw, v, tol, _unit in _scan(how)):
                later.append(r)
                continue
            got = [v for side in how.replace("≈", "=").split("=") if (one := _side(side)) and one[1] for v in one[:1]]
            for raw, v, tol, _unit in _scan(said):
                # (a power of ten apart is the same number in another unit: mm and m, a share and its per cent)
                if not got or any(abs(g * 10.0 ** k - v) <= tol + 1e-9 * max(1.0, v) for g in got for k in range(-6, 7)):
                    stand += [v, *got]
                else:
                    wrong[v] = f"{raw} is not what its arithmetic gives: {how.strip()} comes to {got[0]:.6g}"
        if len(later) == len(waiting):
            break
        known, waiting = known + stand, later
    return stand, wrong


def _near(value: float, tol: float, pool: Any) -> bool:
    """Whether one of the numbers is this one, as exactly as it was written."""
    return any(abs(p - value) <= tol + 1e-9 * max(1.0, value) for p in pool)


def unknown(message: str, allowed: Iterable[float]) -> list[str]:
    """The numbers in a message that are in none of the allowed numbers (within the precision they are written to)."""
    pool = np.unique(np.asarray([abs(v) for v in allowed], float)) if allowed is not None else np.zeros(0)
    missing: list[str] = []
    for raw, value, tol, unit in _scan(message):
        if value <= SMALL_COUNT and float(value).is_integer() and not unit:
            continue
        if len(pool) and any(_near(value * f, tol * f, pool[max(0, k - 1):k + 1]) for f in {1.0, _IN_RECORD.get(unit, 1.0)}
                             for k in [int(np.searchsorted(pool, value * f))]):
            continue
        missing.append(raw)
    return missing
