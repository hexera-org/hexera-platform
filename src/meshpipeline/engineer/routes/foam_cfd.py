# Responsibility: The engineer's CFD routes on the OpenFOAM meshers a user names (snappyHexMesh, cfMesh): each build's case written by that mesher's own configure step from the engineer's commands, run by its own runner where the CFD mesher runs, then measured the same way as the hex core's.
# Owns: the command-to-strategy mapping for snappyHexMesh and cfMesh, the child program (`python -m meshpipeline.engineer.routes.foam_cfd measure|scene <job.json>`) and the parent's build.
# Boundaries: no sizing rule of its own - what the engineer did not command is the mesher's own sizing from the part (snappy_runner.configure_mesh, cfmesh_runner.configure_mesh). A command the mesher has no setting for comes back as not done, in plain words, so the engineer can say so or ask for another engine.
# Collaborates with: engines/cfd_engineer.py (picks this route for a typed engine), engineer/routes/hexcore.py (staging, measures), engines/snappy/snappy_runner.py, engines/cfmesh/cfmesh_runner.py, engines/dispatch.run_engine_local, engines/far_field.py.
from __future__ import annotations

import json
import math
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from meshpipeline.engineer.routes.base import STALL_S, STALLED, BuildResult, run_child, write_json
from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd

MODULE = "meshpipeline.engineer.routes.foam_cfd"
#: the staged surface every OpenFOAM mesher reads (metres; agents/builder/attempt._stage_surface, bodyfit staging)
SURFACE = "input.stl"


def _rows(applied: list[dict[str, Any]], c: dict[str, Any], done: bool, note: str) -> None:
    applied.append({"id": c.get("id"), "op": c.get("op"), "done": bool(done), "note": note})


def _mm(m: float) -> str:
    return f"{m * 1e3:.4g} mm"


def _region_feature(r: dict[str, Any], cell_m: float, name: str) -> dict[str, Any] | None:
    """A region in the air (the engineer's mm, the staged frame) as cfMesh's objectRefinement (metres)."""
    from meshpipeline.engineer.routes.hexcore import _region_m
    got = _region_m(r)
    if got is None:
        return None
    if "box" in got:
        b = got["box"]
        lo, hi = [min(b[i], b[i + 3]) for i in range(3)], [max(b[i], b[i + 3]) for i in range(3)]
        return {"name": name, "type": "box", "cellSize": cell_m, "centre": [(lo[i] + hi[i]) / 2 for i in range(3)],
                "lengthX": hi[0] - lo[0], "lengthY": hi[1] - lo[1], "lengthZ": hi[2] - lo[2]}
    if "sphere" in got:
        s = got["sphere"]
        return {"name": name, "type": "sphere", "cellSize": cell_m, "centre": s[:3], "radius": s[3]}
    if "cylinder" in got:
        c = got["cylinder"]
        return {"name": name, "type": "cone", "cellSize": cell_m, "p0": c[:3], "p1": c[3:6], "radius0": c[6],
                "radius1": c[6]}
    if "cone" in got:
        c = got["cone"]
        return {"name": name, "type": "cone", "cellSize": cell_m, "p0": c[:3], "p1": c[3:6], "radius0": c[6],
                "radius1": c[7] if len(c) > 7 else 0.0}
    return None


def _whole_wall(where: Any, scene: dict[str, Any]) -> bool:
    from meshpipeline.engineer.routes.hexcore import _wall_place
    return _wall_place(list(where or ["all"]), scene) == "wall"


def far_box(analysis: dict[str, Any], controls: list[dict[str, Any]], ff: dict[str, Any],
            applied: list[dict[str, Any]], notes: list[str]) -> tuple[list[float], list[float]]:
    """The far-field box, by the platform's one far-field rule (engines/far_field), on the commanded flow axis and
    margins - else the run's declared flow axis and the rule's own margins, said."""
    from meshpipeline.engines import far_field as FF
    bmin, bmax = list(analysis["bbox_min"]), list(analysis["bbox_max"])
    flow = next((str(c["direction"]) for c in reversed(controls) if c.get("op") == "flow" and c.get("direction")),
                "") or str(ff.get("flow_axis") or "")
    for c in controls:
        if c.get("op") == "flow":
            _rows(applied, c, True, f"the far-field box is laid along {flow}")
    ref_m, flat, ruler_words = FF.chosen_ruler(bmin, bmax, flow or None, ff)
    ruler = FF.ruler_of(bmin, bmax, flow or None, ref_m)
    dom = next((c for c in reversed(controls) if c.get("op") == "domain"), None)
    ext: dict[str, float] = {}
    if dom is not None:
        lengths = str(dom.get("unit") or "mm") == "lengths"
        for k, key in (("upstream", "upstream"), ("downstream", "downstream"), ("sides", "lateral"),
                       ("top", "vertical"), ("bottom", "vertical")):
            if dom.get(k) is not None and key not in ext:
                ext[key] = float(dom[k]) if lengths else float(dom[k]) * 1e-3 / max(ruler, 1e-12)
        _rows(applied, dom, bool(ext), ("the far-field box: " + ", ".join(f"{k} {v:.3g} body lengths"
                                                                         for k, v in ext.items()) + f" ({ruler_words})")
              if ext else "no side of the box was given")
    margins = FF.margins_from(None, ext or None, "", flat=flat)
    if not ext:
        notes.append("far field: the platform's own margins in body lengths (" + ", ".join(
            f"{k} {v:g}" for k, v in margins.items() if isinstance(v, (int, float))) + f"; {ruler_words})")
    dmin, dmax = FF.far_field_box(bmin, bmax, margins, flow_axis=flow or None, reference_length_m=ref_m,
                                  up_axis=ff.get("up_axis"))
    return list(dmin), list(dmax)


class FoamCfd(GmshCfd):
    """CFD on one of the platform's OpenFOAM meshers, built for the engineer: `base` is the run's staged workspace (its
    metre surface, its patch contract, its flow facts); each build is a copy of it with the engineer's commands as the
    mesher's strategy."""

    name = ""
    purpose = "cfd"
    module = MODULE
    #: what the mesher makes, for the engineer and the user
    makes = ""

    def __init__(self, cad_path: str | Path, unit_to_mm: float = 1.0, threads: int = 2, *, base: str | Path = "",
                 state: Any = None, job_id: str = ""):
        from meshpipeline.engineer.routes.hexcore import plan_state
        super().__init__(cad_path, unit_to_mm, threads)
        self.base = str(base or "")
        self.state = plan_state(state)
        self.job_id = str(job_id or "")
        self.geometry = None
        try:
            from meshpipeline.pipeline.geometry_state import materialized
            self.geometry = materialized(state or {}) if isinstance(state, dict) else None
        except Exception:      # noqa: BLE001 - no execution geometry (the lab): the staged metres stand
            self.geometry = None

    # ------------------------------------------------------------------ what each mesher sets (subclasses)
    def strategy(self, controls: list[dict[str, Any]], scene: dict[str, Any], analysis: dict[str, Any],
                 applied: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
        raise NotImplementedError

    def defaults(self, scene) -> dict[str, Any]:
        return {"sizes": f"{self.makes}; sized by the mesher's own rule from the part's wetted area and the cells it "
                         "may spend when no size is set",
                "far_field": "the platform's far-field margins in body lengths along the flow",
                "layers": "the mesher's own standard stack when no layers are set"}

    # ------------------------------------------------------------------ the build
    def _surface(self, case: Path):
        """The case's metre surface as the meshers take it (cad/prepared_surface): the run's own record of how it was
        made metres, else - a case staged in metres by the run, with no execution geometry at hand - in metres."""
        from meshpipeline.cad.prepared_surface import PreparedSurface
        from meshpipeline.cad.staging import staged_surface
        path = case / SURFACE
        if self.geometry is not None:
            return staged_surface(self.geometry, path)
        from meshpipeline.contracts.coordinate_state import from_source_file
        from meshpipeline.contracts.geometry_units import GeometryInterpretation, LengthUnit, ResolutionBasis
        interp = GeometryInterpretation(interpretation_id="staged-metres", owner_id="engineer",
                                        geometry_source_id="staged", unit=LengthUnit("m"), scale_to_metres=1.0,
                                        basis=ResolutionBasis.file_declared, evidence="staged in metres by the run")
        return PreparedSurface(path=path, source_id="staged", interpretation_id="staged-metres",
                               consumed=from_source_file(interp))

    def _stage(self, case: Path, job: dict[str, Any]) -> str:
        """The run's staged inputs into this build's case, with no reading of the user's words left in them (the
        engineer's commands only); '' when staged, else why not."""
        from meshpipeline.engineer.routes.hexcore import NOT_INPUTS, commands_only
        base = Path(self.base) if self.base else None
        if base is not None and base.is_dir():
            for f in base.iterdir():
                if f.is_file() and f.name not in NOT_INPUTS and not f.name.endswith(".log"):
                    shutil.copy2(f, case / f.name)
        if not (case / SURFACE).exists():
            # no staged surface (a lab case from the CAD alone): the scene's own triangles, in metres
            import numpy as np

            from meshpipeline.cad.stl_io import write_stl_binary
            a = np.load(Path(job["scene"]).with_suffix(".npz"))
            write_stl_binary(case / SURFACE, a["X"][a["T"]] * 1e-3)
        commands_only(case, None)
        return ""

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        import meshpipeline.settings.policy as polcfg
        from meshpipeline.cad.analysis import analyze_surface
        from meshpipeline.engines.runtime import get_engine
        from meshpipeline.engines.workspace_facts import contract_patches, contract_wall_patch, read_far_field_request

        out = run_dir / "builds" / build_id
        case = out / "case"
        shutil.rmtree(case, ignore_errors=True)
        case.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        scene_path = run_dir / "scene" / "scene.json"
        job = {"out": str(out), "scene": str(scene_path), "engine": self.name, "cad": self.cad, "unit_to_mm": self.k}
        applied: list[dict[str, Any]] = []
        notes: list[str] = []

        def failed(why: str) -> BuildResult:
            write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                             "error": why})
            return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1),
                               engine=self.name, applied=applied, notes=notes, error=why)

        try:
            self._stage(case, job)
            scene = json.loads(scene_path.read_text(encoding="utf-8"))
            surface = self._surface(case)
            analysis = analyze_surface(surface)
            ff = read_far_field_request(case) or {}
            dmin, dmax = far_box(analysis, controls, ff, applied, notes)
            strategy = self.strategy(controls, scene, analysis, applied, notes)
            for c in controls:
                if c.get("op") == "rework":
                    _rows(applied, c, False, f"{self.makes.split(':')[0]} remeshes the whole case: a rework of one "
                                             "area inside a kept mesh is the hex core's")
            from meshpipeline.engineer.routes.gmsh_cfd import unused_rows
            unused_rows(controls, applied)
            for r in applied:
                r["note"] = str(r.get("note") or "").replace("the gmsh flow route", self.makes.split(":")[0])
            wall = contract_wall_patch(case) or "wall"
            got = get_engine(self.name).configure_mesh(
                case, geometry_file=SURFACE, strategy=strategy, wall_patch=wall,
                contract_patches=contract_patches(case), args={"domain_min": dmin, "domain_max": dmax},
                cell_budget=int(polcfg.CELL_HARD_LIMIT), surface=surface)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(f"the {self.makes.split(':')[0]} case could not be written: {type(exc).__name__}: {exc}")
        if not isinstance(got, dict) or not got.get("success"):
            return failed(str((got or {}).get("error") or "the mesher refused the case"))
        for key in ("size_floor_note", "layers_note"):
            if got.get(key):
                notes.append(str(got[key]))
        write_json(out / "plan.json", {"engine": self.name, "strategy": strategy, "wall": wall,
                                       "domain_min": dmin, "domain_max": dmax,
                                       "configured": {k: v for k, v in got.items() if k not in ("next",)}})
        try:
            from meshpipeline.engineer.routes.hexcore import run_case
            ran = run_case(case, job_id=self.job_id, pass_no=self._pass(run_dir), engine=self.name)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(f"the mesh machine did not run the case: {type(exc).__name__}: {exc}")
        write_json(out / "native.json", {k: v for k, v in ran.items()
                                         if k in ("rc", "timed_out", "stalled", "log_tail", "layer_coverage",
                                                  "per_patch_layers")})
        if int(ran.get("rc", 1)) != 0 or not (case / "constant" / "polyMesh" / "owner").exists():
            tail = str(ran.get("log_tail") or "")[-400:]
            return failed("the mesher stopped making progress, so it was stopped" if ran.get("stalled") else
                          f"{self.makes.split(':')[0]} made no mesh of this case: {tail}")
        write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                         "error": ""})
        write_json(out / "job.json", job)
        code, _s, tail = run_child(self.module, ["measure", str(out / "job.json")], stall_s=stall_s,
                                   log=out / "measure.log", watch=out)
        from meshpipeline.engineer.routes.hexcore import _result
        res = _result(out)
        r = BuildResult.from_dict({**res, "build_id": build_id, "seconds": round(time.monotonic() - t0, 1)})
        if code != 0 and r.ok:
            r.ok, r.error = False, f"the mesh was built but could not be measured (exit {code}): {tail}"
        if code == STALLED and not r.error:
            r.error = "measuring the mesh made no progress, so it was stopped"
        return r

    def _pass(self, run_dir: Path) -> int:
        from meshpipeline.engineer.routes.hexcore import PASS_BASE
        f = run_dir / "builds" / "native_passes.txt"
        n = int(f.read_text().strip() or 0) + 1 if f.exists() else 1
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(n))
        return PASS_BASE + n


def _layer_rows(c: dict[str, Any], scene: dict[str, Any], applied: list[dict[str, Any]], words: str) -> None:
    whole = _whole_wall(c.get("where"), scene)
    _rows(applied, c, True, words + ("" if whole else " (this mesher lays its layers on the whole wall, not on "
                                                        "single faces)"))


class SnappyCfd(FoamCfd):
    """snappyHexMesh: hexahedra cut to the wall, split hexahedra and polyhedra where cells are cut, layers added after
    snapping. Sizes are levels: each halves the background cell."""

    name = "snappy"
    makes = "snappyHexMesh: hexahedra cut to the wall, polyhedra where cells are cut"

    def strategy(self, controls, scene, analysis, applied, notes):
        from meshpipeline.cad.analysis import recommend_refinement
        s: dict[str, Any] = {}
        count = next((c for c in reversed(controls) if c.get("op") == "count_target" and c.get("elements")), None)
        if count is not None:
            s["max_cells"] = int(count["elements"])
            _rows(applied, count, True, f"the case is planned for about {int(count['elements']):,} cells (max_cells; "
                                        "snappyHexMesh may build more where the wall needs it - the built count is "
                                        "measured)")
        base = float(recommend_refinement(analysis, max_cells=int(s.get("max_cells", 8_000_000)))["base_cell"])
        wall_m = None
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            if any(isinstance(w, dict) for w in c.get("where") or []):
                _rows(applied, c, False, "not applied: snappyHexMesh's settings here take no region in the air; "
                                         "the hex core or cfMesh refines a region")
            elif not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "not applied: snappyHexMesh's settings here size the whole wall, not single "
                                         "faces; set the size on the whole body, or use the hex core for one face")
            else:
                wall_m = float(c["size_mm"]) * 1e-3
                lvl = max(0, int(round(math.log2(base / wall_m)))) if wall_m > 0 else 0
                s["surface_level"] = [lvl, lvl]
                _rows(applied, c, True, f"wall cells by surface level {lvl}: the background cell {_mm(base)} halved "
                                        f"{lvl} times is {_mm(base / 2 ** lvl)} (snappyHexMesh sizes in halvings; the "
                                        "built size is measured)")
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["n_layers"] = n
            words = f"{n} layers on the wall" if n else "no boundary layers"
            if n and c.get("first_mm") and wall_m:
                g = float(c.get("growth") or 1.2)
                s["last_layer_rel"] = round(float(c["first_mm"]) * 1e-3 * g ** (n - 1) / wall_m, 4)
                words += (f", the last {s['last_layer_rel']:g} of the wall cell (from a first layer of "
                          f"{float(c['first_mm']):g} mm growing {g:g})")
            elif n and c.get("first_mm"):
                words += "; the first layer height is not set on this mesher without a wall size (its layers are " \
                         "relative to the wall cell)"
            _layer_rows(c, scene, applied, words)
        for c in controls:
            if c.get("op") == "quality_limits":
                skew = c.get("max_skewness")
                if skew is not None and float(skew) <= 4.0:
                    s["quality"] = "strict"
                    _rows(applied, c, True, "snappyHexMesh's strict quality controls (checkMesh skewness under 4)")
                else:
                    _rows(applied, c, False, "not applied: snappyHexMesh has its balanced and strict quality controls "
                                             "only (strict: skewness under 4); the built figures are measured")
        if "surface_level" not in s:
            notes.append(f"wall cells: snappyHexMesh's own level from the part (background cell {_mm(base)})")
        return s


class CfMeshCfd(FoamCfd):
    """cfMesh (cartesianMesh): hexahedra inside, polyhedra at the wall, layers. Sizes are absolute cells, refined by
    halving."""

    name = "cfmesh"
    makes = "cfMesh: hexahedra inside, polyhedra at the wall"

    def strategy(self, controls, scene, analysis, applied, notes):
        s: dict[str, Any] = {}
        features: list[dict[str, Any]] = []
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            cell = float(c["size_mm"]) * 1e-3
            regions = [w for w in c.get("where") or [] if isinstance(w, dict)]
            if regions:
                got = [_region_feature(r, cell, f"{c.get('id') or 'region'}_{i}") for i, r in enumerate(regions)]
                got = [g for g in got if g is not None]
                features += got
                _rows(applied, c, bool(got), f"cells of {_mm(cell)} in {len(got)} region(s) of the air (cfMesh "
                                             "objectRefinements)" if got else "not applied: the region could not be "
                                                                              "read")
            elif not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "not applied: cfMesh's settings here size the whole wall, not single faces; "
                                         "set the size on the whole body, or use the hex core for one face")
            else:
                s["wall_cell"] = cell
                _rows(applied, c, True, f"wall cells of {_mm(cell)} (cfMesh refines by halving from its background "
                                        "cell; the built size is measured)")
        if features:
            s["features"] = features
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["n_layers"] = n
            words = f"{n} layers on the wall" if n else "no boundary layers"
            if n and c.get("growth"):
                s["thickness_ratio"] = float(c["growth"])
                words += f" growing {float(c['growth']):g}"
            if n and c.get("first_mm"):
                s["first_layer_thickness"] = float(c["first_mm"]) * 1e-3
                words += f", first layer {float(c['first_mm']):g} mm"
            _layer_rows(c, scene, applied, words)
        if "wall_cell" not in s:
            notes.append("wall cells: cfMesh's own size from the part's wetted area and the cells it may spend")
        return s


#: the engineer's OpenFOAM routes, by engine name
ROUTES: dict[str, type[FoamCfd]] = {"snappy": SnappyCfd, "cfmesh": CfMeshCfd}


# ---------------------------------------------------------------------------------------------------- child side
def _layers_built(out: Path, q: dict[str, Any], walls: list[str]) -> float | None:
    """The layers built on the wall: snappyHexMesh's own per-patch summary (its log), else the quality record's."""
    try:
        native = json.loads((out / "native.json").read_text())
    except (OSError, ValueError):
        native = {}
    per = native.get("per_patch_layers") or {}
    rows = [per[w] for w in walls if isinstance(per.get(w), dict) and per[w].get("faces")]
    if rows:
        faces = sum(int(r["faces"]) for r in rows)
        return round(sum(float(r.get("layers") or 0.0) * int(r["faces"]) for r in rows) / max(faces, 1), 3)
    got = (q.get("layer_built") or {}).get("median_built")
    return float(got) if got is not None else (float(q["layers_mean"]) if q.get("layers_mean") is not None else None)


def _measure(job: dict[str, Any]) -> None:
    import numpy as np

    from meshpipeline.engineer.routes.hexcore import _checkmesh_failed, _result, _wall_facts, downloads
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches

    out = Path(job["out"])
    ws = out / "case"
    scene_path = Path(job["scene"])
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    engine = str(job.get("engine") or "")
    result: dict[str, Any] = {**_result(out), "ok": False, "engine": engine, "error": ""}
    result.setdefault("applied", [])
    result.setdefault("notes", [])
    try:
        plan = json.loads((out / "plan.json").read_text())
        q = json.loads((ws / "mesh_quality.json").read_text()) if (ws / "mesh_quality.json").exists() else {}
        patches = read_boundary_patches(ws / "constant" / "polyMesh")
        walls = [p["name"] for p in patches if str(p.get("type") or "") == "wall"] or [str(plan.get("wall") or "wall")]
        facts, arrays = _wall_facts(ws, scene, scene_path.with_suffix(".npz"), walls)
        kinds = {k: int(q[k]) for k in ("hexahedra", "prisms", "pyramids", "tetrahedra", "polyhedra") if q.get(k)}
        facts.update(kinds=kinds, elements=int(q.get("cells") or sum(kinds.values())), nodes=None, order=1,
                     engine=engine)
        facts["quality"] = {"metric": "OpenFOAM checkMesh (wall sizes measured on the wall faces)",
                            "min": None, "inverted": len(q.get("fatal") or []),
                            "max_non_ortho": q.get("max_non_ortho"), "max_skewness": q.get("max_skewness"),
                            "mesh_ok": bool(q.get("mesh_ok")), **_checkmesh_failed(ws / "log.checkMesh")}
        built = _layers_built(out, q, walls)
        if built is not None:
            facts["layers"] = {"all": built, **{p["id"]: built for p in scene["parts"]},
                               **{f["id"]: built for f in scene["faces"]}}
        dmin, dmax = plan.get("domain_min") or [], plan.get("domain_max") or []
        facts["cfd"] = {"engine": engine, "patches": [p["name"] for p in patches],
                        "box_mm": [round(float(v) * 1e3, 3) for v in [*dmin, *dmax]],
                        "layer_coverage_pct": q.get("layer_coverage_pct")}
        facts["downloads"] = downloads(ws)
        np.savez_compressed(out / "mesh_facts.npz", **arrays)
        write_json(out / "mesh_facts.json", facts)
        result.update(ok=True, elements=facts["elements"], mesh_path=str(ws / "constant" / "polyMesh"),
                      facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"))
        result["notes"].append("checkMesh: " + ("Mesh OK" if q.get("mesh_ok") else "see the failed checks"))
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        write_json(out / "result.json", result)


def main(argv: list[str]) -> int:
    verb, job_path = argv[1], argv[2]
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    Path(job["out"]).mkdir(parents=True, exist_ok=True)
    if verb == "measure":
        _measure(job)
        return 0
    if verb == "scene":
        from meshpipeline.engineer.routes.gmsh_fea import _scene
        _scene(job)
        return 0
    if verb == "fine":
        from meshpipeline.engineer.routes.gmsh_fea import _fine
        _fine(job)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
