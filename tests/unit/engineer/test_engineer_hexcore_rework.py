"""LAD-cfd-tmp96 on the engineer's hex core route: a build that reworks areas of its base build's mesh runs the
reworks on the base's case (never a new mesh), each said; a base that cannot be reworked stops the build with the reason
and the ways on, nothing built; the redone areas are the look's first candidates."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import picture_set as PS
from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engines.bodyfit import local_rework as LR

CONTROLS = [{"id": "c1", "op": "size", "where": ["all"], "size_mm": 5.0}]
ROUTE = SimpleNamespace(cad="part.step", k=1.0, threads=1)


def _base(run: Path, controls=CONTROLS) -> Path:
    """A base build b1 as the route leaves it: its job, plan and case (a polyMesh's files), and the run's scene."""
    scene = run / "scene" / "scene.json"
    scene.parent.mkdir(parents=True)
    scene.write_text("{}")
    X = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [10, 10, 0]], float)
    np.savez(scene.with_suffix(".npz"), X=X, T=np.array([[0, 1, 2], [1, 3, 2]]), F=np.array([3, 4]))
    b = run / "builds" / "b1"
    pm = b / "case" / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    for name in ("points", "faces", "owner", "neighbour", "boundary"):
        (pm / name).write_text(name if name != "boundary" else "FoamFile\n{\n}\n1\n(\n    wall\n    {\n        type wall;\n        nFaces 1;\n        startFace 0;\n    }\n)\n")
    (b / "case" / "log.checkMesh").write_text("old log")
    (b / "case" / "mesh_quality.json").write_text("{}")
    (b / "job.json").write_text(json.dumps({"controls": controls, "scene": str(scene)}))
    (b / "plan.json").write_text(json.dumps({"wall_m": 0.002}))
    return b


def test_tmp96_the_base_case_is_copied_with_the_reworks_and_faces_turned_into_points(tmp_path):
    limits = [{"id": "c4", "op": "quality_limits", "max_non_ortho": 60}]
    _base(tmp_path, CONTROLS + limits)
    out = tmp_path / "builds" / "b2"
    rw = [{"id": "c2", "op": "rework", "base": "b1", "tool": "layers", "where": {"faces": ["F3"]}, "args": {"n": 7}},
          {"id": "c3", "op": "rework", "base": "b1", "tool": "remesh_size",
           "where": {"point": [1, 2, 3], "radius_mm": 4}, "args": {"factor": 0.5}}]
    assert HC.rework_case(ROUTE, tmp_path, out, CONTROLS + limits + rw) == ""
    spec = json.loads((out / "case" / LR.REWORK_FILE).read_text())
    assert spec["base"] == "b1" and spec["limit_deg"] == 60.0
    first, second = spec["reworks"]
    pts = np.asarray(first["wall_points_mm"])
    assert len(pts) and np.all(pts[:, 2] == 0) and np.all(pts[:, 0] + pts[:, 1] <= 10 + 1e-9)   # on face F3 only
    assert first["reach_mm"] == 4.0                       # twice the base's 2 mm wall cells
    assert "wall_points_mm" not in second and second["args"] == {"factor": 0.5}
    assert (out / "case" / "constant" / "polyMesh" / "owner").read_text() == "owner"
    assert not (out / "case" / "log.checkMesh").exists()
    res = json.loads((out / "result.json").read_text())
    assert res["planned"] and res["reworked"] == "b1"


def test_tmp96_a_base_that_cannot_be_reworked_is_said_with_the_ways_on_and_nothing_is_built(tmp_path):
    rw = [{"id": "c2", "op": "rework", "base": "b1", "tool": "improve_quality", "where": {"box": [0, 0, 0, 1, 1, 1]}}]
    out = tmp_path / "builds" / "b2"
    why = HC.rework_case(ROUTE, tmp_path, out, CONTROLS + rw)
    assert "no build b1" in why and "nothing was built" in why and "To go on" in why
    _base(tmp_path)
    changed = [{**CONTROLS[0], "size_mm": 3.0}]
    why = HC.rework_case(ROUTE, tmp_path, out, changed + rw)
    assert "b1 was meshed with other commands (size c1 changed since)" in why and "meshed again" not in why
    assert not (out / "case").exists()


def test_a_refused_rework_stops_the_build_before_any_mesh_is_made(tmp_path, monkeypatch):
    # NODE-2: never a quiet whole remesh from the CAD in place of the rework Opus asked for
    _base(tmp_path)
    ran = []
    monkeypatch.setattr(HC, "run_child", lambda *a, **k: ran.append("child") or (0, "", ""))
    monkeypatch.setattr(HC, "run_case", lambda *a, **k: ran.append("case") or {"rc": 0})
    route = HC.HexCore.__new__(HC.HexCore)
    # `cad` is read through the route's lazy opener (GmshFea.cad): set the file it holds, no opener
    route._cad, route.open_part, route.k, route.threads, route.base, route.state = "", None, 1.0, 1, "", {}
    route.job_id = "j"
    rw = [{"id": "c2", "op": "rework", "base": "b1", "tool": "layers", "where": {"faces": ["F3"]}}]
    r = route.build(tmp_path, "b2", [{**CONTROLS[0], "size_mm": 3.0}] + rw)
    assert not r.ok and ran == [] and "nothing was built" in r.error
    assert [(a["id"], a["done"]) for a in r.applied] == [("c2", False)]


@pytest.mark.parametrize("earlier", [[], [{"id": "c5", "op": "fix_spot", "how": "fill_with", "fill": "delaunay", "base": "b0"}]])
def test_a_rework_goes_on_from_the_finished_mesh_and_never_plans_a_new_one(tmp_path, monkeypatch, earlier):
    """The plan's child starts a case anew: run for a rework it wiped the base's mesh, and the whole part was meshed again."""
    _base(tmp_path, CONTROLS + earlier)
    ran, seen = [], {}

    def child(_module, args, **_k):
        ran.append(args[0])
        return 0, "", ""

    def machine(case, **_k):
        ran.append("case")
        seen.update(owner=(case / "constant" / "polyMesh" / "owner").read_text(), reworks=(case / LR.REWORK_FILE).exists())
        return {"rc": 1, "error": "the test ends here"}
    monkeypatch.setattr(HC, "run_child", child)
    monkeypatch.setattr(HC, "run_case", machine)
    route = HC.HexCore.__new__(HC.HexCore)
    route._cad, route.open_part, route.k, route.threads, route.base, route.state = "", None, 1.0, 1, "", {}
    route.job_id, route._early = "j", None
    rw = [{"id": "c2", "op": "rework", "base": "b1", "tool": "remesh_size", "where": {"point": [1, 2, 3], "radius_mm": 4},
           "args": {"factor": 0.5}}]
    route.build(tmp_path, "b2", CONTROLS + earlier + rw)
    assert "plan" not in ran and ran.count("case") == 1
    assert seen == {"owner": "owner", "reworks": True}


def test_a_mesh_changed_at_a_place_answers_for_every_command_it_was_made_with(tmp_path):
    """22 Dec, a fan: layers 1.98 mm high for 2.23 asked were told on the first mesh; its rework came back with nothing missed."""
    from meshpipeline.engineer import asked_built as AB
    from meshpipeline.engineer.routes import stands as ST
    layers = {"id": "c2", "op": "layers", "where": ["all"], "count": 5}
    b = _base(tmp_path, [*CONTROLS, layers])
    result = {"applied": [{"id": "c1", "op": "size", "done": True, "note": "5 mm on the wall"},
                          {"id": "c2", "op": "layers", "done": True, "note": "5 layers"}],
              "notes": ["the wall was wrapped", "the changes run on b0's mesh; every cell outside their places stays as it was"]}
    ST.before_measuring(result)
    result["applied"][1].update(done=False, note="5 layers; built 3")            # (what the first mesh measured, onto the same row)
    result["notes"].append("read: measured on the first mesh")
    (b / "result.json").write_text(json.dumps(result))
    now = [{**CONTROLS[0], "id": "c7"}, layers, {"id": "c3", "op": "quality_limits", "max_non_ortho": 65.0},
           {"id": "c4", "op": "rework", "base": "b1", "tool": "remesh_size", "where": {"point": [1, 2, 3], "radius_mm": 4}, "args": {"factor": 0.5}}]
    out = tmp_path / "builds" / "b2"
    assert HC.rework_case(ROUTE, tmp_path, out, now) == ""
    res = json.loads((out / "result.json").read_text())
    rows = {r["id"]: r for r in res["applied"]}
    assert rows["c7"]["note"] == "5 mm on the wall" and rows["c2"] == {"id": "c2", "op": "layers", "done": True, "note": "5 layers"}
    assert set(rows) == {"c7", "c2", "c3"} and res["notes"][0] == "the wall was wrapped" and len(res["notes"]) == 2
    assert json.loads((out / "plan.json").read_text())["_limits"] == {"max_non_ortho": 65.0}
    # measured again on the mesh as it is now: still short of what the card says, and told
    AB.told(res["applied"], now[1:3], SimpleNamespace(facts={"layers": {"F3": 3.0}, "faces": {}, "quality": {"max_non_ortho": 69.0}}, a={}), 100, flow=True)
    assert not rows["c3"]["done"] and "65" in rows["c3"]["note"] and "69" in rows["c3"]["note"]


def test_a_second_rework_keeps_the_row_of_the_first(tmp_path):
    first = {"id": "c2", "op": "rework", "base": "b1", "tool": "remesh_size", "where": {"point": [1, 2, 3], "radius_mm": 4}, "args": {"factor": 0.5}}
    b = _base(tmp_path, [*CONTROLS, first])
    b.rename(tmp_path / "builds" / "b2")
    (tmp_path / "builds" / "b2" / "result.json").write_text(json.dumps(
        {"applied": [{"id": "c1", "op": "size", "done": True, "note": "5 mm"}, {"id": "c2", "op": "rework", "done": True, "note": "halved"}]}))
    out, now = tmp_path / "builds" / "b3", [*CONTROLS, first, {**first, "id": "c3", "base": "b2"}]
    assert HC.rework_case(ROUTE, tmp_path, out, now) == ""
    assert [(r["id"], r["done"]) for r in json.loads((out / "result.json").read_text())["applied"]] == [("c1", True), ("c2", True)]
    assert [r["id"] for r in json.loads((out / "case" / LR.REWORK_FILE).read_text())["reworks"]] == ["c3"]


def test_tmp96_the_rows_from_the_mesh_machine_reach_the_build(tmp_path):
    out = tmp_path / "b2"
    (out / "case").mkdir(parents=True)
    (out / "result.json").write_text(json.dumps({"applied": [{"id": "c1", "op": "size", "done": True}]}))
    views = [{"what": "the whole redone area", "at_mm": [1, 2, 3], "radius_mm": 5, "rework": "c2", "tool": "layers"}]
    (out / "case" / LR.RESULTS_FILE).write_text(json.dumps({
        "rows": [{"id": "c2", "op": "rework", "done": True, "note": "7 layers in F3: ...", "record": {"seconds": 3}}],
        "views": views}))
    HC.rework_rows(out)
    res = json.loads((out / "result.json").read_text())
    assert [r["id"] for r in res["applied"]] == ["c1", "c2"] and res["rework_views"] == views


def test_tmp96_the_redone_area_is_the_looks_first_candidate():
    mesh = SimpleNamespace(facts={"reworked_areas": [
        {"what": "the whole redone area", "at_mm": [1, 2, 3], "radius_mm": 9.0, "rework": "c2", "tool": "layers"},
        {"what": "the area's edge at its worst face (58.1 degrees)", "at_mm": [4, 5, 6], "radius_mm": 2.0,
         "rework": "c2", "tool": "layers"}]})
    got = PS.spots(SimpleNamespace(facts={}), mesh, [], {}, fea=False)
    assert [s["kind"] for s in got[:2]] == ["reworked area", "reworked area"]
    assert got[1]["at_mm"] == [4, 5, 6] and "edge" in got[1]["why"]
    # drawn as a cut through the flow mesh at the spot (no wall near: across z)
    assert got[1]["cut"] == {"axis": "z", "at_mm": 6.0, "centre_mm": [4.0, 5.0, 6.0], "radius_mm": 2.0}
    items, _unknown = PS.resolve(SimpleNamespace(facts={}), mesh, ["S2"], got, None)
    assert items[0]["kind"] == "cut"


def test_tmp96_a_cut_at_a_redone_area_by_the_wall_shows_the_layers_in_profile():
    """The nearest wall triangle lies in the x-y plane (normal along z): the cut is across x or y, never z."""
    scene = SimpleNamespace(X=np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0]], float), T=np.array([[0, 1, 2]]))
    c = PS._cut_through(scene, [3.0, 3.0, 0.5], 4.0)
    assert c["axis"] in ("x", "y") and c["centre_mm"] == [3.0, 3.0, 0.5]


def test_a_rework_is_tried_on_a_copy_and_refused_before_a_build_when_it_changes_nothing(tmp_path, monkeypatch):
    """22 Dec, a fan: "improve quality" was built for four minutes and came out the same in every number."""
    from tests.unit.engines.test_local_rework import _hash, steep_over_the_layers

    from meshpipeline.engineer.session import EngineerSession
    b = _base(tmp_path)
    __import__("shutil").rmtree(b / "case" / "constant" / "polyMesh")
    at, before = steep_over_the_layers(b / "case").tolist(), _hash(b / "case")
    route = HC.HexCore.__new__(HC.HexCore)
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.s, s.caps = tmp_path, {"builds": {"b1": {}}, "controls": list(CONTROLS), "engine": "bodyfit"}, SimpleNamespace(stall_s=600.0)
    s.t = {"mode": "talk"}
    s._route, s._checker = lambda: route, lambda: SimpleNamespace(review=lambda c: ([], []))
    s._add = lambda c: s.s["controls"].append(c) or {"set": "C2"}
    ask = {"base": "b1", "tool": "improve_quality", "where": {"point": at, "radius_mm": 8.0}}
    got = s._t_rework_region(ask, None)
    assert got["set"] == "C2" and "faces past the limit" in got["tried_there"] and "->" in got["tried_there"]
    # the build puts what was tried on the mesh, and does not work it out again
    out = tmp_path / "builds" / "b2"
    rw = [{"id": "C2", "op": "rework", **ask}]
    assert HC.rework_case(ROUTE, tmp_path, out, CONTROLS + rw) == ""
    spec = json.loads((out / "case" / LR.REWORK_FILE).read_text())
    assert spec["reworks"][0]["tried"] and (out / "case" / LR.TRIED_DIR / "points").is_file()
    assert not (out / "case" / LR.TRIED_DIR / "faces").exists(), "only the files that changed"
    monkeypatch.setattr(LR, "run_one", lambda *a, **k: (_ for _ in ()).throw(AssertionError("worked out twice")))
    import meshpipeline.engines.bodyfit.foam_exec as FE
    import meshpipeline.engines.bodyfit.runner as RN
    monkeypatch.setattr(FE, "check_mesh", lambda ws, **_k: {"mesh_ok": True, "fatal": [], "failed_checks": 0, "cells": 3446})
    monkeypatch.setattr(RN, "_census", lambda *a, **k: {})
    LR.run_reworks(out / "case", bashrc="/none")
    row = json.loads((out / "case" / LR.RESULTS_FILE).read_text())["rows"][0]
    assert row["done"] and row["note"] == got["tried_there"] and _hash(out / "case") != before
    assert not (out / "case" / LR.TRIED_DIR).exists() and np.load(out / "case" / LR.MADE_FILE).max() == 1
    # another place, or another limit, is another rework
    assert HC.rework_case(ROUTE, tmp_path, out, CONTROLS + [{**rw[0], "where": {"point": at, "radius_mm": 9.0}}]) == ""
    assert not json.loads((out / "case" / LR.REWORK_FILE).read_text())["reworks"][0].get("tried")
    far = {**ask, "where": {"point": [2.0, 2.0, 20.0], "radius_mm": 3.0}}
    got = s._t_rework_region(far, None)
    assert "not worth a build" in got["refused"] and "already under" in got["refused"] and len(s.s["controls"]) == 2
    assert _hash(b / "case") == before and not list(b.glob(HC.TRY_DIR + "*"))
    # a try that broke says so, and is never told as a place that cannot change
    pts = b / "case" / "constant" / "polyMesh" / "points"
    pts.rename(b / "points")
    got = s._t_rework_region(ask, None)
    assert "the tool itself broke" in got["refused"] and "changes nothing" not in got["refused"] and "cannot move" not in got["refused"]
    (b / "points").rename(pts)
    # what cannot be tried here is left to the build, as before
    (b / "plan.json").unlink()
    assert s._t_rework_region(far, None) == {"set": "C2"}
