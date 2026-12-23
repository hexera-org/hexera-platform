# Responsibility: THE COUNT ASKED SETS THE SIZES on the hex core: the plan's wall cell from the count, the count the wall and the hexahedra are headed for and the mesh comes to, and the build started over at another wall cell while that helps.
# Owns: the count's part of the plan (KEY in the spec), its record on the run's report, what an earlier build of the run measured.
# Boundaries: numbers only. What a plan's sizes cost in cells is engineer/routes/hexcore.hexcore_estimate's; the band and the tries are engines/count_aim's; the runner starts the build over.
# Collaborates with: engines/bodyfit/runner.py and internal_run.py (start, check, filled, set_again), engineer/routes/hexcore.py and hexcore_internal.py (the plan's part), engines/count_aim.py.
"""  1. The plan's wall cell is the one its estimate says makes the count.
  2. Round a body, once the wall and the hexahedra are made - well before the fill takes its minutes - the count they are
     headed for is read: the layers' prisms and the hexahedra are there to count, and the tetrahedra between them follow the
     two surfaces they join, about TETS_PER_TRIANGLE for each triangle of the wall and of the hexahedra's outside.
  3. Once the mesh is made its cells are counted.
  4. Outside the band at 2 or 3, the wall cell is set again from that count and the build starts over, as long as each try
     at least halves the miss (count_aim.again). A build that goes on from another one's stop keeps its sizes.
  5. A later build of the run starts from what this one came to.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from meshpipeline.engines import count_aim as CA

#: the count in the plan, and in the run's report
KEY = "count"
#: tetrahedra between the layers and the hexahedra for each triangle they stand on (wall and hexahedra's outside): v2412
#: lab, 22 Dec, 1.8 to 2.7 on six builds of a wing, a can and a fan at 3 and 8 million cells, up to 3.6 with 8 layers.
#: It only saves a fill that would miss; the mesh itself is counted after (filled), and that sets it right (FILL)
TETS_PER_TRIANGLE = 2.6
#: what a build came to over what it was headed for, from the run's own builds
FILL = "built_over_headed"
#: the plan's own estimate at sizes round the one it was given: what the mesh machine sets the wall cell again by
SPREAD = tuple(2.0 ** (k / 2.0) for k in range(-4, 5))


class SizesAgain(Exception):
    """The build is headed for another count: it starts over at `wall_m`."""

    def __init__(self, count: dict[str, Any], wall_m: float):
        super().__init__(f"started over with wall cells of {wall_m * 1e3:.3g} mm")
        self.count, self.wall_m = count, wall_m


def curve(cells_at: Callable[[float], float], wall_m: float, coarsest_m: float) -> list[list[float]]:
    """[[wall cell, cells]] of the plan's estimate round `wall_m`, finest first."""
    return [[h, float(cells_at(h))] for h in dict.fromkeys(min(wall_m * k, max(coarsest_m, wall_m)) for k in SPREAD)]


def on_curve(points: Sequence[Sequence[float]], wall_m: float) -> float:
    """The estimate at `wall_m`: straight between the points in logarithms, and on past the ends at the end's own slope."""
    xy = [(math.log(h), math.log(max(n, 1.0))) for h, n in points]
    x = math.log(wall_m)
    if len(xy) < 2:
        return math.exp(xy[0][1] + CA.SLOPE * (x - xy[0][0]))
    i = min(max(sum(1 for p in xy if p[0] <= x) - 1, 0), len(xy) - 2)
    (x0, y0), (x1, y1) = xy[i], xy[i + 1]
    return math.exp(y0 + (y1 - y0) * (x - x0) / (x1 - x0))


def headed(spec: Mapping[str, Any], record: Mapping[str, Any]) -> int:
    """The cells the mesh comes to, once its wall and its hexahedra are made; 0 when they do not say."""
    core, parts = record.get("hexcore") or {}, spec.get("estimate_parts") or {}
    tris = int((record.get("surface") or {}).get("triangles") or 0)
    if not core.get("ok") or not tris or not parts.get("wall_triangles"):
        return 0
    layers = float(parts.get("prisms") or 0.0) / float(parts["wall_triangles"])     # (its mean: they may be on some faces only)
    tets = TETS_PER_TRIANGLE * (tris + int(core.get("join_triangles") or 0))
    return int(float((spec.get(KEY) or {}).get(FILL) or 1.0) * (tris * layers + int(core.get("cubes") or 0) + tets))


def start(spec: dict[str, Any], record: dict[str, Any]) -> None:
    """The count asked onto the run's record from its first step: the same dict as the plan's, kept up as it goes."""
    c = spec.get(KEY)
    if isinstance(c, dict) and c.get("asked"):
        c.update(wall_m=float(spec["wall_m"]), far_m=spec.get("far_m"))
        record[KEY] = c


def check(spec: dict[str, Any], record: Mapping[str, Any]) -> None:
    """The count the wall and the hexahedra are headed for; SizesAgain when another wall cell is worth starting over for."""
    if (spec.get(KEY) or {}).get("asked") and (n := headed(spec, record)):
        _look(spec, n, made=False)


def filled(spec: dict[str, Any], ws: str | Path) -> None:
    """The cells of the mesh just made in `ws`, before its checks; SizesAgain as `check`."""
    from meshpipeline.engines.cfd_cell_measures import counts_of
    if not (spec.get(KEY) or {}).get("asked"):
        return
    n = counts_of(Path(ws) / "constant" / "polyMesh") or {}
    if n.get("cells") and not n.get("estimated"):
        _look(spec, int(n["cells"]), made=True)


def _look(spec: dict[str, Any], cells: int, *, made: bool) -> None:
    from meshpipeline.engines.bodyfit import spot_fill as SF
    c, wall = spec[KEY], float(spec["wall_m"])
    tries = c.setdefault("tries", [])
    if made and tries and not tries[-1].get("made"):
        # what the fill came to over what was headed for: this try's and, of the ones never filled, theirs
        k = cells / tries[-1]["cells"]
        c[FILL] = float(c.get(FILL) or 1.0) * k
        for t in tries:
            t["cells"] = t["cells"] if t.get("made") else int(t["cells"] * k)
        tries[-1].update(cells=cells, made=True)
    else:
        tries.append({"wall_m": wall, "cells": cells, **({"made": True} if made else {})})
    c.update(headed=cells, estimated_cells=cells)
    if c.get("hold") or spec.get(SF.RESUME) or not c.get("curve") \
            or not CA.again([t["cells"] for t in tries], c["asked"], c.get("quote") or ""):
        return
    ratio = cells / on_curve(c["curve"], wall)
    new, _n = CA.solve(lambda h: ratio * on_curve(c["curve"], h), c["asked"], wall, coarsest=float(c.get("coarsest_m") or math.inf))
    if abs(math.log(new / wall)) > CA.band(c.get("quote") or "") / abs(CA.SLOPE) / 2.0:     # (else the wall is at its end)
        raise SizesAgain(c, new)


def set_again(spec: dict[str, Any], again: SizesAgain) -> dict[str, Any]:
    """The plan at the wall cell the count was set again to: every size of an inside goes with it (its passages' sizes are
    in its size file: internal_plan.scaled)."""
    from meshpipeline.engines.bodyfit import plan as P
    wall, k = again.wall_m, again.wall_m / float(spec["wall_m"])
    if spec.get("flow") == "internal":
        keys = [x for x in ("far_m", "max_m", "h_max_m", "h_narrow_m", "min_m") if not (x == "min_m" and spec.get("min_typed"))]
        spec.update({x: float(spec[x]) * k for x in keys if spec.get(x)})
        again.count["scale"] = float(again.count.get("scale") or 1.0) * k
        if spec.get("layer_treatment") == "ours":        # (the stack nobody set stands on the wall cell)
            lay = P.layer_plan(wall)
            spec.update(layers=int(lay["layers"]), first_m=float(lay["first_m"]), layer_growth=float(lay["growth"]))
    else:
        spec.update(far_m=max(float(spec.get("far_m") or 0.0), wall), min_m=min(float(spec.get("min_m") or wall), wall),
                    edge_triangles=P.edge_triangles(float(spec.get("edge_m") or 0.0), wall))
    spec.update(wall_m=wall, estimated_cells=int(again.count["asked"]), **{KEY: again.count})
    return spec


def earlier(run_dir: str | Path, *, hold: bool = False) -> dict[str, Any]:
    """What the last build of this run with a count came to, for the next one's sizes: {"asked", "wall_m", "scale" (of an
    inside), "estimated" (the plan's own, there), "ratio" (built over it), FILL, "cells"}. `hold`: this build fixes a place
    in that one, whose sizes stand. {} for none."""
    found: list[tuple[float, dict[str, Any]]] = []
    for f in (Path(run_dir) / "builds").glob("*/native.json"):
        try:
            got = (json.loads(f.read_text(encoding="utf-8")).get("bodyfit") or {}).get(KEY) or {}
        except (OSError, ValueError, AttributeError):
            continue
        try:
            res = json.loads((f.parent / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            res = {}
        if not got.get("wall_m") or not got.get("curve"):
            continue
        est, cells = on_curve(got["curve"], float(got["wall_m"])), int(res.get("elements") or 0) if res.get("ok") else 0
        seen = float(cells or got.get("headed") or 0.0)      # (0: it stopped before anything could be counted)
        found.append((f.stat().st_mtime, {
            "asked": got["asked"], "wall_m": got["wall_m"], "scale": got.get("scale"), "estimated": est, "cells": cells,
            "ratio": seen / est if seen else float(got.get("ratio") or 1.0),
            FILL: float(got.get(FILL) or 1.0) * (cells / float(got["headed"]) if cells and got.get("headed") else 1.0)}))
    return {**max(found, key=lambda x: x[0])[1], **({"hold": True} if hold else {})} if found else {}


def keeps(known: Mapping[str, Any], asked: int, quote: str = "") -> bool:
    """Whether the earlier build's sizes are this one's: it fixes a place in that one, or that one met this very count."""
    return int(known.get("asked") or 0) == int(asked) and (
        bool(known.get("hold")) or CA.met(float(known.get("cells") or 0), asked, quote))


def too_far(est: float, asked: int, quote: str = "", *, sure: bool) -> bool:
    """Whether a plan is too far from the count to be worth building: past the band by what is known, past twice the band
    by the plan's own estimate alone."""
    return not CA.met(est, asked, quote) and CA.off(est, asked) > CA.off(1.0 + CA.band(quote), 1.0) * (1.0 if sure else 2.0)


def words(count: Mapping[str, Any], wall_m: float) -> str:
    """How the count was turned into a size, for its row."""
    tries = [f"{int(t['cells']):,}{'' if t.get('made') else ' (headed for)'} at {CA.mm(float(t['wall_m']) * 1e3)} mm"
             for t in count.get("tries") or []]
    return (f"wall cells of {CA.mm(wall_m * 1e3)} mm, the size this count comes to here"
            + (f"; the cells it came to while the sizes were set: {', '.join(tries)}" if len(tries) > 1 else ""))


__all__ = ["FILL", "KEY", "SizesAgain", "check", "curve", "earlier", "filled", "headed", "keeps", "on_curve", "set_again", "start",
           "too_far", "words"]
