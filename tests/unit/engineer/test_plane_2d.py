# Responsibility: Verify 2D is a setting of the FEA and the CFD card: a plate meshed flat (its area, its groups, its
#   thickness), a part that is no one section refused with its numbers, a whole run of Opus's delivered, and the outline a
#   2D flow is cut from.
# Boundaries: real gmsh and the real FE.drive; the models are recorded; cfMesh itself needs its container (lab).
from __future__ import annotations

import asyncio
import json
import math
import re
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import mesh_as as MA
from meshpipeline.sandbox import picture_jail


def _part(folder, name="plate", tall=False):
    import gmsh
    path = folder / f"{name}.step"
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        occ = gmsh.model.occ
        occ.cut([(3, occ.addBox(-50, -20, 0, 100, 40, 3))], [(3, occ.addCylinder(0, 0, -1, 0, 0, 9, 8))])
        if tall:
            occ.fuse(occ.getEntities(3), [(3, occ.addBox(20, -10, 3, 20, 20, 15))])
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


def _build(tmp_path, cad, controls):
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = GmshFea(str(cad), 1.0)
    route.scene(tmp_path / "run")
    return route.build(tmp_path / "run", "b1", controls)


C = [{"id": "C1", "op": "mesh_as", "where": ["all"], "as": MA.PLANE_STRESS},
     {"id": "C2", "op": "size", "where": ["all"], "size_mm": 3.0},
     {"id": "C3", "op": "group", "name": "HOLE", "faces": ["F7"]}]


@pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")
def test_opuss_own_script_meshes_the_section_and_its_failure_is_a_stop_there(tmp_path):
    """At every failure Opus has its own script (Areen, 22 Dec): a flat section's was told and never run."""
    from meshpipeline.contracts import fix_spot as FX
    from meshpipeline.engineer import plane_spot as PS
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    code = "for f in FACES:\n    gmsh.model.mesh.setAlgorithm(2, f, 5)\ngmsh.model.mesh.generate(2)\nprint('mine')"
    cad = _part(tmp_path)
    got = _build(tmp_path, cad, [*C, {"id": "C4", **PS.own({"how": "script", "code": code}, {})}])
    assert got.ok, got.error
    row = next(r for r in got.applied if r["id"] == "C4")
    assert row["done"] and "meshed by the script" in row["note"] and "it printed:\nmine" in row["note"]
    route, run = GmshFea(str(cad), 1.0), tmp_path / "run"
    bad = route.build(run, "b2", [*C, {"id": "C4", "op": "script", "code": "raise ValueError('my own words')"}])
    assert not bad.ok and "my own words" in bad.error
    route.unforeseen(run, "b2", bad.error)
    stop = FX.read(run / "builds" / "b2")
    assert route.fixer_of(stop) is PS and PS.ways(stop)["script"].needs == ("code",) and not PS.ways(stop)["size"].cannot
    assert route.fixer_of({"kind": "volume"}) is route.fixer


def test_a_plate_is_meshed_on_its_section(tmp_path):
    got = _build(tmp_path, _part(tmp_path), C)
    assert got.ok, got.error
    deck = (tmp_path / "run/builds/b1/plane/mesh.inp").read_text()
    xy = {int(a): (float(b), float(c)) for a, b, c in re.findall(r"^(\d+), (\S+), (\S+), 0\.$", deck, re.M)}
    rows = re.search(r"TYPE=CPS8, ELSET=EALL\n((?:\d[^\n]*\n)+)", deck).group(1).splitlines()
    area = 0.0
    for r in rows:
        p = np.array([xy[int(n)] for n in r.split(",")[1:5]])
        a = 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))
        assert a > 0, "a solver reads them counter-clockwise"
        area += a
    assert area * 1e6 == pytest.approx(4000 - math.pi * 64, rel=0.01)
    assert "*NSET, NSET=HOLE" in deck and "*SURFACE, NAME=HOLE_EDGE" in deck
    assert all(r["done"] for r in got.applied), got.applied
    assert "3 mm thick" in got.applied[0]["note"]


def test_a_hole_sized_by_hand_is_that_size_in_2d_too_coarser_or_finer(tmp_path):
    """(Our own 12 elements round a hole of 8 mm radius are 4.2 mm.)"""
    path = _part(tmp_path)
    for size in (6.5, 1.5):
        at = tmp_path / f"at{size}"
        got = _build(at, path, [*C[:2], {"id": "C3", "op": "size", "where": ["F7"], "size_mm": size},
                                {"id": "C4", "op": "elements", "kind": "tetrahedra", "order": 1}])
        assert got.ok and all(r["done"] for r in got.applied), (got.error, got.applied)
        deck = (at / "run/builds/b1/plane/mesh.inp").read_text()
        xy = np.array([[float(b), float(c)] for b, c in re.findall(r"^\d+, (\S+), (\S+), 0\.$", deck, re.M)]) * 1e3
        r = np.hypot(*(xy - xy.mean(axis=0) * 0).T)
        round_it = int((np.abs(r - np.sort(r)[0]) < 1e-3).sum())
        assert round_it == pytest.approx(2 * math.pi * 8 / size, abs=1), (size, round_it)


def test_a_part_that_is_no_one_section_is_refused_with_its_numbers(tmp_path):
    got = _build(tmp_path, _part(tmp_path, "tall", tall=True), C[:2])
    assert not got.ok and "not one section thick" in got.error and "mm3" in got.error


def test_a_2d_run_is_built_looked_at_and_delivered_by_opus(tmp_path, monkeypatch):
    from tests.unit.engineer.recorded import Recorded, checker_passes, decide, reply, user
    from tests.unit.engineer.test_engineer_live import _Run, _stage

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import ports
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.engines.gmsh.viewer_surface import read_msh
    from meshpipeline.pipeline import opus_run as OR
    said = "2D plane stress, 3 mm elements."
    lines = [{"id": "A1", "says": "about 3 mm", "kind": "asked", "tolerance_pct": 60, "target": 3.0,
              "measure": {"what": "element_size", "where": ["all"]}}]
    engineer = Recorded([
        reply(("set_mesh_as", {"where": ["all"], "as": MA.PLANE_STRESS}),
              ("set_size", {"where": ["all"], "size_mm": 3, "sources": {"size_mm": user(said)}}),
              ("state_plan", {"message": "A flat plane-stress mesh at 3 mm.", "acceptance": lines}), ("build", {})),
        reply(("look_views", {"show": ["iso"]}), decide("deliver")),
        reply(("report", {"message": "Done: a flat mesh at about 3 mm."}))])
    told: list[str] = []

    async def asay(publish, text, *, op_id="", quoted=()):
        told.append(text)
        return True
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": engineer)
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    ws = tmp_path / "ws"
    _stage(_part(tmp_path), ws)
    state = {"purpose": "structural", OR.RUN_OWNER: OR.OWNER_OPUS, "job_id": "j1", "geometry": {"ref": {"original_filename": "Plate A.step"}},
             "user_notes": [{"text": said, "source": "chat", "turn": 1}]}
    ok, _marker, _outcome = asyncio.run(FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run()))
    assert ok, told
    q = json.loads((ws / "quality.json").read_text())
    assert q["fea"]["made_by"] == "engineer" and not q["fatal"] and q["fea"]["plane"]["model"] == MA.PLANE_STRESS
    assert "TYPE=CPS" in (ws / "mesh.inp").read_text() and "** Source: Plate A.step\n" in (ws / "mesh.inp").read_text()
    assert FE.engineer_results(ws)
    seen = read_msh(ws, by_face=True)
    drawn = sum(len(polygons) for _name, polygons, *_rest in seen["patches"])
    assert drawn >= q["cells"], "the viewer draws it"


def test_a_2d_flow_takes_the_parts_outline_and_says_the_axis_when_it_is_another():
    from meshpipeline.engineer.routes.foam_cfd import _section
    a = np.linspace(0, 2 * math.pi, 25)[:-1]
    P = np.c_[np.cos(a), np.sin(a)]
    n = len(P)
    tris = []
    for i in range(n):
        p, q = P[i], P[(i + 1) % n]
        for z, turn in ((0.0, -1), (2.0, 1)):
            tris.append([[0, 0, z], [*p, z], [*q, z]][::turn] if turn == 1 else [[0, 0, z], [*q, z], [*p, z]])
        tris += [[[*p, 0], [*q, 0], [*q, 2]], [[*p, 0], [*q, 2], [*p, 2]]]
    T = np.array(tris, float)
    rim, lo, hi = _section(T, 2)
    assert (len(rim), lo, hi) == (n, 0.0, 2.0)
    assert _section(T, 0) is None and _section(np.roll(T, 1, axis=2), 0) is not None


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("scale", [0.01, 1.0, 100.0])
def test_a_section_across_any_axis_is_turned_into_the_meshers_plane_and_back(axis, scale):
    from meshpipeline.engineer.routes.foam_cfd import _section
    from meshpipeline.engines.cfmesh.cfmesh_runner import turned, turned_back
    box = np.array([[0, 0, 0], [1, 2, 4.0]]) * scale
    c = np.array([[box[i][0], box[j][1], box[k][2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    T = np.array([c[[a, b, d]] for q in quads for a, b, d in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))])
    rim, lo, hi = _section(T, axis)
    assert len(rim) == 4 and hi - lo == pytest.approx([1, 2, 4][axis] * scale)
    flat = turned(rim, axis)
    assert np.ptp(flat[..., 2]) == 0 and np.array_equal(turned_back(flat, axis), rim)
    # a rotation, never a mirror: the triangles keep their outside
    x, y = turned([[1, 0, 0], [0, 1, 0]], axis)
    assert np.array_equal(np.cross(x, y), turned([0, 0, 1], axis))


@pytest.mark.parametrize("scale", [0.01, 1.0, 100.0])
def test_a_thin_sheets_edges_are_read_off_the_sheet_not_the_thick_plate_beside_it(tmp_path, scale):
    import gmsh
    path = tmp_path / "joint.step"
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        occ = gmsh.model.occ
        occ.fragment([(3, occ.addBox(0, 0, 0, 400, 300, 50))], [(3, occ.addBox(200, 0, 50, 1, 300, 200))])
        occ.dilate(occ.getEntities(3), 0, 0, 0, scale, scale, scale)
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    got = _build(tmp_path, path, [{"id": "C1", "op": "mesh_as", "where": ["all"], "as": MA.SHEET},
                                  {"id": "C2", "op": "size", "where": ["P1"], "size_mm": 40 * scale},
                                  {"id": "C3", "op": "size", "where": ["P2"], "size_mm": 12 * scale}])
    assert got.ok, got.error
    facts = json.loads((tmp_path / "run/builds/b1/mesh_facts.json").read_text())
    scene = json.loads((tmp_path / "run/scene/scene.json").read_text())
    thin = [facts["edges"][e["id"]] for e in scene["edges"] if e["parts"] == ["P2"]]
    assert thin and all(r["count"] for r in thin)
    assert max(r["max"] for r in thin) < 20 * scale, "no element of the 50 mm plate among them"
