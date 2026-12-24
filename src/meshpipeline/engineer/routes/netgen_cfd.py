# Responsibility: The engineer's Netgen route for flow through a part: each build planned by Netgen's own passage planner (engines/netgen/plan.plan_staged) with the engineer's commands as its inputs, run where Netgen and OpenFOAM are (the mesh image: Netgen, gmshToFoam, checkMesh, the layer census), and measured for the engineer as every polyMesh build is.
# Owns: the command-to-plan mapping for Netgen (a size on the wall or at a place, the layer stack, the cell count) and its fixes.
# Boundaries: no sizing rule of its own - what the engineer did not command is Netgen's plan from the staged passage (NG-1..NG-5). A command Netgen has no setting for comes back as not done, in plain words.
# Collaborates with: engineer/routes/passage_cfd.py (the build, the job, the measure), engines/netgen/plan.py, engines/netgen/runner.py (the native run), engines/netgen/staging.py (the staged fluid).
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from meshpipeline.engineer.routes.foam_cfd import _mm, _places, _rows, _whole_wall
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
    fills_the_skin = True
    layer_rule = "the whole stack is a share of the cell at the narrowest wall"

    @staticmethod
    def found_layers() -> tuple[int, float]:
        from meshpipeline.engines.netgen import plan as N
        return N.DEFAULT_LAYERS, N.GROWTH

    def cell_mm(self, case: Path) -> float | None:
        from meshpipeline.engines.netgen import plan as P
        try:
            spec = json.loads((case / P.SPEC_FILE).read_text())
            return float(spec["h_narrow_m"]) * float(spec["edge_per_h"]) * 1e3
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _scripts(self, run_dir: Path, surface: Path, applied: list[dict[str, Any]]) -> None:
        """Opus's changes to the wall itself: the crevices it wants shut first, so that its script works on that wall."""
        shut = [c for c in self._fixes if c.get("how") == "close_crevices"]
        for c in shut[-1:]:
            from meshpipeline.engines.netgen.staging import close_crevices
            _rows(applied, c, True, close_crevices(surface.parent, float(c.get("width_mm") or 0.0) * 1e-3))
        super()._scripts(run_dir, surface, applied)

    def fix(self, run_dir, case, controls, got, applied, notes) -> None:
        """Opus's fix "cells": Netgen's own size points filled in at its places."""
        from meshpipeline.engineer import foam_spot as FS
        for c in controls:
            if c.get("how") == "cells":
                size = float(c["size_mm"])
                spot = FS.read(run_dir / "builds" / str(c.get("base") or "")) or {}
                area, words = FS._area(c, run_dir, FS.cell_there(spot) or size)
                at: list[dict[str, Any]] = [*({"region": {"sphere": s}} for s in area["spheres"]),
                                            *({"region": {"box": b}} for b in area["boxes"])]
                if area["faces"]:
                    at.append({"faces": [f"F{k}" for k in area["faces"]]})
                _rows(applied, c, True, f"cells of {size:.3g} mm {words}: {self._sized(case, at, size * 1e-3)}")
        super().fix(run_dir, case, controls, got, applied, notes)

    def _sized(self, case: Path, places: list[dict[str, Any]], size_m: float) -> str:
        """Places (engines/snappy/sized_places) brought to a size in the plan just written; what was done, in words."""
        from meshpipeline.cad.stl_io import read_stl_corners
        from meshpipeline.engines.netgen import plan as P
        from meshpipeline.engines.snappy import sized_places as SP
        at = []
        for p in SP.write(case, case.parents[2] / "scene" / "scene.npz", [{**p, "size_m": size_m} for p in places]):
            at.append(p["region"] if p.get("region") else {"triangles": read_stl_corners(
                case / "constant" / "triSurface" / SP.FOLDER / f"{p['file']}.stl")})
        near, new = P.size_at(case, at, size_m)
        most = float(json.loads((case / P.SPEC_FILE).read_text())["maxh_m"])
        return (f"{near} of Netgen's own size points brought to it and {new:,} added; the cells grow from there"
                + (f". No cell of this plan is larger than {_mm(most)}, so they come out at that" if size_m > most else ""))

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.netgen import plan as P
        return {"sizes": f"about {P.CELLS_ACROSS:g} cells across each passage's own local width (never under "
                         f"{P.CELLS_ACROSS_MIN:g}), no cell larger than the widest opening over "
                         f"{P.CEILING_DIVISIONS:g}, graded at {P.GRADING:g}",
                "layers": f"{P.DEFAULT_LAYERS} prism layers growing {P.GROWTH:g}, the stack {P.LAYER_STACK:g} of the "
                          "cell at the narrowest wall: one stack on the whole wall",
                "cells": f"held under {P.SOFT_BUDGET:,} by coarsening toward the floor across the passage"}

    def payload(self, case: Path) -> list[str]:
        from meshpipeline.engines.netgen.plan import PAYLOAD
        return list(PAYLOAD)

    def inputs(self, controls: list[dict[str, Any]], scene: dict[str, Any], applied: list[dict[str, Any]],
               notes: list[str]) -> dict[str, Any]:
        """The plan's inputs from the commands (make_plan's keywords, metres) and their rows."""
        from meshpipeline.engines.netgen import plan as P
        kw: dict[str, Any] = {"layers": P.DEFAULT_LAYERS}
        self._at: list[tuple[float, list[dict[str, Any]]]] = []
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            if any(isinstance(w, dict) for w in c.get("where") or []) or not _whole_wall(c.get("where"), scene):
                if at := _places(c, scene, applied):
                    self._at.append((float(c["size_mm"]) * 1e-3, at))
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
        self._stack_fixes(kw, applied)
        for c in controls:
            if c.get("op") == "growth" and c.get("rate"):
                _rows(applied, c, False, f"not applied: Netgen grades its cells at {P.GRADING:g} (its own grading); "
                                         "the growth of the layers is set with the layers")
            elif c.get("op") == "elements" and str(c.get("kind") or "") not in ("tetrahedra",
                                                                                 "prisms_and_tetrahedra"):
                _rows(applied, c, False, "not applied: Netgen makes prism layers on the wall and tetrahedra in the "
                                         "fluid; another engine makes other cells")
        return kw

    def _stack_fixes(self, kw: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """Opus's fixes that are the plan's own inputs: the wall's one stack, and the edge angle."""
        for c in self._fixes:
            if c.get("how") == "edge_angle":
                kw["feature_angle"] = float(c["degrees"])
                _rows(applied, c, True, f"the surface cut into faces at every edge sharper than {float(c['degrees']):g} degrees")
            if c.get("how") == "part_sheets":
                kw["part_sheets"] = True
                _rows(applied, c, True, "the wall's sheets set a hair apart where they touch (how many: in the build's notes)")
            if c.get("how") != "stack":
                continue
            said = []
            if c.get("count") is not None:
                kw["layers"] = int(c["count"])
                said.append(f"{int(c['count'])} layers")
            if c.get("height") is not None:
                kw.update({"stack_share": float(c["height"])} if c["height"] else {"layers": 0})
                said.append(f"the stack {float(c['height']):.0%} of its height" if c["height"] else "no layers")
            for key, name, words in (("first_mm", "first_layer", "the first {:g} mm"), ("total_mm", "layer_stack", "{:g} mm in all")):
                if c.get(key):
                    kw[name] = float(c[key]) * 1e-3
                    said.append(words.format(float(c[key])))
            if c.get("growth"):
                kw["growth"] = float(c["growth"])
                said.append(f"growing {float(c['growth']):g}")
            if c.get("run_on") is not None:
                kw["limit_growth"] = not c["run_on"]
                said.append("grown on where Netgen would cut the stack short" if c["run_on"] else "cut short where walls meet")
            _rows(applied, c, True, "on the whole wall: " + ", ".join(said))

    def plan(self, case: Path, controls: list[dict[str, Any]], scene: dict[str, Any],
             applied: list[dict[str, Any]], notes: list[str]) -> str:
        from meshpipeline.engines.netgen.plan import plan_staged, plan_words
        from meshpipeline.engines.netgen.staging import read_staging
        kw = self.inputs(controls, scene, applied, notes)
        layers = int(kw.pop("layers"))
        got = plan_staged(case, self.state.get("intake_patches") or [], layers=layers, **kw)
        if got is None:
            return "the staged fluid's passages could not be measured, so Netgen has no plan for it"
        for size, at in self._at:
            self._sized(case, at, size)
        notes += [str(n) for n in read_staging(case).get("told") or []]
        notes.append(plan_words(got))
        return ""
