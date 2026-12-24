# Responsibility: The engineer's routes on the passage meshers a user names for flow through a part (VMTK, Netgen): each build's case copied from the run's staged fluid, planned by that mesher's own planner from the engineer's commands, run where the CFD mesher runs, then measured for the engineer as every polyMesh build is - and the CFD job that runs them in the shared engineer run.
# Owns: what both passage routes share (the build's staging, the run on the mesh machine, the command rows a passage mesher has no setting for, the run's names), their CFD job kind (PassageCfdJob: the staging told to the engineer when it reads the part, the delivery of the chosen case), and the child program (`python -m meshpipeline.engineer.routes.passage_cfd measure|scene|fine <job.json>`).
# Boundaries: no sizing rule of its own - what the engineer did not command is the mesher's own sizing from the staged passage (engines/vmtk, engines/netgen). Finding the fluid (opening the part at its declared ports) is the engine's staging (agents/builder/attempt._stage_declared, before the run starts); nothing here reads the user's words.
# Collaborates with: engineer/routes/vmtk_cfd.py, engineer/routes/netgen_cfd.py, engineer/routes/foam_cfd.py (the OpenFOAM routes' build and measures), engineer/routes/hexcore.py (run_case, the measures), engines/cfd_engineer.py (CfdJob, deliver_case), engines/fea_engineer.drive_with.
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import fluid_skin as SKIN
from meshpipeline.engineer.routes import stands as ST
from meshpipeline.engineer.routes.base import STALL_S, BuildResult, write_json
from meshpipeline.engineer.routes.foam_cfd import FIX, FoamCfd, _rows
from meshpipeline.engines.cfd_engineer import CfdJob

MODULE = "meshpipeline.engineer.routes.passage_cfd"
#: what a command that needs a box round the body does inside a part
NO_BOX = ("inside a part there is no far-field box: the fluid is the part's inside between its openings, so this has "
          "nothing to set")


class PassageCfd(FoamCfd):
    """A passage mesher for flow through a part, built for the engineer: `base` is the run's staged workspace (the
    engine's staged fluid, opened at the declared ports, and its record); each build is a copy of it with the
    engineer's commands as the mesher's plan. Subclasses say what the mesher sets (`plan`) and where its OpenFOAM case
    lands (`polymesh`)."""

    module = MODULE
    #: flow through a part on this mesher only: the run's own route builds only itself
    also_builds: tuple[str, ...] = ()
    #: the engine's staging record in the run's workspace (written before the run starts)
    staged_record = ""
    #: the staged surface the mesher reads (engineer/surface_fix), and whether its open rims are the openings
    skin, rims = "", False
    #: the staged folders the plan reads besides the workspace's own files
    staged_dirs: tuple[str, ...] = ()
    #: the run's own state, with its file (PassageCfdJob.route): what the engine stages again at corrected openings
    run_state: Any = None

    @staticmethod
    def measure_in_child(job: dict[str, Any]) -> None:
        """A build measured in the child program: the OpenFOAM case's own check (a mesher with its own check says so)."""
        from meshpipeline.engineer.routes.foam_cfd import _measure as foam_measure
        foam_measure(job)

    def job_words(self) -> str:
        return (f"This is INTERNAL flow on {self.makes.split(':')[0]}, the mesher the user asked for: the fluid fills "
                "the part's inside between its openings (the named inlets and outlets below), opened at the declared "
                f"openings before the run started. There is no far-field box, no ground and no flow axis to set. "
                f"{self.makes}.")

    def named(self) -> list[dict[str, Any]]:
        """THE RUN'S NAMES, AS FACTS: the wetted wall and each opening the user approved, as the delivered case's
        patches carry them."""
        patches = [p for p in self.state.get("intake_patches") or [] if isinstance(p, dict) and p.get("name")]
        wall = next((str(p["name"]) for p in patches if str(p.get("type") or "") == "wall"), "wall")
        out = [{"name": wall, "is": "the part's wetted wall: every face the fluid touches"}]
        for p in patches:
            name, kind = str(p["name"]), str(p.get("type") or "")
            if name == wall or kind == "wall":
                continue
            is_ = {"inlet": "an inlet: an opening the fluid enters by",
                   "outlet": "an outlet: an opening the fluid leaves by"}.get(kind, kind or "a named opening")
            out.append({"name": name, "is": is_,
                        **{k: p[k] for k in ("diameter_mm", "area_mm2", "near_mm") if p.get(k) is not None}})
        return out

    # ------------------------------------------------------------------ what each mesher sets (subclasses)
    def plan(self, case: Path, controls: list[dict[str, Any]], scene: dict[str, Any],
             applied: list[dict[str, Any]], notes: list[str]) -> str:
        """Write the mesher's plan into `case` from the commands; '' when written, else why not (plain words)."""
        raise NotImplementedError

    def payload(self, case: Path) -> list[str]:
        """What the mesh machine receives of the case ([] lets the engine's own run seam say it)."""
        return []

    def polymesh(self, case: Path) -> Path:
        """Where the built case's polyMesh is."""
        return case / "constant" / "polyMesh"

    # ------------------------------------------------------------------ the build
    def _stage(self, case: Path, job: dict[str, Any]) -> str:
        from meshpipeline.engineer.routes.hexcore import NOT_INPUTS, commands_only
        base = Path(self.base) if self.base else None
        if base is None or not base.is_dir() or not (base / self.staged_record).exists():
            from meshpipeline.cad.internal_surface import staging_failure
            why = staging_failure(base) if base is not None and base.is_dir() else ""
            return ("the fluid inside the part was not staged for this mesher before the run ("
                    + (f"the part could not be opened at its declared openings: {why}" if why
                       else f"no {self.staged_record}") + "), so there is nothing to mesh")
        for f in base.iterdir():
            if f.is_file() and f.name not in NOT_INPUTS and not f.name.endswith(".log"):
                shutil.copy2(f, case / f.name)
        for d in self.staged_dirs:
            if (base / d).is_dir():
                shutil.copytree(base / d, case / d, dirs_exist_ok=True)
        from meshpipeline.engines.registry import get_spec
        get_spec(self.name).scaffold_workspace(case)        # (the case setup its converter to OpenFOAM reads: routes/foam_cfd too)
        commands_only(case, None)
        return ""

    def try_rework(self, run_dir: Path, c: dict[str, Any], controls: list[dict[str, Any]], *,
                   stall_s: float = STALL_S) -> dict[str, Any] | None:
        from meshpipeline.engineer.routes.hexcore import try_rework
        return try_rework(self, run_dir, c, controls, stall_s=stall_s)

    def in_place(self, run_dir: Path, bid: str) -> dict[str, Any]:
        from meshpipeline.engineer.routes.hexcore import flow_in_place
        return flow_in_place(run_dir / "builds" / bid)

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        if any(c.get("op") == "rework" for c in controls):
            from meshpipeline.engineer.routes.hexcore import rework_build
            return rework_build(self, run_dir, build_id, controls, stall_s=stall_s)
        from meshpipeline.engineer import surface_fix as SF
        made = SF.finished(run_dir, controls)
        if made:
            r = SF.on_the_mesh(self, run_dir, build_id, controls, made, stall_s=stall_s)
        else:
            r = self._build_once(run_dir, build_id, controls, stall_s=stall_s)
        if r.ours or SKIN.stopped(r):
            return r
        case = run_dir / "builds" / build_id / "case"
        return SF.stopped(run_dir, build_id, r, makes=self.makes, surface=case / self.skin, cell_mm=self.cell_mm(case),
                          fixes=any(c.get("op") == FIX for c in controls), rims=self.rims, kept_so=SF.keeps(controls))

    def surface_handed(self, case: Path, controls: list[dict[str, Any]]) -> tuple[dict[str, Path], str, Any] | None:
        """The staged fluid's one closed file, its patches named in it, and the staging's point in the fluid. One the mesher
        closes itself (rims: its openings are open rims) is no closed surface yet: none."""
        if self.rims or not (case / self.skin).is_file() or not (case / self.staged_record).is_file():
            return None
        rec = json.loads((case / self.staged_record).read_text(encoding="utf-8"))
        at = rec.get("interior_point")
        return {"": case / self.skin}, str(rec.get("wall_name") or "wall"), [1e3 * float(v) for v in at] if at else None

    def cell_mm(self, case: Path) -> float | None:
        """The wall cell at the narrowest place of this build's plan, None when the plan does not say."""
        return None

    def _build_once(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
                    stall_s: float = STALL_S, **_solid_only: Any) -> BuildResult:
        # (`_solid_only`: the FEA solid route's own build switches - each part, volume mesher, one thread, mend - which
        # a passage mesher has none of)
        out = run_dir / "builds" / build_id
        case = out / "case"
        shutil.rmtree(case, ignore_errors=True)
        case.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        scene_path = run_dir / "scene" / "scene.json"
        job = {"out": str(out), "scene": str(scene_path), "engine": self.name, "cad": self.cad, "unit_to_mm": self.k,
               "controls": list(controls), "polymesh": str(self.polymesh(case))}
        self._fixes = [c for c in controls if c.get("op") == FIX]
        if (stood := ST.standing(out, job)) is not None:
            ST.go_on(stood, out, job)               # (this very mesh stands: only its measuring stopped)
            return ST.measured(self, out, t0, stall_s)
        applied: list[dict[str, Any]] = []
        notes: list[str] = []

        def failed(why: str, *, ours: bool = False) -> BuildResult:
            write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                             "error": why})
            return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1),
                               engine=self.name, applied=applied, notes=notes, error=why, ours=ours)

        def refused(why: str) -> BuildResult:           # (a hole in the surface is often why: the stop is then at the hole)
            return failed(self.surface_stop(run_dir, out, case, self._fixes, None, applied, notes, why) or why)

        said = self.makes.split(":")[0]
        try:
            # the mesher's own case skeleton, as on the OpenFOAM routes (foam_cfd): Netgen's mesh is converted in the case,
            # and stopped on no system/controlDict (22 Dec lab: every rung, an elbow)
            from meshpipeline.engines.registry import get_spec
            get_spec(self.name).scaffold_workspace(case)
            why = self._stage(case, job)
            if why:
                return failed(why)
            controls = [c for c in controls if c.get("op") != FIX]
            self._scripts(run_dir, case / self.skin, applied)
            scene = json.loads(scene_path.read_text(encoding="utf-8"))
            for c in controls:
                if c.get("op") in ("flow", "domain", "ground"):
                    _rows(applied, c, False, NO_BOX)
                elif c.get("op") == "exports":
                    from meshpipeline.engineer.routes.hexcore import LEFT_OUT
                    _rows(applied, c, True, LEFT_OUT)
            why = self.plan(case, controls, scene, applied, notes)
            if why:
                return refused(why)
            self.fix(run_dir, case, self._fixes, {}, applied, notes)
            from meshpipeline.engineer.routes.gmsh_cfd import unused_rows
            unused_rows(controls, applied, said)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return refused(f"the {said} plan could not be written: {type(exc).__name__}: {exc}")
        write_json(out / "plan.json", {"engine": self.name, "domain_min": [], "domain_max": []})
        if why := self.surface_stop(run_dir, out, case, controls + self._fixes, self.cell_mm(case), applied, notes):
            return failed(why)
        try:
            members = [m for m in self.payload(case) if (case / m).exists()]
            if members:
                from meshpipeline.contracts.mesh_execution import note_native_payload
                note_native_payload(case, members)
            from meshpipeline.engineer.routes.hexcore import run_case
            from meshpipeline.engines import cfd_exports
            cfd_exports.ask(case, controls)
            ran = run_case(case, job_id=self.job_id, pass_no=self._pass(run_dir), engine=self.name)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(ST.not_run(exc), ours=True)
        if fault := ST.machine_fault(ran):
            return failed(ST.not_run(fault), ours=True)
        write_json(out / "native.json", ran)        # all the runner said: a stop is written from it
        # what the run did by itself or could not measure, told with the build (as routes/foam_cfd tells cfMesh's)
        notes += [str(x) for x in (ran.get("quality") or {}).get("told") or [] if str(x).strip()]
        if int(ran.get("rc", 1)) != 0 or not (self.polymesh(case) / "owner").exists():
            tail = FX.ends(ran.get("log_tail"))
            return failed(str(ran["stop"]["why"]) if ran.get("stop") else
                          "the mesher stopped making progress, so it was stopped" if ran.get("stalled") else
                          f"{said} made no OpenFOAM mesh of this fluid: {tail}")
        write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                         "error": ""})
        write_json(out / "job.json", job)
        return ST.measured(self, out, t0, stall_s)


def case_of(mesh_path: str | Path) -> Path:
    """The build's case folder a delivered polyMesh lies in (builds/<id>/case)."""
    p = Path(mesh_path)
    return next((q for q in p.parents if q.name == "case"), p.parent.parent)


class PassageCfdJob(CfdJob):
    """Internal CFD on a passage mesher the user named (VMTK, Netgen), for the shared engineer run
    (engines/fea_engineer.drive_with): the fluid was opened at the declared ports by the engine's staging before the
    run; Opus plans, builds, looks and fixes on that mesher, and the chosen case is delivered as that engine's run
    leaves one."""

    first_words = "Mesh the fluid inside this part for CFD."

    def _route_class(self) -> type[PassageCfd]:
        from meshpipeline.engineer.routes import PASSAGE_ROUTES
        return PASSAGE_ROUTES[self.route_name]()

    async def find(self, ws: Path, state: Any, *, publish: Any, job_id: str, source_path: str = "") -> str:
        """The engine's staging of the fluid, done before the run (agents/builder/attempt._stage_declared). Never a stop
        here (re-audit #3 end_to_end R2, as InternalCfdJob.find under cfd.md R6): a fluid not opened or not found is
        Opus's to tell and settle - turn_facts carries the reason, and every build says it (PassageCfd._stage)."""
        return ""

    def staging_stop(self, ws: Path) -> str:
        """Why the fluid is not staged for this mesher, in plain words ("" when it is): the staging's recorded
        failure, else the missing staging record."""
        from meshpipeline.cad.internal_surface import staging_failure
        why = staging_failure(ws)
        if why:
            return f"the part could not be opened at its declared openings: {why}"
        if not (Path(ws) / self._route_class().staged_record).exists():
            return "the fluid inside the part was not found at the declared openings (nothing was staged)"
        return ""

    def turn_facts(self, ws: Path) -> str:
        if stop := self.staging_stop(ws):
            return ("[The fluid inside the part could NOT be staged for the mesher the user asked for when this run "
                    "started, so no build can run until it is settled (every build says the same reason): "
                    + json.dumps({"why": stop}) + ". Settle it first: look_openings, test_openings, then fix_openings with "
                    "what you see. What is not an opening's to fix, tell the user plainly; do not promise a mesh.]")
        rec_name = self._route_class().staged_record
        try:
            rec = json.loads((Path(ws) / rec_name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        keep = {k: rec.get(k) for k in ("ports", "openings", "radius_m", "wall_name", "wall_triangles",
                                        "n_open_loops", "capping_method", "wall_pieces", "binding_note")
                if rec.get(k) not in (None, "", [], {})}
        return ("[The fluid inside the part was staged for this run (plan every build from it): "
                + json.dumps(keep, default=str)[:4000] + "]") if keep else ""

    def route(self, cad: Path, k: float, *, ws: Path | str, state: Any, job_id: str) -> Any:
        route = self._route_class()(cad, k, base=ws, state=state, job_id=job_id)
        # (the run's own state, with its file: what the engine stages again at corrected openings, engines/openings_set)
        route.run_state = state
        return route

    def deliver(self, ws: Path, mesh_path: Path, *, build, report: str, floor, delivered: str) -> None:
        from meshpipeline.engines.cfd_engineer import deliver_case
        deliver_case(ws, case_of(mesh_path), build=build, report=report, floor=floor, delivered=delivered)


# ---------------------------------------------------------------------------------------------------- child side
def _measure(job: dict[str, Any]) -> None:
    """The build measured by its own mesher's route (PassageCfd.measure_in_child)."""
    from meshpipeline.engineer.routes import PASSAGE_ROUTES
    load = PASSAGE_ROUTES.get(str(job.get("engine") or ""))
    route: type[PassageCfd] = load() if load is not None else PassageCfd
    route.measure_in_child(job)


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
