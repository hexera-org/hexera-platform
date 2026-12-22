"""Opus's two last resorts after a build failed (Areen, 21 Dec): the CAD read another way, and a script of its own."""
from __future__ import annotations

import json

import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import gmsh_prep as PREP
from meshpipeline.engineer import reread as RR
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.sandbox import picture_jail

ORDER = {"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2}


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    """A pin standing on a block, 40 x 30 mm."""
    import gmsh
    f = str(tmp_path_factory.mktemp("cad") / "pair.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 40, 30, 10)
        gmsh.model.occ.addCylinder(20, 15, 10, 0, 0, 25, 6)
        gmsh.model.occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


def _build(cad, run, controls, reading=None):
    r = GmshFea(cad, threads=2)
    r.reading = dict(reading or {})
    r.scene(run)
    return r.build(run, "b1", [ORDER, *controls])


@pytest.mark.parametrize("reading", [{"scaling": "gmsh"}, {"prepare": False}, {"bond": False}, {"heal": True}],
                         ids=lambda r: next(iter(r)))
def test_every_reading_still_meshes_the_part(pair, tmp_path, reading):
    r = _build(pair, tmp_path, [], reading)
    assert r.ok, r.error
    loaded = json.loads((tmp_path / "scene" / "scene.json").read_text())["loaded"]
    assert loaded["bonded"] is (reading.get("bond", True)), loaded


def test_a_reading_nobody_changed_is_the_builds_own():
    assert PREP.reading_of(None) == PREP.reading_of({"unknown": 1}) == PREP.READING


def test_commands_follow_their_faces_to_the_new_numbers():
    def row(i, at, **k):
        return {"id": i, "centre_mm": at, **k}
    old = {"diag_mm": 100, "faces": [row("F1", [0, 0, 0], area_mm2=10), row("F2", [50, 0, 0], area_mm2=10),
                                     row("F3", [80, 0, 0], area_mm2=5)],
           "parts": [row("P1", [9, 9, 9], volume_mm3=7)], "edges": [{"id": "E1", "middle_mm": [1, 1, 1], "length_mm": 2}]}
    new = {"diag_mm": 100, "faces": [row("F7", [50, 0, 0.01], area_mm2=10), row("F8", [0, 0, 0], area_mm2=10)],
           "parts": [row("P1", [9, 9, 9], volume_mm3=7)], "edges": [{"id": "E4", "middle_mm": [1, 1, 1], "length_mm": 2}]}
    controls = [{"id": "C1", "op": "size", "where": ["F1", "E1"], "size_mm": 1, "note": "F1 is the seat"},
                {"id": "C2", "op": "size", "where": ["F3"], "size_mm": 1}, {"id": "C3", "op": "size", "where": ["all"]},
                {"id": "C4", "op": "size", "where": [{"box": [0, 0, 0, 1, 1, 1]}], "size_mm": 2}]
    got, lost = RR.moved(controls, old, new)
    assert [c["id"] for c in got] == ["C1", "C3", "C4"] and lost == ["F3"]
    assert got[0]["where"] == ["F8", "E4"] and got[0]["note"] == "F1 is the seat"
    assert got[1:] == controls[2:]


needs_jail = pytest.mark.skipif(not picture_jail.available()[0], reason="no Landlock or seccomp on this machine")


@needs_jail
def test_a_script_meshes_the_part_and_the_build_checks_it_as_any_other(pair, tmp_path):
    code = "gmsh.option.setNumber('Mesh.MeshSizeMax', 3)\ngmsh.model.mesh.generate(3)\nprint('done', CORES)"
    r = _build(pair, tmp_path, [{"id": "C2", "op": "script", "code": code}])
    assert r.ok, r.error
    row = next(a for a in r.applied if a["op"] == "script")
    assert row["done"] and "done" in row["note"]
    facts = json.loads((tmp_path / "builds" / "b1" / "result.json").read_text())
    assert facts["elements"] > 1000


@needs_jail
@pytest.mark.parametrize(("code", "why"), [
    ("import os\nos.listdir('/home')", "Permission denied"),
    ("import socket\nsocket.create_connection(('169.254.169.254', 80), 2)", "not permitted"),
    ("import subprocess\nsubprocess.run(['ls'])", "not permitted"),
    ("gmsh.model.occ.remove([(3, 2)], recursive=True)\ngmsh.model.occ.synchronize()\ngmsh.model.mesh.generate(3)",
     "changed the part"),
    ("gmsh.clear()", "left no volume mesh"),
    ("raise ValueError('my own words')", "my own words")],
    ids=["other_files", "network", "programs", "lost_part", "no_mesh", "its_own_error"])
def test_a_script_reaches_nothing_else_and_its_failure_says_why(pair, tmp_path, code, why):
    r = _build(pair, tmp_path, [{"id": "C2", "op": "script", "code": code}])
    assert not r.ok and why in r.error, r.error


def _session(cad, tmp_path):
    from meshpipeline.engineer.session import EngineerSession
    return EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": GmshFea(cad, threads=2)}, engineer=None,
                           checker=None)


def test_neither_tool_opens_before_a_build_failed(pair, tmp_path):
    s = _session(pair, tmp_path)
    s.s["engine"] = "gmsh"
    assert "has failed" in s._t_read_cad_again({"bond": False}, None)["refused"]
    assert "did not stop" in s._t_fix_spot({"how": "script", "code": "pass", "why": "x"}, None)["refused"]
    s.s["builds"]["b1"] = {"ok": True, "engine": "gmsh"}
    assert "has failed" in s._t_read_cad_again({"bond": False}, None)["refused"]
    # (a mesh with elements inside out is no mesh: a folding chair's came from how its parts were joined, 22 Dec)
    s.s["builds"]["b1"] = {"ok": True, "engine": "gmsh", "health": {"inverted": 2.0}}
    assert s._last_resort_blocked() == ""
    s.s["builds"]["b1"] = {"ok": False, "engine": "gmsh"}
    s.s["engine"] = "snappy"
    assert "FEA solid route" in s._t_read_cad_again({"bond": False}, None)["refused"]


def test_after_a_failed_build_the_cad_is_read_again_and_a_script_replaces_the_last(pair, tmp_path):
    s = _session(pair, tmp_path)
    s.s["engine"] = "gmsh"
    s.s["builds"]["b1"] = {"ok": False, "engine": "gmsh"}
    assert "already" in s._t_read_cad_again({"bond": True}, None)["refused"]
    got = s._t_read_cad_again({"bond": False}, None)
    assert got["read"]["bond"] is False and got["read"]["scaling"] == "exact"
    assert s._route().reading == {"bond": False}
    assert s.scene.facts["loaded"]["bonded"] is False
    s.t = {"warnings": []}
    FX.unforeseen(s.dir / "builds" / "b1", "it failed")
    if not picture_jail.available()[0]:
        assert "lock a script down" in s._t_fix_spot({"how": "script", "code": "pass", "why": "x"}, None)["refused"]
        return
    s._t_fix_spot({"how": "script", "code": "one = 1", "why": "x"}, None)
    s._t_fix_spot({"how": "script", "code": "two = 2", "why": "the pin first"}, None)
    scripts = [c for c in s.s["controls"] if c["op"] == "script"]
    assert [c["code"] for c in scripts] == ["two = 2"]
    assert "refused" in s._t_fix_spot({"how": "script", "code": "", "why": "x"}, None)
    assert [c["code"] for c in s.s["controls"] if c["op"] == "script"] == ["two = 2"]
