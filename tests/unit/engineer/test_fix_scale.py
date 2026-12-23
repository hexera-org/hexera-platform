# Responsibility: Verify that fixing a spot (contracts/fix_spot) does not depend on a part's size, its file's unit, how many
#   places failed or how many bodies touch.
# Boundaries: gmsh's real builds and the real locked box on made-up parts; the flow meshers' own programs are not run.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import foam_spot as FS
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer import surface_fix as SF
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.sandbox import picture_jail

jailed = pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")


def _lying(path, k: float) -> str:
    """A roller lying in a round trough of a slightly larger radius, drawn k times as large: they touch along one line."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        block, trough = occ.addBox(0, 0, 0, 40 * k, 40 * k, 20 * k), occ.addCylinder(20 * k, -k, 25 * k, 0, 42 * k, 0, 15 * k)
        occ.cut([(3, block)], [(3, trough)])
        occ.addCylinder(20 * k, 5 * k, 24.5 * k, 0, 30 * k, 0, 14.5 * k)
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return str(path)


# (the part's size, what one of its file's units is in mm)
@pytest.mark.parametrize(("k", "unit"), [(0.05, 1.0), (100.0, 1.0), (0.05, 25.4)], ids=["small", "large", "inches"])
def test_a_solid_stops_and_is_fixed_at_any_size(tmp_path, k, unit):
    route = GmshFea(_lying(tmp_path / "lying.step", k), unit, threads=2)
    route.scene(tmp_path)
    size = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1},
            {"id": "C2", "op": "size", "where": ["all"], "size_mm": 4.0 * k * unit}]
    r = route.build(tmp_path, "b1", size)
    at = SPOT.read(tmp_path / "builds" / "b1")
    assert not r.ok and at["they_touch_in_the_cad"] and at["parts"] == ["P1", "P2"], (r.error, at)
    top = 40.0 * k * unit
    assert all(-1e-3 * top <= v <= 1.001 * top for p in at["at_mm"] for v in p)
    r = route.build(tmp_path, "b2", [*size, {"id": "C3", "op": "fix_spot", "base": "b1", "how": "fill_apart", "parts": ["P2"]}])
    assert r.ok and r.elements > 0, r.error
    # and a face made again at a size of its own, which grows away as the rest does
    fix = {"id": "C3", "op": "fix_spot", "base": "b1", "how": "remesh", "faces": at["faces"][:1], "size_mm": 2.0 * k * unit}
    route.build(tmp_path, "b3", [*size, fix])
    row = [x for x in json.loads((tmp_path / "builds" / "b3" / "result.json").read_text())["applied"] if x["id"] == "C3"]
    assert row and row[0]["done"], row


def test_more_touching_bodies_than_a_dozen_are_all_asked_of_the_cad():
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ, n = gmsh.model.occ, 20
        plate = occ.addBox(0, 0, 0, 10 * n, 10, 2)
        blocks = [occ.addBox(10 * i + 1, 1, 2, 8, 8, 5) for i in range(n)]
        occ.synchronize()

        def face(v, z):
            return next(t for _d, t in gmsh.model.getBoundary([(3, v)], oriented=False)
                        if abs(gmsh.model.occ.getCenterOfMass(2, t)[2] - z) < 1e-6)
        pairs = [(face(plate, 2), face(b, 2)) for b in blocks]
        apart = (face(plate, 0), face(blocks[0], 7))
        got = SPOT.touching(gmsh, [*pairs, apart])
        assert all(got[p] for p in pairs) and got[apart] is False
    finally:
        gmsh.finalize()


def _plate(tmp_path, k: float, n: int = 40):
    """A square of n x n x 2 triangles, n*k mm a side, as a scene."""
    g = np.arange(n + 1) * k
    X = np.array([[x, y, 0.0] for y in g for x in g])
    q = np.array([[j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i]
                  for j in range(n) for i in range(n)])
    T = np.vstack([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
    (tmp_path / "scene").mkdir()
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=T, F=np.ones(len(T), dtype=np.int64))
    return tmp_path / "scene" / "scene.npz"


@pytest.mark.parametrize("k", [0.05, 1.0, 100.0])
@pytest.mark.parametrize("cell", [True, False], ids=["the_mesher_gives_its_cell", "it_gives_none"])
def test_every_failing_place_is_kept_and_fixed_at_any_size(tmp_path, k, cell):
    npz, out = _plate(tmp_path, k), tmp_path / "builds" / "b1"
    out.mkdir(parents=True)
    # 100 places, 4 triangles apart
    at = [[(4 * i + 2) * k, (4 * j + 2) * k, 0.0] for i in range(10) for j in range(10)]
    rec = FS.say(out, why="w", kind="layered", scene={"faces": [{"id": "F1", "parts": ["P1"]}]}, scene_npz=npz,
                 cell_mm=0.5 * k if cell else None, points_mm=at, count=100)
    assert rec["faces"] == ["F1"] and rec["parts"] == ["P1"]
    if cell:
        assert len(rec["at_mm"]) == 100
        area, _said = FS._area({"base": "b1"}, tmp_path, 0.5 * k)
        assert len(area["spheres"]) == 100 and area["spheres"][0][3] == pytest.approx(FS.REACH_CELLS * 0.5 * k * 1e-3)
        told = FX.told(rec, FS.step(rec), FS.ways(rec))
        assert told["places_in_all"] == 100 and sum(p["how_many"] for p in told["places"]) >= 50 and len(told["places"]) < 20
    else:
        assert rec["triangles_there_mm"] == pytest.approx(k, rel=1e-3)         # (its own measure, never 1 mm)
        # (they lie together, by that measure)
        assert len(rec["at_mm"]) < 100 and sum(p["how_many"] for p in rec["places"]) == 100 == len(rec["all_mm"])


@jailed
@pytest.mark.parametrize("k", [0.05, 100.0])
def test_a_script_changes_the_triangles_at_any_size(tmp_path, k):
    from tests.unit.engineer.test_surface_fix import _box

    from meshpipeline.cad.stl_io import write_stl_binary
    f, C = tmp_path / "input.stl", _box() * k
    write_stl_binary(f, C * 1e-3)
    npz = _plate(tmp_path, k / 4, 4)
    (tmp_path / "builds" / "b1").mkdir(parents=True)
    FS.say(tmp_path / "builds" / "b1", why="w", kind="case", scene={}, scene_npz=npz, cell_mm=None, points_mm=[[k, k, k]], count=1)
    rows: list[dict] = []
    code = ("d = np.linalg.norm(NODES - np.array(SPOT['at_mm'][0]), axis=1)\n"
            "NODES[d.argmin()] -= 0.05 * SPOT['reach_mm']\n")
    was = SF.read(f).P
    SF.scripts(tmp_path, f, [{"id": "C1", "how": "script", "base": "b1", "code": code}], rows)
    now = SF.read(f).P
    assert rows and rows[0]["done"] and len(now) == len(was) == 98
    far = np.linalg.norm(now - was[np.linalg.norm(was[None] - now[:, None], axis=2).argmin(axis=1)], axis=1)
    assert (far > 1e-3 * k).sum() == 1


def test_two_faces_of_one_part_that_lie_on_each_other_are_told_so():
    """One part drawn with a slit of no width: its two walls lie on each other, and no size frees them."""
    import gmsh
    gmsh.initialize(["-v", "0"], interruptible=False)
    try:
        for k in (0.05, 1.0, 100.0):
            gmsh.clear()
            occ = gmsh.model.occ
            occ.addBox(0, 0, 0, 10 * k, 10 * k, 10 * k)
            occ.addBox(10 * k, 0, 0, 10 * k, 10 * k, 5 * k)
            occ.synchronize()
            end = {round(gmsh.model.occ.getCenterOfMass(2, f)[0] / k, 6): f for f in _faces_of(gmsh, 1)}[10.0]
            foot = {round(gmsh.model.occ.getCenterOfMass(2, f)[0] / k, 6): f for f in _faces_of(gmsh, 2)}[10.0]
            top = next(f for f in _faces_of(gmsh, 1) if abs(gmsh.model.occ.getCenterOfMass(2, f)[2] - 10 * k) < 1e-6 * k)
            gmsh.option.setNumber("Mesh.MeshSizeMax", 3 * k)
            gmsh.model.mesh.generate(2)
            near = SPOT.SAME * 25 * k
            assert SPOT.lies_on(gmsh, end, foot, near) and not SPOT.lies_on(gmsh, top, end, near)
    finally:
        gmsh.finalize()


def _faces_of(gmsh, part):
    return [abs(t) for _d, t in gmsh.model.getBoundary([(3, part)], oriented=False)]
