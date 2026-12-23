# Responsibility: The engineer's CFD routes on the OpenFOAM meshers a user names (snappyHexMesh, cfMesh), round a body and through a part: each build's case written by that mesher's own configure step from the engineer's commands, run by its own runner where the CFD mesher runs, then measured the same way as the hex core's.
# Owns: the command-to-strategy mapping for snappyHexMesh and cfMesh, the child program (`python -m meshpipeline.engineer.routes.foam_cfd measure|scene <job.json>`) and the parent's build.
# Boundaries: no sizing rule of its own - what the engineer did not command is the mesher's own sizing from the part (snappy_runner.configure_mesh, cfmesh_runner.configure_mesh). A command the mesher has no setting for comes back as not done, in plain words, so the engineer can say so or ask for another engine.
# Collaborates with: engines/cfd_engineer.py (picks this route for a typed engine), engineer/routes/hexcore.py (staging, measures), engineer/routes/hexcore_internal.py and engines/bodyfit/internal.py (the fluid found once through a part, its openings' facts), engines/snappy/snappy_runner.py, engines/cfmesh/cfmesh_runner.py, engines/dispatch.run_engine_local, engines/far_field.py.
from __future__ import annotations

import json
import math
import shutil
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import foam_spot
from meshpipeline.engineer.routes.base import STALL_S, STALLED, BuildResult, exit_words, run_child, write_json
from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
from meshpipeline.engineer.surface_fix import CFMESH

MODULE = "meshpipeline.engineer.routes.foam_cfd"
#: the staged surface every OpenFOAM mesher reads (metres; agents/builder/attempt._stage_surface, bodyfit staging)
SURFACE = "input.stl"
#: Opus's fix at the spot a build failed at (engineer/spot, engineer/foam_spot)
FIX = "fix_spot"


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


def _flow_of(controls: list[dict[str, Any]], ff: dict[str, Any]) -> str:
    """The flow's direction: the engineer's last flow command, else the run's own."""
    return next((str(c["direction"]) for c in reversed(controls) if c.get("op") == "flow" and c.get("direction")),
                "") or str(ff.get("flow_axis") or "")


def far_box(analysis: dict[str, Any], controls: list[dict[str, Any]], ff: dict[str, Any],
            applied: list[dict[str, Any]], notes: list[str], *, up: str | None = None) -> tuple[list[float], list[float]]:
    """The far-field box, by the platform's one far-field rule (engines/far_field), on the commanded flow axis and
    margins - else the run's declared flow axis and the rule's own margins, said. `up`: which way is up in the file."""
    from meshpipeline.engines import far_field as FF
    bmin, bmax = list(analysis["bbox_min"]), list(analysis["bbox_max"])
    flow = _flow_of(controls, ff)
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
                                  up_axis=up or ff.get("up_axis"))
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
    #: what can be done at the spot a build stopped at (engineer/session.fix_spot): each mesher its own; none here
    fixer: Any = None
    #: a build that fails, or comes out with invalid cells, stops at its spot for Opus: the engineer's session asks for it
    spots = False
    #: Opus's fixes for the build being made
    _fixes: list[dict[str, Any]] = []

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
        # the mesher's own numbers and what it adds by itself, from the runner that uses them (never copied here)
        from meshpipeline.engines.runtime import get_engine
        return {"far_field": "the platform's far-field margins in body lengths along the flow",
                **get_engine(self.name).external_defaults()}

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
        from meshpipeline.engineer.routes.hexcore import NOT_INPUTS, commands_only, flow_round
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
        flow_round(case, self.state)
        commands_only(case, None)
        return ""

    def _configure(self, run_dir: Path, case: Path, job: dict[str, Any], controls: list[dict[str, Any]],
                   applied: list[dict[str, Any]], notes: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        """This build's case written by the mesher's own configure step: (what it wrote, the plan kept beside the
        build). Round a body: the far-field box and the mesher's strategy from the engineer's commands."""
        import meshpipeline.settings.policy as polcfg
        from meshpipeline.cad.analysis import analyze_surface
        from meshpipeline.engines.far_field import flow_axis_of
        from meshpipeline.engines.ground_plane import floor_of, ground_patch_name, into_the_ground
        from meshpipeline.engines.runtime import get_engine
        from meshpipeline.engines.workspace_facts import contract_patches, contract_wall_patch, read_far_field_request
        self._stage(case, job)
        self._scripts(run_dir, case / SURFACE, applied)
        scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
        surface = self._surface(case)
        analysis = analyze_surface(surface)
        ff = read_far_field_request(case) or {}
        patches, up = self.ground(controls, contract_patches(case), ff.get("up_axis") or self.state.get("up_axis"), applied)
        floor, flow = floor_of(up), _flow_of(controls, ff)
        name = ground_patch_name(patches)
        if name and flow and (why := into_the_ground(name, floor, flow_axis_of(flow)[0])):
            return {"success": False, "error": why}, {"engine": self.name}
        dmin, dmax = far_box(analysis, controls, ff, applied, notes, up=up)
        strategy = self.strategy(controls, scene, analysis, applied, notes)
        self._last_rows(controls, applied)
        wall = contract_wall_patch(case) or "wall"
        got = get_engine(self.name).configure_mesh(
            case, geometry_file=SURFACE, strategy=strategy, wall_patch=wall,
            contract_patches=patches, args={"domain_min": dmin, "domain_max": dmax, "up_axis": up},
            cell_budget=int(strategy.pop("_cells", 0) or polcfg.CELL_HARD_LIMIT), surface=surface)
        return got, {"engine": self.name, "strategy": strategy, "wall": wall, "domain_min": dmin, "domain_max": dmax}

    def ground(self, controls: list[dict[str, Any]], patches: list[dict[str, Any]], up: str | None,
               applied: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str | None]:
        """The run's boundaries and which way is up, with the engineer's ground command over them as the hex core takes one
        (hexcore._with_ground); said as not done on a mesher that lays no ground."""
        from meshpipeline.engineer.routes.hexcore import _with_ground
        from meshpipeline.engines.ground_plane import floor_of, up_word
        from meshpipeline.engines.registry import ENGINE_CATALOG
        for c in (c for c in controls if c.get("op") == "ground"):
            on = bool(c.get("on", True))
            if on and not ENGINE_CATALOG[self.name].supports_ground_plane:
                _rows(applied, c, False, f"{self.makes.split(':')[0]} cannot stand the body on a ground: it is meshed in "
                                         "free air, with the box's floor away from it")
                continue
            got = _with_ground({"intake_patches": patches, "up_axis": up}, c, None)
            patches, up = got["intake_patches"], got["up_axis"]
            _rows(applied, c, True, f"the body stands on the ground: the box's floor lies under it (up is {up_word(floor_of(up))})"
                  if on else "no ground: the body is in free air")
        return patches, up

    def _scripts(self, run_dir: Path, surface: Path, applied: list[dict[str, Any]]) -> None:
        """Opus's scripts at the spots, on the triangles this mesher will read (engineer/surface_fix)."""
        if any(c.get("how") == "script" for c in self._fixes):
            from meshpipeline.engineer.surface_fix import scripts
            scripts(run_dir, surface, self._fixes, applied, cores=self.threads, cad=self.cad, to_mm=self.k)

    def fix(self, run_dir: Path, case: Path, controls: list[dict[str, Any]], got: dict[str, Any],
            applied: list[dict[str, Any]], notes: list[str]) -> None:
        """Opus's fixes at the spots a build before this one failed at, into the case just written. This mesher keeps no
        stage to go on from: they are not made, said."""
        for c in controls:
            if c.get("op") == FIX and not any(r.get("id") == c.get("id") for r in applied):
                _rows(applied, c, False, f"{self.makes.split(':')[0]} makes its mesh in one go: it has no stage to go on "
                                         "from at one spot")

    def configured_rows(self, got: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The applied rows brought to what the mesher's configure step wrote (none here: the commands stand)."""

    def built_rows(self, ran: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The applied rows brought to what the mesher built, from its own log (none here)."""

    def _last_rows(self, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
        """The rows of the commands this mesher has no setting for (a local rework, the rest): not done, said."""
        for c in controls:
            if c.get("op") == "exports":
                from meshpipeline.engineer.routes.hexcore import LEFT_OUT
                _rows(applied, c, True, LEFT_OUT)
            if c.get("op") == "rework":
                _rows(applied, c, False, f"{self.makes.split(':')[0]} remeshes the whole case: a rework of one "
                                         "area inside a kept mesh is the hex core's")
        from meshpipeline.engineer.routes.gmsh_cfd import unused_rows
        unused_rows(controls, applied, self.makes.split(":")[0])

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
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
            # the mesher's own case skeleton (system/controlDict and the rest), as every fresh attempt of it gets one -
            # the staged inputs copied in after are files only (19 Dec lab: cfMesh stopped on no controlDict)
            from meshpipeline.engines.registry import get_spec
            get_spec(self.name).scaffold_workspace(case)
            self._fixes = [c for c in controls if c.get("op") == FIX]
            got, plan = self._configure(run_dir, case, job, [c for c in controls if c.get("op") != FIX], applied, notes)
            if isinstance(got, dict) and got.get("success"):
                self.fix(run_dir, case, controls, got, applied, notes)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(f"the {self.makes.split(':')[0]} case could not be written: {type(exc).__name__}: {exc}")
        if not isinstance(got, dict) or not got.get("success"):
            return failed(str((got or {}).get("error") or "the mesher refused the case"))
        self.configured_rows(got, applied)
        for key in ("size_floor_note", "layers_note"):
            if got.get(key):
                notes.append(str(got[key]))
        # what the mesher's own plan decided by itself (wake, thin parts, budget raises and cuts), told with the build
        notes += [str(x) for x in got.get("told") or [] if str(x).strip()]
        write_json(out / "plan.json", {**plan, "controls": controls, "configured": {k: v for k, v in got.items() if k not in ("next",)}})
        # RUN-9 / RUN-13: a big plan meshes on a bigger or faster machine, decided before it meshes and told with the
        # build (contracts/mesh_machine.route_build)
        from meshpipeline.contracts import mesh_machine as MM
        machine = MM.route_build(case, self.planned_cells(got), engine=self.name, job_id=self.job_id)
        if machine is not None:
            notes.append(str(machine.get("words") or f"this build meshes on {MM.phrase(machine)}"))
        try:
            from meshpipeline.engineer.routes.hexcore import run_case
            from meshpipeline.engines import cfd_exports
            cfd_exports.ask(case, controls)
            ran = run_case(case, job_id=self.job_id, pass_no=self._pass(run_dir), engine=self.name)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(f"the mesh machine did not run the case: {type(exc).__name__}: {exc}")
        write_json(out / "native.json", {k: v for k, v in ran.items()
                                         if k in ("rc", "timed_out", "stalled", "log_tail", "layer_coverage",
                                                  "per_patch_layers", "stage_note", "fault_stage", "stages_kept", "oversize",
                                                  "skewed_before_layers", "faces_closed", "said")})
        if ran.get("stage_words"):
            notes.append(str(ran["stage_words"]))
        if int(ran.get("rc", 1)) != 0 or not (case / "constant" / "polyMesh" / "owner").exists():
            tail = FX.ends(ran.get("log_tail"))
            return failed("the mesher stopped making progress, so it was stopped" if ran.get("stalled") else
                          f"{self.makes.split(':')[0]} made no mesh of this case: {tail}")
        self.built_rows({**ran, "case": str(case)}, applied)
        write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                         "error": ""})
        write_json(out / "job.json", job)
        code, _s, tail = run_child(self.module, ["measure", str(out / "job.json")], stall_s=stall_s,
                                   log=out / "measure.log", watch=out)
        from meshpipeline.engineer.routes.hexcore import _result
        res = _result(out)
        r = BuildResult.from_dict({**res, "build_id": build_id, "seconds": round(time.monotonic() - t0, 1)})
        if code != 0 and r.ok:
            r.ok, r.error = False, f"the mesh was built but could not be measured ({exit_words(code)}): {tail}"
        if code == STALLED and not r.error:
            r.error = "measuring the mesh made no progress, so it was stopped"
        return r

    def planned_cells(self, configured: dict[str, Any]) -> int | None:
        """The cells this build's written case plans to make, for its machine (RUN-9 / RUN-13); None: the mesher's own
        configure step already routed it (cfMesh's run plan)."""
        return None

    def _pass(self, run_dir: Path) -> int:
        from meshpipeline.engineer.routes.hexcore import PASS_BASE
        f = run_dir / "builds" / "native_passes.txt"
        n = int(f.read_text().strip() or 0) + 1 if f.exists() else 1
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(n))
        return PASS_BASE + n


def _layers_short(case: Path) -> dict[str, Any]:
    """Where the layers fell short, from snappyHexMesh's own count on every wall face (engines/snappy/stages.SHORT); {}
    when it left none."""
    import numpy as np

    from meshpipeline.engines.snappy.stages import SHORT
    try:
        with np.load(case / SHORT) as z:
            X, N, total = z["X"] * 1e3, z["N"], int(z["total"])
    except (OSError, ValueError, KeyError):
        return {}
    near = 0.0
    if len(X) > 1:
        from scipy.spatial import cKDTree
        # (faces side by side are one place: twice the usual distance from one of them to the next)
        near = 2.0 * float(np.median(cKDTree(X).query(X, k=2)[0][:, 1]))
    places = foam_spot.groups(X, near) if near else [(x.round(4).tolist(), 1) for x in X]
    return {"faces": len(X), "of": total, "with_none": int((N <= 0).sum()), "places": len(places),
            "most_at": [{"at_mm": p, "faces": k} for p, k in places[:foam_spot.TOLD_PLACES]]}


def _heights(c: dict[str, Any], n: int, own_growth: float) -> tuple[float, dict[str, float], float | None, str, str]:
    """The layer heights one command asks snappyHexMesh for: (growth, the strategy's `first_layer_m` or `stack_m`, the
    whole stack in metres (None: no height asked), the words, why it cannot all hold: '' when it can)."""
    g = max(float(c.get("growth") or own_growth), 1.0)
    first, total = (float(c[k]) * 1e-3 if c.get(k) else None for k in ("first_mm", "total_mm"))
    if first is None and total is None:
        return g, {}, None, "", ""

    def stack(rate: float) -> float:
        return float(first or 0.0) * sum(rate ** k for k in range(n))
    clash = ""
    if first is not None and total is not None:
        if not c.get("growth") and n > 1 and total >= n * first:
            lo, hi = 1.0, 2.0                             # the growth that makes both hold
            while stack(hi) < total:
                hi *= 2.0
            for _ in range(60):
                g = (lo + hi) / 2.0
                lo, hi = (g, hi) if stack(g) < total else (lo, g)
        elif abs(stack(g) - total) > 0.02 * total:
            clash = (f"not all of it can hold: {n} layers from {_mm(first)} growing {g:g} are {_mm(stack(g))} in all, "
                     f"not the {_mm(total)} asked; the first layer was kept")
    if first is not None:
        return g, {"first_layer_m": first}, stack(g), (f", the first {_mm(first)} high, {_mm(stack(g))} in all"), clash
    return g, {"stack_m": float(total or 0.0)}, total, f", {_mm(float(total or 0.0))} in all", ""


def _layer_rows(c: dict[str, Any], scene: dict[str, Any], applied: list[dict[str, Any]], words: str) -> None:
    whole = _whole_wall(c.get("where"), scene)
    _rows(applied, c, whole, words + ("" if whole else " (not as asked: this mesher lays its layers on the whole wall, "
                                                         "not on single faces)"))


def _faults(out: Path) -> int:
    """The checkMesh faults a measured build was left with (its quality record's fatal checks), 0 when none or unread."""
    try:
        q = json.loads((out / "case" / "mesh_quality.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return len(q.get("fatal") or [])


def layer_faults(out: Path) -> str:
    """Why a snappyHexMesh build is made again with the layer stage's cell check on: it added layers under the balanced
    bars and checkMesh found faults (which, and where, in mm); '' when not."""
    try:
        q = json.loads((out / "case" / "mesh_quality.json").read_text(encoding="utf-8"))
        plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    fatal = [str(f) for f in q.get("fatal") or []]
    strategy = plan.get("strategy") or {}
    if not fatal or strategy.get("quality") == "strict" or strategy.get("n_layers") == 0:
        return ""
    if any(f.startswith("case dicts") for f in fatal):
        return ""
    at = "; ".join("(" + ", ".join(f"{float(v) * 1e3:.1f}" for v in p[:3]) + ") mm"
                   for p in (q.get("fatal_points") or [])[:3])
    return (f"the first build's checkMesh found {', '.join(fatal)}" + (f" at {at}" if at else "")
            + ", a fault the layer stage can make with its cell check off")


class SnappyCfd(FoamCfd):
    """snappyHexMesh: hexahedra cut to the wall, split hexahedra and polyhedra where cells are cut, layers added after
    snapping. Sizes are levels: each halves the background cell."""

    name = "snappy"
    makes = "snappyHexMesh: hexahedra cut to the wall, polyhedra where cells are cut"
    #: set while a build is made again with the layer stage's cell check on (layer_faults)
    strict_again = False
    #: the module that says and fixes the spots (engineer/session.fix_spot)
    fixer: Any = foam_spot
    #: a build that fails, or comes out with invalid cells, stops at its spot for Opus (engineer/foam_spot): the
    #: engineer's session asks for it. Off, the build gets itself through (the layer stage's check, once)
    spots = False
    #: the layers command in force: (its row, the layers, the whole stack in metres or None), for built_rows
    _asked_layers: tuple[dict[str, Any], int, float | None] | None = None
    #: the wall size in force: (its row, metres), for configured_rows
    _wall_asked: tuple[dict[str, Any], float] | None = None

    def configured_rows(self, got, applied) -> None:
        """A wall size the case was not written with (coarser than what seals the body, finer than the cells allowed
        for) is said as not done, with the size written."""
        from meshpipeline.engineer import foam_spot as FS
        if self._wall_asked is None:
            return
        row, asked = self._wall_asked
        wrote = (FS.wall_cell_mm(got) or 0.0) * 1e-3
        if wrote > 0 and round(abs(math.log2(wrote / asked)), 2) > 0.5:          # (sizes come in halvings: the nearest one)
            row["done"] = False
            row["note"] = (f"wall cells of {_mm(wrote)} written, not the {_mm(asked)} asked: "
                           + ("the body needs cells this fine to be closed" if wrote < asked else
                              "finer ones do not fit the cells this case may have (a larger count_target lets them)"))

    def _layers_asked(self, row: dict[str, Any], n: int, stack: float | None, clash: str) -> None:
        if self._asked_layers is not None and self._asked_layers[0].get("id") != row.get("id"):
            was = self._asked_layers[0]
            was["done"], was["note"] = False, "not kept: the layers set after it are the ones built"
        if clash:
            row["done"], row["note"] = False, f"{clash}; {row['note']}"
        self._asked_layers = (row, n, stack)

    def built_rows(self, ran, applied) -> None:
        """The layers row says what was asked and what snappyHexMesh says it built, count and height, and where it fell
        short: Opus judges whether that is good enough. Done only when it is what was asked - every wall face with every
        layer, the height the same in the digits snappyHexMesh's own table gives. What closing faces did is said too."""
        shut = dict(ran.get("faces_closed") or {})
        for r in applied:
            if shut and r.get("how") == "close":
                r["done"] = int(shut.get("left") or 0) < int(shut.get("flagged") or 0)
                r["note"] += (f": {shut.get('flagged')} flagged, {shut.get('left')} left; {shut.get('points_moved')} points "
                              f"of the mesh moved, {_mm(float(shut.get('farthest_mm') or 0.0) * 1e-3)} at most"
                              + "; the face most out of square: " + " degrees before, ".join(
                                  f"{float(v):.3g}" for v in shut.get("non_ortho") or ()) + " after"
                              + ("; closing the rest would leave a worse face, so it was not made" if shut.get("left") else ""))
        if self._asked_layers is None:
            return
        row, n, stack = self._asked_layers
        per = [p for p in (ran.get("per_patch_layers") or {}).values() if int(p.get("layers_target") or 0) == n]
        faces = sum(int(p.get("faces") or 0) for p in per)
        if not n or not any(r is row for r in applied):
            return
        if not faces:
            row["done"], row["note"] = False, f"{row['note']}; none was built on the wall"
            return
        layers, high = (sum(float(p.get(k) or 0.0) * int(p["faces"]) for p in per) / faces
                        for k in ("layers", "thickness_m"))
        row["asked"] = {"layers": n, **({"height_mm": float(f"{stack * 1e3:.3g}")} if stack else {})}
        row["built"] = {"layers": round(layers, 2), "height_mm": float(f"{high * 1e3:.3g}")}
        row["note"] += f"; built: {layers:.2f} layers and {_mm(high)} in all, on average over the wall"
        short = _layers_short(Path(str(ran.get("case") or "")))
        if short:
            row["short"] = short
            row["note"] += (f"; {short['faces']:,} of {short['of']:,} wall faces have fewer layers than asked"
                            f" ({short['with_none']:,} have none)"
                            + (", most of them at " + ", ".join(
                                f"({', '.join(f'{v:.4g}' for v in p['at_mm'])}) mm: {p['faces']:,}"
                                for p in short["most_at"]) if short["most_at"] else ""))
        full = not short["faces"] if short else layers >= n
        if not full or (stack and float(f"{high:.3g}") < float(f"{stack:.3g}")):
            row["done"] = False

    def fix(self, run_dir, case, controls, got, applied, notes) -> None:
        from meshpipeline.engineer import foam_spot as FS
        FS.write(case, run_dir, controls, got, run_dir / "scene" / "scene.npz", applied, notes)

    def _stopped(self, run_dir: Path, build_id: str, r: BuildResult, *, fixes: bool) -> BuildResult:
        """The spot this build failed at or left invalid cells at, told to Opus instead of a second try of ours."""
        from meshpipeline.engineer import foam_spot as FS
        out = run_dir / "builds" / build_id

        def of(name: str) -> dict[str, Any]:
            try:
                return dict(json.loads((out / name).read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError):
                return {}
        nat, plan, q = of("native.json"), of("plan.json"), of("case/mesh_quality.json")
        scene = json.loads((run_dir / "scene" / "scene.json").read_text(encoding="utf-8"))
        cell, points = FS.wall_cell_mm(plan.get("configured") or {}), []
        stage, count = str(nat.get("fault_stage") or ""), 0
        more_: dict[str, Any] = {}
        if r.ok:
            fatal, skewed = [str(x) for x in q.get("fatal") or []], int(q.get("skew_faces") or 0)
            kept_so = any(c.get("how") == "as_is" for c in FS.of(plan.get("controls") or [])) and not fatal
            if not fatal and (not skewed or kept_so):
                if skewed:
                    r.notes.append(f"{skewed} faces stay more skewed than OpenFOAM's check allows, the worst "
                                   f"{float(q.get('max_skewness') or 0):.3g}: kept as it is, by choice")
                return r
            at = [[float(v) * 1e3 for v in p[:3]] for p in q.get("fatal_points") or []]
            points = at + [[float(v) * 1e3 for v in p[:3]] for p in q.get("skew_points") or []]
            count, kind = max(len(at), len(fatal)) + skewed, stage or "layered"
            found = [*([", ".join(fatal) + (f" ({len(at)} cells or faces)" if at else "")] if fatal else []),
                     *([f"{skewed} faces more skewed than it allows (the worst {float(q.get('max_skewness') or 0):.3g})"]
                       if skewed else [])]
            before = int(nat.get("skewed_before_layers") or 0)
            why = f"checkMesh found {' and '.join(found)}; made by {FS.WHY.get(kind, kind)}" + (
                ", so they were there before any layer" if kind == "snapped" else
                f", but {before} of the skewed ones were there before the layers" if before else ", the stage before had none")
            more_ = {"mesh_is_valid_but_for_skewed_faces": True} if not fatal else {}
            if (out / "case" / "constant" / "polyMesh" / "owner").is_file():
                more_["finished_mesh_kept"] = True
        elif not nat or str(nat.get("stage_note") or "").startswith("split"):
            kind, why = "fix" if fixes else "case", r.error
        else:
            kind = stage or "start"
            big = dict(nat.get("oversize") or {})
            why = f"snappyHexMesh stopped while {FS.WHY[kind]}: {nat.get('said') or r.error}" if kind in FS.WHY else r.error
            if big:
                kind = "too big"
                why = (f"it was stopped at {int(big.get('cells') or 0):,} cells ({big.get('stage') or 'while meshing'}), "
                       f"far over the {int(big.get('budget') or 0):,} it was planned for: coarser cells, or a larger "
                       "count_target")
        from meshpipeline.engineer import surface_fix as SF
        from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
        surface = out / "case" / (FLUID_BOUNDARY if getattr(self, "flow", "") == "internal" else SURFACE)
        if points:
            there = FS.wall_cells_at(out / "mesh_facts.npz", points, float(cell)) if cell else []
            why += SF.at_places(surface, points, statistics.median(there) if there else cell)      # (as built there)
        elif kind not in ("too big", "fix"):      # (a fix that could not be made says why itself; the spot stands)
            at, n, more = SF.on_surface(surface, count)
            if kind in FS.WHY and not r.ok:
                # (a stage that crashed names no place: what the surface has is told as that, never as where it crashed)
                more_.update(crashed=True, the_surface_it_was_given=more.strip(". "), faults_of_that_surface=[
                    {"at_mm": p, "how_many": k} for p, k in FS.groups(at, FS.JOIN_CELLS * float(cell or 1.0))[:FS.TOLD_PLACES]])
            else:
                points, count, why = at, n, why + more
        FS.say(out, why=why, kind=kind, scene=scene, scene_npz=run_dir / "scene" / "scene.npz", cell_mm=cell,
               points_mm=points, count=count, **more_, stages=[
                   s for s in ("castellated", "snapped")
                   if s in (nat.get("stages_kept") or []) or s in FS.stages_kept(run_dir, plan.get("controls") or [])])
        r.ok, r.error = False, f"stopped at one spot: {why}"
        res = of("result.json")
        write_json(out / "result.json", {**res, "ok": False, "error": r.error})
        return r

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        """THE LAYER STAGE'S OWN FAULTS, MENDED ONCE (ASM9, 21 Dec: the balanced bars leave the tet check off in the
        layer stage; a 0.2 mm wedge between two touching bodies came out with one wrongly oriented face, checkMesh
        called the mesh invalid; the same case with no layers had no such fault, and with the tet check on in the layer
        stage too it had none, layers 2.89 of 3 instead of 2.93). When a build with layers under the balanced bars ends
        with checkMesh faults, it is built once more with the strict bars - never the same settings twice - and the
        build with fewer faults is kept, said in one line."""
        from meshpipeline.engineer import foam_spot as FS
        self._asked_layers = self._wall_asked = None
        self.strict_again = any(c.get("how") == "layer_check" for c in FS.of(controls))
        try:
            r = super().build(run_dir, build_id, controls, stall_s=stall_s)
        finally:
            self.strict_again = False
        out = run_dir / "builds" / build_id
        if self.spots:
            if r.ok and FS.cells_built(run_dir, out, controls, r.applied):
                write_json(out / "result.json", {**json.loads((out / "result.json").read_text(encoding="utf-8")),
                                                 "applied": r.applied})
            return self._stopped(run_dir, build_id, r, fixes=bool(FS.of(controls)))
        why = layer_faults(out) if r.ok else ""
        if not why:
            return r
        first = out.with_name(f"{build_id}_balanced")
        shutil.rmtree(first, ignore_errors=True)
        out.rename(first)
        self.strict_again = True
        try:
            again = super().build(run_dir, build_id, controls, stall_s=stall_s)
        finally:
            self.strict_again = False
        left = _faults(out) if again.ok else None
        if left is None or left >= _faults(first):
            shutil.rmtree(out, ignore_errors=True)
            first.rename(out)
            r.notes.append(f"{why}; it was built again with the layer stage's cell check on (snappyHexMesh's strict "
                           "bars) and that did not leave fewer faults, so the first build stands")
            r.seconds = round(r.seconds + again.seconds, 1)
            return r
        shutil.rmtree(first, ignore_errors=True)
        again.notes.append(f"{why}; it was built again with the layer stage's cell check on (snappyHexMesh's strict "
                           f"bars): {left} checkMesh fault(s) left")
        again.seconds = round(r.seconds + again.seconds, 1)
        return again

    def planned_cells(self, configured: dict[str, Any]) -> int | None:
        # the case's maxGlobalCells: the pass budget, the engineer's count and the mesher's own raises included (RUN-13)
        return int(configured.get("max_cells") or 0) or None

    def strategy(self, controls, scene, analysis, applied, notes):
        from meshpipeline.cad.analysis import recommend_refinement
        s: dict[str, Any] = {}
        count = next((c for c in reversed(controls) if c.get("op") == "count_target" and c.get("elements")), None)
        if count is not None:
            from meshpipeline.engines.snappy.snappy_runner import COUNT_SET
            s["max_cells"], s[COUNT_SET] = int(count["elements"]), True
            _rows(applied, count, True, f"the case is planned for about {int(count['elements']):,} cells (max_cells; "
                                        "snappyHexMesh may build more where the wall needs it - the built count is "
                                        "measured)")
        import meshpipeline.settings.policy as polcfg
        base = float(recommend_refinement(analysis, max_cells=int(s.get("max_cells", polcfg.CELL_HARD_LIMIT)))
                     ["base_cell"])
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
                self._wall_asked = (applied[-1], wall_m)
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["n_layers"] = n
            words = f"{n} layers on the wall" if n else "no boundary layers"
            from meshpipeline.engines.snappy.snappy_runner import EXTERNAL_EXPANSION
            s.pop("first_layer_m", None)
            s.pop("stack_m", None)
            clash, stack = "", None
            if n:
                g, high, stack, said, clash = _heights(c, n, EXTERNAL_EXPANSION)
                s.update(high)
                if c.get("growth") or high:
                    s["expansion_ratio"] = g          # snappyHexMesh's expansionRatio: the engineer's growth, as built
                    words += f", growing {g:.4g}"
                words += said
            _layer_rows(c, scene, applied, words)
            self._layers_asked(applied[-1], n, stack, clash)
        for c in controls:
            if c.get("op") == "quality_limits":
                from meshpipeline.engines.snappy.snappy_runner import MAX_INTERNAL_SKEWNESS as _SKEW
                skew = c.get("max_skewness")
                if skew is not None and float(skew) <= float(_SKEW):
                    s["quality"] = "strict"
                    _rows(applied, c, True, f"snappyHexMesh's strict quality controls (checkMesh skewness under "
                                            f"{_SKEW:g})")
                else:
                    _rows(applied, c, False, "not applied: snappyHexMesh has its balanced and strict quality controls "
                                             f"only (strict: skewness under {_SKEW:g}); the built figures are measured")
        if "surface_level" not in s:
            notes.append(f"wall cells: snappyHexMesh's own level from the part (background cell {_mm(base)})")
        if self.strict_again:
            s["quality"] = "strict"
        return s


class CfMeshCfd(FoamCfd):
    """cfMesh (cartesianMesh): hexahedra inside, polyhedra at the wall, layers. Sizes are absolute cells, refined by
    halving."""

    name = "cfmesh"
    makes = "cfMesh: hexahedra inside, polyhedra at the wall"

    fixer: Any = CFMESH

    def _configure(self, run_dir, case, job, controls, applied, notes):
        """Opus's fix "cells" is a size in the fluid round the places, which cfMesh takes as one of its own regions."""
        from meshpipeline.engineer.surface_fix import cell_spheres
        ids = set()
        for c in self._fixes:
            if c.get("how") == "cells":
                balls, size = cell_spheres(run_dir, c)
                controls = [*controls, {"id": c.get("id"), "op": "size", "size_mm": size, "where": [{"sphere": b} for b in balls]}]
                ids.add(c.get("id"))
        got = super()._configure(run_dir, case, job, controls, applied, notes)
        for r in applied:
            if r.get("id") in ids:
                r["op"] = FIX
        return got

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        r = super().build(run_dir, build_id, controls, stall_s=stall_s)
        if not self.spots:
            return r
        from meshpipeline.engineer import surface_fix as SF
        from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
        out = run_dir / "builds" / build_id
        try:
            cell = float(json.loads((out / "plan.json").read_text())["configured"].get("wall_cell_size") or 0) * 1e3
        except (OSError, ValueError, KeyError, TypeError):
            cell = 0.0
        return SF.stopped(run_dir, build_id, r, makes=self.makes, cell_mm=cell or None, fixes=bool(self._fixes),
                          surface=out / "case" / (FLUID_BOUNDARY if getattr(self, "flow", "") == "internal" else SURFACE))

    def strategy(self, controls, scene, analysis, applied, notes):
        s: dict[str, Any] = {}
        features: list[dict[str, Any]] = []
        self._wall_row: tuple[dict[str, Any], float] | None = None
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
                self._wall_row = (applied[-1], cell)
        if features:
            s["features"] = features
        count = next((c for c in reversed(controls) if c.get("op") == "count_target" and c.get("elements")), None)
        if count is not None:
            s["_cells"] = int(float(count["elements"]))
            _rows(applied, count, True, f"cfMesh's plan is held to about {s['_cells']:,} cells (its own estimate; the "
                                        "built count is measured)")
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["n_layers"] = n
            words = f"{n} layers on the wall" if n else "no boundary layers"
            if n and c.get("growth"):
                s["thickness_ratio"] = float(c["growth"])
                words += f" growing {float(c['growth']):g}"
            first = c.get("first_mm")
            if n and not first and c.get("total_mm"):         # (the height of all of them: the first one that makes it)
                from meshpipeline.engineer.routes.hexcore import _stack
                from meshpipeline.engines.cfmesh.cfmesh_runner import DEFAULT_LAYER_GROWTH
                first = _stack({**c, "growth": c.get("growth") or DEFAULT_LAYER_GROWTH}, {})[2] * 1e3
                words += f", {float(c['total_mm']):g} mm in all"
            if n and first:
                s["first_layer_thickness"] = float(first) * 1e-3
                words += f", first layer {float(first):.3g} mm"
            _layer_rows(c, scene, applied, words)
        for c in controls:
            if c.get("op") != "quality_limits":
                continue
            if c.get("max_non_ortho") is not None:
                # the near-edge rescue's edge on the mesh machine (cfmesh_runner.QUALITY_LIMIT_FILE)
                s["max_non_ortho"] = float(c["max_non_ortho"])
                _rows(applied, c, True, f"cfMesh has no quality setting while meshing; a built mesh past "
                                        f"{float(c['max_non_ortho']):g} degrees of non-orthogonality gets cfMesh's own "
                                        "second tries (its optimiser, a re-mesh that protects the layers), the best "
                                        "measured kept; the built figures are measured")
            else:
                _rows(applied, c, False, "not applied: cfMesh acts on a non-orthogonality limit only (its near-edge "
                                         "second tries); the built figures are measured")
        if "wall_cell" not in s:
            notes.append("wall cells: cfMesh's own size from the part's wetted area and the cells it may spend")
        return s

    def configured_rows(self, got: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The commanded wall cell's row says the wall cell cfMesh's case was written with, when that is not the one
        commanded (its halvings from the background, a passage's caps): the reason is in the build's notes."""
        commanded = getattr(self, "_wall_row", None)
        wrote = got.get("wall_cell_size")
        if commanded is None or not wrote:
            return
        row, asked = commanded
        if abs(float(wrote) - asked) > max(1e-3 * asked, 1e-6):
            row["note"] = (f"wall cells of {_mm(float(wrote))} written, not the {_mm(asked)} commanded (the reason is "
                           "in this build's notes; the built size is measured)")


#: the engineer's OpenFOAM routes round a body, by engine name
ROUTES: dict[str, type[FoamCfd]] = {"snappy": SnappyCfd, "cfmesh": CfMeshCfd}


# ------------------------------------------------------------------------------------------- through a part
#: the patch files the inside routes stage each opening and the wall into, under the build's case
INSIDE_PATCHES = "_inside_patches"


def _bore_m(rec: dict[str, Any]) -> float:
    """The passage the mesher's own wall cell is sized from: the narrowest inlet's hydraulic diameter (metres), else the
    narrowest opening's, else a quarter of the fluid's smallest side."""
    from meshpipeline.engines.bodyfit.internal_plan import hydraulic_diameter
    roles = rec.get("roles") or {}
    rows = [(str(roles.get(n) or ""), float(o.get("flow_area") or o.get("area") or 0.0))
            for n, o in (rec.get("openings") or {}).items() if isinstance(o, dict)]
    inlets = [a for r, a in rows if r == "inlet" and a > 0.0] or [a for _r, a in rows if a > 0.0]
    if inlets:
        return hydraulic_diameter(min(inlets))
    lo, hi = rec.get("bbox_min") or [0, 0, 0], rec.get("bbox_max") or [1, 1, 1]
    return max(min(float(hi[i]) - float(lo[i]) for i in range(3)) / 4.0, 1e-6)


class _Inside(FoamCfd):
    """Flow through a part on an OpenFOAM mesher the user named: the fluid the run found once (engines/bodyfit/
    internal.stage_fluid, the same staging the hex core plans from), each opening its own patch under the user's
    name, the wall the fluid touches; the case written by that mesher's own internal configure step from the
    engineer's commands, run where the CFD mesher runs and measured as the hex core's inside builds are. Mixed in
    before the mesher's round-a-body route."""

    flow = "internal"
    #: a chat on this route settles no other engine (engineer/catalog.connected)
    also_builds: tuple[str, ...] = ()

    def job_words(self) -> str:
        return (f"This is INTERNAL flow on {self.makes.split(':')[0]}, the mesher the user asked for: the fluid fills "
                "the part's inside and flows between its openings (the named inlets and outlets below). There is no "
                "far-field box, no ground and no flow axis to set. " + self.makes.split(":", 1)[-1].strip().capitalize()
                + "; boundary layers on the whole wetted wall.")

    def named(self) -> list[dict[str, Any]]:
        from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
        return HexCoreInternal.named(self)  # type: ignore[arg-type]

    def _staged_base(self, run_dir: Path) -> tuple[str, str]:
        from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
        return HexCoreInternal._staged_base(self, run_dir)  # type: ignore[arg-type]

    def _patch_files(self, case: Path, rec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """(the wall's name, each patch's triangle file in the build's case): the wall as the staged one-file boundary
        holds it (every blind face and left-out opening folded in), each opening its staged lid."""
        from meshpipeline.cad.stl_io import read_stl_solids, write_stl_binary
        from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY, _abs
        wall = str(rec.get("wall_name") or "wall")
        here = case / INSIDE_PATCHES
        here.mkdir(parents=True, exist_ok=True)
        srcs: dict[str, Any] = {}
        for k, v in (rec.get("stls") or {}).items():
            srcs[wall if k in ("wall", wall) else str(k)] = str(_abs(case, str(v)))
        try:
            solids = read_stl_solids(case / FLUID_BOUNDARY) if (case / FLUID_BOUNDARY).exists() else {}
        except Exception:  # noqa: BLE001 - the staged wall file stands
            solids = {}
        import numpy as np
        tris = np.asarray(solids.get(wall) or [], float).reshape(-1, 3, 3)
        if len(tris):
            write_stl_binary(here / "wall.stl", tris)
            srcs[wall] = str(here / "wall.stl")
        return wall, srcs

    def _configure(self, run_dir: Path, case: Path, job: dict[str, Any], controls: list[dict[str, Any]],
                   applied: list[dict[str, Any]], notes: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        from meshpipeline.engineer.routes.hexcore import commands_only
        from meshpipeline.engineer.routes.hexcore_internal import NO_BOX, copy_staged
        from meshpipeline.engines.bodyfit.internal import read_staged
        base, why = self._staged_base(run_dir)
        if not base:
            return {"success": False, "error": why}, {}
        self.base = base
        if not copy_staged(Path(base), case):
            return {"success": False, "error": "the fluid inside the part was not found before this build"}, {}
        commands_only(case, None)
        rec = dict((read_staged(case) or {}).get("rec") or {})
        if not rec.get("interior_point") or not rec.get("stls"):
            return {"success": False, "error": "the fluid inside the part was not found before this build"}, {}
        scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
        if self._fixes:
            from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
            self._scripts(run_dir, case / FLUID_BOUNDARY, applied)
        wall, srcs = self._patch_files(case, rec)
        for c in controls:
            if c.get("op") in ("flow", "domain", "ground"):
                _rows(applied, c, False, NO_BOX)
        strategy = self.inside_strategy(controls, scene, rec, applied, notes)
        self._last_rows(controls, applied)
        got = self.write_inside(case, rec, wall, srcs, strategy)
        roles = rec.get("roles") or {}
        # each opening as the case's patch is named (the meshers' surface names: letters, digits and _)
        ports = [{"name": _surface_name(n), "role": str(roles.get(n) or "outlet")} for n in srcs if n != wall]
        return got, {"engine": self.name, "flow": "internal", "strategy": strategy, "wall": wall, "ports": ports}

    def inside_strategy(self, controls, scene, rec, applied, notes) -> dict[str, Any]:
        raise NotImplementedError

    def write_inside(self, case: Path, rec: dict[str, Any], wall: str, srcs: dict[str, Any],
                     strategy: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


def _surface_name(name: str) -> str:
    """An opening's name as the meshers name its surface: ASCII letters, digits and _, every other character _."""
    return "".join(ch if (ch.isascii() and ch.isalnum()) or ch == "_" else "_" for ch in name) or name


def _box_of_region(r: dict[str, Any]) -> tuple[list[float], list[float], str] | None:
    """A region in the fluid (the engineer's mm) as the box round it, in metres, with what it was."""
    from meshpipeline.engineer.routes.hexcore import _region_m
    got = _region_m(r)
    if got is None:
        return None
    kind, v = next(iter(got.items()))
    if kind == "box":
        return [min(v[i], v[i + 3]) for i in range(3)], [max(v[i], v[i + 3]) for i in range(3)], "the box"
    if kind == "sphere":
        return [v[i] - v[3] for i in range(3)], [v[i] + v[3] for i in range(3)], "the box round the sphere"
    rad = max(v[6:]) if len(v) > 6 else 0.0
    return ([min(v[i], v[i + 3]) - rad for i in range(3)], [max(v[i], v[i + 3]) + rad for i in range(3)],
            f"the box round the {kind}")


class SnappyInside(_Inside, SnappyCfd):
    """snappyHexMesh through a part: the background box round the fluid, castellated to the wall and the openings,
    cut at the point inside the fluid the staging found, snapped, layers added. Sizes are levels: each halves the
    background cell; the cells touching the wall are one level finer than the wall's own in a band eight cells deep."""

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.snappy import snappy_runner as R
        return {"wall_cells": {"rule": f"the narrowest inlet's hydraulic diameter over {R.INTERNAL_CELLS_ACROSS}, "
                               "halved again in a band of cells along the wall (snappyHexMesh's near-wall band)"},
                "openings": "each opening its own patch, refined until its mouth stays open",
                "layers": {"count": R.INTERNAL_LAYERS, "growth": R.INTERNAL_EXPANSION,
                           "rule": f"{R.INTERNAL_LAYERS} layers growing {R.INTERNAL_EXPANSION:g}, the last "
                                   f"{R.INTERNAL_LAST_LAYER_REL:g} of the wall cell, on the whole wetted wall"},
                "cells_without_asking": _cell_limit(),
                "not_on_this_mesher": "a far-field box, a ground, a flow axis, sizes on single faces, layers on "
                                      "chosen faces only (count 0 for none); a region in the fluid is refined as the "
                                      "box round it"}

    def inside_strategy(self, controls, scene, rec, applied, notes) -> dict[str, Any]:
        from meshpipeline.engines.snappy import snappy_runner as R
        bore = _bore_m(rec)
        wall_m = bore / R.INTERNAL_CELLS_ACROSS / 2.0      # the cells on the wall: the near-wall band's
        s: dict[str, Any] = {"max_cells": _cell_limit(), "quality": "balanced", "n_layers": R.INTERNAL_LAYERS,
                             "expansion": R.INTERNAL_EXPANSION, "last_layer_rel": R.INTERNAL_LAST_LAYER_REL}
        sized = False
        for c in controls:
            if c.get("op") == "count_target" and c.get("elements"):
                s["max_cells"] = int(float(c["elements"]))
                _rows(applied, c, True, f"snappyHexMesh may make at most {s['max_cells']:,} cells (maxGlobalCells: it "
                                        "stops refining there); the wall cell sets how fine it is - the built count "
                                        "is measured")
        boxes: list[tuple[dict[str, Any], float, list, list, str]] = []
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            size = float(c["size_mm"]) * 1e-3
            regions = [w for w in c.get("where") or [] if isinstance(w, dict)]
            if regions:
                for r in regions:
                    got = _box_of_region(r)
                    if got is not None:
                        boxes.append((c, size, got[0], got[1], got[2]))
                if not any(b[0] is c for b in boxes):
                    _rows(applied, c, False, "not applied: the region could not be read (a box, sphere, cylinder, "
                                             "cone or point with a radius)")
            elif not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "not applied: snappyHexMesh's settings here size the whole wall, not single "
                                         "faces; set the size on the whole wall, or use the hex core for one face")
            else:
                wall_m, sized = size, True
                _rows(applied, c, True, f"wall cells of {_mm(size)} in a band along the wall, twice that beyond it "
                                        "(snappyHexMesh sizes in halvings; the built size is measured)")
        if not sized:
            notes.append(f"wall cells: snappyHexMesh's own size inside a part, {_mm(wall_m)} (the inlet's "
                         f"{_mm(bore)} bore over {R.INTERNAL_CELLS_ACROSS}, halved along the wall)")
        s["wall_m"] = wall_m
        thin = []
        for c, size, lo, hi, what in boxes:
            bump = max(1, int(round(math.log2(max(2.0 * wall_m / size, 1.0)))))
            thin.append({"min": lo, "max": hi, "level_bump": bump})
            _rows(applied, c, True, f"cells of about {_mm(2.0 * wall_m / 2 ** bump)} in {what} (snappyHexMesh refines "
                                    f"{bump} level(s) past the wall's there; the built size is measured)")
        s["boxes"] = thin
        for c in controls:
            if c.get("op") != "layers":
                continue
            if not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "inside a part the layers grow on the whole wetted wall, not on chosen faces "
                                         "only: set them on the wall (count 0 for none)")
                continue
            n = int(c.get("count") if c.get("count") is not None else R.INTERNAL_LAYERS)
            s["n_layers"] = max(0, n)
            words = f"{n} layers on the whole wetted wall" if n else "no boundary layers"
            s.pop("first_layer_m", None)
            s.pop("stack_m", None)
            clash, stack = "", None
            if n:
                g, high, stack, said, clash = _heights(c, n, R.INTERNAL_EXPANSION)
                s.update(high)
                if c.get("growth") or high:
                    s["expansion"] = g
                    words += f", growing {g:.4g}"
                words += said
            _rows(applied, c, True, words)
            self._layers_asked(applied[-1], n, stack, clash)
        for c in controls:
            if c.get("op") == "quality_limits":
                from meshpipeline.engines.snappy.snappy_runner import MAX_INTERNAL_SKEWNESS as _SKEW
                skew = c.get("max_skewness")
                if skew is not None and float(skew) <= float(_SKEW):
                    s["quality"] = "strict"
                    _rows(applied, c, True, f"snappyHexMesh's strict quality controls (checkMesh skewness under "
                                            f"{_SKEW:g})")
                else:
                    _rows(applied, c, False, "not applied: snappyHexMesh has its balanced and strict quality controls "
                                             f"only (strict: skewness under {_SKEW:g}); the built figures are measured")
        if self.strict_again:
            s["quality"] = "strict"
        return s

    def write_inside(self, case, rec, wall, srcs, strategy) -> dict[str, Any]:
        from meshpipeline.engines.bodyfit.internal_plan import hydraulic_diameter
        from meshpipeline.engines.snappy import snappy_runner as R
        prep = R.prepare_surface_internal(case, surfaces_src=srcs)
        level = R.INTERNAL_SURFACE_LEVEL
        planned = 2.0 * float(strategy["wall_m"])          # the wall's level; the band along it is one finer
        sizes = {n: hydraulic_diameter(float(o.get("flow_area") or o.get("area") or 0.0))
                 for n, o in (rec.get("openings") or {}).items()
                 if isinstance(o, dict) and float(o.get("flow_area") or o.get("area") or 0.0) > 0.0}
        summary = R.render_internal_case(
            case, names=prep["names"], features=prep["features"], wall_key=wall,
            interior_point=rec["interior_point"], bbox_min=rec["bbox_min"], bbox_max=rec["bbox_max"],
            base_cell=planned * 2 ** level, surface_level=level, feature_level=level + 1,
            n_layers=int(strategy["n_layers"]), last_layer_rel=float(strategy["last_layer_rel"]),
            max_cells=int(strategy["max_cells"]), quality=str(strategy["quality"]), port_sizes=sizes,
            thin_regions=list(strategy.get("boxes") or []), expansion_ratio=float(strategy["expansion"]),
            first_layer_m=strategy.get("first_layer_m"), stack_m=strategy.get("stack_m"))
        return {"success": True, **summary}


class CfMeshInside(_Inside, CfMeshCfd):
    """cfMesh through a part: the fluid's own closed boundary (the wall and each opening's lid), filled with hexahedra
    inside and polyhedra at the wall, every passage that carries an opening meshed (cartesianMesh has no seed point)."""

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.cfmesh.cfmesh_runner import CFMESH_CELLS_ACROSS
        return {"wall_cells": f"cfMesh's own size inside a part: about {CFMESH_CELLS_ACROSS:g} cells across the passages "
                              "it measures on the staged wall, refined by halving from its background cell",
                "openings": "each opening its own patch",
                "layers": "cfMesh's own standard stack on the whole wetted wall when no layers are set",
                "cells_without_asking": _cell_limit(),
                "not_on_this_mesher": "a far-field box, a ground, a flow axis, sizes on single faces, layers on "
                                      "chosen faces only (count 0 for none)"}

    def inside_strategy(self, controls, scene, rec, applied, notes) -> dict[str, Any]:
        s = self.strategy([c for c in controls if c.get("op") != "layers" or _whole_wall(c.get("where"), scene)],
                          scene, {}, applied, notes)
        for c in controls:
            if c.get("op") == "layers" and not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "inside a part the layers grow on the whole wetted wall, not on chosen faces "
                                         "only: set them on the wall (count 0 for none)")
        return s

    def write_inside(self, case, rec, wall, srcs, strategy) -> dict[str, Any]:
        from meshpipeline.cad.internal_surface import bound_patches
        from meshpipeline.engines.cfmesh import cfmesh_runner as C
        from meshpipeline.engines.region_check import record_port_openings, trusted_declaration
        from meshpipeline.engines.workspace_facts import contract_patches, contract_wall_patch
        decl = bound_patches(case, [p for p in self.state.get("intake_patches") or [] if isinstance(p, dict)])
        bore = not rec.get("fluid_domain")
        sizing = trusted_declaration(decl, record_port_openings(case, rec.get("openings"), bore=bore,
                                                                intake_patches=decl))
        cells = int(strategy.pop("_cells", 0) or 0) or _cell_limit()
        return C.configure_staged(case, t=rec, srcs=srcs, wall_key=wall, declaration=decl,
                                  sizing_declaration=sizing, strategy=strategy,
                                  wall_patch=contract_wall_patch(case) or wall,
                                  contract_patches=contract_patches(case), args={}, cell_budget=cells)


def _cell_limit() -> int:
    import meshpipeline.settings.policy as polcfg
    return int(polcfg.CELL_HARD_LIMIT)


#: the engineer's OpenFOAM routes through a part, by engine name (engines/cfd_engineer.THROUGH_A_PART)
INSIDE_ROUTES: dict[str, type[FoamCfd]] = {"snappy": SnappyInside, "cfmesh": CfMeshInside}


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
        if not (ws / "mesh_quality.json").exists():
            # AN UNMEASURED CHECK IS NEITHER FAILED NOR PASSED (wave 7 cfd R4): with no checkMesh record the build is
            # not measured - it fails as unmeasured, as the hex core's does - never "checkMesh faults: 1"
            raise FileNotFoundError("checkMesh left no record (mesh_quality.json) for this build: it was not measured")
        q = json.loads((ws / "mesh_quality.json").read_text())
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
        from meshpipeline.engineer.routes.built_sizes import onto
        onto(facts, result["applied"], case=ws, q=q, plan=plan, controls=list(job.get("controls") or []),
             scene_npz=scene_path.with_suffix(".npz"))
        facts["cfd"] = {"engine": engine, "patches": [p["name"] for p in patches],
                        "layer_coverage_pct": q.get("layer_coverage_pct")}
        if plan.get("flow") == "internal":
            # through a part: each opening as the delivered patch is, and the fluid the staging found
            from meshpipeline.engineer.routes.hexcore_internal import opening_facts
            from meshpipeline.engines.bodyfit.internal import staged_facts
            facts["cfd"].update(flow="internal", openings=opening_facts(ws, plan), fluid=staged_facts(ws))
        else:
            dmin, dmax = plan.get("domain_min") or [], plan.get("domain_max") or []
            facts["cfd"]["box_mm"] = [round(float(v) * 1e3, 3) for v in [*dmin, *dmax]]
        facts["downloads"] = downloads(ws)
        np.savez_compressed(out / "mesh_facts.npz", **arrays)
        write_json(out / "mesh_facts.json", facts)
        result.update(ok=True, elements=facts["elements"], mesh_path=str(ws / "constant" / "polyMesh"),
                      facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"))
        result["notes"].append("checkMesh: " + ("Mesh OK" if q.get("mesh_ok") else "see the failed checks"))
        # what the mesher did by itself inside this build (a count drive, a near-edge rescue, its own warnings)
        result["notes"] += [str(x) for x in q.get("told") or [] if str(x).strip()]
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
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
