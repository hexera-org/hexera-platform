"""A place on a finished 2D flow mesh through its route (engineer/routes/foam_cfd.CfMeshCfd._place): the base's case is what
runs, the base's other commands keep their rows, the place gets its own, and a solid flow's rework stays with the old answer."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engineer.routes import base as BASE
from meshpipeline.engineer.routes import foam_cfd as FC
from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engines.bodyfit import local_rework as LRW
from meshpipeline.engines.cfmesh.native import TWO_D_MARKER

ASKED = [{"id": "C1", "op": "mesh_as", "where": ["all"], "as": "flow_2d"},
         {"id": "C2", "op": "size", "where": ["all"], "size_mm": 1}]
BOUNDARY = "FoamFile\n{\n    class polyBoundaryMesh;\n}\n1\n(\n    wall\n    {\n        type wall;\n        nFaces 1;\n        startFace 0;\n    }\n)\n"
PLACE = {"id": "C9", "op": "rework", "base": "b1", "tool": "remesh_size", "where": {"point": [1, 2, 3], "radius_mm": 4},
         "args": {"factor": 0.5}}


@pytest.fixture
def run(tmp_path: Path, monkeypatch) -> Path:
    b1 = tmp_path / "builds" / "b1"
    (b1 / "case" / "constant" / "polyMesh").mkdir(parents=True)
    for n in ("points", "faces", "owner", "neighbour", "boundary"):
        (b1 / "case" / "constant" / "polyMesh" / n).write_text(n if n != "boundary" else BOUNDARY)
    (b1 / "case" / "mesh_quality.json").write_text("{}")
    (b1 / "plan.json").write_text(json.dumps({"engine": "cfmesh", "flat": 2, "wall": "wall", "strategy": {
        "n_layers": 5, "thickness_ratio": 1.25, "first_layer_thickness": 5e-5}, "configured": {"wall_cell_size": 1e-3}}))
    (b1 / "job.json").write_text(json.dumps({"controls": ASKED, "scene": "/another/machine/scene.json"}))
    (b1 / "result.json").write_text(json.dumps({"ok": True, "engine": "cfmesh", "applied": [
        {"id": "C1", "op": "mesh_as", "done": True, "note": "2D"}, {"id": "C2", "op": "size", "done": True, "note": "wall cells of 1 mm"}]}))
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [], "parts": []}))
    np.savez(tmp_path / "scene" / "scene.npz", X=np.zeros((0, 3)), T=np.zeros((0, 3), int), F=np.zeros(0, int))
    monkeypatch.setattr(BASE, "run_child", lambda *a, **k: (0, 0.0, ""))
    return tmp_path


def _ran(seen: dict, rows: list[dict], rc: int = 0):
    def case(ws, **k):
        seen["ask"] = json.loads((ws / LRW.REWORK_FILE).read_text())
        seen["2d"] = (ws / TWO_D_MARKER).is_file()       # (the base here came back from the store, dot files left behind)
        seen["mesh"] = (ws / "constant" / "polyMesh" / "points").read_text()
        (ws / LRW.RESULTS_FILE).write_text(json.dumps({"base": "b1", "rows": rows, "views": []}))
        return {"rc": rc, "log_tail": "it stopped here"}
    return case


def test_the_bases_case_runs_and_its_rows_stand(run, monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(HC, "run_case", _ran(seen, [{"id": "C9", "op": "rework", "done": True, "note": "finer there"}]))
    r = FC.CfMeshCfd("part.step").build(run, "b2", [*ASKED, PLACE])
    assert seen["2d"] and seen["mesh"] == "points" and seen["ask"]["layers"] == {"count": 5, "first_m": 5e-5, "growth": 1.25}
    assert [x["tool"] for x in seen["ask"]["reworks"]] == ["remesh_size"]
    assert [(a["id"], a["note"]) for a in r.applied] == [("C1", "2D"), ("C2", "wall cells of 1 mm"), ("C9", "finer there")]


def test_other_commands_than_the_bases_are_refused_with_the_reason(run, monkeypatch):
    monkeypatch.setattr(HC, "run_case", lambda *a, **k: pytest.fail("nothing may run"))
    changed = [ASKED[0], {**ASKED[1], "size_mm": 2}, PLACE]
    r = FC.CfMeshCfd("part.step").build(run, "b2", changed)
    assert not r.ok and r.error and [a["done"] for a in r.applied] == [False] and r.applied[0]["note"] == r.error


def test_a_run_that_stopped_says_what_it_said(run, monkeypatch):
    monkeypatch.setattr(HC, "run_case", _ran({}, [], rc=1))
    r = FC.CfMeshCfd("part.step").build(run, "b2", [*ASKED, PLACE])
    assert not r.ok and "it stopped here" in r.error


def test_a_solid_flow_does_not_take_this_way(run, monkeypatch):
    monkeypatch.setattr(FC.CfMeshCfd, "_place", lambda *a, **k: pytest.fail("a 3D flow is no section"))
    monkeypatch.setattr(FC.FoamCfd, "build", lambda self, run_dir, build_id, controls, **k: FC.BuildResult(
        build_id=build_id, ok=True, seconds=0.0, engine="cfmesh", applied=[], notes=[], error=""))
    assert FC.CfMeshCfd("part.step").build(run, "b2", [ASKED[1], PLACE]).ok


def test_a_script_at_a_place_of_a_2d_flow_is_refused_before_a_build_and_said(run, monkeypatch):
    monkeypatch.setattr(HC, "run_case", lambda *a, **k: pytest.fail("nothing may run"))
    script = {**PLACE, "tool": "script", "args": {"code": "pass"}}
    route = FC.CfMeshCfd("part.step")
    assert route.try_rework(run, script, ASKED) == {"changed": False, "note": FC.SCRIPT_2D}
    assert route.try_rework(run, PLACE, ASKED) is None          # (every other tool runs, and its build finds out)
    r = route.build(run, "b2", [*ASKED, script])
    assert not r.ok and r.error == FC.SCRIPT_2D and r.applied[0]["note"] == FC.SCRIPT_2D
