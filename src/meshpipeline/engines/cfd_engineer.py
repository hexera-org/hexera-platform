# Responsibility: The CFD job meshed by the AI mesh engineer (engineer/session.py): every 3D CFD run - external flow round a body and internal flow through a part, from CAD or from a triangle file (STL, OBJ, GLB, 3DM) - on the hex core or the OpenFOAM mesher the user named, the engineer's commands as the plan's inputs, each build run on the mesh machine, the chosen case delivered exactly as the mesher leaves one.
# Owns: which CFD runs are the engineer's (applies / driver_for: every 3D one; 2D CFD is its own kept route), the CFD job kinds the shared engineer run takes (engines/fea_engineer.drive_with: CfdJob round a body, InternalCfdJob through a part), the CFD final check, the delivery of the chosen case, and the marker that says the engineer delivered it.
# Boundaries: no meshing decision of its own - the engineer decides, engineer/routes/hexcore (round a body), engineer/routes/hexcore_internal (through a part) and engineer/routes/foam_cfd (a typed snappyHexMesh or cfMesh, round a body or through a part) build. Finding the fluid inside a part is engines/bodyfit/internal.stage_fluid's; nothing here plans a mesh by rule.
# Collaborates with: engines/fea_engineer.py (drive_with, EngineerJob), engineer/routes/hexcore.py, engineer/routes/hexcore_internal.py, engines/bodyfit/spec.py (the run driver), pipeline/graph.py and agents/reviewer/visual.py (the engineer's review stands), engines/openfoam_criteria.py (the gating bar).
from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.contracts.display_names import MESH_ENGINE_WHY, engine_builds
from meshpipeline.engineer.ready_mesh import SAID_ONLY
from meshpipeline.engines.fea_engineer import UNREADABLE, EngineerJob, drive_with

logger = logging.getLogger(__name__)

#: the delivered case's quality file (engines/bodyfit/foam_exec) carries the engineer's block under this key
MARK_KEY = "engineer"
#: the attempt's end when the engineer made no mesh: a real failure, said as one (no other mesher follows on the
#: engineer's run). A stop where the engineer asked the user a question is no failure and carries
#: agents/builder/invoke.STOP_ASKED_USER instead: the run waits on the answer
BUILD_FAILED = "cfd_engineer_build_failed"
#: the engine the engineer's external CFD route builds with (engines/bodyfit)
ROUTE_ENGINE = "bodyfit"
#: the run box's engine row on the engineer's CFD run: the engine that runs and why it, settled before the run starts
#: (dev, 18 Dec: "chosen by Opus" named no engine)
ENGINE_LINE = f"Mesh engine: {engine_builds(ROUTE_ENGINE)} - {MESH_ENGINE_WHY[ROUTE_ENGINE]}"
#: THE ENGINES THE ENGINEER BUILDS CFD WITH (a typed engine wins, and Opus still builds, looks and fixes): the
#: registry's engine -> the engineer's route for it (engineer/catalog). The hex core is the automatic one; the others
#: build when the user asked for them. Every one of them meshes flow round a body and flow through a part (the fluid
#: found once by engines/bodyfit/internal.stage_fluid, engineer/routes/foam_cfd.INSIDE_ROUTES for the OpenFOAM ones).
#: VMTK and Netgen are passage meshers (engineer/routes/passage_cfd): flow through a part only, no far field.
#: (gmsh CFD has no Opus route: a typed gmsh CFD run is said plainly as built by gmsh's own plan and not reviewed by
#: Opus: GMSH_TYPED_LINE)
ROUTE_OF = {"bodyfit": "bodyfit", "snappy": "snappy", "cfmesh": "cfmesh", "vmtk": "vmtk", "netgen": "netgen"}
THROUGH_A_PART = ("bodyfit", "snappy", "cfmesh", "vmtk", "netgen")
#: the passage meshers: flow through a part only - neither builds a far field
ONLY_THROUGH_A_PART = ("vmtk", "netgen")
#: the run box's engine row on a typed gmsh CFD run (no Opus route yet): which mesher, and that Opus does not review it
GMSH_TYPED_LINE = ("Mesh engine: gmsh - you asked for this mesher; it builds by its own plan, and Opus does not build "
                   "or review this mesh (gmsh has no Opus CFD route yet)")


def applies(state: Mapping | None) -> bool:
    """Every CFD run is the engineer's: flow round a body and flow through a part, from CAD or from a triangle file, 3D
    or 2D (a setting of its card: engineer/mesh_as)."""
    s = state or {}
    purpose = str(s.get("purpose") or "").strip()
    flow = str(s.get("flow_topology") or "").strip()
    return purpose in ("external_cfd", "internal_cfd") or (purpose in ("", "cfd") and flow in ("external", "internal"))


#: upload formats that keep a pipeline of their own: an ECXML thermal model is the electronics-thermal route's
OWN_PIPELINE_FORMATS = ("ecxml",)


def engineer_upload(ref: Any) -> bool:
    """A CFD session's upload the engineer meshes: CAD or a triangle file (STL, OBJ, GLB, 3DM ...), by its suffix hint
    or its file name's suffix - never an ECXML thermal model (its own pipeline), and no upload is not one."""
    if ref is None:
        return False
    from pathlib import PurePath

    from meshpipeline.contracts.intake_formats import format_for_suffix, is_cad, is_surface
    suffix = str(getattr(ref, "suffix_hint", "") or "") or PurePath(str(getattr(ref, "original_filename", "")
                                                                         or "")).suffix
    try:
        fmt = format_for_suffix(suffix.lower()) if suffix else None
        return fmt is not None and fmt.key not in OWN_PIPELINE_FORMATS and (is_cad(suffix) or is_surface(suffix))
    except Exception:  # noqa: BLE001 - an unknown file is not the engineer's
        return False


def internal_flow(state: Mapping | None) -> bool:
    """The run is a flow through a part (its purpose, else the flow's kind the run carries)."""
    s = state or {}
    purpose = str(s.get("purpose") or "").strip()
    return purpose == "internal_cfd" or (purpose in ("", "cfd") and str(s.get("flow_topology") or "") == "internal")


def route_name(engine: str, state: Mapping | None) -> str | None:
    """The engineer's route that builds `engine` (a registry name, or the engineer's own route name) on this run, or
    None when the engineer has none for it here: a 2D case, an engine with no engineer route (gmsh CFD, the
    thermal meshers), or a passage mesher (VMTK, Netgen) round a body."""
    e = str(engine or "").strip()
    name = ROUTE_OF.get(e) or (e if e in ROUTE_OF.values() else None)
    if name is None:
        return None
    s = state or {}
    if internal_flow(s) and name not in THROUGH_A_PART:
        return None
    if not internal_flow(s) and name in ONLY_THROUGH_A_PART:
        return None
    return name


#: the run box's engine row on a run whose card has another mesher than the hex core: why this one
CARD_LINE = "the mesher on your card; Opus builds it, looks at it and fixes it"


def typed_line(engine: str) -> str:
    """The run box's engine row when the user asked for the engine: what it builds, and that it was their choice."""
    return f"Mesh engine: {engine_builds(engine)} - you asked for this mesher; Opus builds it, looks at it and fixes it"


def not_routed_line(engine: str, state: Mapping | None) -> str:
    """The run box's engine row when the user asked for an engine that cannot mesh this flow (a passage mesher round a
    body, a thermal model's mesher on a CFD run): which one they asked for, why it does not build here, and that the
    hex core builds the mesh instead - never a run that builds nothing (reviewer_render R2, application R10)."""
    from meshpipeline.contracts.display_names import MESH_ENGINES
    e = str(engine or "").strip()
    said = MESH_ENGINES.get(e, e)
    why = ("meshes flow through a part only, never the air round a body"
           if e in ONLY_THROUGH_A_PART and not internal_flow(state) else "is not a mesher for this kind of flow")
    return (f"Mesh engine: {engine_builds(ROUTE_ENGINE)} - you asked for the {said}, which {why}, so the hex core "
            "builds this mesh instead; Opus builds it, looks at it and fixes it")


def start_engine(purpose: str, geometry_source: Any, asked: str, engine_source: str, *,
                 dimensionality: str = "") -> tuple[str, str] | None:
    """The engine a CFD run on the engineer starts on, with the line the run box says: THE MESHER THE RUN WAS MADE WITH
    (`asked`, its dispatch payload's: the one on the card the user pressed Proceed on - application/card_part.mesher_of -
    or, on a change of a delivered mesh, the one that delivered it), so the staging, the checks and the files delivered
    are that mesher's (Snappy on the card built a good mesh that was then stored by the hex core's
    file list, and nothing was delivered). The hex core when none is named, or one that cannot mesh this flow: one the
    user typed (engine_source user_direct or dispute) is said with why (not_routed_line), and a typed gmsh is said
    plainly as gmsh's own build, not Opus's (GMSH_TYPED_LINE). A 2D case is not the engineer's (the kept 2D route):
    None. Policy kept here, beside the routes, never as an engine-name test in the application. `geometry_source` is
    not read: CAD and triangle files alike."""
    state = {"purpose": str(purpose or ""), "dimensionality": str(dimensionality or "")}
    if not applies(state):
        return None
    engine, typed = str(asked or "") or ROUTE_ENGINE, engine_source in ("user_direct", "dispute")
    if engine == ROUTE_ENGINE:
        return ROUTE_ENGINE, ENGINE_LINE
    if route_name(engine, state) is not None:
        return engine, typed_line(engine) if typed else f"Mesh engine: {engine_builds(engine)} - {CARD_LINE}"
    if typed and engine == "gmsh":
        return "gmsh", GMSH_TYPED_LINE
    logger.info("cfd engineer: %r cannot mesh this flow - the hex core builds it (typed: %s)", engine, typed)
    return ROUTE_ENGINE, not_routed_line(engine, state) if typed else ENGINE_LINE


def driver_for(state: Mapping | None):
    """The run driver of every engine the engineer builds CFD with (EngineSpec.build_driver_for: engines/bodyfit,
    snappy, cfmesh, vmtk, netgen), or None where the engineer has no route (a 2D case, a typed gmsh: its own plan)."""
    s = state or {}
    return drive if applies(s) and route_name(str(s.get("engine") or ROUTE_ENGINE), s) is not None else None


def staged_cad(ws: Path) -> Path | None:
    """The CAD body the hex core was staged with (engines/bodyfit/staging); None for a triangle file or nothing."""
    from meshpipeline.engines.bodyfit.staging import CAD_RECORD
    try:
        rec = json.loads((ws / CAD_RECORD).read_text())
    except (OSError, ValueError):
        return None
    f = ws / str(rec.get("file") or "")
    return f if rec.get("file") and f.is_file() else None


def lay_out_cad(ws: Path, state: Mapping | None) -> Path | None:
    """THE CAD BODY BESIDE THE CASE, WHICHEVER MESHER BUILDS: only the hex core's own staging copies it there, and a run
    starts on the mesher on the card - so a Snappy run was read from its triangle copy (22 Dec: other faces than the
    user saw on the card, and silent minutes while gmsh tried to split them). None for a triangle file, or where it
    cannot be laid out: the surface is read, as before. Never raises."""
    try:
        got = staged_cad(ws)
        if got is not None:
            return got
        from meshpipeline.cad.staging import staged_surface
        from meshpipeline.engines.bodyfit.staging import stage_cad
        from meshpipeline.pipeline.geometry_state import materialized
        geometry = materialized(state or {})
        if geometry is None:
            return None
        return stage_cad(geometry.path, ws, staged_surface(geometry, Path(ws) / "input.stl").consumed)
    except Exception:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the staged surface is read instead
        logger.warning("cfd engineer: the CAD was not laid out beside the case - its surface is read", exc_info=True)
        return None


def staged_body(ws: Path) -> Path | None:
    """What the engineer reads of the staged part: its CAD body, else - a triangle file (STL, OBJ, GLB, 3DM, staged as
    one metre surface) - that surface. None with neither."""
    cad = staged_cad(ws)
    if cad is not None:
        return cad
    stl = Path(ws) / "input.stl"
    return stl if stl.is_file() else None


def staged_to_metres(ws: Path) -> float:
    """The staged CAD's own unit in metres (engines/bodyfit/staging keeps the file's unit and records it); a triangle
    file's surface is staged in metres."""
    from meshpipeline.engines.bodyfit.staging import CAD_RECORD
    try:
        k = float(json.loads((ws / CAD_RECORD).read_text()).get("to_metres") or 1.0)
    except (OSError, ValueError, TypeError):
        return 1.0
    return k if k > 0 else 1.0


#: checkMesh's own bars for the checks that are SAID, never gated (its skewness bar 4, its severe non-orthogonality 70
#: degrees): a mesh whose only failed checks are these is valid - its fatal faults are engines/checkmesh_validity's
SAID_SKEWNESS, SAID_NON_ORTHO = 4.0, 70.0
#: checkMesh's failed-check lines that are said, never gated (the words it uses for skewness, non-orthogonality and
#: aspect ratio; its fatal classes are read separately into the quality record's `fatal`)
SAID_WORDS = ("skew", "non-orthogonal", "aspect ratio")


def final_check(rec: Mapping, facts: Mapping) -> list[dict]:
    """The CFD gating bar on a built case, inside the engineer's loop: no fatal checkMesh fault (the platform's own
    gating criterion, engines/openfoam_criteria.FATAL_TOPOLOGY). Non-orthogonality and skewness are said, not gated:
    checkMesh's "Failed n mesh checks" (mesh_ok false) gates only when something other than them failed (the nine-body assembly, mesh
    hunt 21 Dec: a valid snappyHexMesh build, no fatal fault, 3-5 boundary faces at skewness 7 past checkMesh's 4, was
    called "checkMesh faults: 1" and could never pass)."""
    q = dict(facts.get("quality") or {})
    misses: list[dict] = []
    if int(q.get("inverted") or 0):
        misses.append({"what": "checkMesh faults", "measured": int(q["inverted"]), "floor": 0, "op": "=="})
    elif q.get("mesh_ok") is False and not _only_said(q):
        misses.append({"what": "checkMesh faults", "measured": 1, "floor": 0, "op": "=="})
    from meshpipeline.pipeline.engine_fallback import SOLVER_HARD_NON_ORTHO
    worst = q.get("max_non_ortho")
    if isinstance(worst, (int, float)) and worst > SOLVER_HARD_NON_ORTHO:
        # LAD-cfd-11 (22 Dec): worked on at its places and said first, never a reason to keep a mesh a solver reads
        misses.append({"what": f"worst face non-orthogonality in degrees, past the {SOLVER_HARD_NON_ORTHO:g} a solver's own "
                               "correction holds to", "measured": round(float(worst), 1), "floor": SOLVER_HARD_NON_ORTHO,
                       "op": "<=", SAID_ONLY: True})
    misses += _past_the_flags(q, facts, steep=not any(m.get("floor") == SOLVER_HARD_NON_ORTHO for m in misses))
    from meshpipeline.engineer import fluid_fit
    from meshpipeline.engineer.missing_air import misses as left_without_cells
    if facts.get("no_hexahedra"):
        misses.append({"what": f"hexahedra (the mesher is the hex core; {facts['no_hexahedra']})", "measured": 0, "floor": 1, "op": ">=",
                       SAID_ONLY: True})
    return misses + [{**m, SAID_ONLY: True} for m in (*left_without_cells(facts), *fluid_fit.misses(facts))]


def _past_the_flags(q: Mapping, facts: Mapping, *, steep: bool) -> list[dict]:
    """THE FACES AND CELLS CHECKMESH FLAGS, AS A CATCH WITH THEIR COUNT AND PLACE, as a solid mesh's elements past its shape
    limit are (a mesh with steep faces was reviewed as "passed every line", and Opus tried one of
    the four ways open there). Worked on where they are and said; never a reason to keep the mesh back. `steep`: False where
    the worst of them is told already."""
    bad, out = facts.get("bad_elements") or {}, []
    if not bad.get("cfd"):
        bad = {}
    worst, skew = q.get("max_non_ortho"), q.get("max_skewness")
    if steep and isinstance(worst, (int, float)) and worst > SAID_NON_ORTHO:
        n, of = (q.get("past_limit_faces"), "faces") if q.get("past_limit_faces") else (bad.get("over_70_deg"), "cells")
        out.append({"what": f"non-orthogonality past the {SAID_NON_ORTHO:g} degrees checkMesh flags", "measured": round(float(worst), 1),
                    "unit": " degrees", "floor": SAID_NON_ORTHO, "op": "<=", **({"under_floor": int(n), "of": of} if n else {}),
                    "short": 0.0, SAID_ONLY: True})
    if isinstance(skew, (int, float)) and skew > SAID_SKEWNESS:
        n = bad.get("skew_over_4")
        at = (bad.get("worst_skewness") or [{}])[0]
        out.append({"what": f"skewness past the {SAID_SKEWNESS:g} checkMesh flags", "measured": round(float(skew), 2),
                    "floor": SAID_SKEWNESS, "op": "<=", **({"under_floor": int(n), "of": "cells"} if n else {}), "short": 0.0,
                    **({"where": {k: at[k] for k in ("at_mm", "touches", "part", "inside") if at.get(k)}} if at.get("at_mm") else {}),
                    SAID_ONLY: True})
    return out


def _only_said(q: Mapping) -> bool:
    """Whether a mesh checkMesh failed, with no fatal fault, failed only on what is said (skewness, non-orthogonality,
    aspect ratio): its failed-check lines when the record has them, else its measured skewness or non-orthogonality
    past checkMesh's own bar. Unknown is gated."""
    lines = [str(x).lower() for x in q.get("checkmesh_failed") or []]
    if lines:
        return all(any(w in ln for w in SAID_WORDS) for ln in lines)
    try:
        return (float(q.get("max_skewness") or 0.0) > SAID_SKEWNESS
                or float(q.get("max_non_ortho") or 0.0) > SAID_NON_ORTHO)
    except (TypeError, ValueError):
        return False


def deliver_case(ws: Path, case: Path, *, build: Mapping, report: str, floor: Mapping, delivered: str) -> None:
    """The chosen build's case (the platform's hex core files: constant/polyMesh, system, mesh_quality.json, the
    report, the exports) laid into the run's workspace as the platform's own run leaves them, and marked as the
    engineer's: the finalize, the downloads and the viewer read it as any hex core run."""
    from meshpipeline.contracts.mesh_execution import NATIVE_PASS_FACT
    for item in case.iterdir():
        if item.name == NATIVE_PASS_FACT:
            continue        # the build's own pass on the mesh machine, never the run's
        dst = ws / item.name
        if item.is_dir():
            shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(item, dst)
        else:
            shutil.copy2(item, dst)
    qp = ws / "mesh_quality.json"
    q = json.loads(qp.read_text()) if qp.exists() else {}
    q[MARK_KEY] = {"made_by": "engineer", "build": delivered, "engine": str(build.get("engine") or ROUTE_ENGINE),
                   "controls": list(build.get("controls") or []),
                   "report": report, "floor": dict(floor or {}), "numbers": dict(build.get("numbers") or {})}
    gap = (build.get("numbers") or {}).get("gap_to_cad")
    if gap:
        # how far the wall sits from the CAD, mm (engineer/cad_gap), beside the checkMesh figures
        q["gap_to_cad"] = dict(gap)
    air = (build.get("numbers") or {}).get("air_without_cells")
    if air:
        # the air of the CAD that got no cells (engineer/missing_air)
        q["air_without_cells"] = dict(air)
    qp.write_text(json.dumps(q, indent=1, default=str))
    native = case.parent / "native.json"
    pick = ((json.loads(native.read_text()) if native.exists() else {}).get("bodyfit") or {}).get("pick")
    if isinstance(pick, dict):
        (ws / "bodyfit_outcome.json").write_text(json.dumps(pick, default=str))


def is_engineer_cfd(ws: str | Path) -> bool:
    """A CFD run the engineer delivered (its case's quality file says so)."""
    try:
        q = json.loads((Path(ws) / "mesh_quality.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    return ((q.get(MARK_KEY) or {}) if isinstance(q, dict) else {}).get("made_by") == "engineer"


def count_target_of(ws: str | Path) -> float | None:
    """The count Opus built the delivered case to (its last count_target on that build, set_count_target), or None
    when it set none or the case's quality file cannot be read (resolution_policy.gate_cell_limit reads it)."""
    try:
        q = json.loads((Path(ws) / "mesh_quality.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    mark = (q.get(MARK_KEY) or {}) if isinstance(q, dict) else {}
    for c in reversed(list(mark.get("controls") or [])):
        if isinstance(c, Mapping) and c.get("op") == "count_target":
            elements: Any = c.get("elements")   # (JSON: float() checked)
            try:
                n = float(elements)
            except (TypeError, ValueError):
                return None
            return n if n > 0 else None
    return None


class CfdJob(EngineerJob):
    """External CFD for the shared engineer run (engines/fea_engineer.drive_with): a CAD body, or a triangle file's
    surface. On the hex core unless the user asked for another engine that meshes the air round a body
    (engineer/routes/foam_cfd.ROUTES: snappyHexMesh, cfMesh) - then Opus builds, looks and fixes on that one."""

    purpose = "cfd"
    route_name = "bodyfit"
    picks_engine = False
    first_words = "Mesh the air round this body for CFD."
    failure_marker = BUILD_FAILED
    hands_off = False
    no_part = "The body did not reach the mesher, so no mesh was made. Please upload the file again."
    unreadable = UNREADABLE       # (a plain fact, no guessed remedy: lead decision 4, wave 13)

    def staged(self, ws: Path) -> Path | None:
        return staged_body(ws)

    def prepare(self, ws: Path) -> dict:
        # (the hex core sews loose faces in its own CAD import: engines/bodyfit/bodyfit_mesh._import_cad)
        return {}

    def to_metres(self, ws: Path) -> float:
        return staged_to_metres(ws)

    def __init__(self, route_name: str = ROUTE_ENGINE) -> None:
        self.route_name = str(route_name or ROUTE_ENGINE)

    def route(self, cad: Path, k: float, *, ws: Path | str, state: Any, job_id: str) -> Any:
        from meshpipeline.engineer.routes.foam_cfd import ROUTES
        if self.route_name in ROUTES:
            return ROUTES[self.route_name](cad, k, base=ws, state=state, job_id=job_id)
        from meshpipeline.engineer.routes.hexcore import HexCore
        # (the run builds on this one route: the engines the chat may settle are the chat's, engineer/catalog.connected)
        route = HexCore(cad, k, base=ws, state=state, job_id=job_id)
        route.also_builds = ()
        return route

    def final_check(self, rec: Mapping, facts: Mapping) -> list[dict]:
        return final_check(rec, facts)

    def deliver(self, ws: Path, mesh_path: Path, *, build: Mapping, report: str, floor: Mapping,
                delivered: str) -> None:
        # mesh_path is the case's constant/polyMesh: the case is two folders up
        deliver_case(ws, Path(mesh_path).parent.parent, build=build, report=report, floor=floor,
                     delivered=delivered)


class InternalCfdJob(CfdJob):
    """Internal CFD: the fluid inside the part, found once before the engineer reads the part
    (engines/bodyfit/internal.stage_fluid), then planned, built, looked at and fixed by the engineer like any CFD job -
    on the hex core (engineer/routes/hexcore_internal), or on the OpenFOAM mesher the user asked for
    (engineer/routes/foam_cfd.INSIDE_ROUTES: snappyHexMesh, cfMesh). The passage meshers (VMTK, Netgen) have their
    own job kind (engineer/routes/passage_cfd.PassageCfdJob)."""

    first_words = "Mesh the fluid inside this part for CFD."

    async def find(self, ws: Path, state: Any, *, publish: Any, job_id: str, source_path: str = "") -> str:
        from meshpipeline.engines.bodyfit.internal import stage_fluid
        got = await stage_fluid(ws, state, job_id=job_id, publish=publish, source_path=source_path)
        if got.get("ok") or self.staged(ws) is not None:
            # cfd.md R6: a fluid not found is Opus's to tell and settle (turn_facts carries the stop, the builds say
            # it): the run goes on to the engineer's session with the part read, never ends here on fixed words
            return ""
        return str(got.get("words") or "The fluid inside the part could not be found, so nothing was meshed.")

    def turn_facts(self, ws: Path) -> str:
        from meshpipeline.engines.bodyfit.internal import staged_facts, staging_stop
        stop = staging_stop(ws)
        if stop:
            return ("[The fluid inside the part was NOT found when this run started, so there is no wall to mesh yet: "
                    + json.dumps(stop, default=str) + ". A build stops there (failed_at), and fix_spot has that stop's ways, "
                    "your own script among them. look_openings and test_openings show the openings, fix_openings moves, adds or "
                    "closes them and finds the fluid again.]")
        facts = staged_facts(ws)
        return ("[The fluid inside the part was found for this run (plan every build from it): "
                + json.dumps(facts, default=str) + "]") if facts else ""

    def route(self, cad: Path, k: float, *, ws: Path | str, state: Any, job_id: str) -> Any:
        from meshpipeline.engineer.routes.foam_cfd import INSIDE_ROUTES
        if self.route_name in INSIDE_ROUTES:
            return INSIDE_ROUTES[self.route_name](cad, k, base=ws, state=state, job_id=job_id)
        from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
        # (the run builds on this one route, as round a body: the engines the chat may settle are the chat's)
        route = HexCoreInternal(cad, k, base=ws, state=state, job_id=job_id)
        route.also_builds = ()
        return route


def job_for(state: Mapping | None) -> CfdJob:
    """The CFD job kind of this run on the run's engine: through a part, or round a body."""
    s = state or {}
    name = route_name(str(s.get("engine") or ROUTE_ENGINE), s) or ROUTE_ENGINE
    if internal_flow(s):
        from meshpipeline.engineer.routes import passage_job
        typed = passage_job(name)
        return typed if typed is not None else InternalCfdJob(name)
    return CfdJob(name)


def _stage_for(workspace, state: Mapping | None, engine: str) -> None:
    """The engine's own staging of the declared openings (agents/builder/attempt._stage_declared, the step the run's
    start took) again, for a passage mesher whose openings were set anew (engines/openings_set). A failure is recorded
    there with its reason, and the job tells Opus (engineer/routes/passage_cfd.PassageCfdJob.turn_facts). Never raises."""
    try:
        from meshpipeline.agents.builder.attempt import _stage_declared
        from meshpipeline.pipeline.geometry_state import materialized
        _stage_declared(Path(workspace), materialized(state), dict(state or {}), engine)
    except Exception:  # noqa: BLE001 - the job tells Opus what is missing
        logger.exception("cfd engineer: the %s staging did not run", engine)


async def drive(workspace, state, *, job_id: str, publish, run, source_path: str = ""):
    """engines/bodyfit/driver.drive's contract, the engineer meshing every CFD run: the air round a body (CAD or a
    triangle file) or the fluid through a part - on the run's engine, which is the mesher on the card (start_engine)."""
    import asyncio
    kind = job_for(state)
    await asyncio.to_thread(lay_out_cad, Path(workspace), state)
    return await drive_with(workspace, state, job_id=job_id, publish=publish, run=run, source_path=source_path,
                            kind=kind)
