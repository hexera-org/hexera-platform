# Responsibility: Whether the layers asked and the wall cell go together on the hex core, worked out from the plan before anything is built: the last layer against the first cell outside it, with what would close a step between them - Opus reads it and chooses.
# Boundaries: arithmetic on a plan; it changes nothing and measures nothing (the built step is cfd.layer_top_jump, routes/hexcore.py).
# Collaborates with: engineer/routes/hexcore.py and hexcore_internal.py (the plan child writes it, HexCore.before reads it), engineer/session.py (a build is not started until Opus has chosen).
from __future__ import annotations

import math
from typing import Any

#: the first cell over the layers against the last layer: at most the step between two sizes of cube, the largest step
#: anywhere else in the mesh
LAYER_TOP_AIM_JUMP = 2.0
#: how the words to Opus begin (a build that was not started, not one that failed)
ASK = "not started: "


def _stack(name: str, n: int, first: float, g: float, wall: float) -> dict[str, Any]:
    from meshpipeline.engines.bodyfit.hexcore import FIRST_CELL_PER_SIZE
    cell = FIRST_CELL_PER_SIZE * wall
    last = first * g ** (n - 1)
    mm = lambda v: float(f"{v * 1e3:.4g}")      # noqa: E731
    row: dict[str, Any] = {"on": name, "layers": n, "growth": round(g, 4), "first_layer_mm": mm(first),
                           "last_layer_mm": mm(last), "wall_cell_mm": mm(wall), "first_cell_outside_mm": mm(cell),
                           "step": round(cell / last, 2)}
    aim = LAYER_TOP_AIM_JUMP
    if first > cell * aim:
        row["choose"] = [f"a first layer of at most {mm(cell * aim):g} mm (a lower y+)",
                         f"wall cells of at least {mm(first / aim / FIRST_CELL_PER_SIZE):g} mm"]
        row["says"] = (f"the first layer asked ({mm(first):g} mm) is {first / cell:.3g} times as tall as the first cell outside "
                       f"the layers on {mm(wall):g} mm wall cells (about {mm(cell):g} mm)")
    elif cell > last * aim:
        need = cell / aim
        ways = []
        if g > 1.0001:
            k = 1 + math.ceil(math.log(need / first) / math.log(g) - 1e-9)
            ways.append(f"{k} layers growing {g:g} (last {mm(first * g ** (k - 1)):g} mm)")
        if n > 1:
            ways.append(f"{n} layers growing {(need / first) ** (1.0 / (n - 1)):.3g}")
        ways.append(f"wall cells of {mm(last * aim / FIRST_CELL_PER_SIZE):.3g} mm (many more cells)")
        ways.append(f"a first layer of {mm(need / g ** (n - 1)):.3g} mm (a higher y+)")
        row["choose"] = ways
        row["says"] = (f"the last of the {n} layers is {mm(last):g} mm and the first cell outside them about {mm(cell):g} mm on "
                       f"{mm(wall):g} mm wall cells: a step of {cell / last:.3g} times, where {aim:g} is smooth")
    elif last > cell:
        row["note"] = (f"the last layer planned ({mm(last):g} mm) is taller than the first cell outside (about {mm(cell):g} mm): the "
                       "first layer is built as asked and the layers grow more slowly, so the last is no taller than that cell")
    return row


def of(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per stack of the plan (the whole wall's, or each group of faces' and the rest's), each with its numbers;
    the ones that do not go together with the wall cell carry `says` and `choose`."""
    wall = float(plan.get("wall_m") or 0.0)
    if wall <= 0:
        return []
    g0, f0 = float(plan.get("layer_growth") or 1.2), float(plan.get("first_m") or 0.0)
    if plan.get("layer_groups"):
        asks = [(", ".join(str(f) for f in g.get("faces") or []), int(g.get("count") or 0), float(g.get("first_m") or f0),
                 float(g.get("growth") or g0)) for g in plan["layer_groups"]]
        asks.append(("the rest of the wall", int(plan.get("layers_rest") or 0), float(plan.get("layers_rest_first_m") or f0),
                     float(plan.get("layers_rest_growth") or g0)))
    else:
        asks = [("the whole wall", int(plan.get("layers") or 0), f0, g0)]
    return [_stack(name, n, first, max(g, 1.0), wall) for name, n, first, g in asks if n > 0 and first > 0]


def ask(rows: list[dict[str, Any]]) -> str:
    """What Opus is asked before the build, "" when every stack goes together with the wall cell."""
    bad = [r for r in rows if r.get("says")]
    if not bad:
        return ""
    return (ASK + "the layers and the wall size do not go together. " + ". ".join(
        f"On {r['on']}: {r['says']}. What closes it: {'; or '.join(r['choose'])}" for r in bad)
        + ". Choose from what the user asked for and what the flow needs, set it and build; or build with even_so (why) to "
          "keep it as set, and tell the user about the step")


__all__ = ["ASK", "LAYER_TOP_AIM_JUMP", "ask", "of"]
