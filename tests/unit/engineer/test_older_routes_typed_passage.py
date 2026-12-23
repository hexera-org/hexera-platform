# Responsibility: Verify A TYPED VMTK OR NETGEN GOES THROUGH OPUS (clean-out wave 2, 20 Dec): each is an engineer route
#   (engineer/routes/vmtk_cfd, netgen_cfd over passage_cfd) whose builds take Opus's commands only - a size, the layers,
#   a count - and say plainly what the mesher has no setting for; the run's job tells Opus the engine's staging when
#   it reads the part and delivers the chosen case; a run Opus owns never reaches the builder model or the notes
#   reader (a typed engine Opus has no route for yet, gmsh CFD, is built by its rules plan alone); the catalog offers
#   what the engineer can build and nothing it cannot.
# Boundaries: the routes' command mapping, their build with the mesh machine and the measure child faked, the job, the
#   registry, the specs' run drivers, agents/builder/invoke with the tool loop stubbed. No mesher runs.
from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path

import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer.routes import PASSAGE_ROUTES, passage_job
from meshpipeline.engineer.routes import base as BASE
from meshpipeline.engineer.routes import passage_cfd as PC
from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
from meshpipeline.engineer.routes.vmtk_cfd import VmtkCfd
from meshpipeline.engines import cfd_engineer as CE

INT = {"purpose": "internal_cfd"}
SCENE = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P1"]}]}


def _route(cls, base: Path | None = None, state=None):
    return cls("part.step", 1.0, base=str(base or ""), state={"intake_patches": [
        {"name": "pipe", "type": "wall"}, {"name": "in", "type": "inlet", "diameter_mm": 20},
        {"name": "out", "type": "outlet"}], **(state or {})}, job_id="j")


def _rows(applied):
    return {r["id"]: r for r in applied}


# ------------------------------------------------------------------------------------------------------ registry
def test_the_registry_names_the_passage_routes_and_their_job():
    assert PASSAGE_ROUTES["vmtk"]() is VmtkCfd and PASSAGE_ROUTES["netgen"]() is NetgenCfd
    for name in ("vmtk", "netgen"):
        job = passage_job(name)
        assert isinstance(job, PC.PassageCfdJob) and isinstance(job, CE.CfdJob) and job.route_name == name
        assert not hasattr(job, "no_mesh")           # (no cause guessed per kind: engineer/session.no_mesh_words)
    assert passage_job("snappy") is None and passage_job(None) is None


def test_the_specs_build_a_typed_vmtk_or_netgen_on_opus_s_run_driver():
    from meshpipeline.engines.registry import get_spec
    for engine in ("vmtk", "netgen"):
        spec = get_spec(engine)
        assert spec._load_run_driver() is CE.driver_for and spec.build_driver is None   # no rules driver left


def test_each_route_says_its_job_names_and_defaults_to_opus():
    for cls in (VmtkCfd, NetgenCfd):
        r = _route(cls)
        assert "INTERNAL flow" in r.job_words() and "far-field box" in r.job_words() and r.also_builds == ()
        named = {n["name"]: n for n in r.named()}
        assert named["pipe"]["is"].startswith("the part's wetted wall") and named["in"]["diameter_mm"] == 20
        assert named["out"]["is"].startswith("an outlet")
        assert set(r.defaults(None)) >= {"sizes", "layers"}


# ---------------------------------------------------------------------------------------- Netgen: commands -> plan
def test_netgen_carries_out_sizes_layers_and_a_count_and_says_the_rest():
    applied: list = []
    route = _route(NetgenCfd)
    kw = route.inputs([
        {"id": "C1", "op": "size", "size_mm": 2.0, "where": ["all"]},
        {"id": "C2", "op": "size", "size_mm": 1.0, "where": ["F1"]},
        {"id": "C3", "op": "size", "size_mm": 1.0, "where": [{"box": [0, 0, 0, 1, 1, 1]}]},
        {"id": "C4", "op": "layers", "count": 4, "first_mm": 0.05, "growth": 1.15, "total_mm": 0.4, "where": ["all"]},
        {"id": "C5", "op": "count_target", "elements": 2_000_000},
        {"id": "C6", "op": "growth", "rate": 1.2},
        {"id": "C7", "op": "elements", "kind": "hexahedra"}], SCENE, applied, [])
    assert kw["size"] == pytest.approx(2e-3)
    assert (kw["layers"], kw["growth"], kw["first_layer"], kw["layer_stack"]) == (4, 1.15, pytest.approx(5e-5),
                                                                                  pytest.approx(4e-4))
    assert kw["soft_budget"] == kw["target_cells"] == 2_000_000 and kw["user_budget"] is True
    rows = _rows(applied)
    assert all(rows[c]["done"] for c in ("C1", "C2", "C3", "C4", "C5"))
    # a size on a face and one in a region are the plan's size points there, never the whole wall's
    assert [(size, at[0].get("faces") or at[0]["region"]) for size, at in route._at] == [
        (pytest.approx(1e-3), ["F1"]), (pytest.approx(1e-3), {"box": pytest.approx([0, 0, 0, 1e-3, 1e-3, 1e-3])})]
    for cid in ("C6", "C7"):
        assert not rows[cid]["done"] and rows[cid]["note"].startswith("not applied")


def test_opus_s_fixes_at_a_stop_are_the_netgen_plan_s_inputs():
    from meshpipeline.engineer import surface_fix as SF
    route, applied = _route(NetgenCfd), []

    def fix(cid, how, **a):
        ways = SF.NETGEN.ways({"at_mm": [[1, 1, 1]]})
        ask = {"how": how, "why": "x", **a}
        assert FX.wrong(ask, ways) == ""
        got = {"id": cid, **SF.NETGEN.own(ask, {})}
        assert SF.NETGEN.problems(got) == []
        return got
    route._fixes = [fix("S1", "layers", height=0.5, more={"run_on": True}), fix("S2", "edge_angle", more={"degrees": 45}),
                    fix("S3", "part_sheets")]
    kw = route.inputs([{"id": "C1", "op": "layers", "count": 4, "first_mm": 0.05}], SCENE, applied, [])
    assert kw == {"layers": 4, "first_layer": pytest.approx(5e-5), "stack_share": 0.5, "limit_growth": False,
                  "feature_angle": 45.0, "part_sheets": True}
    rows = _rows(applied)
    assert all(rows[c]["done"] for c in ("S1", "S2", "S3")) and "50% of its height" in rows["S1"]["note"]
    route._fixes = [fix("S4", "layers", count=0)]
    assert route.inputs([], SCENE, [], []) == {"layers": 0}
    for how, bad in (("stack", {"first_mm": -1}), ("stack", {"growth": 0.5}), ("edge_angle", {"degrees": 200}),
                     ("close_crevices", {"width_mm": -1}), ("stack", {"run_on": "yes"})):
        assert SF.NETGEN.problems({"how": how, **bad}), (how, bad)


def test_netgen_with_no_commands_plans_its_own_rules():
    from meshpipeline.engines.netgen import plan as P
    assert _route(NetgenCfd).inputs([], SCENE, [], []) == {"layers": P.DEFAULT_LAYERS}
    applied: list = []
    assert _route(NetgenCfd).inputs([{"id": "C1", "op": "layers", "count": 0}], SCENE, applied, [])["layers"] == 0
    assert _rows(applied)["C1"]["note"].startswith("no prism layers")


def test_netgen_plans_from_the_case_with_opus_s_inputs_never_the_words(tmp_path, monkeypatch):
    from meshpipeline.engines.netgen import plan as P
    seen: dict = {}

    def _plan(ws, patches, *, layers, **kw):
        seen.update(ws=ws, patches=patches, layers=layers, **kw)
        return {"cells_across": 16.0, "h_narrow_m": 0.002, "maxh_m": 0.003, "layers": layers,
                "layer_stack_m": 0.0004, "estimated_cells": 650_000, "edge_per_h": P.EDGE_PER_H}

    monkeypatch.setattr(P, "plan_staged", _plan)
    (tmp_path / "request.txt").write_text("use 9 layers")                     # never read: commands only
    notes: list = []
    why = _route(NetgenCfd).plan(tmp_path, [{"id": "C1", "op": "layers", "count": 3}], SCENE, [], notes)
    assert why == "" and seen["layers"] == 3 and seen["ws"] == tmp_path and len(seen["patches"]) == 3
    assert notes and notes[0].startswith("Netgen: about 16 cells across")
    monkeypatch.setattr(P, "plan_staged", lambda *a, **k: None)
    assert "could not be measured" in _route(NetgenCfd).plan(tmp_path, [], SCENE, [], [])
    assert not hasattr(P, "requested_layers")                                # the word reader is gone


def test_netgen_sends_its_plan_and_the_marks_to_the_mesh_machine(tmp_path):
    from meshpipeline.engines import mark_rework as MRW
    got = _route(NetgenCfd).payload(tmp_path)
    assert {"fluid_boundary.stl", "netgen_spec.json", "netgen_size.txt", "netgen_staging.json"} <= set(got)
    assert "request.txt" not in got and MRW.FILE not in got


# ------------------------------------------------------------------------------------------ VMTK: commands -> spec
def _lumen(tmp_path: Path, radius=0.01) -> Path:
    (tmp_path / "vmtk_staging.json").write_text(json.dumps({"radius_m": {"min": 0.005, "median": radius,
                                                                           "max": 0.02}}))
    return tmp_path


def test_vmtk_turns_a_wall_size_and_a_stack_into_its_shares_of_the_radius(tmp_path):
    applied: list = []
    s = _route(VmtkCfd).spec(_lumen(tmp_path), [
        {"id": "C1", "op": "size", "size_mm": 2.0, "where": ["all"]},
        {"id": "C2", "op": "size", "size_mm": 1.0, "where": [{"sphere": [0, 0, 0, 5]}]},
        {"id": "C3", "op": "layers", "count": 4, "total_mm": 1.0, "growth": 1.4, "where": ["all"]},
        {"id": "C4", "op": "count_target", "elements": 1_500_000},
        {"id": "C5", "op": "growth", "rate": 1.2}], SCENE, applied, [])
    assert s == {"edge_length_factor": 0.2, "boundary_layers": 4, "boundary_layer_thickness_factor": 0.1,
                 "max_cells": 1_500_000}
    rows = _rows(applied)
    assert rows["C1"]["done"] and "median radius 10 mm" in rows["C1"]["note"]
    assert rows["C3"]["done"] and "growth 1.4 not applied" in rows["C3"]["note"]
    assert not rows["C2"]["done"] and not rows["C5"]["done"]


def test_vmtk_without_a_measured_radius_says_the_size_is_not_applied(tmp_path):
    applied: list = []
    notes: list = []
    s = _route(VmtkCfd).spec(tmp_path, [{"id": "C1", "op": "size", "size_mm": 2.0, "where": ["all"]}], SCENE,
                             applied, notes)
    assert s == {} and not applied[0]["done"] and "no measured radius" in applied[0]["note"]
    assert notes == ["wall cells: VMTK's own share of the local radius"]


def test_vmtk_writes_its_spec_by_its_own_configure_step_and_says_a_refusal(tmp_path, monkeypatch):
    from meshpipeline.engines import runtime
    seen: list = []

    def _configure(ws, *, strategy, geometry_file):
        seen.append((ws, dict(strategy), geometry_file))
        return {"spec": {**strategy, "boundary_layers": 2}, "budget_note": "fitted to the budget"}

    monkeypatch.setattr(runtime, "get_engine", lambda _n: types.SimpleNamespace(configure_mesh=_configure))
    applied: list = []
    notes: list = []
    why = _route(VmtkCfd).plan(_lumen(tmp_path), [{"id": "C1", "op": "layers", "count": 5}], SCENE, applied, notes)
    assert why == "" and seen[0][1] == {"boundary_layers": 5} and seen[0][2] == "input.stl"
    assert "the cell budget fitted it to 2" in applied[0]["note"] and "fitted to the budget" in notes
    monkeypatch.setattr(runtime, "get_engine", lambda _n: types.SimpleNamespace(
        configure_mesh=lambda *a, **k: {"code": "vmtk_over_compute_limit", "error": "too many cells"}))
    assert _route(VmtkCfd).plan(tmp_path, [], SCENE, [], []) == "too many cells"


def test_vmtk_reads_no_notes_in_its_configure_step():
    import inspect

    from meshpipeline.engines.vmtk import vmtk_runner as VR
    src = inspect.getsource(VR.configure_mesh)
    assert "cfd_requirements" not in src and "Ask.of" not in src


# --------------------------------------------------------------------------------------------- the build, faked
def _run_dir(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    (run / "scene").mkdir(parents=True)
    (run / "scene" / "scene.json").write_text(json.dumps(SCENE))
    return run


def _base(tmp_path: Path, record: str) -> Path:
    base = tmp_path / "ws"
    (base / "_internal_stls").mkdir(parents=True)
    (base / record).write_text("{}")
    (base / "fluid_boundary.stl").write_text("solid wall\nendsolid wall\n")
    (base / "_internal_stls" / "wall.stl").write_text("x")
    for words in ("request.txt", "mesh_requirements.json"):
        (base / words).write_text("the user's words")
    (base / "mesh_quality.json").write_text("{}")                     # a run's own output, never an input
    return base


def test_a_netgen_build_runs_its_plan_on_the_mesh_machine_and_is_measured(tmp_path, monkeypatch):
    from meshpipeline.contracts import mesh_execution as ME
    from meshpipeline.engineer.routes import hexcore
    run, base = _run_dir(tmp_path), _base(tmp_path, "netgen_staging.json")
    route = _route(NetgenCfd, base)
    monkeypatch.setattr(NetgenCfd, "plan", lambda self, case, controls, scene, applied, notes: (
        (case / "netgen_spec.json").write_text("{}"), "")[1])
    monkeypatch.setattr(NetgenCfd, "surface_handed", lambda *_a: None)      # (this fluid is a file with no triangles)
    ran: dict = {}

    def _run_case(case, *, job_id, pass_no, engine):
        ran.update(case=case, engine=engine, pass_no=pass_no, payload=ME.read_native_payload(case),
                   files=sorted(p.name for p in case.iterdir()), control=(case / "system" / "controlDict").exists())
        (case / "constant" / "polyMesh").mkdir(parents=True)
        (case / "constant" / "polyMesh" / "owner").write_text("x")
        return {"rc": 0, "log_tail": ""}

    def _child(module, args, **_k):
        out = Path(args[1]).parent
        res = json.loads((out / "result.json").read_text())
        (out / "result.json").write_text(json.dumps({**res, "ok": True, "elements": 1234,
                                                     "mesh_path": str(out / "case" / "constant" / "polyMesh")}))
        ran["module"], ran["verb"] = module, args[0]
        return 0, 0.1, ""

    monkeypatch.setattr(hexcore, "run_case", _run_case)
    monkeypatch.setattr(BASE, "run_child", _child)
    got = route.build(run, "B1", [{"id": "C1", "op": "flow", "direction": "+x"}])
    assert got.ok and got.elements == 1234 and ran["engine"] == "netgen" and ran["pass_no"] > 1000
    assert ran["module"] == PC.MODULE and ran["verb"] == "measure"
    # the case is one OpenFOAM can convert the mesh into, and that travels too
    assert (ran["case"] / "system" / "controlDict").is_file() and "system" in ran["payload"]
    # the staged fluid travels, the user's words and the run's own outputs never do
    assert {"fluid_boundary.stl", "netgen_staging.json", "_internal_stls"} <= set(ran["files"])
    assert not {"request.txt", "mesh_requirements.json", "mesh_quality.json"} & set(ran["files"])
    assert "netgen_spec.json" in (ran["payload"] or ())
    # a far-field command inside a part is said as nothing to set
    assert got.applied[0]["id"] == "C1" and not got.applied[0]["done"] and "no far-field box" in got.applied[0]["note"]


def test_a_build_with_no_staged_fluid_or_no_mesh_says_why_in_plain_words(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import hexcore
    run = _run_dir(tmp_path)
    got = _route(VmtkCfd, tmp_path / "nowhere").build(run, "B1", [])
    assert not got.ok and "was not staged for this mesher" in got.error
    base = _base(tmp_path, "vmtk_staging.json")
    monkeypatch.setattr(VmtkCfd, "plan", lambda self, *a: "")
    monkeypatch.setattr(hexcore, "run_case", lambda case, **_k: {"rc": 1, "log_tail": "vmtk: fill failed"})
    got = _route(VmtkCfd, base).build(run, "B2", [])
    assert not got.ok and "VMTK made no OpenFOAM mesh" in got.error and "fill failed" in got.error
    assert json.loads((run / "builds" / "B2" / "result.json").read_text())["ok"] is False


def test_vmtk_s_case_is_its_openfoam_export_and_the_delivery_takes_the_whole_case(tmp_path, monkeypatch):
    case = tmp_path / "run" / "builds" / "B1" / "case"
    assert _route(VmtkCfd).polymesh(case) == case / "openfoam_case" / "constant" / "polyMesh"
    assert PC.case_of(case / "openfoam_case" / "constant" / "polyMesh") == case
    assert PC.case_of(case / "constant" / "polyMesh") == case
    seen: dict = {}
    monkeypatch.setattr(CE, "deliver_case", lambda ws, c, **kw: seen.update(ws=ws, case=c, **kw))
    passage_job("vmtk").deliver(tmp_path, case / "openfoam_case" / "constant" / "polyMesh", build={}, report="r",
                                floor={}, delivered="B1")
    assert seen["case"] == case and seen["delivered"] == "B1"


# ------------------------------------------------------------------------------------------------------ the job
def test_a_staging_that_failed_is_told_to_opus_never_a_stop_in_fixed_words(tmp_path, monkeypatch):
    # re-audit #3 end_to_end R2: the job never ends the run before Opus reads the part; the reason goes to Opus
    # (turn_facts) and every build says it (as InternalCfdJob, cfd.md R6)
    import meshpipeline.cad.internal_surface as IS
    job = passage_job("netgen")
    monkeypatch.setattr(IS, "staging_failure", lambda ws: "")
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")) == ""
    facts = job.turn_facts(tmp_path)
    assert "could NOT be staged" in facts and "nothing was staged" in facts and "do not promise a mesh" in facts
    (tmp_path / "netgen_staging.json").write_text(json.dumps({"openings": {"in": {"area": 3.1}},
                                                              "wall_name": "pipe"}))
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")) == ""
    assert '"wall_name": "pipe"' in job.turn_facts(tmp_path)
    (tmp_path / "netgen_staging.json").unlink()
    monkeypatch.setattr(IS, "staging_failure", lambda ws: "the outlet face is not on the part")
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")) == ""
    facts = job.turn_facts(tmp_path)
    assert "could not be opened at its declared openings" in facts and "outlet face" in facts
    got = _route(NetgenCfd, tmp_path).build(_run_dir(tmp_path), "B1", [])
    assert not got.ok and "outlet face is not on the part" in got.error


def test_the_job_builds_on_the_typed_route_with_the_run_s_workspace(tmp_path):
    route = passage_job("vmtk").route(Path("part.stl"), 1000.0, ws=tmp_path, state={"intake_patches": []},
                                      job_id="j")
    assert isinstance(route, VmtkCfd) and route.base == str(tmp_path) and route.job_id == "j"


# ----------------------------------------------------------------- the builder: a run Opus owns, no model, no words
def _attempt(tmp_path, engine):
    return types.SimpleNamespace(engine=engine, workspace=tmp_path, messages=[{"role": "user", "content": "x"}],
                                 tool_calls=[], mode="initial", max_rounds=5, geometry=None, generation=0,
                                 source_path=None)


def test_an_opus_run_on_a_typed_engine_with_no_opus_route_is_built_by_its_rules_plan_alone(tmp_path, monkeypatch):
    from meshpipeline.agents.builder import invoke
    from meshpipeline.engines import cfd_requirements as CR
    seen: list = []

    async def _loop(messages, workspace, **kw):
        seen.append("rules" if kw.get("provider_call") is not None else "ai")
        return "Submitted by the rules plan.", list(messages)

    async def _read(*_a, **_k):
        seen.append("notes read")

    import meshpipeline.agents.builder.loop as builder_loop
    monkeypatch.setattr(builder_loop, "_run_tool_loop", _loop)
    monkeypatch.setattr(CR, "read_for_attempt", _read)
    monkeypatch.setattr(CR, "flow_run", lambda *a, **k: True)
    monkeypatch.setattr(invoke, "get_spec", lambda *_a, **_k: types.SimpleNamespace(build_driver=None), raising=False)
    state = {"job_id": "b2", "retry_count": 0, "purpose": "external_cfd", "engine": "gmsh",
             "request_txt": "gmsh please, 5 layers"}
    out = asyncio.run(invoke.run_attempt(_attempt(tmp_path, "gmsh"), state, job_id="b2", publish=None, timeout_s=60))
    assert seen == ["rules"] and out.final_text.startswith("Submitted")      # no builder model, no notes reader
    # the same attempt on a kept route (2D structural) still has its builder model first
    seen.clear()
    out = asyncio.run(invoke.run_attempt(_attempt(tmp_path, "gmsh"), {"job_id": "b2k", "retry_count": 0,
                                                                       "purpose": "conjugate_heat_transfer",
                                                                       "dimensionality": "3D"},
                                         job_id="b2k", publish=None, timeout_s=60))
    assert seen[-1] == "ai" and "rules" not in seen


# ---------------------------------------------------------------- the catalog, before the plan step (the chat)
class _InsideChat:
    """The chat's route through a part (application/engineer_part._route_for: HexCoreInternal), as the catalog reads
    it - its real also_builds, no part read."""
    also_builds = HexCoreInternal.also_builds


def test_before_the_plan_step_opus_is_offered_vmtk_and_netgen_and_never_a_row_it_cannot_build(tmp_path):
    from meshpipeline.engineer import catalog as CAT
    from meshpipeline.engineer.session import EngineerSession
    s = EngineerSession(tmp_path / "chat", purpose="cfd", routes={"bodyfit": _InsideChat()}, engineer=None,
                        checker=None)
    rows = {r["engine"]: r for r in s._t_look_engines({}, {})["engines"]}
    assert {"vmtk", "netgen"} <= set(rows) and "gmsh_cfd" not in rows and "snapgrid" not in rows
    assert "through a part only" in rows["vmtk"]["cells"]
    # wave 3 decision 5 (cfd R1): every engine with a route through a part is connected in the chat, as a typed
    # start builds it
    for engine in ("snappy", "cfmesh", "vmtk", "netgen"):
        assert rows[engine]["connected"] is True, engine
    # (re-audit #3 end_to_end D3: snapgrid, the ECXML thermal mesher, is no engine of the engineer's at all)
    assert "snapgrid" not in CAT.ENGINES


@pytest.mark.parametrize("engine", ["vmtk", "netgen", "snappy", "cfmesh"])
def test_before_the_plan_step_opus_settles_a_mesher_through_a_part_and_the_run_reads_it(engine, tmp_path, monkeypatch):
    from meshpipeline.engineer.session import EngineerSession
    s = EngineerSession(tmp_path / "chat", purpose="cfd", routes={"bodyfit": _InsideChat()}, engineer=None,
                        checker=None)
    got = s._t_set_engine({"engine": engine, "as_asked": True}, {})
    assert "refused" not in got and s.s["engine"] == engine and s.s["engine_as_asked"] is True
    s.save()
    job = CE.job_for({**INT, "engine": engine})
    assert job.route_name == engine and (isinstance(job, PC.PassageCfdJob) == (engine in PASSAGE_ROUTES))


@pytest.mark.parametrize("engine", ["vmtk", "netgen"])
def test_the_run_builds_a_passage_mesher_on_the_card_on_its_own_job(engine, tmp_path, monkeypatch):
    import meshpipeline.engines.cfd_engineer as mod
    got = CE.start_engine("internal_cfd", None, engine, "suggested_confirmed")
    assert got[0] == engine and "the mesher on your card" in got[1]
    seen: dict = {}

    async def _drive_with(ws, state, *, kind, **_k):
        seen["kind"] = kind
        return "done"

    monkeypatch.setattr(mod, "drive_with", _drive_with)
    assert asyncio.run(CE.drive(tmp_path, {**INT, "engine": got[0]}, job_id="j", publish=object(), run=None)) == "done"
    assert isinstance(seen["kind"], PC.PassageCfdJob) and seen["kind"].route_name == engine


def test_the_run_s_own_inside_route_builds_only_itself(tmp_path):
    route = CE.InternalCfdJob().route(tmp_path / "p.step", 1.0, ws=tmp_path, state=INT, job_id="j")
    assert route.also_builds == ()


def test_a_typed_vmtk_before_the_plan_step_leaves_the_part_opus_s():
    from types import SimpleNamespace

    from tests._geometry_support import source_ref, source_row

    from meshpipeline.application import engineer_chat as EC
    step = source_ref(owner_id="alice", filename="duct.step", source_id="22222222-2222-4222-8222-222222222223")
    s = SimpleNamespace(id="33333333-3333-4333-8333-333333333334", owner_id="alice", job_id=None,
                        purpose="internal_cfd", geometry_source=source_row(step), intake_patches=[],
                        dimensionality="", user_notes=[], request_txt=None,
                        messages=[{"role": "user", "content": "Internal CFD through this duct, use VMTK"}],
                        intake_gate={"mesh_engine": "vmtk", "engine_source": "user_direct"})
    assert EC.owns(s)


# ------------------------------------------------- the passage routes registered in engines/cfd_engineer.py
@pytest.mark.parametrize("engine", ["vmtk", "netgen"])
def test_a_typed_passage_mesher_through_a_part_starts_on_opus_with_that_mesher(engine):
    from meshpipeline.engines.registry import get_spec
    assert CE.start_engine("internal_cfd", None, engine, "user_direct") == (engine, CE.typed_line(engine))
    st = {**INT, "engine": engine}
    assert CE.driver_for(st) is CE.drive
    assert isinstance(CE.job_for(st), PC.PassageCfdJob) and CE.job_for(st).route_name == engine
    assert get_spec(engine).build_driver_for(st) is CE.drive
    # neither builds a far field: round a body it is no route of Opus's
    assert CE.route_name(engine, {"purpose": "external_cfd"}) is None


@pytest.mark.parametrize("name", ["netgen", "vmtk"])
def test_every_build_has_its_meshers_own_case_setup(tmp_path, name):
    # (lab, 22 Dec: a Netgen build had the staged fluid but no system/controlDict, so its converter to OpenFOAM stopped on
    # every part; a build's folder is new, and only the files of the run's own folder were copied into it)
    from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
    from meshpipeline.engineer.routes.vmtk_cfd import VmtkCfd
    from meshpipeline.engines.registry import get_spec
    base, case, own = tmp_path / "ws", tmp_path / "case", tmp_path / "own"
    for d in (base, case, own):
        d.mkdir()
    route = object.__new__({"netgen": NetgenCfd, "vmtk": VmtkCfd}[name])
    route.base = base
    (base / route.staged_record).write_text("{}")
    assert route._stage(case, {}) == ""
    get_spec(name).scaffold_workspace(own)
    assert {p.relative_to(own) for p in own.rglob("*")} <= {p.relative_to(case) for p in case.rglob("*")}
    assert name != "netgen" or (case / "system" / "controlDict").exists()
