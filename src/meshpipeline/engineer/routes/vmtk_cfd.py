# Responsibility: The engineer's VMTK route for flow through a part: each build's spec written by VMTK's own configure step (engines/vmtk/vmtk_runner.configure_mesh: the staged seeds and radius sizing, the cell budget) from the engineer's commands, run where VMTK and OpenFOAM are, and measured for the engineer - VMTK's own tetrahedra check (mesh.vtu) and the wall sizes on its OpenFOAM case.
# Owns: the command-to-spec mapping for VMTK (the wall cell against the local radius, the layer stack, the cell count) and the child's measure of a VMTK build.
# Boundaries: no sizing rule of its own - what the engineer did not command is VMTK's own sizing from the staged lumen (12+ cells across every passage, its layer stack, the budget fit). A command VMTK has no setting for comes back as not done, in plain words.
# Collaborates with: engineer/routes/passage_cfd.py (the build, the job), engines/vmtk/vmtk_runner.py (configure_mesh, the native run, check_mesh), engines/vmtk/lumen_staging.py (the staged lumen), engineer/routes/hexcore.py (the wall facts).
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from meshpipeline.engineer.routes.base import write_json
from meshpipeline.engineer.routes.foam_cfd import _mm, _rows, _whole_wall, finer_asked
from meshpipeline.engineer.routes.passage_cfd import PassageCfd
from meshpipeline.engineer.surface_fix import VMTK

#: where VMTK's run writes its OpenFOAM case beside mesh.vtu (engines/vmtk/vmtk_runner.export_openfoam_case)
OPENFOAM_CASE = "openfoam_case"


def _radius_median(case: Path) -> float | None:
    """The staged lumen's median local radius, metres (engines/vmtk/lumen_staging's record)."""
    from meshpipeline.engines.vmtk.lumen_staging import read_staging
    r = ((read_staging(case) or {}).get("radius_m") or {}).get("median")
    try:
        return float(r) if r and float(r) > 0 else None
    except (TypeError, ValueError):
        return None


class VmtkCfd(PassageCfd):
    """VMTK inside a part: the wall remeshed with cells sized from the local radius, tetrahedra filling the lumen, prism
    layers on the wall, every opening a capped, named patch (mesh.vtu and its OpenFOAM case)."""

    name = "vmtk"
    makes = "VMTK: tetrahedra sized from the local radius of each passage, prism layers on the wall"
    staged_record = "vmtk_staging.json"
    skin, rims = "lumen_open.vtp", True
    fixer = VMTK
    layer_rule = "the whole stack is a share of the passage's own radius, place by place"

    @staticmethod
    def found_layers() -> tuple[int, float]:
        from meshpipeline.engines.vmtk import vmtk_runner as V
        return int(V._DEFAULTS["boundary_layers"]), V.LAYER_GROWTH_RATIO

    @staticmethod
    def measure_in_child(job: dict[str, Any]) -> None:
        """VMTK's own check of its tetrahedra (the module's `measure`)."""
        measure(job)

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.vmtk.criteria import PASSAGE_MIN_CELLS_ACROSS
        from meshpipeline.engines.vmtk.vmtk_runner import _DEFAULTS
        f = float(_DEFAULTS["edge_length_factor"])
        return {"sizes": f"wall cells {f:g} of the local radius (about {2 / f:.0f} across every passage, never under "
                         f"{PASSAGE_MIN_CELLS_ACROSS}), the inside {_DEFAULTS['volume_element_factor']:g} of the wall "
                         "cell's area, coarsened to fit the cells it may spend",
                "layers": f"{_DEFAULTS['boundary_layers']} prism layers, the stack "
                          f"{_DEFAULTS['boundary_layer_thickness_factor']:g} of the local radius; fewer, then none, "
                          "only when the layered fill does not complete (said)",
                "openings": "each declared opening capped as a named patch"}

    def polymesh(self, case: Path) -> Path:
        return case / OPENFOAM_CASE / "constant" / "polyMesh"

    def spec(self, case: Path, controls: list[dict[str, Any]], scene: dict[str, Any],
             applied: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
        """VMTK's strategy from the commands, and their rows."""
        from meshpipeline.engines.vmtk.vmtk_runner import EDGE_LENGTH_FACTOR_MIN, LAYER_GROWTH_RATIO
        s: dict[str, Any] = {}
        r = _radius_median(case)
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            if any(isinstance(w, dict) for w in c.get("where") or []):
                _rows(applied, c, False, "not applied: VMTK sizes every cell from the local radius; it takes no "
                                         "region inside the fluid")
            elif not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "not applied: VMTK sizes the whole wall from its radius, not single faces; "
                                         "set the size on the whole part, or use the hex core for one face")
            elif r is None:
                _rows(applied, c, False, "not applied: the staged lumen carries no measured radius, so a size cannot "
                                         "be turned into VMTK's share of the radius; its own sizing stands")
            else:
                h = float(c["size_mm"]) * 1e-3
                f = round(max(EDGE_LENGTH_FACTOR_MIN, h / r), 4)
                s["edge_length_factor"] = f
                # cfd R9 (20 Dec): a size finer than VMTK takes is said as clamped, with the size asked
                clamped = (f" - clamped: {_mm(h)} asked is under the finest VMTK takes, {EDGE_LENGTH_FACTOR_MIN:g} "
                           "of the local radius" if h / r < EDGE_LENGTH_FACTOR_MIN else "")
                _rows(applied, c, True, f"wall cells {f:g} of the local radius: {_mm(f * r)} where the passage has "
                                        f"its median radius {_mm(r)}, finer in narrower ones (VMTK sizes from the "
                                        f"radius; the built size is measured){clamped}")
        for c in controls:
            if c.get("op") == "count_target" and c.get("elements"):
                s["max_cells"] = int(c["elements"])
                from meshpipeline.engines.vmtk.criteria import PASSAGE_MIN_CELLS_ACROSS
                _rows(applied, c, True, f"the fill is fitted to about {int(c['elements']):,} cells (VMTK coarsens "
                                        f"the inside first, then the layers, never under {PASSAGE_MIN_CELLS_ACROSS} "
                                        "cells across a passage; the built count is measured)")
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["boundary_layers"] = n
            words = (f"{n} layers on the wall, each of their prisms cut into three tetrahedra (VMTK's mesh is tetrahedra all through)"
                     if n else "no prism layers")
            g = float(c.get("growth") or 0.0)
            if n and g and abs(g - LAYER_GROWTH_RATIO) > 1e-6:
                words += f"; growth {g:g} not applied (VMTK's layers grow {LAYER_GROWTH_RATIO:g})"
            total = None
            if n and c.get("total_mm"):
                total = float(c["total_mm"]) * 1e-3
            elif n and c.get("first_mm"):
                gg = LAYER_GROWTH_RATIO
                total = float(c["first_mm"]) * 1e-3 * (gg ** n - 1) / (gg - 1)
            if total is not None and r is not None:
                s["boundary_layer_thickness_factor"] = round(total / r, 4)
                words += (f", the stack {_mm(total)} at the median radius ({s['boundary_layer_thickness_factor']:g} "
                          "of the local radius: thinner in narrower passages)")
            elif total is not None:
                words += "; the stack height not applied (no measured radius to scale it by)"
            _rows(applied, c, True, words + ("" if _whole_wall(c.get("where"), scene) else
                                             " (VMTK lays its layers on the whole wall, not on single faces)"))
        for c in controls:
            if c.get("op") == "growth" and c.get("rate"):
                _rows(applied, c, False, "not applied: VMTK grades the inside from the wall cells (its own volume "
                                         "factor); it takes no growth rate")
            elif c.get("op") == "elements" and str(c.get("kind") or "") not in ("tetrahedra",
                                                                                 "prisms_and_tetrahedra"):
                _rows(applied, c, False, "not applied: VMTK makes prism layers on the wall and tetrahedra in the "
                                         "fluid; another engine makes other cells")
        from meshpipeline.engines.vmtk.lumen_staging import read_staging
        notes += [str(n) for n in (read_staging(case) or {}).get("told") or []]
        if "edge_length_factor" not in s:
            notes.append("wall cells: VMTK's own share of the local radius")
        return s

    def plan(self, case: Path, controls: list[dict[str, Any]], scene: dict[str, Any],
             applied: list[dict[str, Any]], notes: list[str]) -> str:
        from meshpipeline.engines.runtime import get_engine
        s = self.spec(case, controls, scene, applied, notes)
        got = get_engine("vmtk").configure_mesh(case, strategy=s, geometry_file="input.stl")
        if not isinstance(got, dict) or got.get("error"):
            return str((got or {}).get("error") or "VMTK refused the case")
        spec = dict(got.get("spec") or {})
        for key, row_op in (("boundary_layers", "layers"), ("max_cells", "count_target")):
            asked = s.get(key)
            if asked is not None and spec.get(key) is not None and int(spec[key]) != int(asked):
                for r in applied:
                    if r.get("op") == row_op and r.get("done"):
                        r["note"] += f" - the cell budget fitted it to {int(spec[key]):,}"
        if got.get("budget_note"):
            notes.append(str(got["budget_note"]))
        return ""


# ---------------------------------------------------------------------------------------------------- child side
def measure(job: dict[str, Any]) -> None:
    """A VMTK build measured: VMTK's own check of its tetrahedra (mesh.vtu: inverted or folded cells, the scaled
    Jacobian, layer coverage, cells across the passages) and the wall sizes on its OpenFOAM case."""
    from meshpipeline.engineer import fluid_cells as FC
    from meshpipeline.engineer.routes import built_sizes
    from meshpipeline.engineer.routes.hexcore import _result, _wall_facts, downloads
    from meshpipeline.engines import layer_walls as LW
    from meshpipeline.engines.array_zip import save
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches
    from meshpipeline.engines.vmtk.vmtk_runner import check_mesh

    out = Path(job["out"])
    ws = out / "case"
    scene_path = Path(job["scene"])
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    result: dict[str, Any] = {**_result(out), "ok": False, "engine": "vmtk", "error": ""}
    result.setdefault("applied", [])
    result.setdefault("notes", [])
    try:
        q = check_mesh(ws)
        foam = ws / OPENFOAM_CASE
        patches = read_boundary_patches(foam / "constant" / "polyMesh")
        walls = [p["name"] for p in patches if str(p.get("type") or "") == "wall"] or ["wall"]
        facts, arrays = _wall_facts(foam, scene, scene_path.with_suffix(".npz"), walls)
        facts["finer"] = finer_asked(job, scene)
        cells = int(q.get("cells") or 0)
        facts.update(kinds={"tetrahedra": cells}, elements=cells, nodes=None, order=1, engine="vmtk")
        fatal = list(q.get("fatal") or [])
        facts["quality"] = {"metric": "VMTK's check of its tetrahedra (scaled Jacobian of the inside; wall sizes "
                                      "measured on the wall faces)",
                            "min": q.get("min_quality"), "inverted": len(fatal), "fatal": fatal,
                            "max_non_ortho": q.get("max_non_ortho"), "mesh_ok": bool(q.get("mesh_ok")),
                            "layer_min_quality": q.get("layer_min_quality")}
        if (built := (q.get("layer_built") or {}).get("median_built")) is not None:
            built_sizes.layers_onto(facts, float(built), built_sizes.by_cad_face(foam, q, walls, arrays["O"], scene), scene)
        built_sizes.onto(facts, result["applied"], case=ws, q=q, plan={"layers": q.get("layers_requested"), "wall_name":
                         LW.PART if len(walls) > 1 else walls[0]}, controls=list(job.get("controls") or []),
                         scene_npz=scene_path.with_suffix(".npz"))
        facts["cfd"] = {"engine": "vmtk", "patches": [p["name"] for p in patches], "box_mm": [],
                        **LW.told(q), "passage_cells_across": q.get("passage_cells_across"),
                        "passage_cells_across_local": q.get("passage_cells_across_local"),
                        "under_resolved": q.get("under_resolved")}
        FC.onto(facts, arrays, foam)
        facts["downloads"] = downloads(ws)
        save(out / "mesh_facts.npz", arrays)
        write_json(out / "mesh_facts.json", facts)
        # the case's quality record, as every polyMesh engine's: the delivery marks it as the engineer's
        write_json(ws / "mesh_quality.json", q)
        result.update(ok=True, elements=cells, mesh_path=str(foam / "constant" / "polyMesh"),
                      facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"))
        result["notes"].append("VMTK's check: " + ("valid tetrahedra" if q.get("mesh_ok") else
                                                   "; ".join(fatal) or "see the quality figures"))
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        write_json(out / "result.json", result)
