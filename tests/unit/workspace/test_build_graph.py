# Responsibility: Verify the build graph (UI brief item 4, the pipeline canvas): the stages a build really ran, in
#   order, each from its own record - the mesher and its version, the sub-steps with their times on the one server
#   clock, inputs, checks with pass counts, outputs, log lines, pictures - the wires between them; a running build's
#   stage followed from the run's own events; nothing where no record holds it; a family's "N of M finished"; the
#   trace the run keeps (engineer/build_trace) and the mesher's timeline it is made from (contracts/mesh_progress); the
#   endpoints; and the fixture the console's later canvas is built against is the server's own output.
# Boundaries: pure functions over tests/unit/workspace/build_graph_records.py; the endpoints on the fake ledger with
#   the store, the event log and the job stood in for.
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from tests.unit.workspace import build_graph_records as R

from meshpipeline.application import build_graph as BG


def _by(g: dict) -> dict:
    return {n["id"]: n for n in g["nodes"]}


# ------------------------------------------------------------------------------------------------- one finished build
def test_a_finished_build_is_its_stages_in_the_order_they_ran():
    g = R.graph()
    assert [n["id"] for n in g["nodes"]] == ["cad", "check", "repair", "surface", "volume", "quality", "review",
                                             "fix:b2", "export"]
    assert g["live"] is False and g["seconds"] == 640.0 and "now" not in g
    by = _by(g)
    # the mesher and its own version, as the build recorded them (never a default)
    assert by["volume"]["tool"] == R.GMSH and by["cad"]["tool"] == {"name": "gmsh", "version": "4.15.2", "occ_version": "7.8.1"}
    assert by["check"]["tool"] == {"name": "clean check", "version": "clean-1"}
    # the mesher's own steps, split by what they are, with their times on one clock
    assert [s["key"] for s in by["surface"]["steps"]] == ["edges", "surface"]
    assert [s["key"] for s in by["volume"]["steps"]] == ["volume", "optimising", "curving", "writing"]
    vol = by["volume"]["steps"][0]
    assert vol == {"key": "volume", "label": "Filling the volume", "started_at": "2026-12-21T09:01:28+00:00",
                   "ended_at": "2026-12-21T09:03:21+00:00", "seconds": 113.0, "status": "done", "n": 398112,
                   "unit": "elements", "mesher_seconds": 112.4}
    assert by["surface"]["ended_at"] == by["volume"]["started_at"]
    # the commands as inputs of the stage they act on; a fix round's inputs are what it changed
    assert [i["id"] for i in by["surface"]["inputs"]] == ["C1", "C2"]
    assert [i["id"] for i in by["volume"]["inputs"]] == ["C3", "C6"]
    assert by["fix:b2"]["inputs"] == [
        {"key": "size", "id": "C7", "value": {"size_mm": 0.6, "where": {"faces": ["F12", "F13"]}}},
        {"key": "optimise", "id": "C5", "value": {"method": "netgen"}}]
    assert by["export"]["inputs"][0]["id"] == "C4" and by["export"]["build"] == "b2"


def test_checks_carry_their_pass_counts_and_the_delivered_build_the_parts_limits():
    by = _by(R.graph())
    q = {(c["name"], c["by"]): c for c in by["quality"]["checks"]}
    assert q[("0.8 mm on the bolt holes", "opus")]["passed"] == 1
    assert q[("every element's scaled Jacobian at least 0.1", "product")] | {} == {
        "name": "every element's scaled Jacobian at least 0.1", "value": 0.04, "by": "product", "result": "failed",
        "passed": 0, "of": 1}
    fix = {c["name"]: c for c in by["fix:b2"]["checks"]}
    assert fix["Worst shape"]["by"] == "limits" and fix["Worst shape"]["passed"] == 1
    assert fix["Product check"]["result"] == "passed"
    # the review: its summary, how many of Opus's lines it passed, and the decision after it
    assert by["review"]["review"]["passed"] == 1 and by["review"]["review"]["of"] == 2
    assert by["review"]["decision"]["action"] == "rebuild"
    assert by["review"]["log"] == [{"at": "2026-12-21T09:05:10+00:00",
                                    "text": "Rebuilding with a shape pass at the rib root"}]
    # pictures and bad spots with the build that was delivered
    assert by["fix:b2"]["pictures"] == [{"url": "/api/v1/parts/s/builds/3/compare/worst.png",
                                        "caption": "Rib root, coloured by shape"}]
    assert by["fix:b2"]["delivered"] is True and "pictures" not in by["quality"]
    worst = next(o for o in by["quality"]["outputs"] if o["key"] == "worst_elements")
    assert worst["value"][0]["at_mm"] == [41.2, 8.0, 12.5]


def test_the_check_and_a_skipped_repair_say_what_was_found():
    by = _by(R.graph())
    assert [(c["code"], c["severity"], c.get("count")) for c in by["check"]["checks"]] == [
        ("open_edges", "error", 2), ("loose_tolerance", "error", 1), ("small_edges", "warning", 6)]
    assert by["repair"] == {"id": "repair", "kind": "repair", "label": "Repair", "status": "skipped",
                            "skipped": {"why": "Repair not used; meshing your file as uploaded",
                                        "by": "request", "check_errors": 3}}


def test_the_wires_follow_the_nodes_that_are_there():
    edges = [(e["from"], e["out"], e["to"], e["in"], e.get("kind")) for e in R.graph()["edges"]]
    assert ("cad", "part", "surface", "part", None) in edges          # a skipped repair passes the part on
    assert ("review", "decision", "fix:b2", "commands", "loop") in edges
    assert ("fix:b2", "mesh", "export", "mesh", None) in edges          # the delivered build feeds the export
    assert not any(a == "repair" for a, *_ in edges)


def test_a_repair_that_ran_is_its_own_stage_with_its_steps():
    ev = [json.dumps({"type": "repair_progress", "ts": R.iso(s), "progress": {"stage": k, "text": t}})
          for s, k, t in ((2, "checking", "Checking 3 problems"), (9, "repairing", "Closing 2 open edges"),
                          (30, "done", "Repaired"))]
    repair = {"choice": "meshing", "ran": True, "engine": "v5", "outcome": "repaired", "seconds": 28.0,
              "problems": [{"type": "open_edges", "type_text": "Open edges", "status": "fixed"}],
              "max_change_mm": 0.02, "summary": "Two open edges were closed; the part is the same."}
    g = BG.graph_of(R.build_row(), trace=R.trace(), events=ev + R.events(), check=R.CHECK, repair=repair)
    rep = _by(g)["repair"]
    assert rep["status"] == "done" and rep["tool"] == {"name": "CAD repair", "version": "v5"}
    assert [s["key"] for s in rep["steps"]] == ["checking", "repairing", "done"]
    assert rep["steps"][0]["seconds"] == 7.0 and rep["checks"] == [{"name": "Open edges", "result": "fixed"}]
    edges = [(e["from"], e["to"]) for e in g["edges"]]
    assert ("repair", "surface") in edges and ("cad", "surface") not in edges


# ---------------------------------------------------------------------------------------------------------- live
def test_a_running_build_follows_the_runs_own_events():
    g = R.graph(done=False)
    assert g["live"] is True and g["now"] == "2026-12-21T09:15:00+00:00" and "ended_at" not in g
    by = _by(g)
    assert "export" not in by                                      # not run yet: no node
    fix = by["fix:2"]
    assert fix["status"] == "running" and "ended_at" not in fix and "checks" not in fix
    assert [(s["key"], s["status"]) for s in fix["steps"]] == [("edges", "done"), ("surface", "done"),
                                                                ("volume", "running")]
    assert fix["steps"][-1]["n"] == 260000 and "ended_at" not in fix["steps"][-1]


def _said(s, key, **n):
    """A step the run says after its mesh, as contracts/mesh_progress publishes it: the stage, then its line."""
    from meshpipeline.contracts.narration import STAGES
    kind, words = STAGES[key]
    return [json.dumps({"type": "mesh_stage", "ts": R.iso(s), "key": key, "label": key}),
            json.dumps({"type": "narrate", "ts": R.iso(s), "kind": kind, "text": words, **n})]


def test_what_is_done_with_a_finished_mesh_is_the_export_running():
    """Live, 22 Dec: a finished mesh of 2 M elements was silent for four minutes - nothing on the page moved while its
    files were written and packed."""
    ev = [json.dumps({"type": "meshing", "ts": R.iso(0)}), *_said(1, "writing"),
          json.dumps({"type": "meshed", "ts": R.iso(9), "cells": 2019752}),
          *_said(60, "writing"), *_said(70, "view"), *_said(80, "packing", n=0, of=7, unit="files"),
          json.dumps({"type": "narrate", "ts": R.iso(84), "kind": "export", "text": "Packing your downloads",
                      "n": 5, "of": 7, "unit": "files"})]
    by = _by(BG.graph_of({"number": 1, "status": "building"}, events=ev))
    out = by["export"]
    assert out["status"] == "running" and "outputs" not in out and out["started_at"] == BG._iso(R.iso(60))
    assert [(s["label"], s["status"], s.get("seconds")) for s in out["steps"]] == [
        ("Writing the solver files", "done", 10.0), ("Making the 3D view", "done", 10.0),
        ("Packing your downloads", "running", None)]
    assert (out["steps"][-1]["n"], out["steps"][-1]["of"], out["steps"][-1]["unit"]) == (5, 7, "files")
    # the same step inside a mesher's run is the mesher's
    assert [s["key"] for s in by["volume"]["steps"]] == ["writing"]
    # another build after it: that mesh is not the one the user gets
    again = [*ev, json.dumps({"type": "meshing", "ts": R.iso(90)})]
    assert "export" not in _by(BG.graph_of({"number": 1, "status": "building"}, events=again))
    # and once it is delivered the files are the step's, with the time it took
    done = _by(BG.graph_of({"number": 1, "status": "passed", "ended_at": R.iso(90)}, events=ev,
                           outputs=[{"kind": "mesh", "label": "Mesh", "bytes": 4}]))["export"]
    assert done["status"] == "done" and done["seconds"] == 30.0 and done["outputs"][0]["label"] == "Mesh"


def test_events_alone_give_the_running_builds_steps():
    g = BG.graph_of({"number": 2, "status": "building"}, events=R.events(False)[:8])
    by = _by(g)
    assert list(by) == ["surface", "volume"]
    assert by["surface"]["status"] == "done" and by["volume"]["status"] == "running"
    assert by["volume"]["steps"][0]["n"] == 210000
    assert "tool" not in by["volume"]                              # the log does not say the version: not guessed


# ------------------------------------------------------------------------------------------------------- absent data
def test_no_records_no_nodes():
    assert BG.graph_of({"number": 2, "status": "building"}) == {"build": 2, "status": "building", "live": True,
                                                               "nodes": [], "edges": []}


def test_an_older_build_with_only_the_ledgers_steps_guesses_nothing():
    steps = [{"name": "Getting the machine ready", "seconds": 4, "reused": False},
             {"name": "Filling the volume", "seconds": 40, "reused": True}]
    failed = _by(BG.graph_of({"number": 1, "status": "not_delivered", "steps": steps}))
    assert set(failed) == {"surface", "volume"}
    assert all("status" not in n and "tool" not in n and "started_at" not in n for n in failed.values())
    assert failed["volume"]["steps"] == [{"key": "volume", "label": "Filling the volume", "status": "done",
                                          "seconds": 40.0, "reused": True}]
    ok = _by(BG.graph_of({"number": 1, "status": "passed", "steps": steps}))
    assert ok["surface"]["status"] == "done" and "quality" not in ok      # no check was recorded: none shown


def test_every_node_field_is_a_known_one_and_never_empty():
    for g in (R.graph(), R.graph(False)):
        for n in g["nodes"]:
            assert set(n) <= set(BG.NODE_FIELDS), n
            assert all(v not in (None, "", [], {}) for v in n.values()), n


# ------------------------------------------------------------------------------------------------- family / study
def test_a_family_says_how_many_of_its_meshes_finished_each_stage():
    done, running = R.graph(), R.graph(False)
    rows = [({"number": 3, "status": "passed", "slot": 0, "slot_name": "coarse", "try": 1}, done),
            ({"number": 4, "status": "building", "slot": 1, "slot_name": "medium", "try": 1}, running),
            ({"number": 2, "status": "not_delivered", "slot": 1, "slot_name": "medium", "try": 0}, done)]
    f = BG.family_of({"id": "st_9", "kind": "family", "budget": {"builds": 3}}, rows)
    by = {n["id"]: n for n in f["nodes"]}
    assert f["of"] == 3 and [r["number"] for r in f["runs"]] == [3, 4]     # the newest try per mesh
    assert f["runs"][1]["at"] == "fix:2"
    assert by["surface"]["finished"] == {"n": 2, "of": 3}
    assert by["fix"]["finished"] == {"n": 1, "of": 3} and by["fix"]["running"] == 1
    assert by["export"]["finished"] == {"n": 1, "of": 3}
    lines = {c["name"]: c for c in by["quality"]["checks"]}
    assert lines["0.8 mm on the bolt holes"] == {"name": "0.8 mm on the bolt holes", "passed": 2, "of": 2,
                                                 "by": "opus"}
    floor = [c for c in by["quality"]["checks"] if c["name"].startswith("every element")]
    assert sorted((c["by"], c["passed"], c["of"]) for c in floor) == [("opus", 0, 2), ("product", 0, 2)]
    assert by["volume"]["tool"] == R.GMSH
    without = BG.family_of({"id": "st_9", "kind": "study"}, rows[:1])
    assert without["of"] == 1                          # no budget on record: the meshes it has


# ------------------------------------------------------------------------------------------- what the run records
def test_the_trace_is_the_runs_record_build_by_build():
    from meshpipeline.engineer.build_trace import cad_of, trace_of
    s = {"builds": {"b1": {**R._b1(), "measured": {"L1": 0.79, "floor": 0.04}, "verdicts": {"L1": True, "floor": False},
                           "numbers": R._b1()["numbers"], "error": ""},
                    "b0": {"ok": True, "engine": "gmsh"}}, "delivered": "b1"}
    t = {"builds": ["b1"], "lines": [{"id": "L1", "says": "0.8 mm on the bolt holes"},
                                      {"id": "floor", "says": "every element's scaled Jacobian at least 0.1"},
                                      {"id": "L9", "says": "never measured"}],
         "checks": [{"build": "b1", "summary": "ok", "broken": False, "at": 1.0, "verdicts": {"L1": True}}],
         "decisions": [{"action": "deliver", "after": "b1", "why": "met", "seconds": 4, "at": 2.0}],
         "best": "b1", "delivered": "b1"}
    scene = {"parts": [{}], "faces": [{}] * 3, "edges": [{}] * 5, "box_mm": [0, 0, 0, 1, 1, 1], "diag_mm": 1.7,
             "loaded": {"unit_to_mm": 1.0, "reader": {"name": "gmsh", "version": "4.15.2"}}}
    tr = trace_of(s, t, job_id="j1", scene=scene, done=True)
    assert [b["id"] for b in tr["builds"]] == ["b1"]             # only this run's builds
    b = tr["builds"][0]
    assert b["tool"] == R.GMSH and b["steps"][0]["key"] == "edges" and "error" not in b
    assert [c["id"] for c in b["checklist"]] == ["L1", "floor"]   # a line never measured is left out
    assert b["checklist"][1] == {"id": "floor", "says": "every element's scaled Jacobian at least 0.1",
                                 "measured": 0.04, "passed": False}
    assert b["review"] == {"summary": "ok", "broken": False, "at": 1.0}
    assert tr["decisions"] == [{"action": "deliver", "why": "met", "after": "b1", "at": 2.0}]
    assert tr["delivered"] == "b1" and tr["cad"]["faces"] == 3 and tr["cad"]["reader"]["version"] == "4.15.2"
    assert cad_of(None) == {} and "cad" not in trace_of({}, {}, job_id="j")
    # a run that chose no mesh says none: the one an earlier run delivered is not this run's
    assert "delivered" not in trace_of(s, {"builds": ["b1"]}, job_id="j2", done=True)


def test_keep_writes_beside_the_record_and_to_the_store(tmp_path):
    from meshpipeline.engineer import build_trace as BT
    put = []
    store = SimpleNamespace(upload_file=lambda **kw: put.append((kw["object_key"],
                                                                 json.loads(kw["local_path"].read_text()))))
    session = SimpleNamespace(job_id="j7", dir=tmp_path, s={"builds": {"b1": {"ok": False, "error": "x" * 900}}},
                              t={"builds": ["b1"]})
    assert BT.keep(session, store=store) is True
    assert put[0][0] == "jobs/j7/build_trace.json" and len(put[0][1]["builds"][0]["error"]) == BT.TEXT_MAX
    assert json.loads((tmp_path / BT.TRACE_FILE).read_text())["job_id"] == "j7"
    assert BT.keep(SimpleNamespace(job_id="", dir=tmp_path, s={}, t={}), store=store) is False
    broken = SimpleNamespace(upload_file=lambda **kw: (_ for _ in ()).throw(OSError("down")))
    assert BT.keep(session, store=broken) is False                    # never raises


def test_the_timeline_keeps_each_stage_the_mesher_said_with_its_times():
    from meshpipeline.contracts import mesh_progress as MP
    clock = iter([10.0, 12.0, 12.5, 20.0, 21.0, 30.0])
    tl = MP.Timeline(clock=lambda: next(clock))
    tl.record({"key": "edges", "label": "edges"})                       # 10
    tl.record({"key": "surface", "label": "surface"})                   # 12
    tl.record({"beat": True})                                           # (a heartbeat is no step)
    tl.record({"key": "surface", "label": "surface", "words": "stalled"})   # 12.5: the same stage, not a new one
    tl.record({"key": "volume", "label": "volume", "n": 100, "unit": "elements"})   # 20
    tl.record({"key": "volume", "label": "volume", "n": 900})           # 21: the count moves
    tl.record({"key": "surface", "label": "surface", "mesher_s": 7.5})  # gmsh's own time for its 2D: no new step
    assert tl.close() == [{"key": "edges", "start": 10.0, "end": 12.0}, {"key": "surface", "start": 12.0, "end": 20.0, "mesher_s": 7.5},
                          {"key": "volume", "start": 20.0, "n": 900, "unit": "elements", "end": 30.0}]


def test_relayed_records_the_timeline_with_or_without_a_publisher():
    from meshpipeline.contracts import mesh_progress as MP

    async def run() -> list:
        tl = MP.Timeline()
        with MP.relayed(None, "/w/generation_1/attempt_1", 1, timeline=tl):
            await asyncio.to_thread(MP.report, {"key": "edges", "label": "edges"})
        return tl.close()
    got = asyncio.run(run())
    assert [r["key"] for r in got] == ["edges"] and got[0]["end"] >= got[0]["start"]


def test_the_build_reads_gmshs_own_version_and_algorithms():
    from meshpipeline.engineer.routes.gmsh_fea import tool_of
    nums = {"Mesh.Algorithm": 6, "Mesh.Algorithm3D": 10}
    gmsh = SimpleNamespace(__version__="4.15.2", option=SimpleNamespace(getNumber=lambda k: nums[k]))
    assert tool_of(gmsh) == {"name": "gmsh", "version": "4.15.2", "surface_algorithm": "Frontal-Delaunay",
                             "volume_algorithm": "HXT"}
    assert tool_of(gmsh, settings=False) == {"name": "gmsh", "version": "4.15.2"}
    assert tool_of(SimpleNamespace(option=None)) == {"name": "gmsh"}           # not answered: not said


def test_a_build_result_carries_its_tool_steps_and_times():
    from meshpipeline.engineer.routes.base import BuildResult
    r = BuildResult.from_dict({"build_id": "b1", "ok": True, "seconds": 1.0, "tool": {"name": "gmsh"},
                               "steps": [{"key": "edges"}], "started_at": 1.0, "ended_at": 2.0})
    assert r.to_dict()["tool"] == {"name": "gmsh"} and r.to_dict()["steps"] == [{"key": "edges"}]
    assert BuildResult.from_dict(r.to_dict()) == r


# ---------------------------------------------------------------------------------------------------- the fixture
def test_the_fixture_is_what_the_server_makes():
    """tests/fixtures/workspace/build_graph.json (and the ?mock=1 page's copy) is graph_of over the records, word for
    word: run `python -m tests.unit.workspace.build_graph_records` to write it again after a change."""
    for made, fixture, mock in ((R.graph(), R.FIXTURE, R.MOCK), (R.study_graph(), R.STUDY_FIXTURE, R.STUDY_MOCK),
                                (R.cfd_graph(), R.CFD_FIXTURE, R.CFD_MOCK),
                                (R.graph(done=False), R.LIVE_FIXTURE, R.LIVE_MOCK)):
        want = json.loads(fixture.read_text(encoding="utf-8"))
        assert made == want, fixture.name
        assert json.loads(mock.read_text(encoding="utf-8")) == want, mock.name


# --------------------------------------------------------------------------------------------------- the endpoints
SID = str(uuid.UUID(int=91))


@pytest.fixture
def client(fake_ledger, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from meshpipeline.api.security import owner_dep
    from meshpipeline.api.v1.workspace import builds as B
    from meshpipeline.api.v1.workspace import studies as S
    from meshpipeline.api.v1.workspace.deps import Part, part_session

    app = FastAPI()
    app.include_router(B.router, prefix="/api/v1")
    app.include_router(S.router, prefix="/api/v1")

    async def mine(sid: uuid.UUID) -> Part:
        return Part(session_id=sid, session=None, owner_id="u1", organization_id="")
    app.dependency_overrides[part_session] = mine
    app.dependency_overrides[owner_dep] = lambda: "u1"
    read: list = []
    monkeypatch.setattr(BG, "read_trace", lambda job, **kw: read.append(job) or R.trace())

    async def events(job):
        return R.events()
    monkeypatch.setattr(BG, "aevents", events)
    monkeypatch.setattr(BG, "read_check", lambda sid: R.CHECK)

    async def job(part, build, links=True):
        return R.REPAIR_OFF, R.OUTPUTS if links else [{k: v for k, v in o.items() if k != "url"}
                                                      for o in R.OUTPUTS], {"viewer_section"}
    monkeypatch.setattr(B, "_job_records", job)
    monkeypatch.setattr(B, "_stored_check_views", lambda sid: {"cad_skin"})
    c = TestClient(app)
    c.read = read
    return c


def test_the_build_graph_endpoint(client, fake_ledger):
    from meshpipeline.application import build_ledger as BL
    n = BL.reserve_build(SID, parent=None, study_id=None, round=None, started_by="user", worker_mode=None,
                         engine="gmsh")
    fake_ledger.attach_job(SID, n, "4f1c0e2a-0000-4000-8000-000000000003")
    BL.finish_build(SID, n, status="passed", facts={"cells": 412000}, steps=[], summary="Passed.")
    got = client.get(f"/api/v1/parts/{SID}/builds/{n}/graph")
    assert got.status_code == 200, got.text
    g = got.json()
    assert [x["id"] for x in g["nodes"]][:4] == ["cad", "check", "repair", "surface"] and g["build"] == n
    assert client.read == ["4f1c0e2a-0000-4000-8000-000000000003"]
    by = {x["id"]: x for x in g["nodes"]}
    assert by["cad"]["views"] == [{"kind": "cad_skin", "url": f"/api/v1/geometry/{SID}/check/skin"}]
    # (the job stored a section and delivered a mesh: the delivered build's nodes show them; the files have links)
    assert {v["kind"] for v in by["fix:b2"]["views"]} == {"surface_mesh", "section", "quality_colours"}
    assert all(f.get("url") for f in by["export"]["detail"]["files"])
    assert client.get(f"/api/v1/parts/{SID}/builds/9/graph").status_code == 404


def test_the_study_graph_endpoint(client, fake_ledger, monkeypatch):
    from meshpipeline.application import build_ledger as BL
    from meshpipeline.application import study_service as SS
    for _ in range(2):
        BL.reserve_build(SID, parent=None, study_id="st_5", round=1, started_by="opus", worker_mode="fix",
                         engine="gmsh")
    monkeypatch.setattr(SS, "study_record", lambda sid: {"session_id": SID})
    monkeypatch.setattr(SS, "get_study", lambda sid: {"id": "st_5"})
    monkeypatch.setattr(SS, "dump", lambda st: {"id": "st_5", "kind": "study", "budget": {"builds": 4}})
    got = client.get(f"/api/v1/parts/{SID}/studies/st_5/graph")
    assert got.status_code == 200, got.text
    f = got.json()
    assert f["of"] == 4 and [r["number"] for r in f["runs"]] == [1, 2]
    assert {n["id"]: n["finished"] for n in f["nodes"]}["cad"] == {"n": 2, "of": 4}
    monkeypatch.setattr(SS, "study_record", lambda sid: {"session_id": "someone-else"})
    assert client.get(f"/api/v1/parts/{SID}/studies/st_5/graph").status_code == 404


def test_a_finished_build_with_only_its_log_takes_the_logs_word():
    ev = R.events()
    g = _by(BG.graph_of({"number": 3, "status": "passed"}, events=ev))
    assert g["volume"]["status"] == "done" and g["fix:2"]["status"] == "done"
    assert {o["key"]: o["value"] for o in g["fix:2"]["outputs"]}["elements"] == 412377
    lost = _by(BG.graph_of({"number": 3, "status": "not_delivered"}, events=R.events(False)))
    assert "status" not in lost["fix:2"]                       # the log never closed it: no status, never a guess
    # a complete trace is the whole run: a mesher run past it in the log (an earlier attempt's) is not a build
    one = {**R.trace(), "builds": R.trace()["builds"][:1], "delivered": "b1"}
    assert "fix:2" not in _by(BG.graph_of(R.build_row(), trace=one, events=ev))


def test_a_failed_build_says_its_error_on_the_mesher_node():
    tr = {**R.trace(), "builds": [{"id": "b1", "ok": False, "error": "gmsh made no volume elements",
                                   "started_at": R.at(40), "ended_at": R.at(60)}],
          "decisions": [{"action": "deliver", "after": "b1", "why": "nothing better", "at": R.at(70)}]}
    by = _by(BG.graph_of(R.build_row(), trace=tr))
    assert by["volume"]["status"] == "failed" and by["volume"]["log"][-1] == {"text": "gmsh made no volume elements"}
    assert "quality" not in by and "log" not in by["review"]
