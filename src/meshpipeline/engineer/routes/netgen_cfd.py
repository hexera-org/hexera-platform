# Responsibility: The engineer's Netgen route for flow through a part: each build planned by Netgen's own passage planner (engines/netgen/plan.plan_staged) with the engineer's commands as its inputs, run where Netgen and OpenFOAM are (the mesh image: Netgen, gmshToFoam, checkMesh, the layer census), and measured for the engineer as every polyMesh build is.
# Owns: the command-to-plan mapping for Netgen (a wall size, the layer stack, the cell count).
# Boundaries: no sizing rule of its own - what the engineer did not command is Netgen's plan from the staged passage (NG-1..NG-5). A command Netgen has no setting for comes back as not done, in plain words.
# Collaborates with: engineer/routes/passage_cfd.py (the build, the job, the measure), engines/netgen/plan.py, engines/netgen/runner.py (the native run), engines/netgen/staging.py (the staged fluid).
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from meshpipeline.engineer.routes.foam_cfd import _mm, _rows, _whole_wall
from meshpipeline.engineer.routes.passage_cfd import PassageCfd
from meshpipeline.engineer.surface_fix import NETGEN


class NetgenCfd(PassageCfd):
    """Netgen inside a part: tetrahedra sized from the local passage, prism layers on the wall, every opening a named
    patch (an OpenFOAM case)."""

    name = "netgen"
    makes = "Netgen: tetrahedra sized from each passage's own width, prism layers on the wall"
    staged_record = "netgen_staging.json"
    staged_dirs = ("_internal_stls",)
    skin = "fluid_boundary.stl"
    fixer = NETGEN

    def cell_mm(self, case: Path) -> float | None:
        from meshpipeline.engines.netgen import plan as P
        try:
            spec = json.loads((case / P.SPEC_FILE).read_text())
            return float(spec["h_narrow_m"]) * float(spec["edge_per_h"]) * 1e3
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def fix(self, run_dir, case, controls, got, applied, notes) -> None:
        """Opus's fix "cells": Netgen's own size points, brought down round the places (and one put at each of them)."""
        import numpy as np

        from meshpipeline.engineer.surface_fix import cells_where
        from meshpipeline.engines.netgen import plan as P
        f = case / P.SIZE_FILE
        for c in controls:
            if c.get("how") != "cells":
                continue
            where, size = cells_where(run_dir, c)
            rows = np.array([[float(v) for v in ln.split()] for ln in f.read_text().splitlines()[1:-1]]).reshape(-1, 4)
            h, near = size * 1e-3 / P.EDGE_PER_H, np.zeros(len(rows), dtype=bool)
            own: list[Any] = []         # (a point of its own in each place: its middle, and a box's corners)
            for w in where:
                if b := w.get("sphere"):
                    near |= np.linalg.norm(rows[:, :3] - np.array(b[:3]) * 1e-3, axis=1) <= b[3] * 1e-3
                    own.append(b[:3])
                else:
                    lo, hi = np.minimum(w["box"][:3], w["box"][3:]), np.maximum(w["box"][:3], w["box"][3:])
                    near |= ((rows[:, :3] >= lo * 1e-3) & (rows[:, :3] <= hi * 1e-3)).all(axis=1)
                    own += [(lo + hi) / 2, *(np.where(k, hi, lo) for k in np.ndindex(2, 2, 2))]
            rows[near, 3] = h
            rows = np.vstack([rows, [[*(float(v) * 1e-3 for v in p), h] for p in own]])
            f.write_text(f"{len(rows)}\n" + "".join(" ".join(f"{v:.10g}" for v in r) + "\n" for r in rows) + "0\n")
            spec = json.loads((case / P.SPEC_FILE).read_text())
            spec["min_edge"] = min(float(spec["min_edge"]), h * P.MIN_EDGE_SHARE)
            (case / P.SPEC_FILE).write_text(json.dumps(spec, indent=1, default=float))
            _rows(applied, c, True, f"cells of {size:.3g} mm at {len(where)} place(s), {int(near.sum())} of Netgen's own "
                                    "size points brought to it; the rest grades from there")
        super().fix(run_dir, case, controls, got, applied, notes)

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.netgen import plan as P
        return {"sizes": f"about {P.CELLS_ACROSS:g} cells across each passage's own local width (never under "
                         f"{P.CELLS_ACROSS_MIN:g}), no cell larger than the widest opening over "
                         f"{P.CEILING_DIVISIONS:g}, graded at {P.GRADING:g}",
                "layers": f"{P.DEFAULT_LAYERS} prism layers growing {P.GROWTH:g}, the stack {P.LAYER_STACK:g} of the "
                          "cell at the narrowest wall; a thinner stack, then none, only when the one before gives no "
                          "valid mesh (said)",
                "cells": f"held under {P.SOFT_BUDGET:,} by coarsening toward the floor across the passage"}

    def payload(self, case: Path) -> list[str]:
        from meshpipeline.engines.netgen.plan import PAYLOAD
        return list(PAYLOAD)

    def inputs(self, controls: list[dict[str, Any]], scene: dict[str, Any], applied: list[dict[str, Any]],
               notes: list[str]) -> dict[str, Any]:
        """The plan's inputs from the commands (make_plan's keywords, metres) and their rows."""
        from meshpipeline.engines.netgen import plan as P
        kw: dict[str, Any] = {"layers": P.DEFAULT_LAYERS}
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            if any(isinstance(w, dict) for w in c.get("where") or []):
                _rows(applied, c, False, "not applied: Netgen's plan here takes no region inside the fluid; it "
                                         "sizes every cell from the local passage")
            elif not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "not applied: Netgen's plan here sizes the whole wall, not single faces; "
                                         "set the size on the whole part, or use the hex core for one face")
            else:
                h = float(c["size_mm"]) * 1e-3
                kw["size"] = h
                _rows(applied, c, True, f"every wall cell {_mm(h)}: Netgen's passage sizing is held to it (the "
                                        "built size is measured)")
        for c in controls:
            if c.get("op") == "count_target" and c.get("elements"):
                n = int(c["elements"])
                kw.update(soft_budget=n, user_budget=True, target_cells=n)
                _rows(applied, c, True, f"the plan aims for about {n:,} cells: finer or coarser across the passages "
                                        "until its estimate meets it (the built count is measured)")
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            kw["layers"] = n
            words = f"{n} prism layers on the wall" if n else "no prism layers"
            if n and c.get("growth"):
                kw["growth"] = float(c["growth"])
                words += f" growing {float(c['growth']):g}"
            if n and c.get("first_mm"):
                kw["first_layer"] = float(c["first_mm"]) * 1e-3
                words += f", first layer {float(c['first_mm']):g} mm"
            if n and c.get("total_mm"):
                kw["layer_stack"] = float(c["total_mm"]) * 1e-3
                words += f", the stack {float(c['total_mm']):g} mm"
            _rows(applied, c, True, words + ("" if _whole_wall(c.get("where"), scene) else
                                             " (Netgen grows one stack on the whole wall, not on single faces)"))
        for c in controls:
            if c.get("op") == "growth" and c.get("rate"):
                _rows(applied, c, False, f"not applied: Netgen grades its cells at {P.GRADING:g} (its own grading); "
                                         "the growth of the layers is set with the layers")
            elif c.get("op") == "elements" and str(c.get("kind") or "") not in ("tetrahedra",
                                                                                 "prisms_and_tetrahedra"):
                _rows(applied, c, False, "not applied: Netgen makes prism layers on the wall and tetrahedra in the "
                                         "fluid; another engine makes other cells")
        return kw

    def plan(self, case: Path, controls: list[dict[str, Any]], scene: dict[str, Any],
             applied: list[dict[str, Any]], notes: list[str]) -> str:
        from meshpipeline.engines.netgen.plan import plan_staged, plan_words
        kw = self.inputs(controls, scene, applied, notes)
        layers = int(kw.pop("layers"))
        got = plan_staged(case, self.state.get("intake_patches") or [], layers=layers, **kw)
        if got is None:
            return "the staged fluid's passages could not be measured, so Netgen has no plan for it"
        notes.append(plan_words(got))
        return ""
