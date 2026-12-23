# Responsibility: Bring the cells cfMesh builds to the number the plan asked for, read off the mesher's own first count,
# and say plainly, with both numbers, when the built mesh still lands outside the band around the plan.
# Owns: the prediction of the finished count from the octree's cells and the wall faces, the one rescale of the cell
# sizes that brings it to the plan, the watch that reads it while the mesher runs, and the sentence a miss is told in.
# Boundaries: reads the mesher's log and the case's meshDict; rewrites only the meshDict's cell sizes (through
# native.finer_mesh_dict). It never runs a tool: engines/cfmesh/native stops the mesher and runs it again.
"""THE PLAN'S CELLS ARE THE CELLS BUILT (PLAN-cfd-11).

cfMesh never builds the count the run plan priced: the plan's own estimate of the octree is a pricing figure, and
cfMesh splits its one wall layer only when two or more are asked (fewer: "boundary layers disabled for this patch"). On the lab's parts of 4 Dec 2026 the notchback was
planned at 4.09 M cells and built 2.24 M (0.55 of plan), the elbow 0.30 M for 0.36 M. The finished count is fixed early,
though, and is read off the mesher's own log long before its slow steps: the cells it makes from its octree
("1636863 cells") and the wall faces it then finds ("Found 596974 boundary faces") give

    built = octree cells + wall faces x (1 + layers)        (layers = 0 when fewer than 2 were asked: not split)

    part              octree   wall faces  layers   predicted    built
    notchback          1.64 M     0.593 M    1 (0)     2.23 M    2.24 M
    car with wheels    2.10 M     0.790 M    3         5.26 M    5.24 M
    silencer           163 k      30.1 k     8         434 k     409 k
    pipe                85 k      20.9 k     1 (0)     106 k     107 k

So when the prediction lands outside the band around the plan (mesh_requirements.COUNT_BAND), the mesher is stopped
there (a few per cent of its run), every cell size is scaled by (predicted / planned) ^ (1 / SIZE_EXPONENT) - an
external flow's cells sit on its walls and in its wake, a count that goes with the size squared - and it runs ONCE more.
Only an external flow whose sizes nobody set is driven to the mesher's own plan: a size the user typed, or one the
engineer (Opus) set in its build (sizes_given), is applied as set, and an internal flow's sizes are held by its passages
(a finer gap is a measured need, not a count).

A COUNT ASKED (count_set) SETS THE SIZES, outside and inside: every size nobody set is scaled to it, the ones the user or
Opus set are kept, and the mesher starts again from its first count as long as each start at least halves the miss
(engines/count_aim). A drive that ran is told with the build (native._with_told), never silent. Whatever is built, a mesh outside
the band says so with both numbers - never a silent miss.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from meshpipeline.engines import count_aim as CA

#: PLAN-cfd-11: cfMesh is driven to the plan's cells (one rescale), and a built count outside the band is told.
COUNT_RULE = "PLAN-cfd-11"
#: How the count of an external flow goes with the cell size: cells ~ size ^ -SIZE_EXPONENT.
SIZE_EXPONENT = 2.0
#: The most one rescale moves the sizes (a factor outside this is a plan the octree cannot read right).
FACTOR_MIN, FACTOR_MAX = 0.5, 2.0
#: cfMesh splits its one wall layer only when at least this many are asked.
CFMESH_MIN_LAYERS = 2

_OCTREE_CELLS = re.compile(r"^(\d+) cells\s*$", re.M)
_WALL_FACES = re.compile(r"^Found (\d+) boundary faces", re.M)
_N_LAYERS = re.compile(r"\bnLayers\s+(\d+)\s*;")


def band() -> float:
    from meshpipeline.engines.mesh_requirements import COUNT_BAND
    return float(COUNT_BAND)


def layers_built(meshdict_text: str) -> int:
    """The layers cfMesh splits its wall layer into for the case's meshDict: its largest nLayers, 0 below CFMESH_MIN_LAYERS."""
    got = [int(m.group(1)) for m in _N_LAYERS.finditer(str(meshdict_text or ""))]
    n = max(got) if got else 0
    return n if n >= CFMESH_MIN_LAYERS else 0


def predict(log_text: str, meshdict_text: str) -> dict | None:
    """{"octree", "wall_faces", "layers", "predicted"} once the mesher has printed its octree's cells and the wall faces
    after them; None before."""
    text = str(log_text or "")
    m = _OCTREE_CELLS.search(text)
    if not m:
        return None
    w = _WALL_FACES.search(text, m.end())
    if not w:
        return None
    octree, faces = int(m.group(1)), int(w.group(1))
    layers = layers_built(meshdict_text)
    return {"octree": octree, "wall_faces": faces, "layers": layers, "predicted": octree + faces * (1 + layers)}


def outside(cells: float | None, plan: float | None) -> bool:
    """Whether `cells` lies outside the band around `plan`."""
    if not cells or not plan or plan <= 0:
        return False
    return abs(float(cells) / float(plan) - 1.0) > band()


def factor(predicted: float, plan: float) -> float:
    """The scale on every cell size that brings `predicted` cells to `plan`."""
    f = (float(predicted) / float(plan)) ** (1.0 / SIZE_EXPONENT)
    return max(FACTOR_MIN, min(FACTOR_MAX, f))


def drivable(workspace) -> bool:
    """Whether this case's count may be driven: an external flow, one case (no further passages), 3D, not a wrapped skin,
    no size the user typed (typed_size) and no size the caller set in the case (sizes_given)."""
    ws = Path(workspace)
    from meshpipeline.cad.fluid_passages import PASSAGES_FILE
    from meshpipeline.engines.cfmesh.native import TWO_D_MARKER
    one_case = not any((ws / f).exists() for f in (TWO_D_MARKER, PASSAGES_FILE))
    if count_asked(ws)[0]:
        return one_case
    try:
        from meshpipeline.engines.workspace_facts import read_flow_topology
        if read_flow_topology(ws) != "external":
            return False
    except Exception:  # noqa: BLE001 - an unread flow is not driven
        return False
    return one_case and not typed_size(ws) and not sizes_given(ws)


#: The run plan's keys for a count asked: the count, the user's words with it, the names of the regions sized by the user
#: or Opus (their cells stay), and the mesher's own estimate of the case as it was first written.
ASKED, QUOTE, KEPT, OWN = "asked_cells", "asked_quote", "asked_keeps", "own_estimate"


def _plan(workspace) -> dict:
    from meshpipeline.engines.cfmesh.cfmesh_runner import RUN_PLAN_FILE
    try:
        plan = json.loads((Path(workspace) / RUN_PLAN_FILE).read_text())
    except (OSError, ValueError):
        return {}
    return plan if isinstance(plan, dict) else {}


def count_asked(workspace) -> tuple[int, str, list[str]]:
    """(the count this case is driven to, 0 for none; the user's words with it; the regions whose cells stay)."""
    p = _plan(workspace)
    return int(p.get(ASKED) or 0), str(p.get(QUOTE) or ""), [str(n) for n in p.get(KEPT) or []]


def region_cells(features: list[dict]) -> float:
    """The cells the regions sized by the user or Opus come to by themselves, each filled at its own size."""
    import math

    def volume(f: dict) -> float:
        if f.get("type") == "box":
            return float(f["lengthX"]) * float(f["lengthY"]) * float(f["lengthZ"])
        if f.get("type") == "sphere":
            return 4.0 / 3.0 * math.pi * float(f["radius"]) ** 3
        if f.get("type") == "cone":
            a, b = float(f["radius0"]), float(f["radius1"])
            return math.pi / 3.0 * math.dist(f["p0"], f["p1"]) * (a * a + a * b + b * b)
        return 0.0
    return sum(volume(f) / float(f["cellSize"]) ** 3 for f in features if f.get("cellSize"))


def count_set(workspace, asked: int, *, quote: str = "", regions: list[dict] | None = None) -> str:
    """The count on the case's run plan, its time and machine with it; '' or, when it cannot be built, why - before
    anything is meshed."""
    from meshpipeline.engines.cfmesh import cfmesh_runner as C
    ws, regions, asked = Path(workspace), list(regions or []), int(asked)
    fixed = region_cells(regions)
    if not CA.met(fixed, asked, quote) and fixed > asked * (1.0 + CA.band(quote)) ** 2:     # (a region may lie partly in the body)
        return (f"about {asked:,} cells were asked, and the {len(regions)} region(s) with a cell size of their own come to "
                f"about {int(fixed):,} by themselves. Ask for more cells, or give the regions a coarser size")
    seconds = asked / C.CELLS_PER_SECOND
    if not C.fits_one_run(seconds):
        most = int(C.run_ceiling_s() / C.RUN_CAP_HEADROOM * C.CELLS_PER_SECOND)
        return (f"about {asked:,} cells were asked, and one cfMesh run makes about {most:,} at most. Ask for that many or "
                "fewer, or build on another mesher")
    plan = _plan(ws)
    plan.update({OWN: plan.get("estimated_cells"), "estimated_cells": asked, "estimated_seconds": round(seconds, 1),
                 "run_cap_s": C.run_cap_for(seconds), "fits": True, ASKED: asked, QUOTE: quote,
                 KEPT: [str(f.get("name") or "") for f in regions]})
    (ws / C.RUN_PLAN_FILE).write_text(json.dumps(plan))
    C.machine_for_plan(ws, plan, user_cells=asked)
    return ""


#: The run plan's key for a case whose cell sizes the caller set (the engineer's wall cell or regions).
SIZES_GIVEN = "sizes_given"


def mark_sizes_given(workspace) -> None:
    """Record on the case's run plan (cfmesh_runner.RUN_PLAN_FILE) that its cell sizes were set by the caller, so the
    count drive leaves them as set. A case with no run plan is not driven anyway (nothing to drive to)."""
    from meshpipeline.engines.cfmesh.cfmesh_runner import RUN_PLAN_FILE
    path = Path(workspace) / RUN_PLAN_FILE
    try:
        plan = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    if isinstance(plan, dict):
        path.write_text(json.dumps({**plan, SIZES_GIVEN: True}))


def sizes_given(workspace) -> bool:
    """Whether the case's run plan says its cell sizes were set by the caller (mark_sizes_given)."""
    return bool(_plan(workspace).get(SIZES_GIVEN))


def driven_line(driven: dict | None, typed: bool = False) -> str:
    """The drive, told: 'The mesher's first count read about N cells against the M planned (asked for, when the user
    typed the count), so every cell size was scaled by f and it meshed once more.' - '' when no drive ran."""
    if not isinstance(driven, dict) or not driven.get("factor"):
        return ""
    from meshpipeline.engines.cfmesh.budgets import cells_words
    return (f"The mesher's first count read {cells_words(float(driven.get('predicted') or 0))} against the "
            f"{int(driven.get('planned') or 0):,} {'asked for' if typed else 'planned'}, so every cell size nobody had set "
            f"was scaled by {float(driven['factor']):.3g} and it started again.")


def typed_size(workspace) -> bool:
    """Whether the user typed a cell size anywhere (engines/mesh_requirements' reading beside the case: a size, or a size
    in a place). A reading that only carries flow conditions (a y+, a speed) or a count types none. An unreadable
    reading holds the sizes."""
    from meshpipeline.engines.mesh_requirements import FILE as REQUIREMENTS
    path = Path(workspace) / REQUIREMENTS
    if not path.exists():
        return False
    try:
        req = (json.loads(path.read_text(encoding="utf-8")) or {}).get("requirements") or {}
        sizes = req.get("sizes") or {}
        return any(v is not None for v in sizes.values()) or bool(req.get("local"))
    except (OSError, ValueError, AttributeError):
        return True


def typed_count(workspace) -> int | None:
    """The cell count the user typed as a target ("about 2 million cells": the reading's cells.target), else None.
    A typed count is the number to build: the run plan's own estimate is only a pricing figure (on the lab's wing of
    4 Dec 2026 the plan said "the cell budget is set to 2 million" and priced 4.77 M)."""
    from meshpipeline.engines.mesh_requirements import FILE as REQUIREMENTS
    path = Path(workspace) / REQUIREMENTS
    try:
        req = (json.loads(path.read_text(encoding="utf-8")) or {}).get("requirements") or {}
        target = (req.get("cells") or {}).get("target")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(target, bool) or not isinstance(target, (int, float)) or target <= 0:
        return None
    return int(target)


def goal(workspace, plan_cells: float | None) -> tuple[int | None, bool]:
    """(the count to drive to and tell against, whether it was asked for): the count asked, else the plan's cells."""
    typed = count_asked(workspace)[0] or typed_count(workspace)
    if typed:
        return typed, True
    return (int(plan_cells) if plan_cells else None), False


class CountWatch:
    """PLAN-cfd-11 as a run watch: once the mesher's log gives the finished count and it lands outside the band around
    the plan, it says stop and holds the prediction and the scale to run again with - once for the mesher's own plan, for a
    count `asked` as long as each start at least halves the miss (engines/count_aim.again)."""

    def __init__(self, log: Path, meshdict: Path, plan: float | None, *, asked: bool = False, quote: str = ""):
        self.log, self.meshdict, self.plan, self.asked, self.quote = Path(log), Path(meshdict), plan, asked, quote
        self.tripped: dict | None = None
        self.read: dict | None = None
        #: every start of the mesher: the scale on its sizes since the case was written, and the count it was headed for
        self.tries: list[dict] = []
        self.scale = 1.0

    def _off(self, cells: float) -> bool:
        if not self.asked:
            return len(self.tries) == 1 and outside(cells, self.plan)
        return CA.again([t["cells"] for t in self.tries], float(self.plan or 0), self.quote)

    def _factor(self, cells: float) -> float:
        """The scale to start again with: by how the count went with the size between the last two starts."""
        import math
        if not self.asked:
            return factor(cells, float(self.plan or 0))
        power = -CA.SLOPE
        if len(self.tries) > 1:
            a, b = self.tries[-2:]
            if a["cells"] != b["cells"] and a["scale"] != b["scale"]:
                power = min(3.0, max(1.0, -math.log(b["cells"] / a["cells"]) / math.log(b["scale"] / a["scale"])))
        return (cells / float(self.plan or 0)) ** (1.0 / power)

    def start_again(self) -> float:
        """The scale for the sizes as they stand now; the watch is ready for the next start."""
        f = float((self.tripped or {})["factor"])
        self.scale *= f
        self.tripped = self.read = None
        return f

    def record(self) -> dict:
        """The drive as it ended: the first count, the scale in all, every start."""
        first = self.tries[0]["cells"] if self.tries else 0
        return {"predicted": first, "planned": int(self.plan or 0), "factor": round(self.scale, 4), "rule": COUNT_RULE,
                "tries": list(self.tries)}

    def __call__(self) -> str | None:
        if self.tripped:
            return self.tripped["why"]
        if self.read is not None or not self.plan:
            return None
        try:
            got = predict(self.log.read_text(errors="replace"), self.meshdict.read_text(errors="replace"))
        except OSError:
            return None
        if got is None:
            return None
        self.read = got
        self.tries.append({"scale": round(self.scale, 5), "cells": int(got["predicted"])})
        if not self._off(got["predicted"]):
            return None
        f = self._factor(got["predicted"])
        self.tripped = {**got, "planned": int(self.plan), "factor": round(f, 4), "rule": COUNT_RULE,
                        "why": (f"the mesh would come out at about {got['predicted']:,} cells against the {int(self.plan):,} "
                                f"{'asked' if self.asked else 'planned'} - every cell size nobody set times {f:.3f}")}
        return self.tripped["why"]


def told_line(built: float, plan: float, typed: bool = False) -> str:
    """'This mesh has 2.2 million cells; the plan was 4.1 million (46% fewer).' ('you asked for about 2 million' when
    the user typed the count) - '' inside the band."""
    if not outside(built, plan):
        return ""
    from meshpipeline.engines.cfmesh.budgets import cells_words
    share = abs(float(built) / float(plan) - 1.0) * 100.0
    more = "more" if built > plan else "fewer"
    asked = "you asked for about" if typed else "the plan was"
    want = cells_words(plan).removeprefix("about ").removesuffix(" cells").replace(".0 million", " million")
    return (f"This mesh has {cells_words(built).removeprefix('about ')}; {asked} {want} ({share:.0f}% {more}).")


__all__ = ["CFMESH_MIN_LAYERS", "COUNT_RULE", "CountWatch", "FACTOR_MAX", "FACTOR_MIN", "SIZES_GIVEN", "SIZE_EXPONENT",
           "band", "count_asked", "count_set", "drivable", "driven_line", "factor", "goal", "layers_built",
           "mark_sizes_given", "outside", "predict", "region_cells", "sizes_given", "told_line", "typed_count"]
