# Responsibility: The engineer's Netgen route for flow through a part: each build planned by Netgen's own passage planner (engines/netgen/plan.plan_staged) with the engineer's commands as its inputs, run where Netgen and OpenFOAM are (the mesh image: Netgen, gmshToFoam, checkMesh, the layer census), and measured for the engineer as every polyMesh build is.
# Owns: the command-to-plan mapping for Netgen (a wall size, the layer stack, the cell count).
# Boundaries: no sizing rule of its own - what the engineer did not command is Netgen's plan from the staged passage (NG-1..NG-5). A command Netgen has no setting for comes back as not done, in plain words.
# Collaborates with: engineer/routes/passage_cfd.py (the build, the job, the measure), engines/netgen/plan.py, engines/netgen/runner.py (the native run), engines/netgen/staging.py (the staged fluid).
from __future__ import annotations

from pathlib import Path
from typing import Any

from meshpipeline.engineer.routes.foam_cfd import _mm, _rows, _whole_wall
from meshpipeline.engineer.routes.passage_cfd import PassageCfd


class NetgenCfd(PassageCfd):
    """Netgen inside a part: tetrahedra sized from the local passage, prism layers on the wall, every opening a named
    patch (an OpenFOAM case)."""

    name = "netgen"
    makes = "Netgen: tetrahedra sized from each passage's own width, prism layers on the wall"
    staged_record = "netgen_staging.json"
    staged_dirs = ("_internal_stls",)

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
        from meshpipeline.engines.mark_rework import payload as mark_payload
        from meshpipeline.engines.netgen.plan import PAYLOAD
        return [*PAYLOAD, *mark_payload(case)]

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
                kw["size_lo"] = kw["size_hi"] = h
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
