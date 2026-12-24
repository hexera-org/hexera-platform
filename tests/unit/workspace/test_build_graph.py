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
    # (Opus's review of the first mesh, the fix it led to, and its last word on the mesh that is handed over; no repair was
    # chosen, so no check of the CAD and no repair)
    assert [n["id"] for n in g["nodes"]] == ["cad", "surface", "volume", "quality", "review", "fix:b2", "review:last", "export"]
    assert g["live"] is False and g["seconds"] == 640.0 and "now" not in g
    by = _by(g)
    # the mesher and its own version, as the build recorded them (never a default)
    assert by["volume"]["tool"] == R.GMSH and by["cad"]["tool"] == {"name": "gmsh", "version": "4.15.2", "occ_version": "7.8.1"}
    # the mesher's own steps, split by what they are, with their times on one clock
    assert [s["key"] for s in by["surface"]["steps"]] == ["edges", "surface"]
    assert [s["key"] for s in by["volume"]["steps"]] == ["volume", "optimising", "curving", "writing"]
    vol = by["volume"]["steps"][0]
    assert vol == {"key": "volume", "label": "Filling the volume", "started_at": "2026-12-21T09:01:28+00:00",
                   "ended_at": "2026-12-21T09:03:21+00:00", "seconds": 113.0, "status": "done", "n": 398112,
                   "unit": "elements", "mesher_seconds": 112.4}
    assert by["surface"]["ended_at"] == by["volume"]["started_at"]
    # the commands of the mesh handed over, as inputs of the stage they act on; a fix round's inputs are what it changed
    assert [i["id"] for i in by["surface"]["inputs"]] == ["C1", "C7"]
    assert [i["id"] for i in by["volume"]["inputs"]] == ["C3", "C6", "C5"]
    assert by["fix:b2"]["inputs"] == [
        {"key": "size", "id": "C7", "value": {"size_mm": 0.6, "where": {"faces": ["F12", "F13"]}}},
        {"key": "optimise", "id": "C5", "value": {"method": "netgen"}}]
    assert by["export"]["inputs"][0]["id"] == "C4" and by["export"]["build"] == "b2"


def test_checks_carry_their_pass_counts_and_the_delivered_build_the_parts_limits():
    by = _by(R.graph())
    # Quality speaks of the mesh handed over, and says which one that is
    fix = {c["name"]: c for c in by["fix:b2"]["checks"]}
    assert by["quality"]["checks"] == by["fix:b2"]["checks"] and by["quality"]["mesh"] == "Fix 1"
    assert fix["0.8 mm on the bolt holes"]["passed"] == 1
    assert fix["Worst shape"]["by"] == "limits" and fix["Worst shape"]["passed"] == 1
    assert fix["Product check"]["result"] == "passed"
    # while that fix was still at work, it was the first mesh's: what it missed, by whose check
    q = {(c["name"], c["by"]): c for c in _by(R.graph(False))["quality"]["checks"]}
    assert q[("0.8 mm on the bolt holes", "opus")]["passed"] == 1
    assert q[("every element's scaled Jacobian at least 0.1", "product")] | {} == {
        "name": "every element's scaled Jacobian at least 0.1", "value": 0.04, "by": "product", "result": "failed",
        "passed": 0, "of": 1}
    # the review: its summary, how many of Opus's lines it passed, and the decision after it
    assert by["review"]["review"]["passed"] == 1 and by["review"]["review"]["of"] == 2
    assert by["review"]["decision"]["action"] == "rebuild"
    assert by["review"]["log"] == [{"at": "2026-12-21T09:05:10+00:00",
                                    "text": "Rebuilding with a shape pass at the rib root"}]
    # pictures and bad spots with the build that was delivered
    assert by["fix:b2"]["pictures"] == [{"url": R.WORST,
                                        "caption": "Rib root, coloured by shape"}]
    assert by["fix:b2"]["delivered"] is True and by["quality"]["pictures"] == by["fix:b2"]["pictures"]
    worst = next(o for o in _by(R.graph(False))["quality"]["outputs"] if o["key"] == "worst_elements")
    assert worst["value"][0]["at_mm"] == [41.2, 8.0, 12.5]


def _checked(shape, tmp_path, **facts) -> dict:
    """The graph over the product's own clean check of this shape, as a run that asked for a repair has it."""
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    from meshpipeline.cad.validity import check_cad_file
    p = tmp_path / "part.step"
    w = STEPControl_Writer()
    w.Transfer(shape, STEPControl_StepModelType.STEPControl_AsIs)
    w.Write(str(p))
    v = check_cad_file(p).as_dict()
    return _by(_mended({"facts": {"source_format": "step", "validity": v, **facts}})) | {"v": v}


def _mended(check: dict, trace: dict | None = None) -> dict:
    """The same build, of a user who asked for the repair before it."""
    return BG.graph_of(R.build_row(), trace=trace or R.trace(), events=R.events(), check=check, repair=R.REPAIR_ON)


def _plate():
    """100 x 40 mm, flat, two holes: a 2D section as CAD draws it."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt
    up, face = gp_Dir(0, 0, 1), BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 100, 0, 40).Face()
    for x in (30, 70):
        face = BRepAlgoAPI_Cut(face, BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 20, -5), up), 6, 10).Shape()).Shape()
    return face


def _angle():
    """Two walls that meet at an edge, drawn as surfaces: a thin part with no solid."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec
    a, b, c = gp_Pnt(0, 0, 0), gp_Pnt(10, 0, 0), gp_Pnt(10, 8, 0)
    wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(a, b).Edge(), BRepBuilderAPI_MakeEdge(b, c).Edge()).Wire()
    return BRepPrimAPI_MakePrism(wire, gp_Vec(0, 0, 20)).Shape()


@pytest.mark.parametrize(("shape", "codes", "said"), [
    (_plate, {"flat", "open_shell"}, "The part is read as a flat section: 1 face, 6 edges, 2 holes."),
    (_angle, {"open_shell"}, "The part is read as a surface, not a solid: 2 faces, 7 edges, 1 open outline."),
])
def test_a_part_read_as_a_surface_is_told_as_one_and_its_open_edges_are_no_fault(tmp_path, shape, codes, said):
    by = _checked(shape(), tmp_path, solids=0)
    assert {r["code"] for r in by["v"]["reasons"]} == codes and "sheet" not in by["v"]["summary"]
    chk = by["check"]
    assert chk["log"] == [{"text": said}]
    assert not chk.get("checks") and {"key": "clean", "value": True} in chk["outputs"]
    assert chk["detail"]["clean"] is True and not chk["detail"].get("findings")


def test_an_open_triangle_file_keeps_what_was_found():
    hole = {"code": "open_boundary", "severity": "error", "message": "1 hole in the surface", "count": 1}
    v = {"clean": False, "kind": "triangles", "complete": True, "summary": "The geometry is not clean: 1 hole in the surface", "reasons": [hole]}
    chk = _by(_mended({"facts": {"source_format": "stl", "solids": 0, "validity": v}}))["check"]
    assert chk["log"][0]["text"] == v["summary"] and [c["code"] for c in chk["checks"]] == ["open_boundary"]


def test_an_assemblys_overlap_is_no_fault_and_a_real_one_is_still_said(tmp_path):
    overlap = {"code": "bodies_overlap", "severity": "error", "message": "2 pair(s) of separate bodies pass into each other", "count": 2}
    bad = {"code": "invalid_brep", "severity": "error", "message": "OpenCASCADE finds 1 face(s) invalid", "count": 1}
    flat = {"code": "flat", "severity": "error", "message": "the geometry has no thickness along z", "count": 1}

    def said(reasons, solids):
        v = {"clean": False, "kind": "brep", "complete": True, "summary": "as it was", "reasons": reasons}
        chk = _by(_mended({"facts": {"source_format": "step", "solids": solids, "validity": v}}))["check"]
        return chk["log"][0]["text"], [c["code"] for c in chk.get("checks") or []]
    assert said([overlap], 3) == ("No problem found so far.", [])
    assert said([overlap, bad], 3) == ("The geometry is not clean: OpenCASCADE finds 1 face(s) invalid", ["invalid_brep"])
    assert said([overlap], 1) == ("as it was", ["bodies_overlap"])
    assert said([flat, bad], 0) == ("The part is read as a flat section. The geometry is not clean: OpenCASCADE finds "
                                    "1 face(s) invalid", ["invalid_brep"])


@pytest.mark.parametrize("repair", [R.REPAIR_OFF, {"choice": "off"}, None, {"choice": "meshing", "ran": False}])
def test_with_no_repair_chosen_or_made_neither_the_check_nor_the_repair_is_a_step(repair):
    """The same on every route, and for a run from before: its job says the repair was off."""
    for row, trace, check, events in ((R.build_row(), R.trace(), R.CHECK, R.events()),
                                      ({**R.build_row(), "engine": "snappy"}, R.cfd_trace(), R.CFD_CHECK, R.cfd_events()[4:])):
        g = BG.graph_of(row, trace=trace, events=events, check=check, repair=repair)
        ids = [n["id"] for n in g["nodes"]]
        assert ids[:2] == ["cad", "surface"] and not {"check", "repair"} & set(ids)
        assert {"from": "cad", "out": "part", "to": "surface", "in": "part"} in g["edges"]
        assert not {"check", "repair"} & {e[k] for e in g["edges"] for k in ("from", "to")}


def test_the_check_before_a_repair_says_what_was_found():
    by = _by(_mended(R.CHECK))
    assert [(c["code"], c["severity"], c.get("count")) for c in by["check"]["checks"]] == [
        ("open_edges", "error", 2), ("loose_tolerance", "error", 1), ("small_edges", "warning", 6)]
    assert by["check"]["tool"] == {"name": "clean check", "version": "clean-1"}


NOTHING = {"clean": True, "kind": "brep", "complete": True, "summary": "The geometry is clean.", "reasons": []}


def test_the_check_says_what_the_repairs_own_inspection_found():
    """The repair's inspection is the one that decides what is mended, so the step in front of it says its findings."""
    looked = {"clean": False, "count": 3, "summary": "3 problems in the CAD: 2 gaps between faces; 1 face folded over itself.",
              "problems": [{"code": "gap", "class": "gaps", "words": "gaps between faces", "count": 2, "where": "F3, F4"},
                           {"code": "folded_face", "class": "folds", "words": "a face folded over itself", "count": 1, "where": ""}]}
    chk = _by(_mended({"facts": {"validity": NOTHING, "cad_check": looked}}))["check"]
    assert chk["log"][0]["text"] == looked["summary"] and {"key": "clean", "value": False} in chk["outputs"]
    assert [(c["name"], c.get("count")) for c in chk["checks"]] == [("Gaps between faces at F3, F4", 2), ("A face folded over itself", 1)]


@pytest.mark.parametrize(("kind", "more", "said"), [
    ("crossing", {"count": 906}, "A build stopped at meshing the wall: 906 crossing triangles."),
    ("open", {"spots": 2}, "A build stopped at meshing the wall: 2 places."),
    ("cells", {"count": 12}, "No problem found so far."),                      # (nothing the CAD is to blame for)
])
def test_the_check_never_says_less_than_a_build_of_the_part_has_met(kind, more, said):
    stop = {"at": "surface", "step": "meshing the wall", "kind": kind, **more}
    tr = {**R.trace(), "delivered": "b2"}
    tr["builds"] = [{**tr["builds"][0], "ok": False, "stop": stop}, {**tr["builds"][1], "fix": {}}]
    check = {"facts": {"validity": NOTHING}}
    chk = _by(_mended(check, tr))["check"]
    assert chk["log"][0]["text"] == said and {"key": "clean", "value": kind == "cells"} in chk["outputs"]
    # Opus has looked at the place: its words are the ones that say it
    tr["builds"][1]["fix"] = {"wrong": "The two skins of the rib pass through each other at its foot."}
    chk = _by(_mended(check, tr))["check"]
    assert (chk["log"][0]["text"] == tr["builds"][1]["fix"]["wrong"]) is (kind != "cells")


def test_the_wires_follow_the_nodes_that_are_there():
    edges = [(e["from"], e["out"], e["to"], e["in"], e.get("kind")) for e in R.graph()["edges"]]
    assert ("cad", "part", "surface", "part", None) in edges
    assert ("review", "decision", "fix:b2", "commands", "loop") in edges        # back to the review that asked for it
    assert ("fix:b2", "mesh", "review:last", "mesh", None) in edges
    assert ("fix:b2", "mesh", "export", "mesh", None) in edges          # the delivered build feeds the export


def test_a_repair_that_ran_is_its_own_stage_with_its_steps():
    ev = [json.dumps({"type": "repair_progress", "ts": R.iso(s), "progress": {"stage": k, "text": t}})
          for s, k, t in ((2, "checking", "Checking your CAD"), (4, "checking", "Found 3 problems to fix"),
                          (9, "repairing", "Repairing a thin gap — problem 1 of 3"), (30, "done", "Repair finished: 3 of 3 fixed"))]
    repair = {"choice": "meshing", "ran": True, "engine": "v5", "outcome": "repaired", "seconds": 28.0,
              "problems": [{"type": "open_edges", "type_text": "Open edges", "status": "fixed"}],
              "max_change_mm": 0.02, "summary": "Two open edges were closed; the part is the same."}
    g = BG.graph_of(R.build_row(), trace=R.trace(), events=ev + R.events(), check=R.CHECK, repair=repair)
    rep = _by(g)["repair"]
    assert rep["status"] == "done" and rep["tool"] == {"name": "CAD repair", "version": "v5"}
    assert [(s["key"], s["label"]) for s in rep["steps"]] == [("checking", "Checking your CAD"), ("repairing", "Repairing what was found")]
    assert rep["steps"][0]["seconds"] == 7.0 and rep["checks"] == [{"name": "Open edges", "result": "fixed"}]
    edges = [(e["from"], e["to"]) for e in g["edges"]]
    assert ("repair", "surface") in edges and ("cad", "surface") not in edges
    # at work, it says what it is at: the CAD's own words, never a mesher's (there are no cells to check yet)
    for upto, words in ((1, ["Checking your CAD"]), (2, ["Found 3 problems to fix"]),
                        (3, ["Checking your CAD", "Repairing a thin gap — problem 1 of 3"])):
        now = _by(BG.graph_of({"number": 1, "status": "building"}, events=ev[:upto], check=R.CHECK))
        assert now["repair"]["status"] == "running" and [s["label"] for s in now["repair"]["steps"]] == words
        assert now["check"]["status"] == "done"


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
    """A finished mesh was silent for four minutes - nothing on the page moved while its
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
    # (the finished one's last count, and the one so far of the mesh that is being mended)
    assert sorted((c["by"], c["passed"], c["of"]) for c in floor) == [("opus", 1, 2), ("product", 0, 1)]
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
    assert [x["id"] for x in g["nodes"]][:3] == ["cad", "surface", "volume"] and g["build"] == n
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


# ---------------------------------------------------------------------------- the mark follows the build that counts
def _stopped_in_the_fill(second=None, **run):
    """A flow mesh whose first build stopped in its fill, after its surface and its far field; `second`: the build after it."""
    def build(bid, t, ok, keys, **more):
        return {"id": bid, "ok": ok, "started_at": R.at(t), "ended_at": R.at(t + 40), "controls": [
            {"id": "C1", "op": "size", "size_mm": 5.0}, {"id": "C2", "op": "domain"}, {"id": "C3", "op": "layers"}],
            "steps": [{"key": k, "start": R.at(t + 5 * i), "end": R.at(t + 5 * i + 4)} for i, k in enumerate(keys)], **more}
    whole = ["surface", "background", "volume", "layers"]
    rows = [build("b1", 40, False, whole[:3], error="the fill could not close at the tip")]
    if second is not None:
        rows.append(build("b2", 100, second, whole if second else whole[:1], **({} if second else {"error": "again"})))
    return {**R.trace(), "builds": rows, "decisions": [], **run}


def test_a_step_that_a_fix_got_through_is_green_and_says_so():
    tr = _stopped_in_the_fill(True, delivered="b2")
    refs = {"round_surface@b2": "/b2/surface"}
    by = _by(BG.graph_of({**R.build_row(), "status": "passed"}, trace=tr, views=refs))
    for step in ("surface", "far_field", "volume", "layers"):
        # (a step the first build never came to is the second build's own)
        assert by[step]["status"] == "done" and "b2" in (by[step].get("went_through"), by[step]["build"]), step
    assert by["layers"]["build"] == "b2" and by["volume"]["went_through"] == "b2" and "stopped" not in by["volume"]
    assert [ln["text"] for ln in by["volume"]["log"]][-2:] == [
        "the fill could not close at the tip", "The first try stopped here. Fix 1 went through it."]
    assert "failed" not in {n.get("status") for n in by.values()}
    # (a build that stopped keeps no picture: the step shows the surface of the build that went through it)
    assert {"kind": "round_surface", "url": "/b2/surface"} in by["surface"]["views"]


def test_while_it_is_being_fixed_nothing_is_red_and_what_was_finished_stays_finished():
    by = _by(BG.graph_of({**R.build_row(), "status": "building"}, trace=_stopped_in_the_fill(delivered=None, done=False)))
    assert [by[k]["status"] for k in ("surface", "far_field", "volume", "layers")] == ["done", "done", "stopped", "waiting"]
    assert by["volume"]["stopped"] == "The build stopped here."          # (an older record: it says only that)
    by = _by(BG.graph_of({**R.build_row(), "status": "building"}, trace=_stopped_in_the_fill(False, delivered=None, done=False)))
    assert by["fix:b2"]["status"] == "tried" and "failed" not in {n.get("status") for n in by.values()}


def test_a_fix_whose_record_does_not_say_where_it_stopped_blames_no_later_step():
    """It was made for the step the first build stopped at: that one failed, and the steps after it were never reached."""
    tr = _stopped_in_the_fill(delivered=None)
    tr["builds"][0].update(steps=tr["builds"][0]["steps"][:1], stop={"at": "surface", "step": "the surface mesh", "kind": "crossing", "count": 4})
    tr["builds"].append({**tr["builds"][0], "id": "b2", "started_at": R.at(100), "ended_at": R.at(140), "steps": [], "stop": None, "error": "again"})
    by = _by(BG.graph_of({**R.build_row(), "status": "not_delivered"}, trace=tr))
    assert [by[k]["status"] for k in ("surface", "volume", "layers")] == ["failed", "waiting", "waiting"]
    assert by["surface"]["stopped"] == "Stopped at the surface mesh: 4 crossing triangles." and "stopped" not in by["volume"]
    assert by["fix:b2"]["fixes"] == "surface" and by["fix:b2"]["result"] == {"state": "not_solved", "says": "The build stopped again."}


def test_a_step_is_red_only_where_the_run_ended():
    by = _by(BG.graph_of({**R.build_row(), "status": "not_delivered"}, trace=_stopped_in_the_fill(delivered=None)))
    assert [by[k]["status"] for k in ("surface", "far_field", "volume", "layers")] == ["done", "done", "failed", "waiting"]


def test_a_step_shows_its_own_picture_and_the_step_that_stopped_shows_where():
    refs = {f"{k}@{b}": f"/{b}/{k}" for b in ("b1", "b2") for k in ("round_surface", "round_quality", "stopped_at")}

    def seen(second=None, status="not_delivered", refs=refs, **run):
        by = _by(BG.graph_of({**R.build_row(), "status": status}, trace=_stopped_in_the_fill(second, **run), views=refs))
        assert not [n for n in by.values() if "seen_in" in n or "stopped_in" in n]
        assert all(len(n["views"]) == 1 for n in by.values() if any(v["kind"] == "stopped_at" for v in n.get("views") or []))
        return {k: [v["url"] for v in n.get("views") or []] for k, n in by.items()}
    # the run ended where its only build stopped: the surface it had finished, and the place; nothing on what never ran
    got = seen(delivered=None)
    assert got["surface"] == ["/b1/round_surface"] and got["volume"] == ["/b1/stopped_at"]
    assert not got["layers"] and not got["far_field"] and not got.get("review")
    # while Opus is at it: the same, on the step that waits for it
    got = seen(status="building", delivered=None, done=False)
    assert got["surface"] == ["/b1/round_surface"] and got["volume"] == ["/b1/stopped_at"] and not got["layers"]
    # a second build that stopped earlier: the place on its own step and on the step it stopped at; the first keeps its own
    got = seen(False, delivered=None)
    assert got["fix:b2"] == ["/b2/stopped_at"] and got["surface"] == ["/b2/stopped_at"] and got["volume"] == ["/b1/stopped_at"]
    # a build that went through: no step shows a stop any more, and every picture is of the mesh that was handed over
    got = seen(True, status="passed", delivered="b2", refs={k: u for k, u in refs.items() if k != "stopped_at@b2"})
    assert not [u for us in got.values() for u in us if "stopped_at" in u]
    assert "/b2/round_surface" in got["surface"] and not [u for us in got.values() for u in us if u.startswith("/b1/")]


def test_only_the_build_after_a_stop_or_a_miss_is_a_fix_and_only_the_first_to_get_through_is_named():
    """b1 stopped in its fill, b2 made the mesh, b3 only added what the user asked for next, and was delivered."""
    refs = {"round_surface@b2": "/b2/surface", "round_surface@b3": "/b3/surface", "surface_mesh": "/mesh"}
    tr = _stopped_in_the_fill(True, delivered="b3")
    third = {**tr["builds"][1], "id": "b3", "started_at": R.at(160), "ended_at": R.at(200),
             "controls": [*tr["builds"][1]["controls"], {"id": "C4", "op": "thickness", "mm": 2.0}]}
    tr["builds"].append(third)

    def seen(tr, status="passed"):
        return _by(BG.graph_of({**R.build_row(), "status": status}, trace=tr, views=refs))
    by = seen(tr)
    assert by["fix:b2"]["label"] == "Fix 1" and by["fix:b3"]["label"] == "Change 1"
    assert by["volume"]["log"][-1] == {"text": "The first try stopped here. Fix 1 went through it."}
    for step in ("surface", "far_field", "volume", "layers"):
        assert by[step]["status"] == "done" and by[step]["build"] == "b3", step
    # (the step shows the mesh that was handed over)
    assert [v["url"] for v in by["surface"]["views"]] == ["/mesh", "/b3/surface"]
    assert "/mesh" in [v["url"] for v in by["fix:b3"]["views"]]
    # while the third is still being made, nothing about the second changes
    going = {**tr, "delivered": None, "done": False, "builds": [*tr["builds"][:2], {**third, "ok": None, "ended_at": None}]}
    assert seen(going, "building")["volume"]["log"][-1] == by["volume"]["log"][-1]
    # a second mesh that missed a line of its checks is followed by a fix; one the final check could not judge is not
    for miss, name in (({"checklist": [{"id": "L1", "says": "2 mm walls", "passed": False}]}, "Fix 2"),
                       ({"final_check": [{"what": "every element's scaled Jacobian at least 0.1", "measured": 0.04}]}, "Fix 2"),
                       ({"final_check": [{"what": "a line", "not_judged": True}]}, "Change 1")):
        got = seen({**tr, "builds": [tr["builds"][0], {**tr["builds"][1], **miss}, third]})
        assert got["fix:b3"]["label"] == name, miss
