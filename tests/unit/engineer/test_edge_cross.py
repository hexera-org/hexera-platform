"""Why gmsh cannot mesh a face is measured on its edges and told at the stop (engineer/edge_cross, engineer/spot)."""
from __future__ import annotations

import math

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import edge_cross as EDGES  # noqa: E402
from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402
from meshpipeline.engineer import spot as SPOT  # noqa: E402
from meshpipeline.engineer.gmsh_prep import make_surface  # noqa: E402
from meshpipeline.engines.gmsh import flat_face as FF  # noqa: E402


@pytest.fixture
def g():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
    yield gmsh
    gmsh.finalize()


def _size(mm: float) -> None:
    f = gmsh.model.mesh.field.add("MathEval")
    gmsh.model.mesh.field.setString(f, "F", repr(mm))
    SIZES.set_background(gmsh, f)


def _notched(edge: float):
    """A prism one of whose sides is `edge` long."""
    occ = gmsh.model.occ
    p = [occ.addPoint(*x, 0) for x in ((0, 0), (20, 0), (20, 12), (8 + edge, 15), (8, 15), (0, 12))]
    s = occ.addPlaneSurface([occ.addCurveLoop([occ.addLine(a, b) for a, b in zip(p, p[1:] + p[:1], strict=True)])])
    occ.extrude([(2, s)], 0, 0, 10)
    occ.synchronize()


def _open(part: int = 1) -> int:
    return len(SPOT._one_sided(gmsh, SPOT._skin(gmsh, part)))


def test_the_narrowest_things_at_a_stop_are_told(g):
    _notched(1e-4)
    _size(2.0)
    side = next(f for _d, f in g.model.getEntities(2) if g.model.occ.getMass(2, f) < 0.01)
    rows = EDGES.narrowest(g, [side])
    assert rows[0]["mm"] == pytest.approx(1e-4, rel=0.01)
    assert any(r.get("face") == f"F{side}" and r["mm"] == pytest.approx(1e-4, rel=0.01) for r in rows)


def _rings(gap: float, turn: float = 0.4) -> int:
    """A flat ring `gap` wide between two circles that start at two points."""
    occ = gmsh.model.occ
    a, b = occ.addCircle(0, 0, 0, 10), occ.addCircle(0, 0, 0, 10 - gap)
    occ.rotate([(1, b)], 0, 0, 0, 0, 0, 1, turn)
    s = occ.addPlaneSurface([occ.addCurveLoop([a]), occ.addCurveLoop([b])])
    occ.synchronize()
    return s


def test_edges_that_cross_as_segments_are_named_and_told_as_they_are(g):
    f = _rings(0.1)
    for c, n in ((1, 9), (2, 11)):
        g.model.mesh.setTransfiniteCurve(c, n)
    g.model.mesh.generate(1)
    rows = EDGES.crossed(g, f)
    assert [r["edges"] for r in rows] == [["E1", "E2"]] and rows[0]["apart_mm"] == pytest.approx(0.1, rel=0.01)
    assert rows[0]["segments_mm"] == pytest.approx(2 * 10 * math.sin(math.pi / 8), rel=0.01)
    assert "E1 and E2" in EDGES.words(rows)
    assert "clear" not in EDGES.words(rows) and not any("clear" in k for k in rows[0]), "facts, never what to do"
    n = 60                                  # (each arc now stands 0.014 mm off its segments: less than the two are apart)
    g.model.mesh.clear()
    for c in (1, 2):
        g.model.mesh.setTransfiniteCurve(c, n)
    g.model.mesh.generate(1)
    assert EDGES.crossed(g, f) == []


def test_a_round_face_whose_edges_cross_is_not_unrolled(g):
    occ = g.model.occ
    # (a round skin with a round pipe's end on it: a ring 0.1 mm wide on a cylinder)
    pipe, _ = occ.cut([(3, occ.addCylinder(0, 0, 0, 20, 0, 0, 5))], [(3, occ.addCylinder(-1, 0, 0, 22, 0, 0, 4.9))])
    occ.intersect([(3, occ.addCylinder(0, 0, -20, 0, 0, 40, 12))], pipe)
    occ.synchronize()
    face = next(t for _d, t in g.model.getEntities(2) if g.model.occ.getMass(2, t) < 5 and g.model.getType(2, t) == "Cylinder")
    _size(1.0)
    ring = [abs(c) for _d, c in g.model.getBoundary([(2, face)], oriented=False)]
    for n, crosses in ((5, True), (150, False)):
        g.model.mesh.clear()
        for k, c in enumerate(ring):
            g.model.mesh.setTransfiniteCurve(c, n + k // 2 if g.model.occ.getMass(1, c) > 1 else 2)
        g.model.mesh.generate(1)
        assert bool(EDGES.crossed(g, face)) is crosses
        assert not crosses or face not in {w.face for w in FF._plan(g, SIZES.in_force())}


def test_a_stop_says_which_face_and_which_edges(g, tmp_path):
    f = _rings(0.1)
    g.model.occ.extrude([(2, f)], 0, 0, 5)
    g.model.occ.synchronize()
    for _d, c in g.model.getEntities(1):
        g.model.mesh.setTransfiniteCurve(c, 9 if c % 2 else 11)
    g.model.mesh.generate(1)
    why = RuntimeError("Impossible to recover the edge 19 20")
    # (nothing is looked at past the time the step itself took: told, and the stop goes on)
    stop = SPOT.failed(g, why)
    SPOT.look(g, stop, tmp_path, None)
    assert len(stop.more["faces_not_looked_at"]) == len(stop.faces) == 4 and "edges_that_cross" not in stop.more
    why.took = 60.0
    stop = SPOT.failed(g, why)
    SPOT.look(g, stop, tmp_path, None)
    rows = stop.more["edges_that_cross"]
    assert stop.kind == "surface" and {f"F{f}" for f in stop.faces} == {r["face"] for r in rows} and len(stop.faces) < 4
    assert "crosses itself before any triangle" in str(stop) and stop.more["narrowest_in_the_cad"]


def test_a_face_left_on_edges_split_since_is_made_again_with_the_rest(g):
    g.model.occ.addBox(0, 0, 0, 10, 10, 10)
    g.model.occ.synchronize()
    _size(3.0)
    make_surface(g)
    # (the edge two faces share meshed again finer, as gmsh does for one of them, and a third face stopped at)
    c = 1
    beside = {int(f) for f in g.model.getAdjacencies(1, c)[0]}
    far = next(f for _d, f in g.model.getEntities(2) if f not in beside)
    held = {f: (g.model.mesh.getElementsByType(2, f)[1].reshape(-1, 3), g.model.mesh.getNodes(2, f)) for _d, f in g.model.getEntities(2)}
    seg = FF.steps(g, c).reshape(-1, 2)
    top = int(g.model.mesh.getMaxNodeTag()) + 1
    a, b = (np.asarray(g.model.mesh.getNode(int(n))[0]) for n in seg[0])
    g.model.mesh.addNodes(1, c, [top], (a + b) / 2, [float(g.model.getParametrization(1, c, (a + b) / 2)[0])])
    g.model.mesh.removeElements(1, c)
    g.model.mesh.addElementsByType(c, 1, [], np.concatenate([[seg[0, 0], top, top, seg[0, 1]], seg[1:].ravel()]))
    one = min(beside)
    g.model.mesh.clear([(2, one), (2, far)])
    assert held and SPOT._torn(g) == beside - {one}
    SPOT._rest(g)
    assert _open() == 0 and not SPOT._torn(g)


def test_a_stop_names_the_face_beside_it_whose_edges_gmsh_cut_again(g, tmp_path):
    g.model.occ.addBox(0, 0, 0, 10, 10, 0.05)
    g.model.occ.synchronize()
    c = 1
    a, b = (int(f) for f in g.model.getAdjacencies(1, c)[0])
    far = next(f for _d, f in g.model.getEntities(2) if f != b and not SPOT.curves_of(g, [f]) & SPOT.curves_of(g, [b]))
    (tmp_path / "build.log").write_text("Info    : [ 80%] Meshing surface 77 (Torus, MeshAdapt)\nunrolled: F" + f"{b}=77\n"
                                        "Info    : [ 80%] Serializing surface 77 and refining all its bounding edges\n")
    stop = SPOT.Stopped("Impossible to recover the edge 19 20", [a], [1], [], kind="surface")
    cut = SPOT.cut_beside(g, stop, tmp_path, None)
    assert cut == [f"F{b}"] and stop.faces == [b, a] and f"F{b} came out with triangles inside out" in str(stop)
    assert stop.more["narrowest_in_the_cad"][0]["mm"] == pytest.approx(0.05, rel=0.01)
    # a build that goes on from it knows it too, and a stop elsewhere says nothing of it
    SPOT.say(tmp_path, stop, cut_again=cut)
    nxt = tmp_path / "b2"
    nxt.mkdir()
    for f, says in ((a, True), (far, False)):
        stop = SPOT.Stopped("no", [f], [1], [], kind="surface")
        assert SPOT.cut_beside(g, stop, nxt, tmp_path) == cut
        assert (b in stop.faces) is ("inside out" in str(stop)) is says


def test_only_the_faces_the_log_says_were_begun_are_tried_and_the_one_that_fails_is_named(g, tmp_path, monkeypatch):
    from meshpipeline.engineer import gmsh_prep as PREP
    g.model.occ.addBox(0, 0, 0, 10, 10, 10)
    g.model.occ.synchronize()
    _size(3.0)
    g.model.mesh.generate(1)
    (tmp_path / "build.log").write_text("".join(f"Info    : [ 0%] Meshing surface {f} (Plane, Frontal-Delaunay)\n" for f in (2, 4, 5)))
    real, tried = PREP.surfaces, []

    def surfaces(gm, curves=True):
        shown = [f for _d, f in gm.model.getEntities(2) if gm.model.getVisibility(2, f)]
        tried.append(shown)
        if shown == [4]:
            raise RuntimeError("Impossible to recover the edge 19 20")
        real(gm, curves)
    monkeypatch.setattr(PREP, "surfaces", surfaces)
    why = RuntimeError("Impossible to recover the edge 19 20")
    why.took = 60.0
    stop = SPOT.failed(g, why)
    assert len(stop.faces) == 6
    SPOT.look(g, stop, tmp_path, None)
    assert tried == [[2], [4]] and stop.faces == [4] and "faces_not_looked_at" not in stop.more
    # (none of them fails on its own: said)
    monkeypatch.setattr(PREP, "surfaces", real)
    g.model.mesh.clear([(2, f) for _d, f in g.model.getEntities(2)])
    stop = SPOT.failed(g, why)
    SPOT.look(g, stop, tmp_path, None)
    assert "each of the 3 faces it had begun meshes when it is made on its own" in str(stop)
