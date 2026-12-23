# Responsibility: A COUNT ASKED SETS THE SIZES, on every flow mesher: the size a count comes to, whether what was built is the count asked, whether another try at it is worth it, and the words that say asked and built.
# Boundaries: numbers and words only. What a size costs in cells is each mesher's own estimate or count; the band a count is held to is engines/mesh_requirements' one rule.
# Collaborates with: engines/snappy/count_case.py, engines/cfmesh/count_drive.py, engines/bodyfit/count_again.py (the meshers), engineer/asked_built.told (the row, on every mesher).
"""40 million cells asked, 3.5 million built and the row said "done": the count had only raised a limit (22 Dec). Now a
count sets every size the user or Opus did not set, the mesher's own count corrects it while the mesh is still cheap to
change, and the row says both numbers: far off is not done, and Opus decides what follows.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

#: how a build answers that was stopped before anything was meshed: what is asked cannot all hold, with the numbers
CLASH = "not built: "
#: a flow mesh's cells go with the size to a power between -2 (cells on the wall) and -3 (cells in the air): where the
#: first step starts from; every later one uses what the steps before it measured
SLOPE = -2.5
STEPS = 14


def quote_of(command: Mapping[str, Any]) -> str:
    """The user's own words with the count ("exactly", "+/- 5%"), which may set how near it must come."""
    src = command.get("sources") or {}
    src = src.get("elements") if isinstance(src.get("elements"), Mapping) else src
    return str((src or {}).get("quote") or "") if isinstance(src, Mapping) else ""


def band(quote: str = "") -> float:
    from meshpipeline.engines.mesh_requirements import count_tolerance
    return float(count_tolerance(quote=quote))


def met(built: float, asked: float, quote: str = "") -> bool:
    from meshpipeline.engines.mesh_requirements import count_met
    return bool(built) and count_met(built, asked, band=band(quote))


def off(built: float, asked: float) -> float:
    """How far off, the same for twice as many and half as many: |log(built / asked)|."""
    return abs(math.log(max(float(built), 1.0) / float(asked)))


def solve(cells_at: Callable[[float], float], asked: float, start: float, *, finest: float = 0.0,
          coarsest: float = math.inf, near: float | None = None) -> tuple[float, float]:
    """(the size, its cells): the size whose cells are `asked`, by `cells_at` (fewer cells as the size grows), from
    `start`, never under `finest` or over `coarsest` - the nearest one when neither end reaches it."""
    near = band() / 5.0 if near is None else near
    lo, hi = (math.log(finest) if finest > 0 else -math.inf), math.log(coarsest) if math.isfinite(coarsest) else math.inf
    x, slope, last, best = math.log(start), SLOPE, None, None
    fine = coarse = None                              # (a size with too many cells, one with too few)
    for _ in range(STEPS):
        x = min(max(x, lo), hi)
        y = math.log(max(float(cells_at(math.exp(x))), 1.0) / float(asked))
        if best is None or abs(y) < abs(best[1]):
            best = (x, y)
        if abs(y) <= near or (y > 0 and x >= hi) or (y < 0 and x <= lo):
            break
        fine, coarse = (x, coarse) if y > 0 else (fine, x)
        if last is not None and last[0] != x and (y - last[1]) / (x - last[0]) < -0.5:
            slope = (y - last[1]) / (x - last[0])
        last, x = (x, y), x - y / slope
        if fine is not None and coarse is not None:
            if coarse - fine < 1e-6:
                break
            if not fine < x < coarse:
                x = 0.5 * (fine + coarse)
    assert best is not None
    return math.exp(best[0]), math.exp(best[1]) * float(asked)


def again(counts: Sequence[float], asked: float, quote: str = "") -> bool:
    """Another try is worth it: the last count is off, and the try before it was at least twice as far off (or there was
    none) - so the tries end by themselves wherever a part's cells do not follow the size."""
    if not counts or met(counts[-1], asked, quote):
        return False
    return len(counts) < 2 or off(counts[-1], asked) <= 0.5 * off(counts[-2], asked)


def said(asked: float, built: float, what: str = "cells") -> str:
    share = float(built) / float(asked)
    return (f"{int(asked):,} {what} asked, {int(built):,} built"
            + ("" if 0.995 <= share < 1.005 else f" ({share:.1f} times as many)" if share >= 1.95 else f" ({share:.0%} of them)"))


def mm(size: float) -> str:
    """A cell size in millimetres as it is said: three figures, whole numbers from a thousand on (never 1.29e+03)."""
    return f"{size:.3g}" if abs(size) < 999.5 else f"{size:,.0f}"


__all__ = ["CLASH", "again", "band", "met", "mm", "off", "quote_of", "said", "solve"]
