# Responsibility: Two parts whose meshes go through each other in the finished mesh are measured: an overlap the CAD has too is told, one the CAD does not have stops the build with every place, filled or scripted (22 Dec 2026: a lid and its pin went through each other and the mesh went out).
# Boundaries: a lid and a pin made here and built by the FEA solid route for real; the measure alone on boxes of triangles.
# Collaborates with: meshpipeline.engineer.parts_through, engineer/routes/gmsh_fea.py, engineer/spot.py, engines/fea_joined.py, engines/fea_engineer.py.
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import parts_through as THROUGH
from meshpipeline.engineer import session as S
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engines import fea_engineer as FE
from meshpipeline.engines import fea_joined as FJ
from meshpipeline.engines.gmsh.msh_file import MshFile

gmsh = pytest.importorskip("gmsh")
SIZE = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0}]


def _box(x0, y0, z0, dx, dy, dz):
    p = np.array([[x0 + i * dx, y0 + j * dy, z0 + k * dz] for i in (0, 1) for j in (0, 1) for k in (0, 1)], float)
    quads = [(0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)]
    return p, np.array([t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])


def _two(a, b):
    (p, s), (q, t) = _box(*a), _box(*b)
    return THROUGH.through(np.vstack([p, q]), s, t + len(p), 1e-6)


def test_two_skins_are_as_deep_in_each_other_as_they_are():
    one = (0, 0, 0, 10, 10, 10)
    assert _two(one, (10, 0, 0, 10, 10, 10)) is None                      # they touch
    assert _two(one, (10.2, 0, 0, 10, 10, 10)) is None
    assert _two(one, (9.7, 2, 2, 10, 5, 5))["depth"] == pytest.approx(0.3)
    assert _two(one, (4, 4, 4, 2, 2, 2))["depth"] == pytest.approx(4.0)     # one whole inside the other: nothing crosses
    assert _two(one, (4, 4, -5, 2, 2, 20))["depth"] == pytest.approx(5.0, abs=1.1)      # a bar right through, no corner inside


def _built(run, r_pin, r_hole, controls=SIZE, name="b1"):
    """A lid 5 mm thick with a hole, and a pin through it, each part on its own."""
    step = run / "lid_and_pin.step"
    if not step.exists():
        gmsh.initialize(["-noenv"], interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            o = gmsh.model.occ
            o.cut([(3, o.addBox(-10, -10, 0, 20, 20, 5))], [(3, o.addCylinder(0, 0, -1, 0, 0, 7, r_hole))])
            o.addCylinder(0, 0, -5, 0, 0, 15, r_pin)
            o.synchronize()
            gmsh.write(str(step))
        finally:
            gmsh.finalize()
    route = GmshFea(str(step))
    route.reading = {"bond": False}
    if name == "b1":
        route.scene(run)
    return route.build(run, name, controls)


def _through(got):
    return json.loads(open(got.facts_path, encoding="utf-8").read())["joints"][THROUGH.ROWS]


def test_a_press_fit_the_cad_has_is_told_and_does_not_stop_the_build(tmp_path):
    got = _built(tmp_path, 5.2, 5.0)
    assert got.ok, got.error
    row, = _through(got)
    assert row["parts"] == ["P1", "P2"] and not row["mesh_only"] and row["in_the_cad_mm"] == pytest.approx(0.2, abs=0.01)
    assert 0.2 <= row["depth_mm"] <= 0.2 + sum(row["off_the_cad_mm"]) + 0.001
    said, = FJ.through_said([row], {"P1": "lid", "P2": "pin"})
    assert said.startswith("The lid and the pin go through each other in the mesh, 0.2") and said.endswith("In the CAD they overlap too, by 0.2 mm.")
    # what Opus reads with the build, and the user's list of the real delivery, where it stands first
    scene = SimpleNamespace(facts={"parts": [{"id": "P1", "name": "lid"}, {"id": "P2", "name": "pin"}]})
    joints = json.loads(open(got.facts_path, encoding="utf-8").read())["joints"]
    numbers = S.EngineerSession._joined(SimpleNamespace(_ensure_scene=lambda: scene), joints)
    told, = numbers["joined_parts"]["parts_through_each_other"]
    assert told["names"] == ["lid", "pin"] and told["depth_mm"] == row["depth_mm"] and told["in_the_cad_mm"] == row["in_the_cad_mm"]
    ws = tmp_path / "ws"
    ws.mkdir()
    FE.write_delivery(ws, Path(got.mesh_path), controls=SIZE, report="", panel=FE.panel_numbers({"numbers": numbers}))
    assert FE.joined_said(ws)[0] == said
    # the same from the mesh file, as a rework reads it: what its base had is not held against it, what is new is
    msh = MshFile.read(got.mesh_path)
    again, = THROUGH.measured(msh, tmp_path / "scene" / "scene.json")
    assert again["depth_mm"] == pytest.approx(row["depth_mm"], rel=0.05)
    mine = {**row, "mesh_only": True, "in_the_cad_mm": 0.0}
    job, facts, result = {"scene": str(tmp_path / "scene" / "scene.json")}, {}, {"notes": []}
    assert THROUGH.rework(msh, job, facts, result, {"joints": {THROUGH.ROWS: [mine]}}, changed=False) == ""
    assert facts["joints"][THROUGH.ROWS] == [mine]


@pytest.mark.parametrize("scripted", [False, True])
def test_a_crossing_the_cad_does_not_have_is_a_stop_filled_or_scripted(tmp_path, scripted):
    first = SIZE[0] if not scripted else {
        "id": "C1", "op": "script", "for": "solid", "code": "gmsh.option.setNumber('Mesh.MeshSizeMax', 3)\ngmsh.model.mesh.generate(3)"}
    controls = [first, {"id": "C2", "op": "order", "order": 1}]
    got = _built(tmp_path, 5.0, 5.01, controls)
    stop = SPOT.read(tmp_path / "builds" / "b1")
    assert not got.ok and stop["kind"] == "crossing" and got.error.startswith("stopped at one spot: the meshes of P1 and P2 go through each other")
    assert "in the CAD they do not" in got.error and stop["parts"] == ["P1", "P2"] and stop["surface_kept"]
    row, = stop["parts_through_each_other"]
    assert row["in_the_cad_mm"] == 0 and row["apart_in_the_cad_mm"] == pytest.approx(0.01, abs=1e-4) and row["depth_mm"] > 0
    assert len(stop["at_mm"]) == len(stop["pairs"]) >= 1 and not any(p["touch_in_the_cad"] for p in stop["pairs"])
    ways = SPOT.ways(stop)
    assert {"again", "size", "apart", "script", "resurface", "repair"} <= set(ways) and not ways["script"].cannot
    assert "the user is told" in ways["again"].says and "size_mm" in " ".join(ways["size"].needs)
    # Opus has it filled in this same surface, told of it: it goes out so, and the user reads it
    fix = {"id": "C9", "base": "b1", **SPOT.own({"how": "again", "by": "delaunay", "why": "left"}, stop)}
    got = _built(tmp_path, 5.0, 5.01, [*controls, fix], "b2")
    assert got.ok, got.error
    row, = _through(got)
    assert row["left_as_is"] and any("Left as it is, as asked" in n for n in got.notes)
    # a rework is held to what its base had: this crossing in the base is no fault of it, a new one is
    job, result, msh = {"scene": str(tmp_path / "scene" / "scene.json")}, {"notes": []}, MshFile.read(got.mesh_path)
    assert THROUGH.rework(msh, job, {}, result, {"joints": {THROUGH.ROWS: [row]}}, changed=True) == ""
    assert "P1 and P2 go through each other" in THROUGH.rework(msh, job, {}, result, {"joints": {THROUGH.ROWS: []}}, changed=True)
    assembly = {FJ.ROWS: []}
    FE._joined_said(assembly, {"P1": "lid", "P2": "pin"}, [row])
    assert assembly["joined_said"][0].startswith("The lid and the pin go through each other in the mesh, 0.0")
    assert assembly["joined_said"][0].endswith("In the CAD they do not. It was left as it is.")


def test_two_round_faces_that_touch_in_the_cad_are_told_and_do_not_stop_the_build(tmp_path):
    """They cross at every size: a stop there would have no way on but to leave it."""
    got = _built(tmp_path, 5.0, 5.0)
    assert got.ok, got.error
    row, = _through(got)
    assert row["apart_in_the_cad_mm"] == 0 and 0 < row["depth_mm"] <= sum(row["off_the_cad_mm"]) + row["known_to_mm"]
    said, = FJ.through_said([row], {"P1": "lid", "P2": "pin"})
    assert said.startswith("The lid and the pin go through each other in the mesh, 0.0") and said.endswith("In the CAD they only touch.")


def test_a_finer_size_there_frees_two_parts_that_stand_apart_in_the_cad(tmp_path):
    flat = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0}, {"id": "C2", "op": "order", "order": 1}]
    got = _built(tmp_path, 5.0, 5.01, flat)
    stop = SPOT.read(tmp_path / "builds" / "b1")
    assert not got.ok and stop["parts_through_each_other"][0]["apart_in_the_cad_mm"] == pytest.approx(0.01, abs=1e-4)
    fix = {"id": "C9", "base": "b1", **SPOT.own({"how": "size", "size_mm": 0.5, "faces": ["F7", "F8"], "why": "finer"}, stop)}
    got = _built(tmp_path, 5.0, 5.01, [*flat, fix], "b2")
    assert got.ok, got.error
    assert _through(got) == []
