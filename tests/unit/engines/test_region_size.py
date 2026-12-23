# Responsibility: Verify that a size asked at a place (a region, a face, an edge) grows back evenly with the distance from it in every mesher that takes one: gmsh's fields, the size law inside a part, and the steps of an octree.
# Boundaries: numbers and written dictionaries only; no mesher runs.
# Collaborates with: engines/region_size.py, engines/bodyfit/internal_plan.py, engines/cfmesh/cfmesh_runner.py.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import region_size as RS
from meshpipeline.engines.bodyfit import internal_mesh as IM
from meshpipeline.engines.bodyfit import internal_plan as IP

#: a tap's cylinder across a pipe's wall (metres), its size, and the wall's own size round it
TAP = {"cylinder": [0.25, 0, -0.034, 0.25, 0, -0.018, 0.006]}
FINE, WALL = 0.00067, 0.0025


def _spec():
    return {"max_m": 0.01, "size_growth": 1.2, "regions": [{**TAP, "m": FINE, "id": "C6"}]}


def _ring(r, n=72, z=-25.0):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.column_stack([250 + r * np.cos(a), r * np.sin(a), np.full(n, z)])


def test_the_size_round_a_hole_is_the_same_all_the_way_round_and_grows_evenly_to_the_walls(tmp_path):
    # the wall's own points stand 0.5 mm apart: closer to each other than the region's edge is to most of them
    g = np.arange(-20, 20.1, 0.5)
    P = np.stack(np.meshgrid(250 + g, g, [-25.0], indexing="ij"), -1).reshape(-1, 3)
    law = IM.law_of(tmp_path, _spec(), P, np.full(len(P), WALL * 1e3), np.zeros(len(P)))
    last = 0.0
    for r in np.arange(0, 15, 0.5):
        h = law.many(_ring(r))
        assert np.ptp(h) < 1e-9, f"{r} mm from the hole's axis: {h.min():.3f} to {h.max():.3f} mm"
        assert h[0] == pytest.approx(min(0.67 + 0.2 * max(r - 6.0, 0.0), 2.5))
        assert h[0] == pytest.approx(law(*_ring(r)[0])) and last <= h[0] <= last + 0.2 * 0.5 + 1e-9 or r == 0
        last = h[0]
    # the smallest within a distance is never over what stands there
    near = law.many(_ring(12.0), within=2.0)
    assert np.allclose(near, 0.67 + 0.2 * 4.0)


def test_an_edge_and_a_face_hold_their_size_and_grow_back_from_it(tmp_path):
    a = np.linspace(0, 2 * np.pi, 24)                 # an edge as the part's picture draws it: 24 points round
    rim = np.column_stack([0.25 + 0.004 * np.cos(a), 0.004 * np.sin(a), np.full(24, -0.025)])
    pts, holds = RS.along(rim, np.full(24, 7), FINE)
    d = np.linalg.norm(np.diff(pts[:-24], axis=0), axis=1)
    assert len(pts) > 24 and d.max() <= RS.APART * FINE * (1 + 1e-6)
    apart, _hold = RS.along(np.vstack([rim, rim + [0.1, 0, 0]]), np.repeat([7, 8], 24), FINE)
    assert not ((apart[:, 0] > 0.26) & (apart[:, 0] < 0.34)).any()              # (two edges are not joined up)
    square = np.array([[[0, 0, 0], [0.05, 0, 0], [0.05, 0.05, 0]], [[0, 0, 0], [0.05, 0.05, 0], [0, 0.05, 0]]])
    over, hold = RS.over(square, 0.001)
    assert len(over) <= 2 * RS.MOST_POINTS
    RS.write(tmp_path, [{"points": pts, "m": FINE, "hold_m": holds}, {"points": over, "m": 0.001, "hold_m": hold}])
    law = IM.law_of(tmp_path, {"max_m": 0.01}, np.array([[1e6, 0, 0]]), np.array([10.0]), np.zeros(1))
    for r in (4.0, 5.0, 8.0, 14.0):
        h = law.many(_ring(r))
        assert np.ptp(h) < 0.02 and h.mean() == pytest.approx(0.67 + 0.2 * (r - 4.0), abs=0.05)
    X = np.array([[10.3, 20.7, 0.0], [33.3, 1.9, 0.0], [25, 25, 5.0]])           # on the face, and 5 mm off it
    assert np.allclose(law.many(X), [1.0, 1.0, 2.0], atol=0.06)
    RS.write(tmp_path, [])
    assert not (tmp_path / RS.FILE).exists()


def test_the_size_file_keeps_the_walls_own_points_only(tmp_path):
    IP.write_sizes(tmp_path / IP.SIZE_FILE, [[0, 0, 0]], [0.004], [0.01])
    spec = {**_spec(), "size_file": IP.SIZE_FILE}
    law = IM.size_law(tmp_path, spec)
    assert law(3, 1, 250, 0, -25, 1e22) == pytest.approx(0.67)
    assert law.many(np.array([[250.0, 0, -25]]))[0] == pytest.approx(0.67)


def test_the_fields_outside_a_body_grow_at_the_plans_rate_from_the_region():
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit.bodyfit_mesh import region_fields
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(-60, -60, -60, 120, 120, 120)
        gmsh.model.occ.synchronize()
        spec = {"growth_rate": 0.15, "regions": [
            {"cylinder": [0, 0, -0.01, 0, 0, 0.01, 0.006], "m": 0.002}, {"sphere": [0, 0, 0, 0.006], "m": 0.002},
            {"box": [-0.006, -0.006, -0.006, 0.006, 0.006, 0.006], "m": 0.002}, {"m": 0.002}]}
        ids = region_fields(gmsh.model.mesh.field, spec, 40.0)
        assert len(ids) == 3
        for i in ids:
            gmsh.model.mesh.field.setAsBackgroundMesh(i)
            gmsh.option.setNumber("Mesh.MeshSizeMax", 40)
            got = [gmsh.model.mesh.field.getType(i)]
            assert got[0] in ("MathEval", "Ball", "Box") and (got[0] == "MathEval" or gmsh.model.mesh.field.getNumber(
                i, "Thickness") == pytest.approx((40 - 2) / 0.15))
    finally:
        gmsh.finalize()


def test_an_octree_goes_back_to_its_background_a_few_cells_of_each_size_at_a_time():
    from meshpipeline.engines.cfmesh import cfmesh_runner as C
    steps = RS.halvings({"sphere": [0, 0, 0, 5.0]}, 1.0, 10.0, cells=3)
    assert [c for _r, c in steps] == [1.0, 2.0, 4.0, 8.0]
    assert [r["sphere"][3] for r, _c in steps] == [5.0, 11.0, 23.0, 47.0]        # 3 cells of each more
    own = [{"name": "C2_0", "type": "cone", "cellSize": 0.001, "p0": [0, 0, 0], "p1": [0.1, 0, 0], "radius0": 0.01,
            "radius1": 0.02}, {"name": "b", "type": "box", "cellSize": 0.002, "centre": [0, 0, 0], "lengthX": 0.01,
                               "lengthY": 0.02, "lengthZ": 0.03}, {"name": "l", "type": "line", "cellSize": 0.001}]
    got = C._stepped(own, 0.0041)
    assert [(g["name"], g["cellSize"]) for g in got] == [("C2_0", 0.001), ("C2_0_step1", 0.002), ("C2_0_step2", 0.004),
                                                         ("b", 0.002), ("b_step1", 0.004), ("l", 0.001)]
    assert got[1]["p0"] == pytest.approx([-0.006, 0, 0]) and got[1]["radius1"] == pytest.approx(0.026)
    assert got[4]["lengthX"] == pytest.approx(0.034) and got[0] == own[0]
    assert len(C._object_refinement_blocks(got)) == 5


def test_snappys_region_is_its_own_shape_never_the_box_round_it():
    from meshpipeline.engineer.routes.hexcore import _region_m
    text = RS.foam_shape(_region_m({"cylinder": [250, 0, -34, 250, 0, -18, 6]}))
    assert text == "type searchableCylinder; point1 (0.25 0 -0.034); point2 (0.25 0 -0.018); radius 0.006;"
    assert RS.foam_shape({"nothing": 1}) == ""


def test_the_hex_cores_cubes_go_as_fine_as_a_region_asks():
    from meshpipeline.engines.bodyfit import hexcore as HX
    spec = {"wall_m": WALL, "far_m": 0.01, "domain_min": [0, 0, 0], "domain_max": [1, 1, 1], "growth_rate": 0.2,
            "regions": [{**TAP, "m": FINE}, {**TAP, "m": 0.005}]}
    core = HX.plan_core(spec)
    cube = [core["cube_max_m"] / 2 ** k for k in core["region_levels"]]
    assert cube == [pytest.approx(WALL / 4), pytest.approx(0.005)] and core["cube_min_m"] == WALL
