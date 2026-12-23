"""A slit whose two walls lie on each other (22 Dec): no element fits between them, so their triangles cross at every
size. "cut_out" joins the two walls and keeps the part's shape, and what is asked beside it afterwards goes through. A slit that
has a width stays open."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from tests.unit.engineer import synthetic_parts as PARTS  # noqa: E402

from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
from meshpipeline.engineer import spot as SPOT  # noqa: E402
from meshpipeline.engineer import surface_cross as CROSS  # noqa: E402
from meshpipeline.engineer import surface_refill as FILL  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402

WALLS = {9, 10}
CUT = {"how": "cut_out"}


def _open(path, size):
    gmsh.model.occ.importShapes(str(path))
    gmsh.model.occ.synchronize()
    for k in ("Mesh.MeshSizeMax", "Mesh.MeshSizeMin"):
        gmsh.option.setNumber(k, size)


@pytest.fixture
def model(tmp_path):
    crack, slot = PARTS.plate_with_a_crack(tmp_path), PARTS.block_with_a_ring_slot(tmp_path, 0.001)
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield {"crack": crack, "slot": slot}
    gmsh.finalize()


def _inside():
    X, T, _own = CROSS.surface(gmsh)
    return abs(CROSS._enclosed(X, T))


def _filled():
    PREP.generate_volumes(gmsh)
    tet = [int(t) for t in gmsh.model.mesh.getElements(3)[1][0]]
    return float(sum(gmsh.model.mesh.getElementQualities(tet, "volume")))


def test_the_two_walls_are_joined_and_the_part_keeps_its_shape(model):
    _open(model["crack"], 1.0)
    PREP.make_surface(gmsh)
    assert {f for k in CROSS.find(gmsh)["pairs"] for f in k} == WALLS
    said = SPOT.fix(gmsh, CUT, cores=1)
    assert "joined across F9 and F10" in said and "neither is a wall of it any more" in said and "cut out and closed" not in said, said
    assert "up to 0 mm off" in said and "changed by +0 mm3" in said, said
    assert CROSS.find(gmsh)["count"] == 0 and _inside() == pytest.approx(800, rel=1e-9)
    assert not SPOT.empty(gmsh)                     # each wall keeps a triangle: with none, no volume mesher fills the part
    assert _filled() == pytest.approx(800, rel=1e-9)


def test_walls_whose_edges_have_other_points_are_joined_too(model):
    _open(model["crack"], 1.0)
    of = [{abs(int(c)) for _d, c in gmsh.model.getBoundary([(2, f)], oriented=False)} for f in sorted(WALLS)]
    for c in of[0] - of[1]:
        gmsh.model.mesh.setTransfiniteCurve(c, 4)
    for c in of[1] - of[0]:
        gmsh.model.mesh.setTransfiniteCurve(c, 7)
    PREP.make_surface(gmsh)
    assert "joined across F9 and F10" in SPOT.fix(gmsh, CUT, cores=1)
    assert CROSS.find(gmsh)["count"] == 0 and _inside() == pytest.approx(800, rel=1e-9)


def test_a_finer_size_beside_a_joined_slit_goes_through(model):
    """It ended in "Unknown node": what stood on a face made again was followed one step, not to the end."""
    _open(model["crack"], 1.0)
    PREP.make_surface(gmsh)
    SPOT.fix(gmsh, CUT, cores=1)
    beside = {int(f) for w in WALLS for _d, c in gmsh.model.getBoundary([(2, w)], oriented=False)
              for f in gmsh.model.getAdjacencies(1, abs(c))[0]} - WALLS
    assert len(beside) >= 4
    for f in [*sorted(beside), *sorted(WALLS)]:
        said = SPOT.fix(gmsh, {"how": "remesh", "faces": [f"F{f}"], "size_mm": 0.5}, cores=1)
        assert "cut out of the new triangles too" in said and "joined across F9 and F10" in said, (f, said)
        assert CROSS.find(gmsh)["count"] == 0 and _inside() == pytest.approx(800, rel=1e-9), f
    assert _filled() == pytest.approx(800, rel=1e-9)


def test_a_slit_that_has_a_width_stays_open(model):
    """One thousandth of a millimetre: far less than any element, and still room the part was drawn with."""
    _open(model["slot"], 4.0)
    PREP.make_surface(gmsh)
    pairs = list(CROSS.find(gmsh)["pairs"])
    assert pairs and set(SPOT.touching(gmsh, pairs).values()) == {False}
    before = CROSS.surface(gmsh)
    with pytest.raises(RuntimeError, match="nothing was cut out: P1: no opening") as no:
        SPOT.fix(gmsh, CUT, cores=1)
    assert not isinstance(no.value, SPOT.NothingThere)
    assert all(np.array_equal(a, b) for a, b in zip(before, CROSS.surface(gmsh), strict=True))


def _two_walls(apart):
    """A closed box of 2 x 1 x 1 whose middle holds two walls `apart` from each other, all the way through but for one edge."""
    a = 1 - apart
    X = np.array([[0, 0, 0], [a, 0, 0], [1, 0, 0], [2, 0, 0], [2, 1, 0], [1, 1, 0], [0, 1, 0],
                  [0, 0, 1], [a, 0, 1], [1, 0, 1], [2, 0, 1], [2, 1, 1], [1, 1, 1], [0, 1, 1]], float)
    flat = [(0, 1, 5, 6), (2, 3, 4, 5)]
    quads = [*(tuple(reversed(q)) for q in flat), *(tuple(i + 7 for i in q) for q in flat), (0, 1, 8, 7), (2, 3, 10, 9), (3, 4, 11, 10),
             (4, 5, 12, 11), (5, 6, 13, 12), (6, 0, 7, 13), (1, 5, 12, 8), (5, 2, 9, 12)]
    T = np.array([t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))])
    return X, T, np.repeat(np.arange(1, len(quads) + 1), 2)


@pytest.mark.parametrize(("apart", "lying", "joined"), [
    (0.0, None, True), (0.0, {(11, 12)}, True), (0.0, set(), False), (1e-3, None, False), (1e-3, {(11, 12)}, False)])
def test_only_walls_with_nothing_between_them_are_joined(apart, lying, joined):
    X, T, face = _two_walls(apart)
    assert not len(FILL.open_edges(T))
    at = np.array([[int(np.flatnonzero(face == 11)[0]), int(np.flatnonzero(face == 12)[0])]])
    t, f, _was, slits = FILL.join_slits(X, T, face, at, np.zeros(0, int), lying)
    assert (slits == [[11, 12]]) is joined
    assert not len(FILL.open_edges(t)) and set(f.tolist()) == set(face.tolist()) - ({11, 12} if joined else set())
    assert (t.tolist() == T.tolist()) is not joined


SIZE = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 1.0}]


def test_a_build_joins_the_slit_and_goes_on_to_a_whole_mesh(tmp_path):
    """End to end: the stop says what lies there, the cut out mends it, a finer size after it holds, and with another size of
    the part since the old cut out is made on the new surface (that build stopped before any face was meshed)."""
    route = GmshFea(str(PARTS.plate_with_a_crack(tmp_path)), threads=2)
    route.scene(tmp_path)
    assert not route.build(tmp_path, "b1", SIZE).ok
    stop = SPOT.read(tmp_path / "builds" / "b1")
    lie = next(r for r in stop["narrowest_in_the_cad"] if r.get("lie on each other"))
    assert stop["faces"] == ["F9", "F10"] and lie["over_mm2"] == pytest.approx(8.0, rel=0.01), stop
    assert lie["which_is_pct_of"] == {"F9": 100, "F10": 100} and lie["between_them"].startswith("nothing, neither metal nor room"), lie
    cut = {"id": "C3", "op": "fix_spot", "base": "b1", "how": "cut_out"}
    r = route.build(tmp_path, "b2", [*SIZE, cut])
    assert r.ok, r.error
    finer = {"id": "C4", "op": "fix_spot", "base": "b2", "how": "remesh", "faces": ["F9", "F10"], "size_mm": 0.5}
    r = route.build(tmp_path, "b3", [*SIZE, cut, finer])
    assert r.ok, r.error
    assert "joined across" in next(a["note"] for a in r.applied if a["id"] == "C4"), r.applied
    r = route.build(tmp_path, "b4", [SIZE[0], {**SIZE[1], "size_mm": 0.8}, cut])
    assert r.ok and any("made afresh" in n for n in r.notes), (r.error, r.notes)
    assert "joined across" in next(a["note"] for a in r.applied if a["id"] == "C3"), r.applied
