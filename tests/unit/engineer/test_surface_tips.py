"""A sharp tip gmsh leaves out of the surface mesh, or makes flat, is meshed again up to its point (engineer/surface_tips)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import surface_cross as CROSS  # noqa: E402
from meshpipeline.engineer import surface_tips as TIPS  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _mesh(size: float) -> None:
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.model.mesh.generate(2)


def _volume(X: np.ndarray, T: np.ndarray) -> float:
    from meshpipeline.cad.ingest.surface import _consistent_flips
    T = T.copy()
    turned = np.asarray(_consistent_flips(T)).astype(bool)
    T[turned] = T[turned][:, [0, 2, 1]]
    return abs(float(np.einsum("ij,ij->i", X[T[:, 0]], np.cross(X[T[:, 1]], X[T[:, 2]])).sum())) / 6.0


def _height() -> float:
    """How high the sound triangles reach (two that lie on each other hold nothing)."""
    X, T, _own = CROSS.surface(gmsh)
    _u, which, n = np.unique(np.sort(T, axis=1), axis=0, return_inverse=True, return_counts=True)
    return float(X[np.unique(T[n[np.asarray(which).ravel()] == 1])][:, 2].max())


@pytest.mark.parametrize(("radius", "height", "size"), [(5, 100, 12), (3, 170, 12), (12, 170, 16)])
def test_a_lost_cone_tip_is_meshed_to_its_point_and_the_volume_fills(model, radius, height, size):
    gmsh.model.occ.addCone(0, 0, 0, 0, 0, height, radius, 0)
    _mesh(size)
    if not TIPS.lost_tips(gmsh):
        pytest.skip("this gmsh meshes the tip")
    assert _height() < 0.999 * height
    assert TIPS.make_tips(gmsh) == 1
    assert _height() == pytest.approx(height) and not TIPS.lost_tips(gmsh)
    X, T, _own = CROSS.surface(gmsh)
    edges = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    assert (np.unique(edges, axis=0, return_counts=True)[1] == 2).all()
    assert CROSS.find(gmsh)["count"] == 0
    # every point is on the CAD
    r = np.linalg.norm(X[np.unique(T)][:, :2], axis=1)
    assert (r <= radius * (1 - X[np.unique(T)][:, 2] / height) + 1e-6 * height).all()
    assert 0.6 < _volume(X, T) / (np.pi * radius ** 2 * height / 3) <= 1.0
    gmsh.model.mesh.generate(3)
    tets = np.asarray(gmsh.model.mesh.getElementsByType(4)[1])
    assert len(tets) and gmsh.model.mesh.getNode(int(max(tets, key=lambda n: gmsh.model.mesh.getNode(int(n))[0][2])))[0][2] \
        == pytest.approx(height)


def test_a_tip_where_two_faces_meet_keeps_its_edges_on_the_curves(model):
    # (a four-sided needle: four flat faces, four edges to the point)
    base = [gmsh.model.occ.addPoint(x, y, 0) for x, y in ((3, 0), (0, 3), (-3, 0), (0, -3))]
    top = gmsh.model.occ.addPoint(0, 0, 170)
    low = [gmsh.model.occ.addLine(base[i], base[(i + 1) % 4]) for i in range(4)]
    up = [gmsh.model.occ.addLine(p, top) for p in base]
    faces = [gmsh.model.occ.addPlaneSurface([gmsh.model.occ.addCurveLoop([low[i], up[(i + 1) % 4], up[i]])])
             for i in range(4)] + [gmsh.model.occ.addPlaneSurface([gmsh.model.occ.addCurveLoop(low)])]
    gmsh.model.occ.addVolume([gmsh.model.occ.addSurfaceLoop(faces)])
    _mesh(12)
    lost = TIPS.lost_tips(gmsh)
    if not lost:
        pytest.skip("this gmsh meshes the tip")
    made = TIPS.make_tips(gmsh)
    X, T, _own = CROSS.surface(gmsh)
    edges = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    if made:
        assert _height() == pytest.approx(170) and (np.unique(edges, axis=0, return_counts=True)[1] == 2).all()
    else:
        assert TIPS.lost_tips(gmsh)                 # left as it was, and still reported


def test_a_curved_nose_follows_the_cad(model):
    p = [gmsh.model.occ.addPoint(*x) for x in ((0, 0, 0), (4, 0, 0), (0, 0, 120), (3.2, 0, 50))]
    arc = gmsh.model.occ.addBSpline([p[1], p[3], p[2]])
    wire = [gmsh.model.occ.addLine(p[0], p[1]), arc, gmsh.model.occ.addLine(p[2], p[0])]
    face = gmsh.model.occ.addPlaneSurface([gmsh.model.occ.addCurveLoop(wire)])
    gmsh.model.occ.revolve([(2, face)], 0, 0, 0, 0, 0, 1, 2 * np.pi)
    gmsh.model.occ.synchronize()
    gmsh.model.occ.remove([(2, face)], recursive=False)
    _mesh(12)
    if not TIPS.lost_tips(gmsh):
        pytest.skip("this gmsh meshes the tip")
    TIPS.make_tips(gmsh)
    assert _height() == pytest.approx(120) and CROSS.find(gmsh)["count"] == 0


def test_a_part_with_every_point_meshed_is_not_touched(model):
    gmsh.model.occ.addCone(0, 0, 0, 0, 0, 40, 30, 0)
    gmsh.model.occ.addSphere(100, 0, 0, 10)
    gmsh.model.occ.addBox(200, 0, 0, 10, 10, 10)
    _mesh(5)
    before = CROSS.surface(gmsh)[1]
    assert not TIPS.lost_tips(gmsh) and TIPS.make_tips(gmsh) == 0
    assert np.array_equal(before, CROSS.surface(gmsh)[1])


def test_a_ring_that_does_not_go_round_is_refused():
    a = np.linspace(0, 2 * np.pi, 8, endpoint=False)
    ring = np.column_stack([np.cos(a), np.sin(a), np.zeros(8)])
    tip = np.array([0, 0, 5.0])
    assert TIPS._goes_round(ring, tip)
    assert not TIPS._goes_round(ring[[0, 2, 1, 3, 4, 5, 6, 7]], tip)       # it turns back on itself
    assert not TIPS._goes_round(ring * [1, 0, 1], tip)                     # flat
    assert TIPS._loop(np.array([[1, 2], [2, 3], [3, 1]])) and TIPS._loop(np.array([[1, 2], [2, 3]])) is None


def test_a_tip_is_made_the_same_way_on_a_part_of_any_size(model):
    """The rings go by the mesh's own ring round the tip: neither the scale nor a large body beside it changes them."""
    def points(scale: float, beside: bool) -> int:
        gmsh.clear()
        gmsh.model.occ.addCone(0, 0, 0, 0, 0, 100 * scale, 5 * scale, 0)
        if beside:
            gmsh.model.occ.addBox(300 * scale, 0, 0, 1e5 * scale, 1e4 * scale, 1e4 * scale)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 1e9)
        gmsh.model.mesh.setSize(gmsh.model.getEntities(0), 1e4 * scale)
        gmsh.model.mesh.setSize(gmsh.model.getBoundary([(3, 1)], recursive=True), 12 * scale)
        gmsh.model.mesh.generate(2)
        if not TIPS.lost_tips(gmsh):
            pytest.skip("this gmsh meshes the tip")
        before = len(gmsh.model.mesh.getNodes()[0])
        assert TIPS.make_tips(gmsh) == 1 and not TIPS.lost_tips(gmsh)
        return len(gmsh.model.mesh.getNodes()[0]) - before

    # (gmsh's own mesh of the same cone differs from one scale to the next, so the counts are only near each other)
    n = [points(1.0, False), points(0.05, False), points(100.0, False), points(1.0, True)]
    assert min(n) > 0 and max(n) <= 3 * min(n), n


def test_a_lost_tip_is_a_fact_of_the_build_with_its_place_and_no_advice(tmp_path):
    import json
    from pathlib import Path

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea

    cad = tmp_path / "cone.step"
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        gmsh.model.occ.addCone(0, 0, 0, 0, 0, 100, 5, 0)
        gmsh.model.occ.synchronize()
        gmsh.write(str(cad))
    finally:
        gmsh.finalize()
    route = GmshFea(str(cad), threads=1)
    route.scene(tmp_path)
    r = route.build(tmp_path, "b1", [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1},
                                     {"id": "C2", "op": "size", "where": ["all"], "size_mm": 12.0}])
    if not r.ok:                                        # (it stopped instead: the stop says it)
        lost = json.loads((tmp_path / "builds" / "b1" / "spot.json").read_text())["lost_tips"]
        assert lost[0]["at_mm"] == [0.0, 0.0, 100.0]
        return
    facts = json.loads(Path(r.facts_path).read_text())
    reach = float(np.load(r.arrays_path)["X"][:, 2].max()) if "X" in np.load(r.arrays_path).files else None
    if not facts.get("lost_tips"):
        assert reach is None or reach == pytest.approx(100, abs=0.1)
        pytest.skip("the tip is in the mesh at this size")
    (tip,) = facts["lost_tips"]
    assert tip["at_mm"] == [0.0, 0.0, 100.0] and tip["mm"] > 1 and tip["faces"]
    (said,) = [n for n in r.notes if "sharp tip" in n]
    assert "not in the mesh" in said and "[0.0, 0.0, 100.0]" in said and "finer" not in said


def test_a_mesh_that_reaches_every_tip_says_nothing(model):
    model.model.occ.addBox(0, 0, 0, 10, 10, 10)
    _mesh(4.0)
    assert TIPS.measured(model) == []
    TIPS.measure(model)
    assert TIPS.measured(model) == []
