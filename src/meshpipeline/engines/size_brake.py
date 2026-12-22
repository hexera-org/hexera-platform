# Responsibility: Stop a native mesher (snappyHexMesh, cartesianMesh) whose mesh is going to come out far bigger than its plan,
# as soon as its own log says so - after castellation, and before the layer stage spends hours on it.
# Owns: the size brake's margin, reading snappy's cell counts as they are printed, and the verdict.
# Boundaries: reads the run's log only; the run is stopped by sandbox/safe_exec (the `watch` hook) and
# re-planned smaller by the snappy driver (engines/snappy/drivers, planner.coarsen_after_timeout) or the cfMesh builder.
"""A DETERMINISTIC SIZE BRAKE, NOT A CLOCK (Areen, 25 Oct).

The old 2,400 s cap was quietly acting as a size brake: on the two propeller-rig plates the lab plan
asked for 2M cells, the first pass was cut by the clock and re-planned smaller (1.8M / 2.8M). With
the clock gone (contracts/native_time) the full first pass ran to 7.1M and 13.0M cells - the layer
stage alone added 10M on A2's 2.2M wall faces. snappyHexMesh prints its own counts as it goes, and
they are the same on every run of the same case:

  "Refined mesh : cells:N"            - the castellated mesh, when castellation ends
  "Ideal layer addition : cells:X"    - the mesh WITH every requested layer, printed after snapping
                                        and BEFORE the layer stage runs (the final count is within a
                                        few percent of it: 0.92-1.00 of it on 70 lab runs)

The brake reads them. When the castellated count passes SIZE_BRAKE_MARGIN times the case's own cell
budget (its plan's, PLAN_CELLS_FILE), or the with-layers count passes SIZE_BRAKE_LAYER_MARGIN times
it, the run is stopped there and the driver re-plans the pass with a smaller budget.

THE MARGIN, FROM DATA: on 71 finished external and internal lab runs (plan = maxGlobalCells), the
castellated count read 0.03-0.83x the plan at the 95th percentile (one 1.62x), and the ideal-with-
layers count 0.04-1.18x - with nothing between 1.18x and 3.2x (hx_shell_side 3.29x, then the plates
at 3.5x and 6.5x). 1.5x sits in that gap for the castellated count.

THE WITH-LAYERS COUNT GETS 2.0x: it is what snappy WOULD make if every layer went on everywhere, and
on a thin plate it is well above what comes out. A2.SPlate's pass at a 1M castellation budget read
3,403,690 cells with layers - 1.70x its 2M plan - and finished production-grade at 2,776,512 (1.39x,
0.82 of the estimate; main, lab 25 Oct). At 1.5x the brake stopped that good pass and cut the plate
to 0.54M (lab, cfdtime-brake3). 2.0x keeps it, and still stops every run that was really running
away (hx_shell_side 3.29x, the plates' first passes at 3.5x and 6.5x).

External bodies only, for now: the internal path's budget is raised by its own gap and thin-feature
boxes after the plan, and two internal vessels read 2.3-2.7x their lab plan while staying inside the
cell limit; they keep meshing as before until the internal budget is measured the same way."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

#: How far over its own cell budget a run's castellated mesh may come before it is stopped and re-planned.
SIZE_BRAKE_MARGIN = 1.5
#: The same for snappy's with-layers estimate, which reads above what the layer stage really adds
#: (A2.SPlate: estimate 1.70x the plan, finished mesh 1.39x) - see the module docstring.
SIZE_BRAKE_LAYER_MARGIN = 2.0

_REFINED = re.compile(r"(?m)^\s*Refined mesh\s*:\s*cells:\s*([0-9.eE+]+)")
_IDEAL = re.compile(r"(?m)^\s*Ideal layer addition\s*:\s*cells:\s*([0-9.eE+]+)")
#: snappyHexMesh's two counts, in the order it prints them, each with its own margin (None: the
#: brake's own)
SNAPPY_COUNTS = (("castellated", _REFINED, None), ("with layers", _IDEAL, SIZE_BRAKE_LAYER_MARGIN))
#: cartesianMesh's: the mesh it builds from its octree, printed as "<N> cells" before it maps the
#: surface, adds layers and optimises (cfMesh, engines/cfmesh/native)
CFMESH_COUNTS = (("from the octree", re.compile(r"(?m)^\s*(\d+) cells\s*$"), None),)
_MAX_GLOBAL = re.compile(r"maxGlobalCells\s+(\d+)")


#: The workspace fact a snappy case records its PLAN's cell budget in (the finished mesh's, layers
#: and all) - which can be above the castellation budget written as maxGlobalCells, when the plan
#: left room for the layers (snappy_runner.castellation_budget).
PLAN_CELLS_FILE = "system/plan_cells.json"


#: blockMesh's blocks: `hex (<8 vertices>) (<nx> <ny> <nz>)`
_HEX_BLOCK = re.compile(r"hex\s*\([^)]*\)\s*\(\s*(\d+)\s+(\d+)\s+(\d+)\s*\)")


def background_cells(workspace) -> int:
    """The cells the case's background mesh starts from: every blockMesh block's nx*ny*nz in its
    system/blockMeshDict (0 when it cannot be read). snappyHexMesh only ever refines and removes
    from this mesh, and no castellation budget changes it."""
    try:
        text = (Path(workspace) / "system" / "blockMeshDict").read_text(errors="replace")
    except OSError:
        return 0
    return sum(int(a) * int(b) * int(c) for a, b, c in _HEX_BLOCK.findall(text))


# RUN-8: The rule behind the brake: it measures what the case was priced at, and never stops a run its
# re-plan cannot make smaller (cfMesh: release_band).


def case_budget(workspace) -> int | None:
    """The cell budget the brake measures a case against: its plan's (PLAN_CELLS_FILE), else
    maxGlobalCells in its snappyHexMeshDict; None when neither can be read. Never the castellation
    budget alone: on a large thin plate the layers are about 3.5 times the castellated cells whatever
    its size, so measured against the castellation budget the brake would trip on every pass and
    shrink the mesh until the body was lost (lab, 25 Oct: A1/A2 down to 0.39M cells, no body).

    NEVER BELOW THE BACKGROUND MESH (background_cells): the brake answers a mesh REFINED far past its
    plan, and re-plans the castellation budget smaller - which cannot shrink the background the case
    starts from. A plan whose budget is under its own background (a 40,000-cell plan on a 138,240-cell
    blockMesh: release validation's native snappy pass, 26 Oct) read "3.3 times its budget" before any
    refinement, was stopped and could only be stopped again on every re-plan. And whether it was
    stopped at all depended on timing - the watch looks every 10 s, so a fast run on 4 ranks finished
    first and passed while the same case on 8 oversubscribed ranks was stopped - a size brake must
    give the same answer on every machine.

    THE CELLS THE CASE WAS PRICED AT (RUN-8): the plan's record carries the cells the gap boxes
    between an external body's parts raised snappy's ceiling by (snappy_runner.render_snappy_case)."""
    import json
    budget: int | None = None
    try:
        rec = json.loads((Path(workspace) / PLAN_CELLS_FILE).read_text()) or {}
        v = int(rec.get("plan_cells") or 0)
        if v > 0:
            budget = v
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if budget is None:
        try:
            m = _MAX_GLOBAL.search((Path(workspace) / "system" / "snappyHexMeshDict").read_text(errors="replace"))
        except OSError:
            return None
        if not m:
            return None
        budget = int(m.group(1))
    return max(budget, background_cells(workspace))


#: castellation's end in snappyHexMesh's log, after the castellated mesh is written ("Mesh refined in = N s.";
#: each refinement iteration prints "Refined mesh in = ..." instead)
_CAST_END = re.compile(r"(?m)^\s*Mesh refined in\s*=")
#: one patch of a polyMesh/boundary file: its name, type, face count and first face
_BOUNDARY_PATCH = re.compile(r"(?s)\n\s*\"?([^\s{}\"]+)\"?\s*\{\s*type\s+(\w+);.*?nFaces\s+(\d+);.*?startFace\s+(\d+);")
#: the per-patch layer counts of a snappyHexMeshDict (addLayersControls' layers block)
_LAYERS_ENTRY = re.compile(r"\"?([^\s{}\";]+)\"?\s*\{\s*nSurfaceLayers\s+(\d+)\s*;")
#: the stage name of a with-layers count read off the castellated mesh's own wall (RUN-12)
CASTELLATED_WALL = "castellated wall"


def layer_counts_of(workspace) -> dict[str, int]:
    """{patch name or pattern: layers} from the case's snappyHexMeshDict ({} when it has none)."""
    try:
        text = (Path(workspace) / "system" / "snappyHexMeshDict").read_text(errors="replace")
    except OSError:
        return {}
    block = text.split("addLayersControls", 1)[-1] if "addLayersControls" in text else ""
    return {name: int(n) for name, n in _LAYERS_ENTRY.findall(block) if int(n) > 0}


def castellated_layer_cells(case_dir, layers: dict[str, int]) -> tuple[int, int] | None:
    """(the wall faces that take layers, the cells those layers add) on the castellated mesh snappyHexMesh wrote to
    the case: its first time when each stage has a time of its own (engines/snappy/stages), else constant - in every
    rank's folder, or the case's own on one rank. None when no boundary file is there or no patch takes layers.
    A FACE HERE IS A CELL ON THE WALL: snapping makes one face of all the stair faces a cell has on the wall, and the
    layers stand on that one (a wing: 228,080 cut faces, 152,766 snapped). The cut faces count where the cells cannot
    be read."""
    from meshpipeline.engines.cfd_cell_measures import owners
    root = Path(case_dir)
    files = next((f for f in (sorted(root.glob(f"{rank}{when}/polyMesh/boundary")) for when in ("1", "constant")
                              for rank in ("processor*/", "")) if f), [])
    faces = cells = 0
    read = False
    for f in files:
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        read, own = True, owners(f.parent)
        for name, kind, n, first in _BOUNDARY_PATCH.findall(text):
            if kind.startswith("processor"):
                continue
            k = next((v for pat, v in layers.items() if pat == name or _matches(pat, name)), 0)
            if k:
                of = own[int(first):int(first) + int(n)] if own is not None else ()
                on = len(np.unique(of)) if len(of) == int(n) else int(n)
                faces += on
                cells += on * int(k)
    return (faces, cells) if read and faces else None


def _matches(pattern: str, name: str) -> bool:
    try:
        return re.fullmatch(pattern, name) is not None
    except re.error:
        return False


class SizeBrake:
    """A `watch` for sandbox/safe_exec.run_guarded: called while snappyHexMesh runs, it reads the new
    part of its log and returns a reason (and keeps `tripped`) once a printed count passes the
    margin. Reads only what was appended since the last call, so a long log costs nothing.

    AT CASTELLATION'S END (RUN-12), given `case_dir` and the case's `layers`: the castellated mesh is on disk, so its
    wall's faces say what the layers will add - the with-layers count snappy prints only after snapping. A pass
    that will be thrown away stops before it snaps (RM5's first pass: 21 of its 44 minutes were castellation, then
    14 snapping a mesh the brake stopped)."""

    def __init__(self, log_path, budget: int, *, margin: float = SIZE_BRAKE_MARGIN,
                 counts=SNAPPY_COUNTS, case_dir=None, layers: dict[str, int] | None = None,
                 release: tuple[int, int] | None = None) -> None:
        self.log_path, self.budget, self.margin = Path(log_path), int(budget), float(margin)
        self.counts = tuple(counts)
        self.case_dir = Path(case_dir) if case_dir is not None else None
        self.layers = dict(layers or {})
        self._offset, self._carry = 0, ""
        self.tripped: dict | None = None
        #: ENG-tmp7 (release_band): a count inside this band is not stopped - the case came out this size again
        self.release = release
        self.released: dict | None = None
        #: every count read so far, by stage (the last of each): a stop on the with-layers count
        #: carries the castellated count beside it
        self.seen: dict[str, int] = {}

    def _new_text(self) -> str:
        try:
            with self.log_path.open("rb") as fh:
                fh.seek(self._offset)
                data = fh.read()
                self._offset += len(data)
        except OSError:
            return ""
        text = self._carry + data.decode("utf-8", errors="replace")
        cut = text.rfind("\n")
        self._carry = text[cut + 1:] if cut >= 0 else text
        return text[:cut + 1] if cut >= 0 else ""

    def __call__(self) -> str | None:
        if self.tripped is not None or self.budget <= 0:
            return None
        text = self._new_text()
        for stage, rx, own in self.counts:
            margin = max(self.margin, own) if own else self.margin
            for raw in rx.findall(text):
                cells = int(float(raw))
                self.seen[stage] = cells
                if cells > margin * self.budget and self.release and self.release[0] <= cells <= self.release[1]:
                    # ENG-tmp7: the same case size again after a stop - built, and its size said
                    self.released = {"stage": stage, "cells": cells, "budget": self.budget, "rule": RELEASE_RULE,
                                     "ratio": round(cells / self.budget, 2) if self.budget else None}
                    continue
                if cells > margin * self.budget:
                    self.tripped = {"stage": stage, "cells": cells, "budget": self.budget,
                                    "margin": margin, "ratio": round(cells / self.budget, 2),
                                    **({"castellated": self.seen["castellated"]}
                                       if stage != "castellated" and "castellated" in self.seen else {})}
                    return (f"the mesh {stage} reads {cells:,} cells, {cells / self.budget:.1f} times its "
                            f"budget of {self.budget:,}")
        if self.case_dir is not None and self.layers and "castellated" in self.seen and _CAST_END.search(text):
            got = castellated_layer_cells(self.case_dir, self.layers)
            if got is not None:
                faces, added = got
                cells = self.seen["castellated"] + added
                self.seen[CASTELLATED_WALL] = cells
                margin = max(self.margin, SIZE_BRAKE_LAYER_MARGIN)
                if cells > margin * self.budget:
                    # read as the with-layers count, from the castellated wall
                    self.tripped = {"stage": "with layers", "source": CASTELLATED_WALL, "cells": cells,
                                    "budget": self.budget, "margin": margin, "ratio": round(cells / self.budget, 2),
                                    "castellated": self.seen["castellated"], "wall_faces": faces}
                    return (f"the mesh with layers comes to {cells:,} cells on its castellated wall ({faces:,} "
                            f"faces), {cells / self.budget:.1f} times its budget of {self.budget:,} - stopped "
                            "before snapping")
        return None


#: ENG-tmp7: RUN-8 FOR A MESHER RE-PLANNED BY A MODEL. The brake stops a run so a smaller case can be meshed; when the
#: re-planned case comes out about as big as the one stopped (at least RELEASE_SHARE of the smallest count stopped
#: before), its settings cannot make it smaller - the part sets its size (thin parts, the wall layer's cell) - and
#: stopping it again can only end the run with nothing. It is built then, while it fits what one job builds, and its
#: size is said beside it. On 4 Dec cfMesh's octree read 4,476,598 then 4,476,553 cells on a 1.3 M plan, then 1.40 M,
#: 1.83 M and 5.09 M on smaller plans: stopped ten times, no mesh.
RELEASE_RULE = "ENG-tmp7"
RELEASE_SHARE = 0.8
TRIPS_FILE = "system/size_brake_trips.json"


def note_trip(workspace, tripped: dict | None) -> None:
    """Keep a stopped run's count beside the case (TRIPS_FILE), for the next run of it (release_band). Never raises."""
    import json
    if not isinstance(tripped, dict) or not tripped.get("cells"):
        return
    p = Path(workspace) / TRIPS_FILE
    try:
        rows = json.loads(p.read_text()) if p.exists() else []
        rows = rows if isinstance(rows, list) else []
        rows.append({k: tripped.get(k) for k in ("stage", "cells", "budget", "ratio")})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rows[-20:]))
    except (OSError, ValueError, TypeError):
        pass


def release_band(workspace, ceiling: int) -> tuple[int, int] | None:
    """The counts the brake lets through for this case (ENG-tmp7): from RELEASE_SHARE of the smallest count an earlier
    run of it was stopped at, up to `ceiling` (what one job builds); None before any stop."""
    import json
    try:
        rows = json.loads((Path(workspace) / TRIPS_FILE).read_text())
        counts = [int(r.get("cells") or 0) for r in rows if isinstance(r, dict)]
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    counts = [c for c in counts if c > 0]
    if not counts or int(ceiling) <= 0:
        return None
    low = int(RELEASE_SHARE * min(counts))
    return (low, int(ceiling)) if low <= int(ceiling) else None


__all__ = ["CASTELLATED_WALL", "castellated_layer_cells", "layer_counts_of", "PLAN_CELLS_FILE",
           "CFMESH_COUNTS", "RELEASE_RULE", "RELEASE_SHARE", "TRIPS_FILE",
           "note_trip", "release_band",
           "SIZE_BRAKE_MARGIN", "SIZE_BRAKE_LAYER_MARGIN", "SNAPPY_COUNTS",
           "SizeBrake", "background_cells", "case_budget"]
