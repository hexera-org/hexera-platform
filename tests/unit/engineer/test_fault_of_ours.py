# Responsibility: Verify that a fault of ours never counts against Opus's settings, on every flow mesher: a mesh machine that did not
#   run a case lets the same commands run again, and a mesh whose measuring stopped stands - the same commands measure it and
#   build nothing (engineer/routes/stands).
# Boundaries: the routes' and the session's own code runs; the case's planning, the mesh machine and the measuring child are stood
#   in, so no mesher runs.
# Collaborates with: meshpipeline.engineer.session, engineer/routes (hexcore, foam_cfd, passage_cfd), tests/unit/engineer/recorded.py.
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from tests.unit.engineer.flow_routes import flow_routes
from tests.unit.engineer.recorded import Recorded, checker_passes, decide, derived, reply, session

from meshpipeline.application.native_submission import OPERATION_LENGTH, attempt_scoped_operation
from meshpipeline.contracts import last_words as LW
from meshpipeline.contracts.mesh_execution import MACHINE_LOST_KEY, RC_INFRASTRUCTURE, note_native_pass
from meshpipeline.contracts.narration import stage_words
from meshpipeline.engineer.routes import base as B
from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engineer.routes import stands
from meshpipeline.engineer.session import EngineerSession

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")
DOWN = "the VM went away"
DIED = ("Traceback (most recent call last):\n  File \"/app/src/meshpipeline/engines/made_up.py\", line 41, in read\n"
        "KeyError: 'domain_min'\n")
ROUTES = flow_routes()


class Machine:
    """The mesh machine and the measuring child, each told how to end: a mesh is made only when it runs."""

    def __init__(self, route, monkeypatch):
        self.polymesh = getattr(route, "polymesh", lambda case: case / "constant" / "polyMesh")
        self.runs, self.measures, self.down, self.measure_dies = 0, 0, None, False
        self.jobs: list[str] = []
        monkeypatch.setattr(HC, "run_case", self.run)
        monkeypatch.setattr(B, "run_child", self.child)
        monkeypatch.setattr(HC, "run_child", self.child)

    def run(self, case, pass_no=1, **_k):
        self.runs += 1
        note_native_pass(case, pass_no)
        self.jobs.append(attempt_scoped_operation(case))
        if isinstance(self.down, BaseException):
            raise self.down
        if isinstance(self.down, dict):
            return self.down
        if self.down:
            return {"rc": RC_INFRASTRUCTURE, "timed_out": False, "log_tail": f"[VM]\n{self.down}"}
        case = Path(case)
        pm = self.polymesh(case)
        pm.mkdir(parents=True, exist_ok=True)
        (pm / "owner").write_text(str(self.runs))
        (case / "mesh_quality.json").write_text("{}")
        return {"rc": 0, "log_tail": ""}

    def child(self, module, args, **_k):
        if args[0] != "measure":
            return 0, 0.0, ""
        self.measures += 1
        if self.measure_dies:
            return -9, 0.1, "killed"
        out = Path(json.loads(Path(args[1]).read_text())["out"])
        res = json.loads((out / "result.json").read_text()) if (out / "result.json").is_file() else {}
        (out / "result.json").write_text(json.dumps({**res, "ok": True, "error": "", "elements": 7}))
        return 0, 0.1, ""


@pytest.fixture(params=list(ROUTES))
def route(request, tmp_path, monkeypatch):
    """A flow route of the registry whose case is planned at once."""
    from meshpipeline.engines import registry
    cls = ROUTES[request.param]
    r = cls(tmp_path / "part.step")
    monkeypatch.setattr(registry, "get_spec", lambda name: type("S", (), {"scaffold_workspace": lambda self, c: None})())
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"parts": [], "faces": []}))
    if hasattr(r, "staged_record"):
        monkeypatch.setattr(cls, "_stage", lambda self, case, job: "")
        monkeypatch.setattr(cls, "plan", lambda self, *a: "")
    elif hasattr(r, "_configure"):
        monkeypatch.setattr(cls, "_configure", lambda self, *a: ({"success": True}, {"engine": self.name}))
    else:
        monkeypatch.setattr(cls, "_job", lambda self, run_dir, out, controls: {
            "out": str(out), "scene": str(run_dir / "scene" / "scene.json"), "controls": list(controls)})
        monkeypatch.setattr(cls, "_settle", lambda self, job: None)

        def planned(self, out, job):
            (out / "case").mkdir(parents=True, exist_ok=True)
            (out / "result.json").write_text(json.dumps({"planned": True}))
            return True
        monkeypatch.setattr(cls, "_planned", planned)
    return r


def _session_of(run, route):
    """As much of Opus's session as writes a build's stop."""
    me = EngineerSession.__new__(EngineerSession)
    me.dir, me.routes, me.s = run, {route.name: route}, {"engine": route.name, "controls": [], "builds": {}}
    return me


def _build(route, run, bid, controls):
    """The route's own build under whatever finds the fluid first (that has its own tests)."""
    if hasattr(route, "_built"):
        return route._built(run, bid, controls)
    from meshpipeline.engineer.routes import foam_cfd as FC
    if isinstance(route, FC._Inside):
        return super(FC._Inside, route).build(run, bid, controls)
    return route.build(run, bid, controls)


SIZE = {"id": "C1", "op": "exports", "formats": []}


@pytest.mark.parametrize("down", [RuntimeError(DOWN), DOWN], ids=["raises", "says so"])
def test_a_machine_that_did_not_run_is_our_fault_and_no_stop_of_the_mesher(route, tmp_path, monkeypatch, down):
    m = Machine(route, monkeypatch)
    m.down = down
    got = _build(route, tmp_path, "b1", [SIZE])
    assert not got.ok and got.ours and DOWN in got.error and stands.OURS in got.error
    assert not (tmp_path / "builds" / "b1" / "spot.json").exists()
    m.down = None
    again = _build(route, tmp_path, "b2", [SIZE])
    assert m.runs == 2 and not again.ours


def test_only_a_lost_machine_invites_the_same_commands_again(route, tmp_path, monkeypatch):
    m = Machine(route, monkeypatch)
    for bid, more, again in (("b1", {MACHINE_LOST_KEY: True}, True), ("b2", {}, False)):
        m.down = {"rc": RC_INFRASTRUCTURE, "timed_out": False, "log_tail": DOWN, **more}
        got = _build(route, tmp_path, bid, [SIZE])
        assert got.ours and stands.OURS in got.error and (stands.LOST in got.error) == again


def test_a_meshing_program_that_died_is_a_stop_with_its_last_words(route, tmp_path, monkeypatch):
    m = Machine(route, monkeypatch)
    m.down = LW.result(LW.said(DIED, step="cells"))
    got = _build(route, tmp_path, "b1", [SIZE])
    first = got.error.splitlines()[0]
    assert not got.ok and not got.ours and "KeyError: 'domain_min'" in first and "engines/made_up.py:41 in read" in first
    assert stage_words("cells")[1] in first and "Traceback" in got.error
    assert stands.LOST not in got.error and stands.OURS not in got.error
    out = tmp_path / "builds" / "b1"
    assert LW.of_build(out)["step"] == "cells"
    # the stop Opus reads is that, and marked for the user's row
    me = _session_of(tmp_path, route)
    me._reaches_opus(route, "b1", got, [SIZE])
    stop = json.loads((out / "spot.json").read_text())
    assert stop["broke_off"] is True and "KeyError: 'domain_min'" in stop["why"]


def test_no_mesh_job_has_the_name_of_an_earlier_one(route, tmp_path, monkeypatch):
    m = Machine(route, monkeypatch)
    for attempt in ("attempt_1", "attempt_2"):          # (each attempt's builds are numbered from b1 again)
        run = tmp_path / "generation_1" / attempt / "engineer"
        (run / "scene").mkdir(parents=True)
        (run / "scene" / "scene.json").write_text(json.dumps({"parts": [], "faces": []}))
        for n in (1, 2):
            _build(route, run, f"b{n}", [{**SIZE, "formats": [attempt, n]}])
    assert m.runs == 4 and len(set(m.jobs)) == 4, m.jobs


def test_a_mesh_job_s_name_fits_the_claims_table(tmp_path, monkeypatch):
    from meshpipeline.contracts import mesh_machine
    from meshpipeline.persistence.models import Base
    held = [c.type.length for t in Base.metadata.tables.values() for c in t.columns if c.name == "semantic_operation"]
    assert held and min(held) >= OPERATION_LENGTH
    case = tmp_path / "attempt_12" / "engineer" / "builds" / "b1" / "case"
    case.mkdir(parents=True)
    names = set()
    for p in (500_001, 500_002):
        for machine in ("c3d-highmem-360-lssd", "c3d-highmem-360-metal"):
            monkeypatch.setattr(mesh_machine, "read", lambda ws, machine=machine: {"where": "gce", "machine": machine})
            note_native_pass(case, p)
            names.add(attempt_scoped_operation(case))
    assert len(names) == 4 and max(map(len, names)) <= OPERATION_LENGTH


def test_a_mesh_whose_measuring_stopped_is_measured_again_and_never_built_again(route, tmp_path, monkeypatch):
    m = Machine(route, monkeypatch)
    m.measure_dies = True
    got = _build(route, tmp_path, "b1", [SIZE])
    assert not got.ok and got.ours and "could not be measured" in got.error and m.runs == 1
    # (its rows go under the ids the commands have now, whatever Opus says beside them)
    m.measure_dies = False
    res = tmp_path / "builds" / "b1" / "result.json"
    res.write_text(json.dumps({**json.loads(res.read_text()), "applied": [{"id": "C1", "op": "exports", "done": True}]}))
    again = _build(route, tmp_path, "b2", [{**SIZE, "id": "C9", "note": "the same again"}])
    assert m.runs == 1 and m.measures == 2 and again.elements == 7 and not again.ours
    assert [r["id"] for r in again.applied] == ["C9"]
    assert not (tmp_path / "builds" / "b2" / stands.FILE).exists()
    # other commands are another mesh
    _build(route, tmp_path, "b3", [{**SIZE, "formats": ["stl"]}])
    assert m.runs == 2


@gmsh_needed
@pytest.mark.parametrize(("kind", "times"), [("lost", 3), ("ours", 2), ("died", 1)])
def test_the_same_commands_run_again_only_while_nothing_says_they_would_end_the_same(tmp_path, kind, times):
    """A lost machine says nothing about them; any other fault of ours is no accident once it came back with the same words; a
    program that died on them dies on them again."""
    from tests.unit.engineer import synthetic_parts as SP
    cad = SP.two_blocks(tmp_path)
    line = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
            "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 10}
    size = ("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("asked 6 mm")}})
    plan = ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [line]})
    again = reply(decide("rebuild", "once more"), ("build", {}))
    eng = Recorded([reply(size, plan, ("build", {})), again, again],
                   when_empty=reply(decide("deliver", "it failed"), ("report", {"message": "No mesh was made."})))
    s = session(tmp_path, cad, eng, checker_passes())
    ran: list[str] = []
    words = LW.words(LW.said(DIED, step="cells")) if kind == "died" else stands.not_run(DOWN, lost=kind == "lost")

    def down(run_dir, build_id, controls, **_kw):
        ran.append(build_id)
        return B.BuildResult(build_id=build_id, ok=False, seconds=0.1, engine="gmsh", error=words, ours=kind != "died")
    s.routes["gmsh"].build = down
    asyncio.run(s.turn("blocks about 6 mm"))
    assert ran == ["b1", "b2", "b3"][:times]
    heard = json.dumps(s.s["messages"], default=str)
    refused = [m["content"] for m in s.s["messages"] if m.get("role") == "tool" and "Building them again fails the same way" in str(m["content"])]
    assert bool(refused) == (kind != "lost")
    assert all(("KeyError: 'domain_min'" if kind == "died" else DOWN) in said for said in refused)
    assert ("count as tried now" in heard) == (kind == "ours")
