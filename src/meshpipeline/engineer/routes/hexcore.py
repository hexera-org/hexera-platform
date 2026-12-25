# Responsibility: The hex core CFD route (engines/bodyfit) for the engineer: the platform's own hex core planner and runner, with the engineer's commands written over the plan's numbers, then the built mesh measured the same way as every other route.
# Owns: the child program (`python -m meshpipeline.engineer.routes.hexcore plan|measure <job.json>`): staging, the command-to-plan mapping, the measures of the delivered OpenFOAM mesh; and the parent's build, which sends each planned case to the mesh machine (contracts/mesh_execution) - CFD meshes where OpenFOAM is, never on the worker.
# Boundaries: the hex core decides nothing new here - its planner fills what the engineer did not command and its runner
#             builds as always. What it has no setting for (a size on one face, an edge) comes back as not done, in
#             plain words, so the engineer can choose another engine or tell the user.
# Collaborates with: engines/bodyfit/driver.plan_case, engines/bodyfit/runner._run_bodyfit_local, engines/bodyfit/plan.write_spec, engineer/routes/gmsh_fea.py (scene facts), engineer/mesh_facts.py.
from __future__ import annotations

import contextlib
import json
import logging
import math
import shutil
import signal
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import mesh_progress
from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT, SKEWNESS_LIMIT
from meshpipeline.engineer import cfd_wall as CW
from meshpipeline.engineer import controls as CTL
from meshpipeline.engineer.controls import in_force
from meshpipeline.engineer.routes import built_sizes as BS
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engineer.routes import layer_fit as LF
from meshpipeline.engineer.routes import plan_early as PE
from meshpipeline.engineer.routes import stands as ST
from meshpipeline.engineer.routes.base import (
    STALL_S,
    STALLED,
    STOPPED,
    BuildResult,
    ended,
    exit_words,
    run_child,
    write_json,
)
from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
from meshpipeline.engineer.size_rows import NOT_DONE_TOL
from meshpipeline.engines import child_says
from meshpipeline.engines import count_aim as CA
from meshpipeline.engines.bodyfit import count_again as CNT
from meshpipeline.engines.checkmesh_validity import failed_lines, lines_of, own_words_of, with_faults

logger = logging.getLogger(__name__)

MODULE = "meshpipeline.engineer.routes.hexcore"
#: what the hex core planner reads of the run's state (engines/bodyfit/driver.plan_case, ground_of, may_wrap): the
#: openings and ground the user marked, the up axis, the flow's kind - never the user's words or a fidelity pick read
#: from them (the audit, 16 Dec: those are the engineer's to read, and reach a build only as its commands)
#: ("far_field": what a build with no staged run is given of the flow round the body - a study's: card_part.around_of)
PLAN_STATE = ("intake_patches", "up_axis", "flow_topology", "far_field")
#: the run's own outputs in a staged workspace - never copied into a build's case (each build writes its own)
NOT_INPUTS = ("mesh_quality.json", "bodyfit_spec.json", "bodyfit_report.json", "bodyfit_outcome.json",
              ".native_pass", "result.json")
#: THE ENGINEER'S COMMANDS ONLY (the audit, 16 Dec; Areen: Opus governs, nothing hard-coded): a build's case carries no
#: reading of the user's words - not their text (the hex core's driver read the box margins, the wait words and the
#: layer count from it), not the old reader's requirements (wall size, growth, layers, count aim, a "wake" size) - and
#: its run state none of the words or the fidelity pick. What the engineer did not set is the mesher's own default,
#: told to the engineer before it decides (mesher_defaults, look_engines)
#: the hex core's layer builders (set_layers builder): gmsh's layers grown on the whole wall (route A), or our own prisms
#: built cell by cell, stepped where there is no room (route P; "auto" or none). The one named runs, once
LAYER_BUILDERS = {"grown_on_wall": "A", "cell_by_cell": "P"}
BUILDER_WORDS = {"grown_on_wall": "grown on the wall", "cell_by_cell": "built cell by cell"}
WORDS_FILES = ("request.txt", "mesh_requirements.json", "cfd_requirements_plan.json", "user_notes.txt")
WORDS_STATE = ("request_txt", "user_notes", "notes", "effective_mesh_fidelity")
#: a native pass number of the engineer's own, far above the platform driver's (1, 2, ...): each build is its own run
#: on the mesh machine (application/native_submission: the pass joins the run's identity)
PASS_BASE = 1000


def plan_state(state: Any) -> dict[str, Any]:
    """The part of the run's state the hex core plans from, as plain data a child program can read."""
    s = dict(state or {}) if isinstance(state, dict) else {}
    out: dict[str, Any] = {}
    for k in PLAN_STATE:
        v = s.get(k)
        try:
            json.dumps(v)
        except TypeError:
            v = str(v)
        if v not in (None, "", []):
            out[k] = v
    return out


_passes = threading.Lock()


def next_pass(run_dir: Path) -> int:
    """The number of the next mesh job of this attempt, never given twice (native_submission joins the attempt to it)."""
    f = Path(run_dir) / "builds" / "native_passes.txt"
    with _passes:
        n = int(f.read_text().strip() or 0) + 1 if f.exists() else 1
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(n))
    return PASS_BASE + n


def cells_to_carry(ws: Path) -> int:
    """How many cells the run of this case has to hold: those of the mesh that lies in it or that a run before made of it (some
    places changed, a check, a fill made again), else what its plan counts on, the planner's or the engineer's, the larger."""
    from meshpipeline.engines.bodyfit import plan as PL
    from meshpipeline.engines.bodyfit import runner as R
    from meshpipeline.engines.bodyfit import spot_script as SS

    def of(name: str) -> dict[str, Any]:
        try:
            return dict(json.loads((Path(ws) / name).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return {}
    report, spec = of(R.REPORT_FILE), of(PL.SPEC_FILE)
    made = [SS.how_many(Path(ws) / "constant" / "polyMesh"), of(R.QUALITY_FILE).get("cells"),
            (report.get("built") or {}).get("cells"), *(r.get("cells") for r in report.get("routes") or [])]
    return max(int(float(n or 0)) for n in (*made, *(spec.get(k) for k in ("estimated_cells", "planner_estimated_cells"))))


def run_case(ws: Path, *, job_id: str = "", pass_no: int = 1, engine: str = "bodyfit") -> dict[str, Any]:
    """One planned case meshed by `engine` where the CFD mesher runs: the mesh machine when the run has one (a pass of
    its own, and off its wall to a bigger machine as the platform's driver does), else here (the lab, the tests) - by
    the mesh image's own local runner."""
    from meshpipeline.contracts.mesh_execution import mesh_executor_bound, note_native_pass
    if not mesh_executor_bound():
        if engine == "bodyfit":
            from meshpipeline.engines.bodyfit.runner import _run_bodyfit_local
            return dict(_run_bodyfit_local(ws) or {})
        from meshpipeline.contracts.native_time import wall_for
        from meshpipeline.engines.dispatch import run_engine_local
        return dict(run_engine_local(ws, engine=engine, timeout=int(wall_for(ws))) or {})
    from meshpipeline.contracts.native_time import run_off_the_wall
    from meshpipeline.engines.runtime import get_engine
    note_native_pass(ws, pass_no)
    from meshpipeline.contracts import mesh_machine
    # RUN-9 / RUN-13: A MESH TOO BIG FOR THE STANDARD MACHINE IS NOT SENT THERE, and a change of some places of one no more
    # than the whole of it: its check holds all its cells
    before = mesh_machine.read(ws)
    if mesh_machine.route_cells(ws, cells_to_carry(ws), why="its cells") != before:
        mesh_machine.route_build(ws, None, engine=engine, job_id=job_id)        # (the why record)
    mesh_machine.use_ready(ws, job_id)          # RUN-20: the machine its job holds, looked for at every run
    runner = get_engine(engine)
    # (a mesher stopped at its machine's time limit says nothing any more: what it kept is read off the folder)
    kept = getattr(runner, "goes_on_from", None)
    return dict(run_off_the_wall(ws, lambda cap: runner.run_cartesian_mesh(ws, timeout=cap), engine=engine,
                                 job_id=job_id, kept_by=(lambda: kept(ws)) if kept else None) or {})


def _tell_the_machine(out: Path, ran: dict[str, Any]) -> None:
    """A run that moved to a bigger machine, onto the build's notes: why, and what it went on from."""
    if ran.get("stage_words"):
        res = _result(out)
        write_json(out / "result.json", {**res, "notes": [*(res.get("notes") or []), str(ran["stage_words"])]})


#: the numbers of a `quality_limits` command
LIMITS = ("max_non_ortho", "max_skewness", "max_aspect_ratio", "min_quality", "max_growth")
#: the row of a flow plan's `exports` command
LEFT_OUT = "the downloads the user unticked are not written"


class HexCore(GmshCfd):
    """CFD on the hex core: hexahedra in the air, prism layers on the wall, tetrahedra between (an OpenFOAM case).
    `base` is the run's staged workspace (its CAD, its far-field request, the openings, the leak closing): each build
    plans from a copy of it with the run's own state, so the engineer's case is the platform's case plus its commands."""

    name = "bodyfit"
    purpose = "cfd"
    module = MODULE
    #: the engines the run builds round a body when the user asks for them (engines/cfd_engineer.ROUTE_OF): a chat on
    #: this route may settle them (engineer/catalog.connected); a run's own route builds only itself
    also_builds: tuple[str, ...] = ("snappy", "cfmesh")

    #: what says and fixes the spot a build stopped at (engineer/session.fix_spot): the wall's own, and everything after it
    fixer: Any = SC

    def fixer_of(self, stop: dict[str, Any]) -> Any:
        return CW if stop.get("stage") == CW.STAGE else self.fixer

    def steps_after(self, stop: dict[str, Any]) -> dict[str, Any]:
        """The steps a build that stopped here did not reach, by name: the stop names their tools too (contracts/fix_spot)."""
        return {"the mesh on that wall": self.fixer} if stop.get("stage") == CW.STAGE else {}

    #: what Opus may choose with no stop to answer: that this part is wrapped
    ahead: Any = (CW, {"wrap": CW.WRAP})

    def unforeseen(self, run_dir: Path, build_id: str, why: str) -> None:
        """A build that failed and named no stop: past a wall it still has, or at the wall."""
        out = run_dir / "builds" / build_id
        out.mkdir(parents=True, exist_ok=True)      # (one that failed before it wrote anything)
        if any((out / "case" / f).is_file() for f in SC.WALLS):
            SC.say(out, {"kind": "unforeseen", "why": why, "kept": ["wall"]}, run_dir / "scene" / "scene.json")
        else:
            CW.tell(run_dir, out, {"kind": "unforeseen", "why": why})

    def __init__(self, cad_path: str | Path, unit_to_mm: float = 1.0, threads: int = 2, *, base: str | Path = "",
                 state: Any = None, job_id: str = ""):
        super().__init__(cad_path, unit_to_mm, threads)
        self.base = str(base or "")
        self.state = plan_state(state)
        self.job_id = str(job_id or "")

    def defaults(self, scene) -> dict[str, Any]:
        """What this mesher does with anything left unset (mesher_defaults)."""
        return mesher_defaults(list(getattr(scene, "box", None) or []))

    def named(self) -> list[dict[str, Any]]:
        """THE RUN'S NAMES, AS FACTS: the walls and openings the user approved at intake (their own names, as the
        delivered case's patches will carry them), each with what it is in the hex core's case."""
        from meshpipeline.engines.bodyfit.driver import _names
        from meshpipeline.engines.ground_plane import is_ground
        patches = [p for p in self.state.get("intake_patches") or [] if isinstance(p, dict) and p.get("name")]
        n = _names(patches)
        out = [{"name": n["wall_name"], "is": "the body's wall: every face of the part"},
               {"name": n["far_name"], "is": "the far field: the box's faces round the body"}]
        if n.get("inlet_name"):
            out += [{"name": n["inlet_name"], "is": "the box face the flow enters by"},
                    {"name": n["outlet_name"], "is": "the box face the flow leaves by"}]
        for p in patches:
            name, kind = str(p["name"]), str(p.get("type") or "")
            if is_ground(name, kind):
                out.append({"name": name, "is": f"the ground under the body (up is {self.state.get('up_axis') or 'not set'})"})
            elif name not in {r["name"] for r in out}:
                extra = {k: v for k, v in p.items() if k not in ("name", "type") and v not in (None, "", [])}
                out.append({"name": name, "is": kind or "a named patch", **extra})
        return out

    def job_extra(self) -> dict[str, Any]:
        """What a route built on this one adds to a build's job (hexcore_internal: the inside wrap's one try)."""
        return {}

    def _pass(self, run_dir: Path) -> int:
        return next_pass(run_dir)

    def try_rework(self, run_dir: Path, c: dict[str, Any], controls: list[dict[str, Any]], *,
                   stall_s: float = STALL_S) -> dict[str, Any] | None:
        return try_rework(self, run_dir, c, controls, stall_s=stall_s)

    def in_place(self, run_dir: Path, bid: str) -> dict[str, Any]:
        return flow_in_place(run_dir / "builds" / bid)

    def _job(self, run_dir: Path, out: Path, controls: list[dict[str, Any]]) -> dict[str, Any]:
        from meshpipeline.cad.staged_surface import drawn
        scene = run_dir / "scene" / "scene.json"
        if self.base:
            with contextlib.suppress(RuntimeError):      # (the plan asks for it again: why it cannot be drawn is the plan's stop)
                drawn(self.base)                         # (once for every build, and before what a plan is made from is written down)
        read = [scene, scene.with_suffix(".npz"), *([f for f in Path(self.base).iterdir() if _planned_from(f)]
                                                    if self.base and Path(self.base).is_dir() else [Path(self.cad)])]
        return {"cad": self.cad, "unit_to_mm": self.k, "out": str(out), "controls": in_force(controls),
                "scene": str(scene), "threads": self.threads, "base": self.base,
                "state": self.state, "inputs": PE.inputs(read), **self.job_extra(),
                "count_known": CNT.earlier(run_dir, hold=bool(SC.of(controls) or CW.of(controls)))}

    #: the plan begun when the run took the card (plan_early), until the build it is for
    _early: PE.Early | None = None

    def _settle(self, job: dict[str, Any]) -> None:
        early, self._early = self._early, None
        if early is not None:
            early.settle(job)

    def drop_early(self) -> None:
        early, self._early = self._early, None
        if early is not None:
            early.drop()

    def _plan_first(self, out: Path, job: dict[str, Any], stall_s: float) -> bool:
        """The case planned before its build is spent, the plan kept for the build. False: it could not be planned."""
        shutil.rmtree(out / "case", ignore_errors=True)       # (an earlier plan of this build with other commands)
        (out / "result.json").unlink(missing_ok=True)         # (never beside another job: _planned)
        write_json(out / "job.json", job)
        run_child(self.module, ["plan", str(out / "job.json")], stall_s=stall_s, log=out / "plan.log", watch=out)
        res = _result(out)
        if res.get("planned"):
            write_json(out / "result.json", {**res, "planned_only": True})
        return bool(res.get("planned"))

    def plan_early(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float = STALL_S) -> None:
        """RUN-22: the next build's case planned while Opus starts it (routes/plan_early)."""
        if any(c.get("op") in ("rework", SC.OP) for c in controls):
            return                                # (as before(): these go on from a build)
        out = run_dir / "builds" / build_id
        job = self._job(run_dir, out, controls)
        self._settle(job)
        if not self._planned(out, job):
            self._early = PE.Early(job, lambda j: self._plan_first(out, j, stall_s))

    @staticmethod
    def _planned(out: Path, job: dict[str, Any]) -> bool:
        """Whether `out` holds this very job planned and not yet built (before)."""
        try:
            return bool(_result(out).get("planned_only")) and \
                json.loads((out / "job.json").read_text(encoding="utf-8")) == json.loads(json.dumps(job, default=str))
        except (OSError, ValueError):
            return False

    def before(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float = STALL_S) -> str:
        """WHAT OPUS HAS TO CHOOSE BEFORE THIS BUILD IS SPENT, "" when nothing: the case is planned, and where the layers
        asked and the wall cell cannot go together the numbers and the ways out are said (layer_fit). The plan is kept
        for the build. A plan that fails is the build's own to say."""
        if any(c.get("op") in ("rework", SC.OP) for c in controls):
            return ""                             # (these go on from a build whose stack stands)
        out = run_dir / "builds" / build_id
        job = self._job(run_dir, out, controls)
        if not self._planned(out, job):
            mesh_progress.report({"key": "laying_out", "label": "laying out the cells"})
        self._settle(job)
        if not self._planned(out, job) and not self._plan_first(out, job, stall_s):
            return ""
        return LF.ask(list(_result(out).get("layer_fit") or []))

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        out = run_dir / "builds" / build_id
        job = self._job(run_dir, out, controls)
        t0 = time.monotonic()
        self._settle(job)
        planned = self._planned(out, job)

        def failed(why: str, *, ours: bool = False) -> BuildResult:
            res = _result(out)
            return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1), engine=self.name, ours=ours,
                               applied=list(res.get("applied") or []), notes=list(res.get("notes") or []), error=why)


        if (stood := ST.standing(out, job)) is not None:
            ST.go_on(stood, out, job)               # (this very mesh stands: only its measuring stopped)
            return ST.measured(self, out, t0, stall_s)

        # LAD-cfd-tmp96: reworks run on their base build's mesh, every cell outside their areas kept. A base that
        # cannot be reworked stops this build with the reason and the ways on (NODE-2): a rework Opus asked for never
        # turns quietly into a whole remesh from the CAD
        refused = rework_case(self, run_dir, out, controls, stall_s=stall_s) if any(c.get("op") == "rework" for c in controls) else None
        if refused:
            return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1), engine=self.name,
                               applied=[{"id": c.get("id"), "op": "rework", "done": False, "note": refused}
                                        for c in controls if c.get("op") == "rework"], notes=[], error=refused)
        write_json(out / "job.json", job)
        (out / SC.FILE).unlink(missing_ok=True)
        # (a rework's case is laid already, its base's mesh in it: planned or armed again, that mesh would be wiped and the whole part
        # meshed anew)
        laid = refused is not None
        going_on = not laid and SC.go_on(run_dir, out, controls, job)
        if not laid and not going_on and not planned:
            code, _s, _tail = run_child(self.module, ["plan", str(out / "job.json")], stall_s=stall_s,
                                       log=out / "plan.log", watch=out)
            res = _result(out)
            if code != 0 or not res.get("planned"):
                why = str(res.get("error") or ended("the hex core's planning", code, out / "plan.log"))
                CW.fix_stopped(out, controls, why)
                return failed(why)
        try:
            from meshpipeline.engines import cfd_exports
            cfd_exports.ask(out / "case", controls)
            if not laid and (why := SC.arm(run_dir, out, controls, resumed=going_on, cores=self.threads, cad=self.cad, to_mm=self.k)):
                SC.not_run(run_dir, out, controls, why)
                return failed(why)
            ran = run_case(out / "case", job_id=self.job_id, pass_no=self._pass(run_dir))
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(ST.not_run(exc), ours=True)
        if (no := ST.no_mesh(ran, out)) is not None:
            return failed(no.why, ours=no.ours)
        _tell_the_machine(out, ran)
        write_json(out / "native.json", ran)        # all the mesh machine said, beside the build
        _count_settled(out, controls, ran)
        if CW.of(controls) and not laid:
            res = _result(out)
            CW.done(out, controls, res.get("applied") or [], ran.get("bodyfit") or {})
            write_json(out / "result.json", res)
        if SC.of(controls) and not laid:
            res = _result(out)
            res["applied"] = [r for r in res.get("applied") or []
                              if r.get("id") not in {c.get("id") for c in SC.of(controls)}] \
                + SC.fix_rows(controls, ran.get("bodyfit") or {}, out=out)
            write_json(out / "result.json", res)
        if back := (ran.get("bodyfit") or {}).get("mends_put_back"):
            res = _result(out)
            write_json(out / "result.json", {**res, "notes": [*(res.get("notes") or []), *back]})
        again = (ran.get("bodyfit") or {}).get("same_as")
        if isinstance(again, dict):
            return failed(BS.same_words(again, out / "case", Path(job["scene"]).with_suffix(".npz")))
        spot, made = (ran.get("bodyfit") or {}).get("spot"), int(ran.get("rc", 1)) == 0 and (out / "case" / "mesh_quality.json").exists()
        # (a stop whose mesh is whole is a finished build: it is measured, and the stop is written beside it then, _measure)
        if isinstance(spot, dict) and not (made and FX.stands(spot)):
            return failed(SC.words(SC.say(out, spot, Path(job["scene"]))))
        if not made:
            stop = (ran.get("bodyfit") or {}).get("wall_stop")
            if isinstance(stop, dict):
                if stop.get("kind") in ("slow", "died") and CW.resumed(out):
                    CW.fix_stopped(out, controls, str(stop.get("why")), how="remesh")     # (the kept wall still stands)
                told = CW.read(out) or CW.tell(run_dir, out, stop)
                return failed(f"stopped at the wall surface: {told['why']}")
            said = _not_built_words(ran)
            return failed(said)
        if refused == "":
            rework_rows(out)
        return ST.measured(self, out, t0, stall_s)


#: a rework's reach round its faces when the engineer gives none: this many wall cells (told in mesher_defaults)
REWORK_REACH_WALL_CELLS = 2.0
#: a reworked area may come out worse only up to this non-orthogonality (degrees) when the engineer set no limit: the bar
#: every flow mesh is held to, whole or changed at a place (told in mesher_defaults; quality_limits' max_non_ortho wins)
REWORK_NON_ORTHO_DEG = NON_ORTHO_LIMIT


def _count_settled(out: Path, controls: list[dict[str, Any]], ran: dict[str, Any]) -> None:
    """The wall cell the mesh machine settled on for the count asked, onto the plan the build is measured against and the
    count's row."""
    got = (ran.get("bodyfit") or {}).get(CNT.KEY)
    if not isinstance(got, dict) or not got.get("wall_m"):
        return
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    plan.update({k: got[k] for k in ("wall_m", "far_m", "estimated_cells") if got.get(k)})
    plan[CNT.KEY] = got
    write_json(out / "plan.json", plan)
    res, cid = _result(out), next((c.get("id") for c in reversed(controls) if c.get("op") == "count_target"), None)
    for r in res.get("applied") or []:
        if r.get("id") == cid and r.get("op") == "count_target":
            r["note"] = CNT.words(got, float(got["wall_m"]))
    write_json(out / "result.json", res)


def _wall_mm(plan: dict[str, Any]) -> float:
    """The wall cell a build was planned with, mm (0: its plan does not say)."""
    from meshpipeline.engineer import foam_spot as FS
    return float(plan.get("wall_m") or 0.0) * 1e3 or float(FS.wall_cell_mm(plan.get("configured") or {}) or 0.0)


def try_rework(route: Any, run_dir: Path, c: dict[str, Any], controls: list[dict[str, Any]], *,
               stall_s: float = STALL_S) -> dict[str, Any] | None:
    """WHAT A REWORK WOULD DO, BEFORE A BUILD IS SPENT ON IT (22 Dec, a fan: "improve quality" built for four minutes
    to come out as it went in): run on a copy of its base's mesh, whichever mesher made that. {changed, note, before,
    after}, what it made kept for the build; nothing changed: `why`, and the same as a `stop` (contracts/fix_spot). A tool
    that crashed or hung is such a stop too, `crashed`. None when there is no such mesh here to try it on (the build says
    so), when this machine has no memory to try it (the build makes it on a mesh machine), or the user stopped it."""
    base = str(c.get("base") or "")
    bdir = run_dir / "builds" / base
    out = bdir / f"{TRY_DIR}_{uuid.uuid4().hex[:8]}"
    try:
        plan = json.loads((bdir / "plan.json").read_text(encoding="utf-8"))
        scene = run_dir / "scene" / "scene.json"
        todo, rows = _rework_items(scene, base, _wall_mm(plan), [c], builds=bdir.parent, script=_script_reads(route, scene, [c]))
    except (OSError, ValueError, KeyError):
        return None
    if not todo:
        return {"changed": False, "note": str(rows[0]["note"])}
    try:
        out.mkdir(parents=True)
        write_json(out / "job.json", {"out": str(out), "item": todo[0], "base": base, "limit_deg": _rework_limit(controls),
                                      "case": str(bdir / "case"), "keep": str(bdir / TRIED)})
        code, _s, tail = run_child(HexCore.module, ["try", str(out / "job.json")], stall_s=stall_s, log=out / "try.log", watch=out)
        if code == STOPPED:
            return None
        got = _result(out, "tried.json")
        if code in (child_says.NO_ROOM, -signal.SIGKILL) or got.pop("ran_out", None):
            logger.warning("%s was not tried before its build: %s", c.get("tool"), child_says.ended_words(code, tail) or "out of memory")
            return None
        return got if code == 0 and got else _try_broke(todo[0], base, code, stall_s, tail)
    finally:
        shutil.rmtree(out, ignore_errors=True)


def _try_broke(item: dict[str, Any], base: str, code: int, stall_s: float, tail: str) -> dict[str, Any]:
    """A rework whose own process ended without an answer, as try_rework tells it: how it ended, its last words."""
    from meshpipeline.engines.bodyfit import local_rework as LRW
    how = f"no sign of life for {stall_s / 60.0:.0f} minutes, so it was stopped" if code == STALLED else exit_words(code)
    rec = {"crashed": True, "why": f"the tool did not finish ({how})" + (f": {FX.ends(tail)}" if tail else "")}
    return {"changed": False, **rec, "note": LRW.rework_words(item, rec, base),
            "stop": {**LRW.stop_of(rec, item), "kept": [f"{base}, as it was"]}}


def flow_in_place(bdir: Path) -> dict[str, Any]:
    """What can be changed in the finished mesh of a flow build (engineer/finished_spot), and what cannot, with why."""
    from meshpipeline.engines.bodyfit import spot_script as SS
    plan = _result(bdir, "plan.json")
    if why := SS.unfit(bdir / "case"):
        return {"kind": "flow", "cannot": {"all": f"no cell of this mesh is changed in place: {why}"}}
    one_deep = "this mesh is one cell deep, and it fills with tetrahedra" if plan.get("flat") is not None else ""
    return {"kind": "flow", "cannot": {"size": one_deep, "improve": one_deep, "new_layers": one_deep}}


def _script_reads(route: Any, scene: str | Path, reworks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What a script at a spot reads beside the cells there (engines/bodyfit/spot_script), None with no script among these."""
    if not any(c.get("tool") == "script" for c in reworks):
        return None
    return {"cad": str(route.cad), "to_mm": float(route.k), "cores": int(route.threads), "scene": str(scene)}


def rework_build(route: Any, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float = STALL_S) -> BuildResult:
    """A BUILD THAT CHANGES PLACES OF ITS BASE'S MESH, for the flow meshers that make theirs in one go: every one leaves
    the same kind of case, so the machine that reworks the hex core's reworks theirs, and the route measures what comes out
    as it measures its own meshes."""
    out, t0 = run_dir / "builds" / build_id, time.monotonic()

    def ended(why: str, *, ours: bool = False) -> BuildResult:
        rows = [{"id": c.get("id"), "op": "rework", "done": False, "note": why} for c in controls if c.get("op") == "rework"]
        write_json(out / "result.json", {"ok": False, "engine": route.name, "applied": rows, "notes": [], "error": why})
        return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1), engine=route.name,
                           applied=rows, notes=[], error=why, ours=ours)
    if (r := ST.left_to_measure(route, out, controls, t0, stall_s)) is not None:
        return r
    out.mkdir(parents=True, exist_ok=True)
    if why := rework_case(route, run_dir, out, controls, stall_s=stall_s):
        return ended(why)
    base = _result(out)["reworked"]
    try:
        ran = run_case(out / "case", job_id=route.job_id, pass_no=route._pass(run_dir))
    except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
        return ended(ST.not_run(exc), ours=True)
    if (no := ST.no_mesh(ran, out)) is not None:
        return ended(no.why, ours=no.ours)
    _tell_the_machine(out, ran)
    if int(ran.get("rc", 1)) != 0 or not (out / "case" / "mesh_quality.json").exists():
        return ended(f"the rework of {base} did not finish: {FX.ends(ran.get('log_tail'))}")
    rework_rows(out)
    write_json(out / "result.json", {**_result(out), "engine": route.name})
    if (run_dir / "builds" / base / "native.json").is_file():
        shutil.copy2(run_dir / "builds" / base / "native.json", out / "native.json")
    was = json.loads((run_dir / "builds" / base / "job.json").read_text(encoding="utf-8"))
    write_json(out / "job.json", {**was, "out": str(out), "controls": list(controls),
                                  **({"polymesh": str(out / "case" / "constant" / "polyMesh")} if was.get("polymesh") else {})})
    return ST.measured(route, out, t0, stall_s)


def redone_areas(result: dict[str, Any], facts: dict[str, Any]) -> None:
    """The areas a rework changed, into the mesh's facts (the pictures of them, picture_set.spots)."""
    if result.get("rework_views"):
        facts["reworked_areas"] = list(result["rework_views"])
        facts["reworked"] = {"base": result.get("reworked"), "records": result.get("rework_records") or []}


def rework_case(route: Any, run_dir: Path, out: Path, controls: list[dict[str, Any]], *, stall_s: float = STALL_S) -> str:
    """A build that reworks areas of its base build's mesh: the base's case copied into this build with the reworks
    to run (engines/bodyfit/local_rework.REWORK_FILE, faces turned into points spread over them). '' when the case is
    ready (the mesh machine runs the reworks, never a new mesh); else why not and the ways on - nothing is built."""
    from meshpipeline.engines.bodyfit import local_rework as LRW
    reworks = [c for c in controls if c.get("op") == "rework"]
    base = str(reworks[-1].get("base") or "")
    bdir = run_dir / "builds" / base
    stood, notes = ST.rows_of(bdir, controls)
    in_it = {str(r["id"]) for r in stood if r.get("op") == "rework"}       # (changes the base's own mesh has already)
    reworks = [c for c in reworks if str(c.get("id")) not in in_it]
    try:
        base_job = json.loads((bdir / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return (f"there is no build {base} to rework, so nothing was built. To go on: rework a build that exists, "
                "or rebuild the whole part from the CAD without the rework")
    if other := CTL.changed_since(base_job.get("controls"), controls):
        return f"{base} was meshed with other commands ({other}), and a rework keeps the mesh as it was: nothing was built"
    if not (bdir / "case" / "constant" / "polyMesh" / "owner").is_file() or not (bdir / "plan.json").is_file():
        return (f"{base} left no mesh to rework, so nothing was built. To go on: rework a build that has a mesh, "
                "or rebuild the whole part from the CAD")
    from meshpipeline.engines.bodyfit import spot_script as SS
    if why := SS.unfit(bdir / "case"):
        return f"{base}'s cells cannot be changed in place: {why}"
    ws = out / "case"
    shutil.rmtree(ws, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(bdir / "case", ws, ignore=shutil.ignore_patterns(
        "log.*", "*.log", ".native_payload", "_bodyfit_ceiling", "_rework_keep", "_base_check", LRW.REWORK_FILE, LRW.RESULTS_FILE, LRW.MADE_FILE))
    plan = json.loads((bdir / "plan.json").read_text(encoding="utf-8"))
    limits = [c for c in controls if c.get("op") == "quality_limits"]      # (the ones in force now: they change no cell)
    plan.pop("_limits", None)
    if limits:
        plan["_limits"] = {k: float(c[k]) for c in limits for k in LIMITS if c.get(k) is not None}
        plan["_limits_id"] = limits[-1].get("id")
    write_json(out / "plan.json", plan)
    told = {str(r["id"]) for r in stood}
    stood += [{"id": c.get("id"), "op": c["op"], "done": True, "note": LEFT_OUT if c["op"] == "exports" else "measured on the finished mesh"}
              for c in controls if c.get("op") in CTL.OFF_THE_MESH and c["op"] != "rework" and str(c.get("id")) not in told]
    # (the run's own scene, whose face ids the commands use: the base may come from a run on another machine)
    scene = run_dir / "scene" / "scene.json"
    todo, rows = _rework_items(scene, base, _wall_mm(plan), reworks, builds=bdir.parent, script=_script_reads(route, scene, reworks))
    tried, limit = bdir / TRIED, _rework_limit(controls)

    def kept(c: dict[str, Any]) -> bool:
        return (tried / "key").is_file() and (tried / "key").read_text() == _tried_key(c, limit)
    if todo and todo[0]["tool"] == SS.TOOL and not kept(todo[0]):          # (a script runs here, beside its CAD, never there)
        try_rework(route, run_dir, next(c for c in reworks if c.get("id") == todo[0]["id"]), controls, stall_s=stall_s)
    if todo and kept(todo[0]):
        shutil.copytree(tried, ws / LRW.TRIED_DIR, ignore=shutil.ignore_patterns("key"))
        todo[0]["tried"] = True
    write_json(ws / LRW.REWORK_FILE, {"base": base, "reworks": todo, "limit_deg": _rework_limit(controls),
                                      LRW.ASPECT: _checkmesh_failed(bdir / "case" / "log.checkMesh").get(LRW.ASPECT)})
    write_json(out / "result.json", {"ok": False, "planned": True, "engine": str(plan.get("engine") or "bodyfit"), "applied": [*stood, *rows],
                                     "notes": [*notes, f"{ST.ON_ANOTHERS}{base}'s mesh; every cell outside their places "
                                               "stays as it was"], "error": "", "reworked": base})
    return ""


def _rework_limit(controls: list[dict[str, Any]]) -> float:
    """The area may come out worse only up to the engineer's own non-orthogonality limit where it set one, else
    REWORK_NON_ORTHO_DEG (told in mesher_defaults); never worse than it was past that."""
    return next((float(c["max_non_ortho"]) for c in reversed(controls) if c.get("op") == "quality_limits"
                 and c.get("max_non_ortho") is not None), REWORK_NON_ORTHO_DEG)


def _rework_items(scene: Path, base: str, wall_mm: float, reworks: list[dict[str, Any]], *, builds: Path,
                  script: dict[str, Any] | None = None) -> tuple[list[dict], list[dict]]:
    """The reworks as the mesh machine reads them (faces turned into points spread over them; `script`: what a script
    reads beside the cells), and a row for each one that cannot run on this base."""
    import numpy as np

    from meshpipeline.engineer import finished_spot as FIN
    a = np.load(scene.with_suffix(".npz"))
    X, T, F = a["X"], a["T"], a["F"]
    rows: list[dict[str, Any]] = []
    todo: list[dict[str, Any]] = []
    for c in reworks:
        if str(c.get("base")) != base:
            rows.append({"id": c.get("id"), "op": "rework", "done": False,
                         "note": f"reworks {c.get('base')}, not {base} (one base per build)"})
            continue
        item = {k: c.get(k) for k in ("id", "tool", "where", "args")} | ({"with": script} if c.get("tool") == "script" and script else {})
        if (c.get("where") or {}).get("bad"):
            with np.load(builds / base / "mesh_facts.npz") as z:
                item["where"] = {"places": FIN.places(z)}
            if not item["where"]["places"]:
                rows.append({"id": c.get("id"), "op": "rework", "done": False, "note": f"no cell of {base} is past a limit: name a place"})
                continue
        faces = list((c.get("where") or {}).get("faces") or [])
        if faces:
            from meshpipeline.engines import cfd_picked as CP
            t = X[T[np.isin(F, [int(str(f)[1:]) for f in faces])]]
            if not len(t):
                rows.append({"id": c.get("id"), "op": "rework", "done": False,
                             "note": f"{', '.join(map(str, faces))}: no such faces on the part; nothing changed"})
                continue
            pts = CP.spread(t, max(wall_mm / 2.0, 1e-3), 20000)
            item["wall_points_mm"] = np.round(pts, 6).tolist()
            item["reach_mm"] = float((c.get("args") or {}).get("reach_mm")
                                     or REWORK_REACH_WALL_CELLS * max(wall_mm, 1e-3))
        todo.append(item)
    return todo, rows


#: a rework tried on a copy of its base's mesh, in the base build's folder; and what the last one made, for the build
TRY_DIR, TRIED = "_rework_try", "_rework_tried"


def _tried_key(item: dict[str, Any], limit: float) -> str:
    """The same rework on the same base: everything its result hangs on."""
    return json.dumps({**{k: v for k, v in item.items() if k not in ("id", "tried")}, "limit": limit}, sort_keys=True, default=str)


def _try(job: dict[str, Any]) -> None:
    """One rework run in job["out"] on a small mesh of its place in job["case"]'s, or on a copy of that whole mesh, and
    what it did (tried.json)."""
    from meshpipeline.engines.bodyfit import local_rework as LRW
    from meshpipeline.engines.bodyfit import spot_rework as SR
    out, case, keep, limit = Path(job["out"]), Path(job["case"]), Path(job["keep"]), float(job["limit_deg"])
    try:
        said = json.loads((case / "mesh_quality.json").read_text())
    except (OSError, ValueError):
        said = {}
    rec = SR.try_out(case, job["item"], said, out, keep, limit_deg=limit)
    if rec is None:
        pm = case / "constant" / "polyMesh"
        shutil.copytree(pm, out / "constant" / "polyMesh")
        rec = LRW.run_one(out, job["item"], limit_deg=limit)
        if rec.get("changed"):
            LRW.keep_tried(out, pm, keep, rec)
    ran_out = rec.pop(LRW.RAN_OUT, None) is not None
    if rec.get("changed"):
        (keep / "key").write_text(_tried_key(job["item"], float(job["limit_deg"])))
    write_json(out / "tried.json", {"changed": bool(rec.get("changed")), **({"ran_out": True} if ran_out else {}), "note": LRW.rework_words(job["item"], rec, job["base"]),
                                    **({} if rec.get("changed") else
                                       {"stop": {**LRW.stop_of(rec, job["item"]), "kept": [f"{job['base']}, as it was"]}}),
                                    **{k: rec.get(k) for k in ("before", "after", "why", "crashed", "looked", "seconds", "printed", "wall_off_the_part_mm")
                                       if rec.get(k) not in (None, "")}})


def rework_rows(out: Path) -> None:
    """Each rework's row from the mesh machine's record, into this build's result (the measure step keeps them)."""
    from meshpipeline.engines.bodyfit import local_rework as LRW
    try:
        got = json.loads((out / "case" / LRW.RESULTS_FILE).read_text())
    except (OSError, ValueError):
        got = {}
    res = _result(out)
    res.setdefault("applied", [])
    rows = got.get("rows") or []
    res["applied"] += [{k: r.get(k) for k in ("id", "op", "done", "note")} for r in rows]
    if not rows:
        res["applied"].append({"id": None, "op": "rework", "done": False,
                               "note": "the mesh machine sent back no record of the reworks; the mesh is the base's"})
    res["rework_views"] = got.get("views") or []
    res["rework_records"] = [r.get("record") for r in rows]
    write_json(out / "result.json", res)


def _result(out: Path, name: str = "result.json") -> dict[str, Any]:
    try:
        return json.loads((out / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _not_built_words(ran: dict[str, Any]) -> str:
    """Why the hex core made no mesh of this case, in the platform's own words where it gave them."""
    rec = ran.get("bodyfit") or {}
    if isinstance(rec.get("not_closed"), dict):
        nc = rec["not_closed"]
        return (f"the wall is not closed ({int(nc.get('open_edges') or 0)} open edges, "
                f"{int(nc.get('loose_faces') or 0)} loose faces), so the hex core cannot tell the air from the body")
    if isinstance(rec.get("wrap"), dict) and rec["wrap"].get("refused"):
        return f"the wrap of the file was refused: {rec['wrap']['refused']}"
    if ran.get("stalled"):
        return "the mesher stopped making progress, so it was stopped"
    return f"the hex core did not finish: {FX.ends(ran.get('log_tail'))}"


# ---------------------------------------------------------------------------------------------------- child side
def _wall_place(where: list[Any], scene: dict[str, Any]) -> str:
    """'wall' when the places are the whole body (all, or every part), 'faces' when they are single faces or edges,
    'region' when they are a box or sphere in space."""
    parts = {p["id"] for p in scene["parts"]}
    named = set()
    for r in where or []:
        if isinstance(r, dict):
            return "region"
        named.add(str(r))
    if "all" in named or (named and named >= parts):
        return "wall"
    return "faces"


def plan_overrides(plan: dict[str, Any], controls: list[dict[str, Any]], scene: dict[str, Any],
                   applied: list[dict[str, Any]]) -> dict[str, Any]:
    """The engineer's commands written over the hex core plan (sizes in metres there). Pure: no files."""
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    from meshpipeline.engines.bodyfit import plan as P
    plan = dict(plan)
    m = 1e-3
    groups: list[dict[str, Any]] = []
    whole: dict[str, Any] | None = None
    edges_on = far_set = False
    #: the commands that set the wall cell, in order: the last one's is built
    walls: list[dict[str, Any]] = []
    planned = {k: plan[k] for k in ("curvature_points", "thin_edges", "sharp_edges") if k in plan}      # (the plan's own)
    for c in controls:
        op, cid = c.get("op"), c.get("id")

        def done(note: str, ok: bool = True, cid: Any = cid, op: Any = op) -> None:
            applied.append({"id": cid, "op": op, "done": ok, "note": note})

        if op == "size":
            place = _wall_place(c.get("where") or [], scene)
            size = float(c["size_mm"])
            if place == "wall":
                plan["wall_m"] = size * m
                plan["wall_why"] = "the engineer's size on the wall"
                walls.append(c)
                plan["min_m"] = min(float(plan.get("min_m") or size * m), size * m)
                done(f"cells of {size:g} mm on the body, its sharp edges too: finer only where an edge is thin or a face curves; "
                     "they grow away from it (the largest is the far field's own size, far_cell_mm)")
            elif place == "region":
                # REFINEMENT REGIONS: each box, sphere, cylinder, cone or point-with-radius its own region (cubes at the
                # level that fits the size, the tetrahedra round them held to it); the planner's wake box stays
                said = []
                for r in (x for x in c["where"] if isinstance(x, dict)):
                    reg = _region_m(r)
                    if reg is None:
                        continue
                    plan.setdefault("regions", []).append({**reg, "m": size * m, "id": cid})
                    said.append(_region_words(r))
                if said:
                    done(f"cells of {size:g} mm in " + "; ".join(said) + " (the cubes there at the level that fits, "
                         "the tetrahedra round them held to it)")
                else:
                    done("no region the hex core can refine was given (a box, sphere, cylinder, cone or point "
                         "with a radius)", ok=False)
            else:
                # VER-mark7's face sizing (bodyfit/mark_sizing): the faces get the size, growing back to the wall's
                # cells at the wall stage's own rate; the cubes follow the finer wall (hexcore_block.fine_classes).
                # An edge gets a band along it: marked on the faces either side, held along the edge's own points
                where = c.get("where") or []
                edges = [str(r) for r in where if str(r).startswith("E") and str(r) in _edge_ids(scene)]
                faces = _faces_of([r for r in where if str(r) not in edges], scene)
                said = []
                if faces:
                    plan.setdefault("_face_sizes", []).append({"id": cid, "faces": faces, "mm": size})
                    said.append(f"cells of {size:g} mm on {', '.join(faces)}, growing back to the wall's own cells "
                                "around them")
                if edges:
                    plan.setdefault("_edge_sizes", []).append({"id": cid, "edges": edges, "mm": size})
                    said.append(f"a band of {size:g} mm cells along {', '.join(edges)}, growing back to the cells of "
                                "the faces either side at the wall's own rate")
                if not said:
                    done("no face or edge of the part was named", ok=False)
                    continue
                done("; ".join(said))
        elif op == "layers":
            place = _wall_place(c.get("where") or [], scene)
            if place == "region":
                done("layers grow on faces: pick the wall faces (a box or a sphere is not a wall)", ok=False)
                continue
            n, g, first, first_own = _stack(c, plan)
            if place == "faces":
                faces = _faces_of(c.get("where") or [], scene)
                if not faces:
                    done("layers grow on faces: no face of the part was named (an edge is not a wall)", ok=False)
                    continue
                for grp in groups:      # a later command on a face replaces an earlier one there
                    grp["faces"] = [f for f in grp["faces"] if f not in faces]
                groups.append({"id": cid, "faces": faces, "count": n, "first_m": first, "first_own": first_own, "growth": g})
                done(f"{n} layers on {', '.join(faces)}")
                continue
            whole = {"id": cid, "count": n, "first_m": first, "first_own": first_own, "growth": g}
            builder = str(c.get("builder") or "")
            if builder in LAYER_BUILDERS:
                plan["layer_route"] = LAYER_BUILDERS[builder]
            plan.update(layers=n, layer_growth=g, layers_typed=True, first_m=first, first_own=first_own)
            done(f"{n} layers on the whole wall, growing {g:g}x"
                 + (f", {BUILDER_WORDS[builder]}" if builder in LAYER_BUILDERS else ""))
        elif op == "exports":
            done(LEFT_OUT)
        elif op == "flow":
            done(f"the flow runs along {c.get('direction')} (the far-field box is laid along it)")
        elif op == "growth":
            rate = float(c["rate"])
            plan["growth_rate"] = max(rate - 1.0, 0.01)
            done(f"cells grow {rate:g}x from one to the next, from the wall out")
        elif op == "count_target":
            walls.append(c)
            done("")                         # (its size is set below, once every other command is in: _count_sizes)
        elif op == "elements":
            done("the hex core always makes hexahedra in the air, prisms on the wall and tetrahedra between; the "
                 "kind is not a setting", ok=str(c.get("kind") or "") in ("hexahedra", "hex_core", "hexahedra_core"))
        elif op == "graded_size":
            near, far, over = float(c["near_mm"]), float(c["far_mm"]), float(c["over_mm"])
            place = _wall_place(c.get("from") or [], scene)
            if place == "wall" and over > 0 and far >= near:
                # the hex core's fill already grows as min(far, wall + rate x distance) from the wall
                plan["wall_m"], plan["far_m"] = near * m, far * m
                plan["growth_rate"] = max((far - near) / over, 0.01)
                plan["min_m"] = min(float(plan.get("min_m") or near * m), near * m)
                plan["wall_why"], far_set = "the engineer's graded size", True
                walls.append(c)
                done(f"{near:g} mm at the wall, growing to {far:g} mm {over:g} mm out")
            elif place == "faces" and _faces_of(c.get("from") or [], scene):
                faces = _faces_of(c.get("from") or [], scene)
                plan.setdefault("_face_sizes", []).append({"id": cid, "faces": faces, "mm": near})
                done(f"{near:g} mm on {', '.join(faces)}, growing back to the wall's cells at the wall stage's own "
                     f"rate (0.3 mm per mm), not to {far:g} mm over {over:g} mm: the hex core grades from faces at "
                     "one rate (a graded size from the whole wall takes all three)", ok=False)
            else:
                done("the hex core grades from the wall or from faces: a region, an edge alone or a size that "
                     "shrinks outward is not graded here", ok=False)
        elif op == "quality_limits":
            done(_limits_planned(plan, c), ok=True)
            plan.setdefault("_limits", {}).update({k: float(c[k]) for k in LIMITS if c.get(k) is not None})
            plan["_limits_id"] = cid
        elif op == "expression_size":
            from meshpipeline.engineer.formula import FormulaError, evaluate
            try:
                evaluate(str(c.get("expression") or ""), [[0.0, 0.0, 0.0]])
            except FormulaError as exc:
                done(f"the formula was not used: {exc}", ok=False)
            else:
                plan["_formula"] = {"id": cid, "expression": str(c["expression"]),
                                    "within": list(c.get("within") or [])}
                done("the formula, sampled (the hex core takes no formula itself)")
        elif op == "domain":
            far = c.get("far_cell_mm")
            if far:
                plan["far_m"], far_set = max(float(far) * m, float(plan.get("wall_m") or 0.0)), True
            if c.get("wake_cell_mm"):
                plan["wake_m"] = float(c["wake_cell_mm"]) * m
            words = _domain_words(plan, c)
            made = True
            if c.get("split_box"):
                made = bool(plan.get("box_patches"))
                words += ("; the box is split: " + ", ".join(sorted((plan.get("box_patches") or {}).values()))
                          if plan.get("box_patches") else "; the box is not split into sides and top: "
                          + str(plan.get("box_words") or "only a body on the ground gets the wind-tunnel box"))
            done(words, ok=made and not (c.get("bottom") and c.get("top") is not None
                                             and abs(float(c["bottom"]) - float(c["top"])) > 1e-9
                                             and not plan.get("ground")))
        elif op == "ground":
            if not c.get("on", True):
                done("no ground: the body is in free air" if not plan.get("ground") else
                     "the run's own ground stays: it was declared with the job", ok=not plan.get("ground"))
            elif plan.get("ground"):
                g = plan["ground"]
                done(f"the body stands on the ground: the box's floor across {'xyz'[int(g['axis'])]} under it, at "
                     f"{float(g['at_m']) * 1e3:.4g} mm (where the body meets it: {g.get('contact')})"
                     + ("; the box has its own inlet, outlet, sides and top" if plan.get("box_patches") else ""))
            else:
                done("no ground was laid: the hex core could not lay it",
                     ok=False)
        elif op == "optimise":
            method = str(c.get("method") or "")
            if method == "straight_midsides":
                done("the hex core's cells are linear (no midside nodes), so they are straight already")
            else:
                done(f"the hex core has no {method} pass; its own shape mend runs on every build instead (checkMesh's "
                     "skewed faces mended where they are by moving the inner points round them, the wall never "
                     "moved, and cells past the limits rebuilt locally), so this asks nothing more of it", ok=False)
        elif op == "mesh_faces_as_one":
            faces = [str(f) for f in c.get("faces") or [] if str(f) in {x["id"] for x in scene["faces"]}]
            if len(faces) < 2:
                done("not applied: fewer than two of those faces are on the part "
                     f"({', '.join(faces) or 'none found'}), so there is nothing to mesh as one", ok=False)
            else:
                plan.setdefault("_as_one", []).append({"id": cid, "faces": faces})
                done(f"{', '.join(faces)} asked to mesh as one surface on the wall (gmsh compound): no cells forced "
                     "along the curves between them; the built wall confirms whether gmsh took it")
        elif op == "auto_refinement":
            if not c.get("on", True):
                what = {str(k) for k in c.get("what") or REFINED}
                off = []
                if "curvature" in what:
                    plan["curvature_points"] = 0
                    off.append("curved faces")
                if "sharp_edges" in what:
                    plan["sharp_edges"] = False
                    off.append("sharp edges")
                if "thin" in what:
                    plan["thin_edges"] = False
                    off.append("thin edges (half their thickness)")
                part = [r for r in c.get("where") or ["all"] if str(r) != "all"]
                warn = ""
                if "thin" in what or "sharp_edges" in what:
                    # the user's choice wins; the cost is said before the build (a 0.6 mm trailing edge under 5 mm
                    # cells: checkMesh's non-orthogonality 67 -> 81 degrees on the lab wing)
                    warn = ("; expect worse cell shapes at thin and sharp edges (cells several times their "
                            "thickness there)")
                done(f"the refinement on {', '.join(off)} is off on the whole wall" + warn
                     + (f" (the hex core switches it for the whole wall, not only {', '.join(map(str, part))}: to "
                        "keep it elsewhere, size those places instead)" if part else ""), ok=not part)
            else:
                # (the list says which refinement is on, as the card's ticks do: what it leaves out is off - 22 Dec, the
                # curves unticked on the card were refined all the same)
                ppc, on = c.get("points_per_circle"), {str(k) for k in c.get("what") or REFINED}
                edges_on, left = "sharp_edges" in on, []
                for k in ("curvature_points", "thin_edges", "sharp_edges"):
                    plan.pop(k, None)
                plan.update(planned)
                for kind, field, none in (("curvature", "curvature_points", 0), ("thin", "thin_edges", False)):
                    if kind not in on and not (ppc and kind == "curvature"):
                        plan[field] = none
                        left.append(REFINED[kind])
                if ppc:
                    plan["curvature_points"] = int(ppc)
                own = [REFINED[k] for k in ("curvature", "thin") if REFINED[k] not in left and not (ppc and k == "curvature")]
                note = "; ".join([*([f"curved faces get {int(ppc)} cells round a full circle"] if ppc else []),
                                  *([f"the hex core refines {' and '.join(own)} on its own"] if own else []),
                                  *([f"no finer cells on {' and '.join(left)}"] if left else [])])
                if edges_on:
                    note += f"; sharp edges get cells {1.0 / ES.EDGE_DIV:g} of the wall cell"
                if c.get("elements_through_thickness"):
                    note += ("; the cells through a thin wall are the hex core's own (half the local thickness), "
                             "not a setting")
                done(note, ok=bool(ppc) or not c.get("elements_through_thickness"))
    if not edges_on:
        # THE WALL SIZE SAID IS THE ONE BUILT, asked or the mesher's own: the wall's sharp edges take it too, and only a
        # thin edge or a curve goes finer, for its own shape. On a part of many edges their quarter cells made
        # most of the wall finer than its card said. Finer edges are Opus's to ask (auto_refinement sharp_edges)
        plan["edge_scale"] = ES.AS_THE_WALL
    named_over_the_rule(plan.get("_face_sizes"), scene, plan.get("curvature_points"), applied)
    groups = [g for g in groups if g["faces"]]
    if groups:
        _layer_groups(plan, groups, whole)
    P.follow_wall(plan)
    if walls and walls[-1].get("op") == "count_target":
        plan[CNT.KEY] = {"asked": int(float(walls[-1]["elements"])), "quote": CA.quote_of(walls[-1]), "id": walls[-1].get("id"),
                         "far_set": far_set}
        _count_sizes(plan, applied)
    _one_wall_size(plan, walls, applied)
    _first_layers_said(plan, whole, applied)
    # (fix_wall has its own rows: cfd_wall.carry)
    # EVERY COMMAND GETS A ROW: one the hex core has no setting for is said, never dropped
    rowed = {r.get("id") for r in applied}
    for c in controls:
        if c.get("id") not in rowed and c.get("op") not in ("engine", "fix_wall"):
            applied.append({"id": c.get("id"), "op": c.get("op"), "done": False,
                            "note": f"the hex core has no setting for {str(c.get('op')).replace('_', ' ')}; nothing "
                                    "changed for it"})
    return plan


def named_over_the_rule(asks: list[dict[str, Any]] | None, scene: dict[str, Any], points: int | None, applied: list[dict[str, Any]]) -> None:
    """Each named face's size coarser than the cells round its curve: built as asked, and what that leaves said on its row."""
    from meshpipeline.engines.bodyfit import plan as P
    for s in asks or []:
        row = next((r for r in applied if r.get("id") == s["id"] and r.get("done")), None)
        if row is not None:
            row["note"] += BS.over_the_rule(s["faces"], scene, float(s["mm"]), P.CURVATURE_POINTS if points is None else int(points))


def _one_wall_size(plan: dict[str, Any], walls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
    """A WALL SIZE AND A CELL COUNT SET THE SAME WALL CELL, and the later command is the one built: the earlier one's row
    says so. (22 Dec, a finned body with 4 mm wall cells and about 2,000,000 cells: 1.75 mm was built while the 4 mm row
    said it was carried out.)"""
    built = float(plan.get("wall_m") or 0.0) * 1e3
    if not any(c.get("op") == "count_target" for c in walls):
        return
    rows = {r.get("id"): r for r in applied}
    for c in walls[:-1]:
        r, size = rows[c.get("id")], float(c.get("size_mm") or c.get("near_mm") or 0.0)
        if size and walls[-1].get("op") == "count_target" and abs(size - built) > 1e-3 * built:
            r["done"] = False
            r["note"] = (f"not kept: the cell count set after it needs wall cells of {CA.mm(built)} mm, not "
                         f"{CA.mm(size)} mm; keep the size or the count, not both")
        elif c.get("op") == "count_target":
            r["done"] = False
            r["note"] = (f"not kept: the wall cells of {CA.mm(built)} mm set after it decide the count, not the "
                         f"{int(float(c['elements'])):,} cells asked; keep the size or the count, not both")


def _count_sizes(plan: dict[str, Any], applied: list[dict[str, Any]], scene_npz: Path | None = None) -> str:
    """THE COUNT ASKED SETS THE WALL CELL, by the hex core's own estimate of this plan (hexcore_estimate) times what an
    earlier build of the run came to over it; every other size set stands. Why it cannot be met, with the numbers, or ""."""
    c = plan[CNT.KEY]
    scene_npz = scene_npz or (Path(plan["_scene_npz"]) if plan.get("_scene_npz") else None)
    known, asked, quote = dict(plan.get("_count_known") or {}), int(c["asked"]), str(c.get("quote") or "")
    ratio = float(known.get("ratio") or 1.0)
    c["ratio"] = ratio
    if known.get(CNT.FILL):
        c[CNT.FILL] = float(known[CNT.FILL])

    def cells_at(h: float) -> float:
        return float(hexcore_estimate(_with_wall(plan, h), _face_areas(scene_npz) if scene_npz else None, scene_npz)["cells"])
    held = bool(known.get("hold"))
    if CNT.keeps(known, asked, quote) and (held or abs(cells_at(float(known["wall_m"])) / float(known["estimated"]) - 1.0) < SAME_CASE):
        wall = float(known["wall_m"])
    else:
        wall = _wall_for_count(plan, asked / ratio, scene_npz) or float(plan["wall_m"]) * (
            float(plan.get("estimated_cells") or asked) / asked) ** 0.5
    c["hold"] = held
    plan.update(_with_wall(plan, wall), wall_why=f"sized for about {asked:,} cells")
    # (the count is the build's budget too: no ceiling of ours makes the wall coarser under it)
    plan["budget"] = max(int(plan.get("budget") or 0), asked)
    row = next((r for r in applied if r.get("id") == c.get("id") and r.get("op") == "count_target"), None)
    if row is not None:
        row["note"] = CNT.words(c, wall)
    try:
        c["coarsest_m"] = _coarsest(plan)
        c["curve"] = CNT.curve(cells_at, wall, c["coarsest_m"])
        est = ratio * cells_at(wall)
    except Exception:  # noqa: BLE001 - a plan that cannot be counted is built at the size above, and its row says what came
        return ""
    if held or not CNT.too_far(est, asked, quote, sure=bool(known)):
        return ""
    if est > asked:
        return (f"about {asked:,} cells were asked, and with the coarsest wall cells the other sizes leave ({CA.mm(wall * 1e3)} mm) the "
                f"mesh comes to about {int(est):,}. Ask for that many or more, or make what takes them smaller (the regions, "
                "the far field, the layers)")
    return (f"about {asked:,} cells were asked, and with the finest wall cells tried ({CA.mm(wall * 1e3)} mm) the mesh comes to about "
            f"{int(est):,}. Ask for that many or fewer")


#: an earlier build's sizes are this one's too when its plan comes to the same cells within this
SAME_CASE = 0.02


def _with_wall(plan: dict[str, Any], h: float) -> dict[str, Any]:
    """The plan at another wall cell: the air is never finer than the wall, no floor is above it, and the layers nobody
    gave a height stand on it."""
    from meshpipeline.engines.bodyfit import plan as P
    far = max(float(plan.get("far_m") or h), h)
    return P.follow_wall({**plan, "wall_m": h, "far_m": far, "min_m": min(float(plan.get("min_m") or h), h)})


def _coarsest(plan: dict[str, Any]) -> float:
    """The largest wall cell a count may come to: the body still a few cells long, the far field's own cell where that was
    set, and no more than a region's or the wake's (no hexahedra are finer than the wall's cells: region_cube_mm)."""
    long = max((float(b) - float(a) for a, b in zip(plan.get("body_min") or [], plan.get("body_max") or [], strict=True)),
               default=0.0)
    ends = [long / BODY_CELLS if long else float(plan.get("far_m") or plan["wall_m"]),
            *(float(r["m"]) for r in plan.get("regions") or [] if r.get("m")), *([float(plan["wake_m"])] if plan.get("wake_m") else [])]
    if (plan.get(CNT.KEY) or {}).get("far_set"):
        ends.append(float(plan["far_m"]))
    return min(ends)


#: the coarsest wall a count may come to still has this many cells along the body
BODY_CELLS = 8


def _reach_m(plan: dict[str, Any]) -> dict[str, float]:
    """How far the box lies from the body on each side ({} inside a part, where there is none)."""
    from meshpipeline.engines.far_field import box_reach
    if not all(plan.get(k) for k in ("body_min", "body_max", "domain_min", "domain_max")):
        return {}
    ax, g = int(plan.get("flow_axis") or 0), plan.get("ground") or {}
    vert = int(g["axis"]) if g else 2 if ax != 2 else 1
    return box_reach(plan["body_min"], plan["body_max"], plan["domain_min"], plan["domain_max"],
                     flow_axis=("+" if int(plan.get("flow_sign") or 1) > 0 else "-") + "xyz"[ax],
                     up_axis=("-" if g.get("side") == "max" else "+") + "xyz"[vert], ground=bool(g))


def _domain_words(plan: dict[str, Any], c: dict[str, Any]) -> str:
    """The box the hex core planned, side by side with what the command asked (mm)."""
    at, g = _reach_m(plan), plan.get("ground") or {}
    up, down, sides, top, bottom = (float(at.get(k) or 0.0) for k in ("upstream", "downstream", "sides", "top", "bottom"))
    ruler = float(plan.get("ruler_m") or 0) * 1e3
    words = (f"the box reaches {up * 1e3:.4g} mm upstream, {down * 1e3:.4g} mm downstream, {sides * 1e3:.4g} mm to "
             f"the sides, {top * 1e3:.4g} mm above" + ("" if g else f" and {bottom * 1e3:.4g} mm below")
             + f" the body (its length along the flow, {ruler:.4g} mm, is the unit the margins are kept in)")
    from meshpipeline.engines import far_field as FF
    much = FF.blocked_words(float(plan.get("blocked_share") or 0.0))
    if much:
        words += (f"; the body fills {much} of the section the flow passes through (under {FF.BLOCKAGE_MAX:.0%} is usual: "
                  "the flow speeds up around it) - the box is as it was set, tell the user")
    if c.get("far_cell_mm"):
        words += f"; far cells {float(plan['far_m']) * 1e3:.4g} mm"
    if c.get("wake_cell_mm"):
        cube = region_cube_mm(plan, float(c["wake_cell_mm"]), wake=True)
        words += (f"; the box behind the body asked at {float(c['wake_cell_mm']):.4g} mm"
                  + (f", filled with cubes of {cube:.4g} mm (the hex core's cubes step by halves)" if cube else ""))
    if c.get("bottom") and not g and c.get("top") is not None and abs(float(c["bottom"]) - float(c["top"])) > 1e-9:
        words += ("; the hex core keeps the box the same distance above and below a body in free air, so "
                  f"{float(c['top']):g} is used for both (a ground would lay the floor where the body meets it)")
    elif c.get("bottom") and g:
        words += "; the ground is the box's floor, so the distance below the body has nothing to set"
    return words


def _with_ground(state: dict[str, Any], c: dict[str, Any] | None, dom: dict[str, Any] | None) -> dict[str, Any]:
    """The run's state with the engineer's ground (named 'ground', under the up axis it gave) and the box split it
    asked: the intake's own records, so the hex core lays them as it lays a declared ground (driver.ground_of)."""
    from meshpipeline.engines.ground_plane import is_ground
    s = dict(state)
    rows = [dict(p) for p in s.get("intake_patches") or [] if isinstance(p, dict)]
    if c is not None:
        rows = [p for p in rows if not is_ground(str(p.get("name") or ""), str(p.get("type") or ""))]
        if c.get("on", True):
            rows.append({"name": "ground", "type": "wall"})
        if c.get("up"):          # (it says which sides of the box are above, below and beside, on the ground or in free air)
            s["up_axis"] = str(c["up"])
    if dom is not None and dom.get("split_box"):
        names = {str(p.get("type") or "") for p in rows}
        rows += [p for p in ({"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"},
                             {"name": "sides", "type": "patch"}, {"name": "top", "type": "patch"})
                 if p["type"] not in names or p["name"] in ("sides", "top")]
    s["intake_patches"] = rows
    return s


def _region_m(r: dict[str, Any]) -> dict[str, Any] | None:
    """A region in metres, as the hex core's regions take it: box, sphere (a point with a radius is a sphere),
    cylinder or cone."""
    m = 1e-3
    try:
        if r.get("box"):
            return {"box": [float(v) * m for v in r["box"]]}
        if r.get("sphere"):
            return {"sphere": [float(v) * m for v in r["sphere"]]}
        if r.get("point") and r.get("radius_mm"):
            return {"sphere": [float(v) * m for v in r["point"]] + [float(r["radius_mm"]) * m]}
        if r.get("cylinder"):
            return {"cylinder": [float(v) * m for v in r["cylinder"]]}
        if r.get("cone"):
            return {"cone": [float(v) * m for v in r["cone"]]}
    except (TypeError, ValueError):
        return None
    return None


def cone_volume(c) -> float:
    """A cone's (a frustum's) volume from [x1, y1, z1, x2, y2, z2, r1, r2]: pi L (r1^2 + r1 r2 + r2^2) / 3."""
    import math

    c = [float(v) for v in c]
    return math.pi * math.dist(c[:3], c[3:6]) * (c[6] ** 2 + c[6] * c[7] + c[7] ** 2) / 3.0


#: THE HEX CORE'S CELL ESTIMATE (16 Dec): the air's cells besides the cubes - the band's tetrahedra and the polyhedra
#: of the join - per wall triangle (v2412 lab, 10 builds of a wing, a car body, a missile, a block on the ground and the
#: formula wing: 3.1-5.2, median 3.7)
AIR_PER_WALL_TRI = 3.8
#: the plain wall cells as the wall meshes them, against the count of the wall cell alone (bodyfit/plan: 1.13)
PLAIN_WALL_FACTOR = 1.13
#: the finest the wall's bands go: a quarter of the wall cell (bodyfit/edge_sizing), so the wall never holds more
#: triangles than its area at that size
EDGE_CELL_SHARE = 0.25


def _box_overlap(a: list[float], b: list[float]) -> float:
    v = 1.0
    for i in range(3):
        lo = max(min(a[i], a[i + 3]), min(b[i], b[i + 3]))
        hi = min(max(a[i], a[i + 3]), max(b[i], b[i + 3]))
        v *= max(hi - lo, 0.0)
    return v


def region_cubes(plan: dict[str, Any]) -> int:
    """The cubes the refinement regions hold AS BUILT: each at the cube the hex core makes there (the largest halving
    at or under its ask, region_cube_mm - up to half the ask, so up to 8 times the cells of the ask itself), finest
    first, a box's volume already inside a finer box not counted again."""
    import math

    done: list[tuple[list[float], float]] = []
    n = 0.0
    regs = []
    for r in plan.get("regions") or []:
        cube = region_cube_mm(plan, float(r.get("m") or 0.0) * 1e3)
        if cube:
            regs.append((cube * 1e-3, r))
    for h, r in sorted(regs, key=lambda x: x[0]):
        if r.get("box"):
            b = [float(v) for v in r["box"]]
            vol = abs((b[3] - b[0]) * (b[4] - b[1]) * (b[5] - b[2]))
            vol = max(vol - sum(_box_overlap(b, f) for f, _h in done), 0.0)
            done.append((b, h))
        elif r.get("sphere"):
            vol = 4.0 / 3.0 * math.pi * float(r["sphere"][3]) ** 3
        elif r.get("cylinder"):
            c = [float(v) for v in r["cylinder"]]
            vol = math.pi * c[6] ** 2 * math.dist(c[:3], c[3:6])
        elif r.get("cone"):
            vol = cone_volume(r["cone"])
        else:
            continue
        n += vol / h ** 3
    return int(n)


#: a CAD edge between two triangles of one face bending less than this is curvature (sized by the curvature points);
#: more is a sharp edge (the edge bands' count)
CURVE_MAX_DEG = 30.0


def curved_wall_triangles(plan: dict[str, Any], scene_npz: Path | None) -> float | None:
    """The wall's plain and curved cells as gmsh's curvature sizing makes them: on each CAD triangle the size is the
    smaller of the wall cell and a circle's length over the curvature points at the curvature read there (the bend to
    its neighbours over the distance), held at the curved faces' floor (bodyfit/edge_sizing.curve_floor). v2412 lab,
    16 Dec: built / counted 0.70-1.26 on six parts, where the plain count plus the planner's curved cells read
    0.5 of the wing's wall. None when the scene cannot be read."""
    import numpy as np

    from meshpipeline.engines.bodyfit import edge_sizing as ES
    from meshpipeline.engines.bodyfit import plan as P
    if scene_npz is None:
        return None
    try:
        a = np.load(scene_npz)
        X, T, F = a["X"] * 1e-3, a["T"], a["F"]
    except Exception:  # noqa: BLE001 - the planner's curved count stands in
        return None
    if not len(T):
        return None
    h = float(plan["wall_m"])
    hmin = ES.curve_floor(h, float(plan.get("min_m") or h / 16.0), float(plan.get("edge_scale") or 1.0))
    # the plan's points per circle (0: curvature refinement off, as the mesher reads it - bodyfit_mesh), else the
    # planner's own default (bodyfit/plan.CURVATURE_POINTS)
    asked = plan.get("curvature_points")
    npts = P.CURVATURE_POINTS if asked is None else int(asked)
    t = X[T]
    nrm = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    ar = 0.5 * np.linalg.norm(nrm, axis=1)
    nrm = nrm / np.maximum(2.0 * ar, 1e-30)[:, None]
    c = t.mean(axis=1)
    E = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    tid = np.tile(np.arange(len(T)), 3)
    o = np.lexsort((E[:, 1], E[:, 0]))
    E, tid = E[o], tid[o]
    same = np.all(E[1:] == E[:-1], axis=1)
    i, j = tid[:-1][same], tid[1:][same]
    ang = np.arccos(np.clip((nrm[i] * nrm[j]).sum(axis=1), -1.0, 1.0))
    d = np.linalg.norm(c[i] - c[j], axis=1)
    smooth = (ang < np.radians(CURVE_MAX_DEG)) & (F[i] == F[j])
    kap = np.where(smooth, ang / np.maximum(d, 1e-12), 0.0)
    k = np.zeros(len(T))
    np.maximum.at(k, i, kap)
    np.maximum.at(k, j, kap)
    s = (np.clip(np.where(k > 0, 2.0 * np.pi / (npts * np.maximum(k, 1e-12)), h), hmin, h) if npts > 0
         else np.full(len(T), h))
    for mk in plan.get("marks") or []:
        mm = float(mk.get("mm") or 0.0) * 1e-3
        if str(mk.get("what") or "size") != "size" or mm <= 0:
            continue
        if mk.get("line_m"):
            # a band (along an edge, or the formula's points): its size on its points, growing back at the edge
            # bands' rate (bodyfit/edge_sizing.EDGE_RATE) with the distance from them
            from scipy.spatial import cKDTree
            dist, _ = cKDTree(np.asarray(mk["line_m"], float)).query(c, k=1)
            s = np.minimum(s, np.maximum(mm + float(ES.EDGE_RATE) * dist, hmin))
        elif mk.get("faces"):
            # a face size asked: its faces are at that size, whatever the curvature asks (bodyfit/mark_sizing)
            s[np.isin(F, [int(str(f)[1:]) for f in mk["faces"]])] = mm
    return float((ar / (P.TRI_AREA_PER_H2 * s * s)).sum())


def wall_triangles(plan: dict[str, Any], face_area_m2: dict[str, float] | None = None,
                   curved: float | None = None) -> int:
    """The wall's triangles as the hex core meshes it, at the plan's final wall cell: the plain and curved cells
    (`curved`, curved_wall_triangles; else the plain count plus the planner's curved cells), the sharp edges' bands
    (bodyfit/plan.fine_triangles, recounted at this wall cell), and each face size asked over its faces' area; never more than the wall's area at its finest band cell."""
    from meshpipeline.engines.bodyfit import plan as P
    h = float(plan["wall_m"])
    area = float(plan.get("wall_area_m2") or 0.0)
    plain = area / (P.TRI_AREA_PER_H2 * h * h)
    rate = float(plan.get("growth_rate") or P.GROWTH_RATE)
    edge_m = 0.0 if plan.get("sharp_edges") is False or float(plan.get("edge_scale") or 1.0) > 1.0 \
        else float(plan.get("edge_m") or 0.0)
    if curved is not None:
        plain_and_curved = PLAIN_WALL_FACTOR * curved
        fine = P.fine_triangles(edge_m, h, 0.0, rate)
    else:
        plain_and_curved = PLAIN_WALL_FACTOR * plain
        fine = P.fine_triangles(edge_m, h, float(plan.get("curve_triangles") or 0.0), rate)
    marked = 0.0
    for m in ([] if curved is not None else plan.get("marks") or []):
        if str(m.get("what") or "size") != "size":
            continue
        s = float(m.get("mm") or 0.0) * 1e-3
        a = sum((face_area_m2 or {}).get(str(f), 0.0) for f in m.get("faces") or [])
        if s > 0 and a > 0:
            marked += a / (P.TRI_AREA_PER_H2 * s * s) - a / (P.TRI_AREA_PER_H2 * h * h)
    cap = area / (P.TRI_AREA_PER_H2 * (EDGE_CELL_SHARE * h) ** 2)
    return int(min(plain_and_curved + fine + marked, max(cap, plain_and_curved)))


def hexcore_estimate(plan: dict[str, Any], face_area_m2: dict[str, float] | None = None,
                     scene_npz: Path | None = None) -> dict[str, int]:
    """THE CELLS THE HEX CORE WILL BUILD, counted from the plan as it goes to the build (every size, region, formula
    box and layer set): prisms on the wall triangles, the cubes (each refinement shell round the wall, the wake, the
    coarse block - engines/bodyfit/hexcore.estimate_cubes - and the regions at the cube they really get), and the
    band and join cells per wall triangle. v2412 lab, 16 Dec, built / estimated on ten builds: the formula wing 0.99
    (4.81 M built; the old plan said 2.07 M - the bodyfit fill's count with regions at their ask), the car body 1.13,
    the wing with 8 layers 1.07, the plain wing 0.92-1.13, the missile 0.79, a 60 mm block on the ground 0.64 (its
    cubes counted under the floor too)."""
    from meshpipeline.engines.bodyfit import hexcore as HXC
    tris = wall_triangles(plan, face_area_m2, curved_wall_triangles(plan, scene_npz))
    layers = float(max(0, int(plan.get("layers") or 0)))
    if plan.get("layer_groups") and face_area_m2:
        # LAYERS ON CHOSEN FACES: each group's count over its faces' share of the wall, the rest's count elsewhere
        total = sum(face_area_m2.values()) or 1.0
        taken: set[str] = set()
        held = 0.0
        for g in plan["layer_groups"]:
            fs = [str(f) for f in g.get("faces") or [] if str(f) not in taken]
            taken.update(fs)
            held += float(g.get("count") or 0) * sum(face_area_m2.get(f, 0.0) for f in fs)
        rest = total - sum(face_area_m2.get(f, 0.0) for f in taken)
        layers = (held + float(plan.get("layers_rest") or 0) * max(rest, 0.0)) / total
    spec = {**plan, "regions": []}
    cubes = int(HXC.estimate_cubes(spec, HXC.plan_core(spec), float(plan.get("wall_area_m2") or 0.0)))
    reg = region_cubes(plan)
    total = int(tris * (layers + AIR_PER_WALL_TRI) + cubes + reg)
    return {"cells": total, "wall_triangles": tris, "prisms": int(tris * layers), "cubes": cubes, "region_cubes": reg,
            "band": int(tris * AIR_PER_WALL_TRI)}


def _wall_for_count(plan: dict[str, Any], target: float, scene_npz: Path | None = None) -> float | None:
    """The wall cell (m) at which hexcore_estimate meets `target` cells, the nearest one where none does (count_aim.solve);
    None when this plan cannot be counted."""
    try:
        areas = _face_areas(scene_npz) if scene_npz else None
        return CA.solve(lambda h: float(hexcore_estimate(_with_wall(plan, h), areas, scene_npz)["cells"]), float(target),
                        float(plan["wall_m"]), coarsest=_coarsest(plan), near=0.01)[0]
    except Exception:  # noqa: BLE001 - said by the caller's own rule
        return None


def _face_areas(scene_npz: Path) -> dict[str, float]:
    import numpy as np
    try:
        a = np.load(scene_npz)
        X, T, F = a["X"] * 1e-3, a["T"], a["F"]
        t = X[T]
        ar = 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
        out: dict[str, float] = {}
        for f, v in zip(F.tolist(), ar.tolist(), strict=False):
            out[f"F{int(f)}"] = out.get(f"F{int(f)}", 0.0) + float(v)
        return out
    except Exception:  # noqa: BLE001 - face sizes uncounted in the estimate, never a plan less
        return {}


def _regions_estimate(plan: dict[str, Any], result: dict[str, Any], scene_npz: Path | None = None) -> None:
    """THE PLAN'S CELL ESTIMATE, recounted for the hex core once every command is in (the planner's own count is the
    tetrahedral fill's, made before the engineer's sizes, regions and formula changed the plan); said when it passes
    the ceiling. A count that cannot be made keeps the planner's."""
    try:
        est_d = hexcore_estimate(plan, _face_areas(scene_npz) if scene_npz is not None else None, scene_npz)
    except Exception:  # noqa: BLE001 - the planner's estimate stands
        return
    plan["planner_estimated_cells"] = plan.get("estimated_cells")
    plan["estimate_parts"] = est_d
    # (a count asked: times what the run's earlier build came to over it)
    est, extra = int(float((plan.get(CNT.KEY) or {}).get("ratio") or 1.0) * est_d["cells"]), est_d["region_cubes"]
    plan["estimated_cells"], plan["region_cells"] = est, extra
    # above the cells built without asking (CELL_BUILD_WITHOUT_ASKING through bodyfit/plan.cell_aim, or the
    # engineer's own count when larger) the engineer is told before the build
    from meshpipeline.engines.bodyfit.plan import _cells, cell_ceiling
    above = cell_ceiling(plan)
    if est > above and not extra:
        result["notes"].append(f"the plan holds about {est:,} cells, above {_cells(above)}: a coarser "
                               "wall cell or fewer layers keeps it lighter")
    elif est > above:
        result["notes"].append(f"the refinement regions hold about {extra:,} cells (about {est:,} in all, above "
                               f"{_cells(above)}): a coarser size in them or a smaller region keeps it lighter")


def _region_words(r: dict[str, Any]) -> str:
    if r.get("box"):
        return "the box " + ", ".join(f"{float(v):g}" for v in r["box"]) + " mm"
    if r.get("sphere"):
        return f"the sphere of {float(r['sphere'][3]):g} mm round ({', '.join(f'{float(v):g}' for v in r['sphere'][:3])})"
    if r.get("point"):
        return f"{float(r['radius_mm']):g} mm round ({', '.join(f'{float(v):g}' for v in r['point'])})"
    if r.get("cone"):
        c = [float(v) for v in r["cone"]]
        return (f"the cone from {c[6]:g} mm radius at ({', '.join(f'{v:g}' for v in c[:3])}) to {c[7]:g} mm at "
                f"({', '.join(f'{v:g}' for v in c[3:6])})")
    return f"the cylinder of {float(r['cylinder'][6]):g} mm radius"


def _edge_ids(scene: dict[str, Any]) -> set[str]:
    return {e["id"] for e in scene.get("edges") or []}


def _stack(c: dict[str, Any], plan: dict[str, Any]) -> tuple[int, float, float, bool]:
    """(count, growth, first layer in metres, whether that one is the mesher's own) of one layers command, the plan's own
    where it leaves one out."""
    from meshpipeline.engines.bodyfit import plan as P
    n = int(c["count"]) if c.get("count") is not None else int(plan.get("layers") or 0)
    g = float(c.get("growth") or plan.get("layer_growth") or P.DEFAULT_GROWTH)
    first, total = (float(c[k]) * 1e-3 if c.get(k) else None for k in ("first_mm", "total_mm"))
    return n, g, *P.asked_first(plan.get("wall_m"), g, n, first=first, total=total)


def _first_layers_said(plan: dict[str, Any], whole: dict[str, Any] | None, applied: list[dict[str, Any]]) -> None:
    """Each layers command's row says its first layer as planned, and that nobody asked for it where nobody did."""
    first = {g["id"]: (g["first_m"], g["first_own"]) for g in plan.get("layer_groups") or [] if g["count"] > 0}
    if whole and whole["count"] > 0:
        first[whole["id"]] = (plan["layers_rest_first_m"] if plan.get("layer_groups") else plan["first_m"], whole["first_own"])
    for r in applied:
        if r.get("done") and r.get("id") in first and r.get("op") == "layers":
            h, own = first[r["id"]]
            r["note"] += f", first layer {h * 1e3:.3g} mm" + (" (the hex core's own: none was asked)" if own else "")


def _faces_of(where: list[Any], scene: dict[str, Any]) -> list[str]:
    """The scene's face ids a place list names: faces as named, a part as all of its faces (edges name no wall)."""
    ids = {f["id"] for f in scene["faces"]}
    out: list[str] = []
    for r in where:
        r = str(r)
        got = [r] if r in ids else [f["id"] for f in scene["faces"] if r in (f.get("parts") or [])]
        out += [f for f in got if f not in out]
    return out


def _layer_groups(plan: dict[str, Any], groups: list[dict[str, Any]], whole: dict[str, Any] | None) -> None:
    """LAYERS ON CHOSEN FACES (CFDREQ-64 on the hex core): each group's own count and first layer on its faces, the
    rest of the wall the whole-wall layers when a command set them, else none. The stack the mesher grows is the
    tallest asked; each wall spot holds its own group's count (bodyfit_mesh.group_layers)."""
    rest = whole or {"count": 0, "first_m": float(plan.get("first_m") or 0.0), "first_own": False,
                     "growth": float(plan.get("layer_growth") or 1.2)}
    layered = [g for g in (*groups, rest) if g["count"] > 0]
    # EACH GROUP ITS OWN GROWTH: the stack is planned from the thickest first layer (plan.follow_wall) at the fastest growth
    # asked, so every group's own column (its count, first layer and growth) fits under it and is re-spaced to its own top
    plan.update(layers=max((g["count"] for g in layered), default=0),
                layer_growth=max((float(g["growth"]) for g in layered), default=float(rest["growth"])), layers_typed=True,
                layer_groups=[dict(g) for g in groups],
                layers_rest=int(rest["count"]), layers_rest_first_m=float(rest["first_m"]),
                layers_rest_first_own=bool(rest["first_own"]), layers_rest_growth=float(rest["growth"]))


def _stage(job: dict[str, Any], ws: Path, scene_npz: Path) -> None:
    import numpy as np

    from meshpipeline.cad.stl_io import write_stl_binary
    from meshpipeline.engines.bodyfit.staging import CAD_RECORD, CAD_STEM

    cad = Path(job["cad"])
    dst = ws / f"{CAD_STEM}{cad.suffix.lower()}"
    shutil.copy2(cad, dst)
    (ws / CAD_RECORD).write_text(json.dumps({"file": dst.name, "to_metres": float(job.get("unit_to_mm") or 1.0) * 1e-3}))
    a = np.load(scene_npz)
    tris = a["X"][a["T"]] * 1e-3
    write_stl_binary(ws / "input.stl", tris)


def _edge_points(L: Any, Lc: Any, step: float) -> tuple[Any, Any, Any]:
    """The CAD edges' drawn lines as points no further apart than `step` (mm), the edge each is on, and the length of it (mm)
    each stands for (the drawn points themselves, there for their ends, none)."""
    import numpy as np
    if len(L) < 2:
        return L, Lc, np.zeros(len(L))
    on = np.flatnonzero(Lc[1:] == Lc[:-1])
    far = np.linalg.norm(L[on + 1] - L[on], axis=1)
    n = np.clip(np.ceil(far / max(step, 1e-9)), 1, 2000).astype(int)
    k = np.repeat(on, n)
    t = np.concatenate([np.arange(m) / m for m in n]) if len(n) else np.zeros(0)
    return (np.vstack([L, L[k] + t[:, None] * (L[k + 1] - L[k])]), np.concatenate([Lc, Lc[k]]),
            np.concatenate([np.zeros(len(L)), np.repeat(far / n, n)]))


def _wall_facts(ws: Path, scene: dict[str, Any], scene_npz: Path,
                wall: str | list[str], *, flat: int | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Sizes on the wall as built (engines/cell_size, mm), given to the CAD face it lies on. `wall`:
    the wall patch, or every patch of the body's wall. `flat`: the axis a 2D mesh is one cell deep along - the edges along its depth
    are no size of its cells."""
    import numpy as np
    from scipy.spatial import cKDTree

    from meshpipeline.cad.fork_map import limits
    from meshpipeline.engines.polymesh_surface import (
        boundary_faces,
        by_corner_count,
        fans,
        read_boundary_patches,
        read_points,
    )

    pm = ws / "constant" / "polyMesh"
    names = [wall] if isinstance(wall, str) else list(wall)
    patches = [p for p in read_boundary_patches(pm) if p["name"] in names]
    if not patches:
        raise ValueError(f"no wall patch named {', '.join(names)}")
    P = np.asarray(read_points(pm), dtype=float) * 1e3
    sizes, runs = zip(*(boundary_faces(pm, p["start_face"], p["n_faces"]) for p in patches), strict=True)
    size, corners = np.concatenate(sizes), np.concatenate(runs)
    C = np.zeros((len(size), 3))
    H = np.zeros(len(size))
    W = np.zeros(len(size))
    for at, ids in by_corner_count(size, corners):
        v = P[ids]
        C[at] = v.mean(axis=1)
        side = np.roll(v, -1, axis=1) - v
        long = np.linalg.norm(side, axis=2)
        # (of a 2D mesh the edges along its depth are left out)
        counted = np.ones(long.shape) if flat is None else np.abs(side[:, :, flat]) < 0.5 * long
        with np.errstate(invalid="ignore"):
            H[at] = (long * counted).sum(axis=1) / counted.sum(axis=1)
        out_of = v - C[at][:, None]
        W[at] = 0.5 * np.linalg.norm(np.cross(out_of, np.roll(out_of, -1, axis=1)).sum(axis=1), axis=1)
        if flat is None and ids.shape[1] > 4:
            # (cut by a finer neighbour's corners, its edges are not its size: the square of its area is, cell_size.of_faces)
            H[at] = np.sqrt(W[at])
    tris, tri_owner = fans(size, corners)
    cores = int(limits()["cpus"])
    a = np.load(scene_npz)
    SX, ST, SF = a["X"], a["T"], a["F"]
    cent = SX[ST].mean(axis=1)
    owner_face = SF[cKDTree(cent).query(C, workers=cores)[1]]
    from meshpipeline.engines.cell_size import spread

    out: dict[str, Any] = {"parts": {}, "faces": {}, "edges": {}}
    for f in scene["faces"]:
        tag = int(str(f["id"])[1:])
        out["faces"][f["id"]] = spread(H[owner_face == tag], W[owner_face == tag])
    for p in scene["parts"]:
        tags = [int(str(f["id"])[1:]) for f in scene["faces"] if p["id"] in (f.get("parts") or [])]
        its = np.isin(owner_face, tags)
        out["parts"][p["id"]] = spread(H[its], W[its])
        out.setdefault("part_faces", {})[p["id"]] = [f"F{t}" for t in tags]
    # SIZES ALONG EDGES: the wall faces whose centre lies within their own size of an edge's points, given to the edge
    L, Lc = (a["L"], a["Lc"]) if "L" in a.files else (np.zeros((0, 3)), np.zeros(0, dtype=np.int64))
    if len(L):
        d, j = cKDTree(L).query(C, workers=cores)
        on = d <= H
        for e in scene.get("edges") or []:
            sel = on & (Lc[j] == int(str(e["id"])[1:]))
            if sel.any():
                out["edges"][e["id"]] = spread(H[sel], H[sel])
    used = np.unique(tris)
    remap = np.full(len(P), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    along: dict[str, Any] = {}
    if len(L) and len(C):
        # an edge is no element of a flow mesh: the size at each of its points is the wall cell's beside it
        try:
            LC, LO, LW = _edge_points(L, Lc, float(np.percentile(H, 10)))
            along = {"LC": LC, "LH": H[cKDTree(C).query(LC)[1]], "LW": LW, "LO": LO.astype(np.int64)}
        except ImportError:
            pass
    arrays = {"C": C, "H": H, "W": W, "O": owner_face.astype(np.int64), **along, "MX": P[used],
              "MT": remap[tris], "MF": owner_face[tri_owner], "ME": tri_owner}
    if flat is not None:
        out["one_cell_deep_along"] = int(flat)
    # where the mesh ends without a wall of the part (its openings, the far field, the ground): with the wall, all of its
    # boundary (engineer/missing_air)
    rest = [boundary_faces(pm, p["start_face"], p["n_faces"]) for p in read_boundary_patches(pm)
            if p["name"] not in names and p["n_faces"]]
    if rest:
        ends, _own = fans(np.concatenate([r[0] for r in rest]), np.concatenate([r[1] for r in rest]))
        on, at = np.unique(ends, return_inverse=True)
        arrays.update(OX=P[on], OT=at.reshape(-1, 3))
    return out, arrays


def commands_only(ws: Path, state: dict[str, Any] | None) -> dict[str, Any]:
    """A build's case and run state with no reading of the user's words left in them (WORDS_FILES, WORDS_STATE, the
    far-field request's typed extents): the build takes the engineer's commands and the mesher's defaults only."""
    for name in WORDS_FILES:
        (ws / name).unlink(missing_ok=True)
    ffp = ws / "far_field_request.json"
    try:
        ff = json.loads(ffp.read_text()) if ffp.exists() else None
    except ValueError:
        ff = None
    if isinstance(ff, dict) and ff.pop("requested_extents", None) is not None:
        ffp.write_text(json.dumps(ff))
    return {k: v for k, v in dict(state or {}).items() if k not in WORDS_STATE}


def flow_round(ws: Path, state: dict[str, Any] | None, controls: list[dict[str, Any]]) -> None:
    """THE CASE'S ONE RECORD OF HOW THE FLOW MEETS THE PART, on every mesher: the way it runs and which way is up as the plan's
    own commands have them (engineer/flow_setup), beside the reference length the run staged. The box, the cells behind the
    body, the floor and the names of the box's sides are read from here, so none of them can be laid for another flow."""
    from meshpipeline.engines.workspace_facts import read_far_field_request
    ff = {**dict((state or {}).get("far_field") or {}), **(read_far_field_request(ws) or {})}
    for key, op, of in (("flow_axis", "flow", "direction"), ("up_axis", "ground", "up")):
        set_ = next((str(c[of]) for c in reversed(controls) if c.get("op") == op and c.get(of)), "")
        if v := set_ or ff.get(key) or (state or {}).get(key):
            ff[key] = v
    if ff:
        (ws / "far_field_request.json").write_text(json.dumps(ff), encoding="utf-8")


def not_set(ws: Path, controls: list[dict[str, Any]]) -> str:
    """WHY NO BOX IS LAID ROUND THE BODY: nobody set the way the flow runs, which way is up (flow_round) or how far the box
    reaches; "" when all are set. The build stops there for Opus - nothing is taken from the body's shape or assumed."""
    from meshpipeline.engineer.controls import box_open
    from meshpipeline.engines.workspace_facts import read_far_field_request
    ff = read_far_field_request(ws) or {}
    open_ = [w for w, key in (("the way the flow runs (set_flow)", "flow_axis"), ("which way is up (set_ground)", "up_axis"))
             if not ff.get(key)]
    if sides := box_open(controls):
        open_.append(f"how far the far field reaches (set_domain: {', '.join(sides)})")
    return f"{' and '.join(open_)} {'is' if len(open_) == 1 else 'are'} not set, and nothing is assumed: set it and build again" if open_ else ""


def _lay_sides(ws: Path, dom: dict[str, Any]) -> None:
    """THE ENGINEER'S BOX: its sides kept with the case in the planner's unit (the body's length along the flow, or the
    reference length typed), so the box, the cells behind the body and the estimate all follow."""
    from meshpipeline.engines import far_field as FF
    from meshpipeline.engines.bodyfit import staging as S
    from meshpipeline.engines.workspace_facts import read_far_field_request
    tris = S.body_triangles(ws)
    if not len(tris):
        return                               # (no body: the plan says so)
    ff = read_far_field_request(ws) or {}
    lo, hi = (tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0))
    flow = ff.get("flow_axis")
    one = 1.0 if str(dom.get("unit") or "mm") == "lengths" else \
        1e-3 / max(FF.ruler_of(lo, hi, flow, FF.chosen_ruler(lo, hi, flow, ff)[0]), 1e-12)
    sides = {"upstream": dom.get("upstream"), "downstream": dom.get("downstream"), "lateral": dom.get("sides"),
             "vertical": dom.get("top") or dom.get("bottom")}
    ff["requested_extents"] = {k: float(v) * one for k, v in sides.items() if v}
    (ws / "far_field_request.json").write_text(json.dumps(ff), encoding="utf-8")


def _planned_from(f: Path) -> bool:
    """Whether a file of the run's workspace is one a case is planned from."""
    return f.is_file() and f.name not in (*NOT_INPUTS, *WORDS_FILES) and not f.name.endswith(".log")


def _from_base(base: Path, ws: Path) -> bool:
    """The run's staged inputs copied into this build's case (files only; the run's own outputs left behind)."""
    if not base.is_dir():
        return False
    from meshpipeline.engines.bodyfit.staging import CAD_RECORD
    copied = 0
    for f in base.iterdir():
        if f.is_file() and f.name not in NOT_INPUTS and not f.name.endswith(".log"):
            shutil.copy2(f, ws / f.name)
            copied += 1
    return copied > 0 and ((ws / CAD_RECORD).exists() or (ws / "input.stl").exists())


def _plan(job: dict[str, Any]) -> None:
    out = Path(job["out"])
    ws = out / "case"
    shutil.rmtree(ws, ignore_errors=True)
    ws.mkdir(parents=True, exist_ok=True)
    controls = list(job.get("controls") or [])
    scene_path = Path(job["scene"])
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    result: dict[str, Any] = {"ok": False, "planned": False, "engine": "bodyfit", "applied": [], "notes": [],
                              "error": ""}
    try:
        from meshpipeline.engines.bodyfit import plan as P
        from meshpipeline.engines.bodyfit.driver import GroundUnusable, plan_case
        from meshpipeline.engines.bodyfit.staging import CAD_RECORD

        base = str(job.get("base") or "")
        if not (base and _from_base(Path(base), ws)):
            _stage(job, ws, scene_path.with_suffix(".npz"))
        flow_round(ws, job.get("state"), controls)
        state = commands_only(ws, job.get("state"))
        if why := not_set(ws, controls):
            result["error"] = why
            return
        if CW.on_triangles(job, controls, ws / "input.stl", result["applied"]):
            (ws / CAD_RECORD).unlink(missing_ok=True)       # (the wall is now those triangles, not the CAD's faces)
        wrap = ""
        if not (ws / CAD_RECORD).exists():
            from meshpipeline.engines.bodyfit.wrapped_run import REASON_STL
            wrap = REASON_STL
        gnd = next((c for c in reversed(controls) if c.get("op") == "ground"), None)
        dom = next((c for c in reversed(controls) if c.get("op") == "domain"), None)
        if gnd is not None or (dom is not None and dom.get("split_box")):
            state = _with_ground(state, gnd, dom)
        _lay_sides(ws, dom or {})
        try:
            plan = plan_case(ws, state, wrap_reason=wrap)
        except GroundUnusable as exc:       # (a ground is never taken away by code: Opus decides which of the two is not so)
            result["error"] = str(exc)
            return
        if plan is None:
            result["error"] = "the hex core found no closed wall to plan on"
            return
        plan["_scene_npz"] = str(scene_path.with_suffix(".npz"))
        plan["_count_known"] = job.get("count_known") or {}
        plan = plan_overrides(plan, controls, scene, result["applied"])
        if plan.get("layer_groups"):
            _write_groups(ws, plan, scene, scene_path.with_suffix(".npz"))
        if plan.get("_formula"):
            _formula_sizes(plan, scene_path.with_suffix(".npz"), scene, result["applied"])
        if plan.get("_face_sizes") or plan.get("_edge_sizes") or plan.get("_as_one") or plan.get("_formula_bands"):
            _write_marks(plan, scene_path.with_suffix(".npz"), scene)
        if plan.get(CNT.KEY) and (why := _count_sizes(plan, result["applied"])):      # (with the sizes on places in it now)
            result["error"] = CA.CLASH + why
            return
        for key in ("_scene_npz", "_count_known"):
            plan.pop(key, None)
        _regions_estimate(plan, result, scene_path.with_suffix(".npz"))
        result["layer_fit"] = LF.of(plan)
        result["notes"] += [r["note"] for r in result["layer_fit"] if r.get("note")]
        CW.carry(job, plan, controls, ws, scene_path.with_suffix(".npz"), result["applied"])
        from meshpipeline.engines.bodyfit import size_rules as SR
        write_json(out / "plan.json", plan)
        P.write_spec(ws, {**plan, SR.BEFORE: SR.finished(out, plan, controls)})
        result["notes"].append(P.plan_words(plan))
        result["planned"] = True
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        write_json(out / "result.json", result)


#: each layer group's faces as triangles (metres), beside the case's inputs (bodyfit_mesh.group_layers reads them)
GROUP_STL = "layer_group_{}.stl"


def _ascii_stl(path: Path, tris) -> None:
    rows = ["solid g"]
    for t in tris:
        rows.append("facet normal 0 0 0\nouter loop\n" + "\n".join(f"vertex {x:.9g} {y:.9g} {z:.9g}" for x, y, z in t)
                    + "\nendloop\nendfacet")
    rows.append("endsolid g")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rows) + "\n")


def points_over(t, wall_m: float) -> Any:
    """Points over these triangles, metres: an eighth of the wall cell apart, or as many as mark_sizing carries."""
    from meshpipeline.engines import cfd_picked as CP
    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    return CP.spread(t, max(wall_m / 8.0, 1e-6), MKS.MAX_POINTS)


def _write_marks(plan: dict[str, Any], scene_npz: Path, scene: dict[str, Any] | None = None) -> None:
    """Sizes on faces, bands along edges and faces meshed as one, as the hex core's face marks (bodyfit/mark_sizing,
    VER-mark7): points over each face's triangles in metres, in the wall's frame (an edge's marks: the faces either
    side, and the edge's own points it is held along); a later size on a face replaces an earlier one there."""
    import math

    import numpy as np

    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    asks = plan.pop("_face_sizes", [])
    a = np.load(scene_npz)
    X, T, F = a["X"] * 1e-3, a["T"], a["F"]
    L = a["L"] * 1e-3 if "L" in a.files else np.zeros((0, 3))
    Lc = a["Lc"] if "Lc" in a.files else np.zeros(0, dtype=np.int64)

    def points(faces: list[str]) -> list | None:
        pts = points_over(X[T[np.isin(F, [int(str(f)[1:]) for f in faces])]], float(plan.get("wall_m") or 0.0))
        return np.round(pts, 9).tolist() if len(pts) else None
    taken: set[str] = set()
    marks = []
    for s in reversed(asks):
        faces = [f for f in s["faces"] if f not in taken]
        taken.update(faces)
        if not faces:
            continue
        pts = points(faces)
        if pts is None:
            continue
        marks.append({"id": str(s["id"]), "what": "size", "mm": float(s["mm"]), "factor": None, "faces": faces,
                      "pts_m": pts})
    marks.reverse()
    beside = {e["id"]: list(e.get("faces") or []) for e in (scene or {}).get("edges") or []}
    for s in plan.pop("_edge_sizes", []):
        for e in s["edges"]:
            line = L[Lc == int(str(e)[1:])]
            faces = beside.get(e) or []
            pts = points(faces) if faces else None
            if not len(line) or pts is None:
                continue
            # the edge's points about a fifth of the size apart, so the band follows the whole edge
            seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
            if len(seg) and float(seg.max()) > float(s["mm"]) * 1e-3 / 5:
                fine = [line[0]]
                for p, q in zip(line[:-1], line[1:], strict=True):
                    n = max(int(math.ceil(float(np.linalg.norm(q - p)) / (float(s["mm"]) * 1e-3 / 5))), 1)
                    fine += [p + (q - p) * (k / n) for k in range(1, n + 1)]
                line = np.asarray(fine)
            marks.append({"id": str(s["id"]), "what": "size", "mm": float(s["mm"]), "factor": None, "faces": faces,
                          "edge": e, "pts_m": pts, "line_m": np.round(line, 9).tolist()})
    for s in plan.pop("_formula_bands", []):
        # a formula band: its own sampled points hold its size, the faces they lie on carry it (as an edge's band)
        pts = points(s["faces"])
        if pts is not None:
            marks.append({"id": str(s["id"]), "what": "size", "mm": float(s["mm"]), "factor": None,
                          "faces": s["faces"], "pts_m": pts, "line_m": s["line_m"]})
    for s in plan.pop("_as_one", []):
        pts = points(s["faces"]) if len(s["faces"]) >= 2 else None
        if pts is not None:
            marks.append({"id": str(s["id"]), "what": MKS.AS_ONE, "mm": None, "factor": None, "faces": s["faces"],
                          "pts_m": pts})
    if marks:
        plan[MKS.PLAN_KEY] = marks
        plan["min_m"] = min([float(plan.get("min_m") or 1e9)] + [float(mk["mm"]) * 1e-3 for mk in marks
                                                                 if mk.get("mm")])


#: the formula sampled in the air on this many points along each side of the box
FORMULA_GRID = 24
#: points kept per wall band (the band's own size holds round each)
FORMULA_BAND_POINTS = 4000


def _formula_sizes(plan: dict[str, Any], scene_npz: Path, scene: dict[str, Any], applied: list[dict]) -> None:
    """THE FORMULA, SAMPLED - the hex core's honest stand-in for a size formula: on the wall, the formula at each
    triangle's centre gives the wall cell (its coarsest value there) and bands a half, a quarter... of it held round
    their own points (marks); in the air, on a grid over the box, each level finer than the far cells becomes one
    refinement box round the points that ask for it. Between samples the size grades at the hex core's own rate. The
    row says it is a stand-in and what was sampled."""
    import math

    import numpy as np

    from meshpipeline.engineer.formula import FormulaError, evaluate
    f = plan.pop("_formula")
    row = next((r for r in applied if str(r.get("id")) == str(f["id"])), None)
    a = np.load(scene_npz)
    X, T, F = a["X"], a["T"], a["F"]
    keep = np.ones(len(T), bool)
    within = [str(w) for w in f.get("within") or [] if str(w).startswith("F")]
    if within:
        keep = np.isin(F, [int(w[1:]) for w in within])
    C = X[T].mean(axis=1)
    floor = max(float(plan.get("min_m") or 0.0) * 1e3, 1e-3)
    far = float(plan.get("far_m") or 1.0) * 1e3
    try:
        v = np.clip(evaluate(f["expression"], C[keep]), floor, far)
    except FormulaError as exc:
        if row:
            row.update(done=False, note=f"the formula was not used: {exc}")
        return
    v = np.where(np.isfinite(v), v, far)
    words = []
    if len(v):
        wall = float(np.percentile(v, 90))
        if not within:
            plan["wall_m"] = wall * 1e-3
        else:
            wall = float(plan.get("wall_m") or wall * 1e-3) * 1e3
        # the nearest halving of the wall cell (a band one step finer than asked costs up to 8x its cells: the
        # wing's 0.5 mm asked was held at 0.28 and the fill reached 10.7 M cells)
        k = np.round(np.log2(np.maximum(wall / v, 1.0))).astype(int)
        bands = []
        for lv in sorted(set(k.tolist()) - {0}):
            pick = np.flatnonzero(keep)[k == lv]
            if len(pick) > FORMULA_BAND_POINTS:
                pick = pick[np.linspace(0, len(pick) - 1, FORMULA_BAND_POINTS).astype(int)]
            faces = sorted({f"F{int(x)}" for x in F[pick]}, key=lambda s: int(s[1:]))
            size = wall / 2 ** lv
            bands.append({"id": f["id"], "mm": size, "faces": faces, "line_m": np.round(C[pick] * 1e-3, 9).tolist()})
        plan["_formula_bands"] = bands
        words.append(f"on the wall it runs {float(v.min()):.3g}-{float(v.max()):.3g} mm: wall cells "
                     f"{wall:.3g} mm" + (f", with {len(bands)} finer bands down to "
                                          f"{min(b['mm'] for b in bands):.3g} mm held round the points that ask for "
                                          "them" if bands else ""))
    lo, hi = np.array(plan.get("domain_min") or [0, 0, 0]) * 1e3, np.array(plan.get("domain_max") or [0, 0, 0]) * 1e3
    if (hi > lo).all():
        g = [np.linspace(lo[i], hi[i], FORMULA_GRID) for i in range(3)]
        P = np.stack(np.meshgrid(*g, indexing="ij"), axis=-1).reshape(-1, 3)
        try:
            va = np.clip(evaluate(f["expression"], P), floor, far)
        except FormulaError:
            va = np.full(len(P), far)
        step = (hi - lo) / (FORMULA_GRID - 1)
        boxes = []
        for lv in range(1, 12):
            size = far / 2 ** lv
            if size < float(plan.get("wall_m") or 0.0) * 1e3 * 0.99:
                break
            ask = va <= size * math.sqrt(2.0)
            if not ask.any():
                continue
            b0, b1 = P[ask].min(axis=0) - step / 2, P[ask].max(axis=0) + step / 2
            boxes.append({"box": [*(np.maximum(b0, lo) * 1e-3).tolist(), *(np.minimum(b1, hi) * 1e-3).tolist()],
                          "m": size * 1e-3, "id": f["id"]})
        if boxes:
            plan["regions"] = [*(plan.get("regions") or []), *boxes]
            words.append(f"in the air {len(boxes)} refinement boxes, {min(b['m'] for b in boxes) * 1e3:.3g}-"
                         f"{max(b['m'] for b in boxes) * 1e3:.3g} mm, round the places it asks for finer than the "
                         f"far cells ({far:.3g} mm)")
    if row:
        row["note"] = ("the formula, sampled - the hex core takes no formula itself, so this is a stand-in: "
                       + "; ".join(words or ["it asked nothing finer than the cells already planned"])
                       + "; between samples the size grades at the hex core's own rate")


def _write_groups(ws: Path, plan: dict[str, Any], scene: dict[str, Any], scene_npz: Path) -> None:
    """Each layer group's faces (and the rest of the wall, `rest`) written as triangles in metres in the case; the
    group's record names its file."""
    import numpy as np

    a = np.load(scene_npz)
    X, T, F = a["X"] * 1e-3, a["T"], a["F"]
    taken: set[str] = set()
    for k, g in enumerate(plan["layer_groups"], start=1):
        tags = [int(str(f)[1:]) for f in g["faces"]]
        g["file"] = GROUP_STL.format(k)
        _ascii_stl(ws / g["file"], X[T[np.isin(F, tags)]])
        taken.update(g["faces"])
    rest = [int(str(f["id"])[1:]) for f in scene["faces"] if f["id"] not in taken]
    plan["layers_rest_faces"] = [f"F{t}" for t in rest]
    if rest:
        plan["layers_rest_file"] = GROUP_STL.format("rest")
        _ascii_stl(ws / plan["layers_rest_file"], X[T[np.isin(F, rest)]])


#: the hex core's route records, the delivered route first (each carries rec["layer_groups"] when groups were built)
ROUTE_RECORDS = ("bodyfit_P.json", "bodyfit_A2.json", "bodyfit_A.json", "bodyfit_B.json")


def _taper_rec(ws: Path) -> list[dict[str, Any]]:
    """The layer groups' taper facts (engines/bodyfit/bodyfit_mesh.group_taper) from the first route record that has
    them: per group taper_mm, first_min_mm, first_max_mm, border."""
    for name in ROUTE_RECORDS:
        try:
            rec = json.loads((ws / name).read_text())
        except (OSError, ValueError):
            continue
        stack = [rec]
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                lg = o.get("layer_groups")
                if isinstance(lg, dict) and any("taper_mm" in g for g in lg.get("groups") or []):
                    return list(lg["groups"])
                stack.extend(v for v in o.values() if isinstance(v, (dict, list)))
            elif isinstance(o, list):
                stack.extend(v for v in o if isinstance(v, (dict, list)))
    return []


def taper_words(g: dict[str, Any], first_mm: float | None) -> str:
    """One group's taper in plain words (the integration session, 16 Dec: "F1: full 0.1 mm stack from 7.5 mm in from
    its border with F4; first layer 0.02-0.1 mm in that band"); "" when it has no band."""
    width = float(g.get("taper_mm") or 0.0)
    if width <= 0.0:
        return ""
    against = sorted({f for b in g.get("border") or [] for f in b.get("faces") or []})
    first = f"{first_mm:.3g} mm " if first_mm else ""
    return (f"{', '.join(g.get('faces') or [])}: full {first}stack from {width:.3g} mm in from its border"
            + (f" with {', '.join(against)}" if against else "")
            + f"; first layer {float(g.get('first_min_mm') or 0):.2g}-{float(g.get('first_max_mm') or 0):.2g} mm in "
            "that band (it tapers down to the bare faces so no cell there is past 70 degrees; y+ is lower there)")


def _taper_rows(ws: Path, plan: dict[str, Any], rows: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
    """Each layer group's taper onto its facts row and its command's row."""
    tapers = {str(g.get("id")): g for g in _taper_rec(ws)}
    if not tapers:
        return
    asked = {str(g["id"]): g for g in plan.get("layer_groups") or []}
    for r in rows:
        gid = str(r.get("group") or r.get("id"))       # group_cover's rows name it "group"
        g = tapers.get(gid)
        if g is None:
            continue
        r.update({k: g.get(k) for k in ("taper_mm", "first_min_mm", "first_max_mm", "border")})
        first = asked.get(gid, {}).get("first_m")
        said = taper_words(g, float(first) * 1e3 if first else None)
        row = next((a for a in applied if str(a.get("id")) == gid), None)
        if said and row is not None and said not in str(row.get("note") or ""):
            row["note"] = f"{row.get('note') or ''} - {said}".lstrip(" -")


def _group_layers(ws: Path, plan: dict[str, Any]) -> list[dict[str, Any]]:
    """THE LAYERS EACH GROUP GOT, measured on the built case (engines/cfd_layers_here.measure): on its faces, the
    median count, the share of their area with every asked layer and with any layer. The rest of the wall the same."""
    from meshpipeline.engines.bodyfit.bodyfit_mesh import group_cover
    return list(group_cover(ws, plan).get("layer_group_cover") or [])


#: the share of the box's span, measured from the body's box, past which a cell counts as far out
FAR_SHARE = 0.5


#: a region holds its size when at most this share of its volume is of cells coarser than asked (cells straddling its edge)
REGION_OVER_PCT = 1.0
#: a cell this many times the ask is nearer twice it, the next cube up, than it
COARSER_CELL = math.sqrt(2.0)


def _depth_inside(ref: dict[str, Any], C) -> Any:
    """How far each point lies inside the region, from its nearest boundary (mm; negative outside)."""
    import numpy as np
    if "box" in ref:
        x0, y0, z0, x1, y1, z1 = (float(v) for v in ref["box"])
        lo = np.array([min(x0, x1), min(y0, y1), min(z0, z1)])
        hi = np.array([max(x0, x1), max(y0, y1), max(z0, z1)])
        return np.minimum(C - lo, hi - C).min(axis=1)
    if "sphere" in ref:
        x, y, z, r = (float(v) for v in ref["sphere"])
        return r - np.linalg.norm(C - np.array([x, y, z]), axis=1)
    if "cone" in ref:
        c = np.asarray([float(v) for v in ref["cone"]])
        a, b, r1, r2 = c[:3], c[3:6], c[6], c[7]
        ax = b - a
        L = float(np.linalg.norm(ax)) or 1e-30
        t = ((C - a) @ ax) / L
        radial = np.linalg.norm(C - a - np.outer(t / L, ax), axis=1)
        r = r1 + (r2 - r1) * np.clip(t / L, 0.0, 1.0)
        # to the slanted side: the radial gap times the cosine of the half angle
        return np.minimum(np.minimum(t, L - t), (r - radial) * L / float(np.hypot(L, r2 - r1)))
    c = np.asarray([float(v) for v in ref["cylinder"]])
    a, b, r = c[:3], c[3:6], c[6]
    ax = b - a
    L = float(np.linalg.norm(ax)) or 1e-30
    t = ((C - a) @ ax) / L
    radial = np.linalg.norm(C - a - np.outer(t / L, ax), axis=1)
    return np.minimum(np.minimum(t, L - t), r - radial)


def region_cube_mm(plan: dict[str, Any], asked_mm: float, *, wake: bool = False) -> float | None:
    """The cube the hex core builds in a region asked at `asked_mm`: it steps cube sizes by halves from its coarsest
    cube, and takes the largest step at or under the ask (engines/bodyfit/hexcore.region_level). None unknown."""
    try:
        from meshpipeline.engines.bodyfit import hexcore as HXC
        wall, far = float(plan["wall_m"]), float(plan["far_m"])
        n = HXC.block_levels(wall, far, plan.get("domain_min"), plan.get("domain_max"))
        cube_max = wall * 2 ** n
        return cube_max / 2 ** HXC.region_level(cube_max, asked_mm * 1e-3) * 1e3
    except (KeyError, TypeError, ValueError, ZeroDivisionError, ImportError):
        return None


#: the most cells the way to the wall is measured from
DEEP_SAMPLE = 200_000


def _deep(C: Any, H: Any, V: Any, wall: Any) -> dict[str, float]:
    """The cells deep in the fluid, the half of it farthest from the wall: how far off it they are, and their size (mm)."""
    import numpy as np
    from scipy.spatial import cKDTree

    from meshpipeline.engines.cell_size import middle
    some = np.unique(np.linspace(0, len(C) - 1, min(len(C), DEEP_SAMPLE)).astype(np.int64))
    off, H, V = cKDTree(np.asarray(wall, float)).query(C[some], workers=-1)[0], H[some], V[some]
    far = off >= middle(off, V)
    return {"off_wall_mm": round(middle(off[far], V[far]), 4), "size_mm": round(middle(H[far], V[far]), 4)}


def _air_cells(ws: Path, plan: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """THE CELLS IN THE AIR as built (engineer/fluid_cells: {VC, VH, VW}), and their sizes by where they are, all by volume:
    near the body (within two wall cells of its box), in the planner's wake box, far out, and in each refinement region.
    None when the mesh cannot be read."""
    import numpy as np

    from meshpipeline.engineer import fluid_cells as FC
    from meshpipeline.engineer.mesh_facts import inside_region
    from meshpipeline.engines.cell_size import middle, spread
    read = FC.read(ws)
    if read is None:
        return None
    arrays = FC.arrays(read)
    C, Hc, V = arrays["VC"].astype(float), arrays["VH"].astype(float), arrays["VW"].astype(float)
    m = 1e3
    bmin, bmax = np.asarray(plan.get("body_min") or [0, 0, 0]) * m, np.asarray(plan.get("body_max") or [0, 0, 0]) * m
    dmin, dmax = np.asarray(plan.get("domain_min") or bmin / m) * m, np.asarray(plan.get("domain_max") or bmax / m) * m
    gap = np.maximum(np.maximum(bmin - C, C - bmax), 0.0).max(axis=1)
    reach = float((np.maximum(bmin - dmin, dmax - bmax)).max())
    near, far = gap <= 2.0 * float(plan.get("wall_m") or 0) * m, gap >= FAR_SHARE * reach
    out: dict[str, Any] = {"measure": "each cell's own spacing (a layer cell's along the wall), mm; the middle by volume",
                           "all": spread(Hc, V), "near_body": spread(Hc[near], V[near]), "far_out": spread(Hc[far], V[far])}
    if plan.get("wake_min") and plan.get("wake_max"):
        lo, hi = np.asarray(plan["wake_min"]) * m, np.asarray(plan["wake_max"]) * m
        its = np.all((C >= lo) & (C <= hi), axis=1)
        out["wake_box"] = spread(Hc[its], V[its])
    rows = []
    for r in plan.get("regions") or []:
        ref = {k: [float(v) * m for v in r[k]] for k in ("box", "sphere", "cylinder", "cone") if r.get(k)}
        its = inside_region(ref, C)
        inside, v = Hc[its], V[its]
        asked = float(r["m"]) * m
        # (an even mesh's cells spread about their size; one nearer twice the ask than the ask came from the coarser cells beside)
        coarse = inside > asked * COARSER_CELL
        over = 100.0 * float(v[coarse].sum() / v.sum()) if v.sum() > 0 else 0.0
        mid = middle(inside, v) if len(inside) else 0.0
        row = {"id": r.get("id"), **ref, "asked_mm": round(asked, 5), "built": spread(inside, v),
               "over_asked_pct": round(over, 2), "over_asked_cells": int(coarse.sum()),
               "held": bool(len(inside)) and over <= REGION_OVER_PCT and mid <= asked * (1.0 + NOT_DONE_TOL)}
        cube = region_cube_mm(plan, asked)
        if cube is not None:
            row["cube_mm"] = round(cube, 5)
        if coarse.any():
            # WHERE THE MISSES SIT (16 Dec): a coarser cell within one asked size of the region's boundary straddles
            # its edge (the cells there are cut from the coarser cubes outside); one deeper in is a real miss
            depth = _depth_inside(ref, C[its])
            row["over_at_edge_pct"] = round(100.0 * float(v[coarse & (depth <= asked)].sum() / max(v[coarse].sum(), 1e-300)), 1)
        rows.append(row)
    if rows:
        out["regions"] = rows
    try:
        out["bad_cells"] = FC.worst(read, Hc, CELL_KINDS, held=arrays)
    except MemoryError:
        raise
    except Exception:  # noqa: BLE001 - the worst cells are a figure less, never a build less
        pass
    return arrays, out


#: what each kind of cell is in a hex core mesh (engineer/fluid_cells.KINDS, in its order)
CELL_KINDS = ("hexahedron (cube)", "prism (layer)", "tetrahedron (band)", "pyramid", "polyhedron (join)")


#: THE LAYER TOP IS CLOSED BY THE STACK (16 Dec lab; the missile: 5.3x with 5 layers at 1.2, 3.9x with 5 at 1.3 at the
#: same cells, 3.7x with 7 at 1.2 at +8% cells - on v2412 that one put 6 faces past 70 degrees at the nose): the first air cell stands on the layer top's own triangle, so
#: finer air cells over it barely move it (the Ahmed body: 9.0 -> 9.04 mm with the band's cells on the top 2.6 times
#: finer, at more cells) - a last layer nearer that cell does (layer_fit.LAYER_TOP_AIM_JUMP)


def mesher_defaults(box_mm: list[float] | None) -> dict[str, Any]:
    """What the hex core does with anything the engineer leaves unset (engines/bodyfit/plan, far_field), with the
    numbers for this body where its size gives them - told to the engineer BEFORE it decides (look_engines)."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit.hexcore import FIRST_CELL_PER_SIZE
    ext = None
    if box_mm and len(box_mm) == 6:
        ext = max(float(box_mm[i + 3]) - float(box_mm[i]) for i in range(3))
    wall = max(ext / P.WALL_DIVISIONS, ext / P.MIN_WALL_DIVISIONS) if ext else None
    n, first, g = P.default_stack(wall * 1e-3) if wall else (P.DEFAULT_LAYERS, None, P.DEFAULT_GROWTH)
    mm = (lambda v: round(float(v), 4)) if ext else (lambda v: None)
    return {
        "wall_cell_mm": {"value": mm(wall) if wall else None, "rule": f"the body's largest extent over "
                         f"{P.WALL_DIVISIONS:g} (finer, to four times its narrowest width, on a thin body; never under "
                         f"its extent over {P.MIN_WALL_DIVISIONS:g})"},
        "growth_into_the_air": {"value": P.GROWTH_RATE, "rule": "cells grow by this share of their distance from the "
                                "wall, to the far cell"},
        "far_cell": {"rule": f"{P.FAR_RULERS:g} of the body's length along the flow (or the box's span over "
                     f"{P.FAR_SPAN_DIVISIONS:g}, when larger)"},
        "wake": {"rule": f"a box from the body's back to {P.WAKE_RULERS:g} body lengths behind it, cells the larger "
                 f"of twice the wall cell and the body length over {P.WAKE_CELLS_PER_RULER:g}"},
        "layers": {"count": n, "growth": g, "first_mm": mm(first * 1e3) if first else None,
                   "rule": f"{n} layers growing {g:g}, the last {P.LAST_LAYER_REL:g} of the wall cell. The first layer "
                           "asked is the one built wherever the stack has room; the layers stop growing where the next "
                           "would be taller than the first cell outside them, about "
                           f"{FIRST_CELL_PER_SIZE:g} of the wall cell. A last layer under 1/{LF.LAYER_TOP_AIM_JUMP:g} of "
                           "that cell leaves a step there: the build is not started until you chose what closes it"},
        "sharp_edges": ES.told(wall),
        "curved_faces": {"points_per_circle": P.CURVATURE_POINTS},
        "faces_sized_by_name": BS.BY_NAME,
        "wall_or_fluid": BS.WALL_OR_FLUID,
        "cells_without_asking": P.cell_aim(),
        "layer_builders": {"words": {k: P.ROUTE_WORDS[k] for k in ("A", "P")},
                           "rule": "the layers are built cell by cell (P), or grown on the wall (A) when your layers "
                                   "command names that builder; one of them, once. A body on the ground and layers on "
                                   "chosen faces always get cell by cell. Which one is in the build's facts "
                                   "(layer_route)"},
        "shape_mend": "a few badly shaped cells are mended in place after the fill (always on)",
        "cell_ceiling": {"value": P.cell_aim(), "rule": "a finished mesh past the larger of this and your count_target is "
                         "kept as it is; its cells, this ceiling and about the wall size that would come to it are in "
                         "the build's facts (cfd.past_cell_ceiling). A count_target above it lifts it"},
        "rework": {"reach_wall_cells": REWORK_REACH_WALL_CELLS, "non_ortho_limit_deg": REWORK_NON_ORTHO_DEG,
                   "rule": "a rework reaches this many wall cells round its faces unless reach_mm is given, and may "
                           "come out worse only up to this non-orthogonality unless quality_limits sets max_non_ortho"},
        # cfd R8 (20 Dec): the hex core's own fixed rules inside the build, told before it, with their numbers
        "wall_refits": {"max": BM.WALL_REFITS, "cells_at": BM.REFIT_AT,
                        "rule": "when the wall's own triangles take the mesh past the plan's estimate (and past "
                                "cells_at, or your count when smaller), its smallest curved details are meshed again "
                                f"coarser, up to {P.MAX_COARSEN:g} times a pass and at most max passes; the build's "
                                "facts say so (wall_refit)"},
        "default_wall_coarsening": {"max_factor": P.MAX_COARSEN,
                                    "rule": "with no wall size or count of yours, the default wall cell is made up to "
                                            "this many times coarser until the plan fits cells_without_asking; the "
                                            "plan line says so"},
    }


def layer_top_fix(plan: dict[str, Any], median: float, warn: float, *, cells: int | None = None,
                  prisms: int | None = None) -> dict[str, Any]:
    """For a measured layer-top jump over our aim (layer_fit.LAYER_TOP_AIM_JUMP): whether it is past the product's `warn` too,
    and the stacks that would bring it to the aim - the cell over the stack stays, so the last layer must grow by
    median / aim - as the plan's count at a faster growth, or more layers at the plan's growth (with the cells that
    adds, from the prisms per layer). {} when the jump is within the aim or the plan has no stack."""
    n, g, first = int(plan.get("layers") or 0), float(plan.get("layer_growth") or 1.2), float(plan.get("first_m") or 0)
    aim = LF.LAYER_TOP_AIM_JUMP
    if median <= aim or n <= 0 or first <= 0:
        return {}
    last = first * g ** (n - 1)
    need = last * median / aim
    out: dict[str, Any] = {"aim": round(aim, 2), "past_the_warning": median > warn,
                           "last_layer_mm": round(last * 1e3, 4), "last_layer_needed_mm": round(need * 1e3, 4)}
    if g > 1.0001:
        out["layers_needed"] = 1 + math.ceil(math.log(need / first) / math.log(g))
        if cells and prisms:
            out["layers_needed_adds_cells_pct"] = round(100.0 * prisms / n * (out["layers_needed"] - n) / cells, 1)
    if n > 1:
        out["growth_needed"] = round((need / first) ** (1.0 / (n - 1)), 3)
    ways = []
    if "growth_needed" in out:
        ways.append(f"{n} layers growing {out['growth_needed']:g} (no more cells)")
    if "layers_needed" in out:
        cost = (f", about +{out['layers_needed_adds_cells_pct']:g}% cells" if "layers_needed_adds_cells_pct" in out
                else ", more cells")
        ways.append(f"about {out['layers_needed']} layers growing {g:g}{cost} (a taller stack at sharp corners and "
                    "tips)")
    out["closes_it"] = (f"a last layer of about {need * 1e3:.3g} mm (now {last * 1e3:.3g} mm): " + ", or ".join(ways)
                        + " - the air cell over the stack stays as it is")
    return out


def region_built_words(reg: dict[str, Any]) -> str:
    """A region's air as built, in words for the AI and the user: the largest cell inside against the ask, where the
    coarser ones sit, and the cube the hex core could build there when its halving steps miss the ask."""
    b = reg.get("built") or {}
    asked = float(reg.get("asked_mm") or 0.0)
    mid, big, pct = (float(v or 0.0) for v in (b.get("median"), b.get("max"), reg.get("over_asked_pct")))
    words = (f"built in the air: {mid:.3g} mm in the middle by volume against {asked:.3g} mm asked, the largest of its "
             f"{int(b.get('count') or 0):,} cells {big:.3g} mm")
    if pct or int(reg.get("over_asked_cells") or 0):
        words += f"; {pct if pct else '<0.01'}% of it is of cells nearer twice the ask"
        if reg.get("over_at_edge_pct") is not None:
            e = float(reg["over_at_edge_pct"])
            words += (f", {e:g}% of those at its edges (within one asked cell of its boundary, cut from the coarser cubes "
                      "outside)" + ("" if e >= 90 else ", the rest deeper inside"))
    cube = reg.get("cube_mm")
    if cube is not None and asked > 0 and abs(cube - asked) > 0.02 * asked:
        words += (f"; the hex core steps cube sizes by halves, so the nearest it builds at or under {asked:.3g} mm is "
                  f"{cube:.3g} mm, used inside")
    if not reg.get("held"):
        words += ("; to hold the ask to its edges, reach the region one cell past the place that needs it, or ask a "
                  "size one halving finer")
    return words


def _find(rec: Any, key: str) -> Any:
    """The first value under `key` anywhere in a nested report."""
    if isinstance(rec, dict):
        if key in rec:
            return rec[key]
        rec = list(rec.values())
    if isinstance(rec, list):
        for v in rec:
            got = _find(v, key)
            if got is not None:
                return got
    return None


def _built_marks(ws: Path, plan: dict[str, Any], applied: list[dict[str, Any]],
                 edges: dict[str, Any] | None = None) -> None:
    """What the wall stage made of the marks, on each command's row: a size, band or group of faces it did not find
    on the wall is said as not done there (the plan only planned it)."""
    try:
        from meshpipeline.engines.bodyfit.runner import REPORT_FILE
        rep = json.loads((ws / REPORT_FILE).read_text())
    except (OSError, ValueError, ImportError):
        # no wall report: a group of faces asked to mesh as one is not known to be one - never said as done
        for mk in plan.get("marks") or []:
            row = next((r for r in applied if str(r.get("id")) == str(mk.get("id"))), None)
            if mk.get("what") == "as_one" and row is not None and row.get("done"):
                row["done"] = False
                row["note"] += (" - but the wall stage left no report, so it is not known that gmsh set them as one; "
                                "take them as meshed as drawn")
        return
    found = {str(m.get("id")): m for m in _find(rep, "marks_found") or []}
    joined = {str(g.get("id")): g for g in _find(rep, "as_one") or []}
    built = {str(m.get("id")): m for m in (rep.get("surface") or {}).get("marks") or [] if isinstance(m, dict)}
    for mk in plan.get("marks") or []:
        mid = str(mk.get("id"))
        row = next((r for r in applied if str(r.get("id")) == mid), None)
        if row is None or not row.get("done"):
            continue
        if mk.get("what") == "as_one":
            g = joined.get(mid)
            if not g or g.get("not_set") or len(g.get("surfaces") or []) < 2:
                row["done"] = False
                row["note"] += " - but the wall stage did not set them as one (gmsh found fewer than two of them " \
                               "on the wall, or refused the group); they were meshed as drawn"
        elif mid in found and not (found[mid].get("surfaces")):
            row["done"] = False
            row["note"] += " - but the wall stage did not find those faces on the wall, so they kept the wall's cells"
        elif mk.get("what") == "size" and mid in built:
            if (words := BS.size_words(built[mid])) not in row["note"]:      # (one ask on several edges: said once)
                row["note"] += words
            on = (edges or {}).get(str(mk.get("edge") or ""))
            on = on.get("median") if isinstance(on, dict) else on     # facts["edges"][E] is that edge's figures
            if isinstance(on, (int, float)) and "coarser than" in row["note"]:
                # the line split as asked, the cells beside it coarser (faces meshed as one: gmsh's compound mesher
                # does not hold the band next to the curve - v2412 lab, 16 Dec)
                row["note"] += (f"; the edge itself is split at {float(on):.3g} mm, the cells beside it on the faces "
                                "are the coarser ones" + (" (those faces are meshed as one: gmsh's compound mesher "
                                                          "follows the band less closely; meshing them as drawn "
                                                          "holds it)" if plan.get("_as_one") else ""))
        elif mk.get("what") == "size" and isinstance(rep.get("surface"), dict):
            # (22 Dec, a plate read from triangles: "cells of 0.5 mm on F7" stood as done on a wall that knows no faces)
            why = _find(rep, "marks_why") or ("the wall was remeshed as one from its triangles (" + str(
                rep["surface"].get("why") or "a wrap") + "), which gives no face or edge a size of its own"
                if rep.get("wrap") else "the wall stage left no measure of it")
            row["done"] = False
            row["note"] += f" - but it is not on the mesh: {why}"


#: checkMesh's own lines the hex core is held to and mends to (contracts/quality_limits, which skew_mend.SKEW_LIMIT reads)
CHECK_NON_ORTHO, CHECK_SKEW = NON_ORTHO_LIMIT, SKEWNESS_LIMIT


#: the refinements the hex core makes by itself, by the names set_automatic_refinement's list has
REFINED = {"curvature": "curved faces", "sharp_edges": "sharp edges", "thin": "thin edges"}


def _limits_planned(plan: dict[str, Any], c: dict[str, Any]) -> str:
    """What the hex core does for each quality limit asked: set it, or the nearest real option, in words."""
    words = []
    g = c.get("max_growth")
    if g is not None:
        rate = max(float(g) - 1.0, 0.05)
        if rate < float(plan.get("growth_rate") or 1.0):
            plan["growth_rate"] = rate
            words.append(f"cells grow at most {float(g):g}x from one to the next (the hex core's rate set to "
                         f"{rate:.3g} mm per mm, which also gives more cells)")
        else:
            words.append(f"cells already grow under {float(g):g}x (the hex core's rate {float(plan.get('growth_rate') or 0.0):.3g})")
    n = c.get("max_non_ortho")
    if n is not None:
        words.append(f"non-orthogonality under {float(n):g} degrees: " + (
            f"the hex core holds every build under checkMesh's {CHECK_NON_ORTHO:g} and mends what is past it"
            if float(n) >= CHECK_NON_ORTHO else
            f"after the build its mend squares the faces past {float(n):g} by moving the points between the layers and "
            "the cubes, and the top of the layers where those cannot (the wall, the layers under it and the cubes stay); "
            "a face it cannot square is said with what holds it"))
    s = c.get("max_skewness")
    if s is not None:
        words.append(f"skewness under {float(s):g}: " + (
            f"the hex core's mend squares faces past checkMesh's {CHECK_SKEW:g}" if float(s) >= CHECK_SKEW else
            f"its mend squares faces past {CHECK_SKEW:g} and aims at 3 where it moves points, but has no tighter "
            "setting; measured after the build and said"))
    if c.get("max_aspect_ratio") is not None:
        words.append(f"aspect ratio under {float(c['max_aspect_ratio']):g}: the wall layers are thin by design, so "
                     "the nearest options are fewer or thicker layers (set_layers); measured after the build")
    if c.get("min_quality") is not None:
        words.append(f"tetrahedra shape value over {float(c['min_quality']):g}: the hex core's tetrahedra are "
                     "optimised by gmsh on every build, with no threshold of its own; measured after the build")
    return "; ".join(words)


def _checkmesh_failed(log_path: Path, q: dict[str, Any] | None = None) -> dict[str, Any]:
    """checkMesh's own failed checks (its lines starting "***", every one, as it words them) and its worst aspect ratio, for the
    facts the engineer reads. Where a mesher leaves no log: the lines its record `q` holds; {} when there is neither."""
    try:
        log = log_path.read_text(errors="replace")
    except OSError:
        return {"checkmesh_failed": told} if (told := lines_of(q or {})) else {}
    from meshpipeline.engines.bodyfit.spot_rework import aspect_in
    failed = [own_words_of(ln) for ln in failed_lines(log)] or lines_of(q or {})
    return {"max_aspect_ratio": aspect_in(log), **({"checkmesh_failed": failed} if failed else {})}


def _limits_built(ws: Path, plan: dict[str, Any], q: dict[str, Any], applied: list[dict[str, Any]]) -> dict:
    """Each limit asked, against the built mesh (checkMesh's numbers; the aspect ratio from its log): met or missed
    with the number, on the command's row (a miss turns the row not done, with the nearest option said there)."""
    from meshpipeline.engines.bodyfit.spot_rework import aspect_in
    lim = plan.get("_limits") or {}
    row = next((r for r in applied if str(r.get("id")) == str(plan.get("_limits_id"))), None)
    got: dict[str, Any] = {"max_non_ortho": q.get("max_non_ortho"), "max_skewness": q.get("max_skewness")}
    try:
        got["max_aspect_ratio"] = aspect_in((ws / "log.checkMesh").read_text(errors="replace"))
    except OSError:
        got["max_aspect_ratio"] = None
    out, missed, unread = {}, [], []
    for k, v in lim.items():
        b = got.get(k)
        if k in ("max_growth", "min_quality"):
            continue
        if b is None:
            unread.append(f"{k.replace('max_', 'max ').replace('_', ' ')} (limit {float(v):g})")
            continue
        ok = float(b) <= float(v)
        out[k] = {"limit": v, "built": b, "met": ok}
        if not ok:
            missed.append(f"{k.replace('max_', 'max ').replace('_', ' ')} {float(b):.4g} (limit {float(v):g})")
    if row is not None and out:
        row["note"] += " - built: " + ", ".join(f"{k.replace('_', ' ')} {float(r['built']):.4g}" for k, r in out.items())
        if missed:
            row["done"] = False
            row["note"] += "; missed: " + ", ".join(missed)
    if row is not None and unread:
        row["done"] = False
        row["note"] += "; not read, the mesh check gave no number: " + ", ".join(unread)
    bm = _band_mend_read(ws)
    if bm is not None and "max_non_ortho" in out:
        out["max_non_ortho"]["mend"] = {k: bm.get(k) for k in ("changed", "faces_over_before", "faces_over_after",
                                                                "max_before", "max_after", "points_moved",
                                                                "skew_max_changed_before", "skew_max_changed_after", "why")}
        if row is not None:
            row["note"] += "; " + _band_mend_note(bm, float(lim["max_non_ortho"]))
    return out


def _band_mend_read(ws: Path) -> dict | None:
    """The hex core's band mend record (engines/bodyfit/runner.BAND_MEND_FILE), None when it did not run."""
    try:
        got = json.loads((ws / "band_mend.json").read_text())
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def _band_mend_note(bm: dict, limit: float) -> str:
    """What the band mend did for the asked non-orthogonality, and why any face stays past it."""
    said = bm.get("words") or ""
    if not bm.get("changed"):
        return f"the band mend could not square the faces past {limit:g} degrees ({bm.get('why') or 'no free point'})"
    left = list(bm.get("left") or [])
    if left:
        whys = sorted({str(x.get("why") or "")[:120] for x in left if x.get("why")})
        said += (f" The closest it reaches is {float(bm.get('max_after') or 0):.1f} degrees at {len(left):,} face(s)"
                 + (f": {whys[0]}" if whys else "") + ".")
    return said


def downloads(ws: Path) -> dict[str, Any]:
    """B11: the flow downloads of this build, for the engineer to tell: the formats the delivery writes, and those the
    plan left out."""
    from meshpipeline.engines import cfd_exports as CX

    label = {f: lab.split(" - ")[0] for _k, f, lab in CX.EXPORT_ARTIFACTS}
    skip = CX.skipped(ws)
    return {"written_on_delivery": [label[f] for f in CX.FILES if f not in skip],
            **({"not_asked": [label[f] for f in CX.FILES if f in skip]} if skip else {})}


def build_choices(out: Path, q: dict[str, Any]) -> dict[str, Any]:
    """What the hex core chose inside the build, for the engineer to judge and tell (cfd.md R7): whether the wall it
    looks at is the CAD's own surface or a wrap of it (and why), which layer route the build picked and why (the
    way the layers were built), and whether the mesh came out past the cells built without asking, and by how much.
    Never raises: what cannot be read is left out."""
    try:
        native = json.loads((out / "native.json").read_text()).get("bodyfit") or {}
    except (OSError, ValueError, AttributeError):
        native = {}
    bf = q.get("bodyfit") if isinstance(q.get("bodyfit"), dict) else {}
    pick = native.get("pick") if isinstance(native.get("pick"), dict) else {}
    told: dict[str, Any] = {}
    route = pick.get("route") or bf.get("route")
    if route:
        from meshpipeline.engines.bodyfit.plan import ROUTE_WORDS
        told["layer_route"] = {"route": route, "is": ROUTE_WORDS.get(str(route), "the layers"),
                               "why": pick.get("why") or bf.get("why"),
                               **{k: v for k, v in pick.items() if k.endswith("_words") and v}}
    w = q.get("wrap") if isinstance(q.get("wrap"), dict) else None
    if w:
        told["wall"] = {"wrapped": bool(w.get("wrapped")), "direct": bool(w.get("direct")), "why": w.get("reason"),
                        "sealed_gap_mm": w.get("sealed_gap_mm"), "words": w.get("words")}
    else:
        told["wall"] = {"wrapped": False, "is": "the CAD's own surface, meshed as drawn"}
    past = bf.get("past_cell_ceiling") or native.get("past_cell_ceiling")
    if isinstance(past, dict) and past:
        told["past_cell_ceiling"] = {**past, "words": (
            f"the mesh came out at {int(past['cells']):,} cells, past the {int(past['ceiling']):,} built without asking"
            + (f"; its wall cell is {float(past['wall_mm']):.4g} mm, and about {float(past['wall_mm_at_ceiling']):.4g} mm "
               "comes to that count" if past.get("wall_mm") else ""))}
    # cfd R8 (20 Dec): the wall meshed again coarser inside the build (bodyfit_mesh._mesh_wall: WALL_REFITS, REFIT_AT)
    for name in ("bodyfit_surface.json", "bodyfit_isurface.json"):
        try:
            rec = json.loads((out / "case" / name).read_text())
        except (OSError, ValueError):
            continue
        join = rec.get("join") if isinstance(rec, dict) else None
        if isinstance(join, dict) and join.get("words") and "join" not in told:
            # WALL-tmp40: what the wall stage did to join the part's solids (skins left out), in its own words
            told["join"] = {"words": str(join["words"])}
        if isinstance(rec, dict) and rec.get("read_prep") and "read_prep" not in told:
            # WALL-tmp43: what the wall's read did to the file (edges shorter than their own tolerance merged)
            from meshpipeline.engines.bodyfit.bodyfit_mesh import read_prep_words
            told["read_prep"] = {"words": read_prep_words(rec), **{k: v for k, v in rec["read_prep"].items()
                                                                    if k in ("edges", "parts")}}
        n = int((rec or {}).get("wall_refits") or 0) if isinstance(rec, dict) else 0
        if n:
            told["wall_refit"] = {"passes": n, "words": rec.get("wall_refit_words") or (
                f"the wall was meshed again {n} time{'s' if n != 1 else ''} with its small details coarser, to keep "
                "the mesh near its plan")}
            break
    return told


def fill_facts(q: dict[str, Any]) -> dict[str, Any]:
    """What fills the space off the wall: hexahedra and the other kinds by volume, as measured, and the mesher's own
    sentence (why there are none, or where there was no room)."""
    vol, said = q.get("cell_census_volume_pct"), ((q.get("bodyfit") or {}).get("filler") or {}).get("sentence")
    split = (q.get("cube_share") or {}).get("join_cubes")
    return {k: v for k, v in (("by_volume_pct", dict(vol) if isinstance(vol, dict) else None),
                              ("hexahedra_with_one_face_split_at_the_join", split), ("words", said)) if v}


def _stop_beside(out: Path, scene_path: Path, notes: list[str]) -> None:
    """The stop of a whole mesh that misses a check, written beside the finished build once it is measured (contracts/fix_spot.STANDS):
    a build whose measuring stopped has none, and the same commands go on from its mesh."""
    try:
        native = out / "native.json"
        spot = ((json.loads(native.read_text(encoding="utf-8")) if native.is_file() else {}).get("bodyfit") or {}).get("spot")
        if isinstance(spot, dict) and FX.stands(spot):
            SC.say(out, spot, scene_path)
    except Exception as exc:  # noqa: BLE001 - said on its own; the mesh stands without it
        notes.append(f"the places its check names could not be written down ({type(exc).__name__}: {exc})"[:300])


def _measure(job: dict[str, Any]) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from meshpipeline.engines.array_zip import save

    out = Path(job["out"])
    ws = out / "case"
    scene_path = Path(job["scene"])
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene_npz = scene_path.with_suffix(".npz")
    result: dict[str, Any] = {**_result(out), "ok": False, "engine": "bodyfit", "error": ""}
    result.setdefault("applied", [])
    result.setdefault("notes", [])
    ST.before_measuring(result)
    try:
        from meshpipeline.engines import layer_walls as LW
        plan = json.loads((out / "plan.json").read_text())
        q = with_faults(json.loads((ws / "mesh_quality.json").read_text()))
        # (the air's cells are measured while the wall's are: both only read the mesh)
        with ThreadPoolExecutor(1) as beside:
            the_air = beside.submit(_air_cells, ws, plan)
            facts, arrays = _wall_facts(ws, scene, scene_npz, str(plan.get("wall_name") or "wall"))
        from meshpipeline.engineer import asked_places as AP
        facts["grows"] = float(plan.get("growth_rate") or 0.3)
        facts["finer"] = AP.finer(list(job.get("controls") or []), scene, facts["grows"], wall=True)
        kinds = {k: int(q[k]) for k in ("hexahedra", "prisms", "pyramids", "tetrahedra", "polyhedra") if q.get(k)}
        facts.update(kinds=kinds, elements=int(q.get("cells") or sum(kinds.values())), nodes=None, order=1,
                     engine="bodyfit")
        facts["quality"] = {"metric": "OpenFOAM checkMesh (wall sizes measured on the wall faces)",
                            "min": None, "inverted": len(q.get("fatal") or []),
                            "max_non_ortho": q.get("max_non_ortho"), "max_skewness": q.get("max_skewness"),
                            "past_limit_faces": q.get("severe_non_ortho_faces"), "mesh_ok": bool(q.get("mesh_ok")),
                            # 19 Dec, lab: a failed checkMesh told Opus only "fails" - which check, with its number
                            **_checkmesh_failed(ws / "log.checkMesh", q)}
        facts["fill"] = fill_facts(q)
        from meshpipeline.engines.bodyfit import spot_fill as SF
        if not kinds.get("hexahedra") and (SF.all_tets(plan) or SF.ALL_TETS_WORDS in str(facts["fill"].get("words") or "")):
            facts["no_hexahedra"] = SF.ALL_TETS_WORDS
        if (built := (q.get("layer_built") or {}).get("median_built")) is not None:
            BS.layers_onto(facts, float(built), BS.by_cad_face(ws, q, [str(plan.get("wall_name") or "wall")], arrays["O"], scene), scene)
        if plan.get("layer_groups"):
            # LAYERS ON CHOSEN FACES: each face is given its own group's measured layers, never the wall's mean
            rows = _group_layers(ws, plan)
            facts["layer_groups"] = rows
            facts.setdefault("layers", {})
            facts["layer_cover"] = {}
            for r in rows:
                for f in r["faces"]:
                    if r.get("median") is not None:
                        facts["layers"][f] = float(r["median"])
                    if r.get("any_pct") is not None:
                        facts["layer_cover"][f] = float(r["any_pct"])
            try:
                _taper_rows(ws, plan, rows, result["applied"])
            except Exception as exc:  # noqa: BLE001 - the taper's words are words; the mesh stands without them
                result.setdefault("notes", []).append(f"the layer taper could not be read back ({exc})"[:300])
        try:
            _built_marks(ws, plan, result["applied"], facts.get("edges") or {})
        except Exception as exc:  # noqa: BLE001 - the rows' built figures are words; the mesh stands without them
            result.setdefault("notes", []).append(f"the built sizes at the marks could not be read back ({exc})"[:300])
        BS.onto(facts, result["applied"], case=ws, q=q, plan=plan, controls=list(job.get("controls") or []),
                scene_npz=scene_npz, arrays=arrays)
        if plan.get("_limits"):
            facts["limits"] = _limits_built(ws, plan, q, result["applied"])
        facts["cfd"] = {"wall_cell_mm": round(float(plan["wall_m"]) * 1e3, 5),
                        "far_cell_mm": round(float(plan["far_m"]) * 1e3, 4),
                        **LW.told(q), "route": (q.get("bodyfit") or {}).get("route"),
                        **BS.built_box(_reach_m(plan), plan.get("ruler_m")), **build_choices(out, q)}
        if (facts["cfd"].get("read_prep") or {}).get("words"):
            result["notes"].append("read: " + str(facts["cfd"]["read_prep"]["words"]))
        if (facts["cfd"].get("join") or {}).get("words"):
            result["notes"].append("join: " + str(facts["cfd"]["join"]["words"]))
        if (facts["cfd"].get("past_cell_ceiling") or {}).get("words"):
            result["notes"].append("cell ceiling: " + str(facts["cfd"]["past_cell_ceiling"]["words"]))
        jump = q.get("layer_to_core_jump") or {}
        if jump.get("median") is not None:
            # the step from the last layer to the air over it (layer_census.core_jump: the cell over each whole stack,
            # by height), with the stack that closes it
            facts["cfd"]["layer_top_jump"] = {
                "median": jump.get("median"), "p95": jump.get("p95"), "warn_above": jump.get("warn_above"),
                "measure": "the air cell just over each whole stack, its height over the last layer's (middle value "
                           "over the wall)",
                **layer_top_fix(plan, float(jump["median"]), float(jump.get("warn_above") or 5.0),
                                cells=q.get("cells"), prisms=q.get("prisms"))}
        air = the_air.result()
        if air is not None:
            wall = arrays.get("C")
            if wall is not None and len(wall):
                air[1]["deep"] = _deep(*(air[0][k].astype(float) for k in ("VC", "VH", "VW")), wall)
            facts["air"] = air[1]
            arrays.update(air[0])
            bad = facts["air"].pop("bad_cells", None)
            if bad:
                # the worst cells as the engineer's bad elements (look_bad_elements, the bad spots it may look at)
                facts["bad_elements"] = bad
            for reg in facts["air"].get("regions") or []:
                # each region's row says what the air there was built at
                row = next((r for r in result["applied"] if str(r.get("id")) == str(reg.get("id"))), None)
                if row is None or not row.get("done") or "built in the air" in str(row.get("note")):
                    continue
                row["note"] += " - " + region_built_words(reg)
        redone_areas(result, facts)
        try:
            SC.on_mesh(out, list(job.get("controls") or []), result["applied"], [str(plan.get("wall_name") or "wall")])
        except Exception as exc:  # noqa: BLE001 - said on its own; the mesh stands without it
            result["notes"].append(f"what the fix did on the finished mesh could not be measured ({type(exc).__name__}: {exc})"[:300])
        child_says.say("measuring", "Writing down what was measured")
        facts["downloads"] = downloads(ws)
        save(out / "mesh_facts.npz", arrays)
        write_json(out / "mesh_facts.json", facts)
        result.update(ok=True, elements=facts["elements"], mesh_path=str(ws / "constant" / "polyMesh"),
                      facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"))
        _stop_beside(out, scene_path, result["notes"])
    except MemoryError:
        raise                     # (the mesh stands, and was not measured: engines/child_says.run, stands.measured)
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        write_json(out / "result.json", result)


def main(argv: list[str]) -> int:
    verb, job_path = argv[1], argv[2]
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    Path(job["out"]).mkdir(parents=True, exist_ok=True)
    if verb == "plan":
        _plan(job)
        return 0
    if verb == "measure":
        _measure(job)
        return 0
    if verb == "try":
        _try(job)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(child_says.run(lambda: main(sys.argv)))
