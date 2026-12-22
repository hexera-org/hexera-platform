# Responsibility: Verify LAD-cfd-tmp29 (a flat band tetrahedron is mended where it is, the layers and everything past the cells round it untouched, and is the cube core's stop only when the mend leaves one) and LAD-cfd-tmp28's join order (the band sees the join in one order whatever order it came in).
# Boundaries: small real gmsh volumes; no mesher run.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import flat_mend as FM
from meshpipeline.engines.bodyfit import hexcore_band as HBD

gmsh = pytest.importorskip("gmsh")
SIZE = 0.12


@pytest.fixture()
def block():
    """A unit block of tetrahedra on three rows of prisms: (the block's volume, the prisms' volume)."""
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("block")
        p = [gmsh.model.geo.addPoint(x, y, 0.0, SIZE) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
        base = gmsh.model.geo.addPlaneSurface([gmsh.model.geo.addCurveLoop([gmsh.model.geo.addLine(p[k], p[(k + 1) % 4]) for k in range(4)])])
        up = gmsh.model.geo.extrude([(2, base)], 0, 0, 1)
        down = gmsh.model.geo.extrude([(2, base)], 0, 0, -0.1, numElements=[3], recombine=True)
        gmsh.model.geo.synchronize()
        gmsh.model.mesh.generate(3)
        yield up[1][1], down[1][1]
    finally:
        gmsh.finalize()


def _read(volume: int):
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    X = np.zeros((int(tags.max()) + 1, 3))
    X[tags.astype(np.int64)] = xyz.reshape(-1, 3)
    return X, gmsh.model.mesh.getElementsByType(4, volume)[1].astype(np.int64).reshape(-1, 4)


def _volumes(X, T):
    a, b, c, d = (X[T[:, k]] for k in range(4))
    return np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a) / 6.0


def _flatten(volume: int, how_near: float = 1.0) -> int:
    """One inner point pushed into the face across from it in one of its cells (all the way at 1), the cells round it
    still open; the point."""
    X, T = _read(volume)
    for n in gmsh.model.mesh.getNodes(3, volume, includeBoundary=False)[0].astype(np.int64).tolist():
        star = T[(T == n).any(axis=1)]
        for t in star:
            Y = X.copy()
            Y[n] = X[n] + how_near * (X[t[t != n]].mean(axis=0) - X[n])
            if np.sort(_volumes(Y, star))[1] > 1e-3 * SIZE ** 3:
                gmsh.model.mesh.setNode(n, Y[n].tolist(), [])
                return n
    raise AssertionError("no cell can be flattened alone")


def _prisms(volume: int) -> np.ndarray:
    conn = gmsh.model.mesh.getElementsByType(6, volume)[1].astype(np.int64)
    X, _ = _read(volume)
    return X[conn]


@pytest.mark.parametrize("methods", [FM.METHODS, ("",)])
def test_a_flat_cell_is_mended_and_only_the_cells_round_it_change(block, monkeypatch, methods):
    monkeypatch.setattr(FM, "METHODS", methods)
    band, layers = block
    n = _flatten(band)
    X0, T0 = _read(band)
    stood, outer = _prisms(layers), FM.skin(T0)
    assert HBD._flat_band(gmsh, SIZE) > 0
    rec: dict = {}
    assert HBD._mend_flat(gmsh, SIZE, [band], rec) == 0 == HBD._flat_band(gmsh, SIZE)
    X1, T1 = _read(band)
    assert _volumes(X1, T1).min() > 0 and np.isclose(_volumes(X1, T1).sum(), 1.0)
    assert np.array_equal(_prisms(layers), stood)                                # the layers stand where they stood
    assert np.array_equal(FM.skin(T1), outer) and np.array_equal(X1[np.unique(outer)], X0[np.unique(outer)])
    far = ~FM.around(T0, (T0 == n).any(axis=1), 8 if len(rec["band_flat_mend"]) > len(methods) else 4)
    assert {tuple(t) for t in np.sort(T0[far], axis=1)} <= {tuple(t) for t in np.sort(T1, axis=1)}
    own = gmsh.model.mesh.getNodes(3, band, includeBoundary=False)[0].astype(np.int64)
    assert np.isin(own, T1).all()                                                # no point left without a cell
    assert gmsh.model.getCurrent() == "block" and "round the flat cells" not in gmsh.model.list()


def test_a_cell_the_solvers_check_calls_stretched_is_mended_too(block):
    band, _layers = block
    _flatten(band, 1.0 - 2e-5)                                                   # a height the floor alone lets through
    assert HBD._flat_band(gmsh, SIZE) == 0 and (FM.stretched(*_read(band)) > 1000).sum() == 1
    rec: dict = {}
    assert HBD._mend_flat(gmsh, SIZE, [band], rec) == 0 and rec["band_flat_tets"] == 1 and rec["band_flat_tets_left"] == 0
    assert FM.stretched(*_read(band)).max() < 100
    even = np.array([[0.0, 0, 0], [1, 1, 0], [1, 0, 1], [0, 1, 1]])
    assert FM.stretched(even, [[0, 1, 3, 2]])[0] == pytest.approx(3 ** (2 / 3))            # 2 across each axis, 1/3 inside


def test_the_steep_faces_a_fill_is_left_with_are_put_right_in_one_go(block):
    from meshpipeline.engines.bodyfit import straighten as ST
    band, layers = block
    _flatten(band, 0.97)
    X0, T0 = _read(band)
    stood = _prisms(layers)
    c = ST.face_cosines(X0, T0, ST.neighbours(T0))
    bar = float(np.degrees(np.arccos(c.min()))) - 5.0
    rec = ST.straighten_in(gmsh, [band], bar)
    X1, T1 = _read(band)
    assert rec["bad_before"] > 0 == rec["bad_after"] and rec["after"] < bar < rec["before"]
    assert np.array_equal(T0, T1) and _volumes(X1, T1).min() > 0 and np.array_equal(_prisms(layers), stood)
    assert (X0 != X1).any(axis=1).sum() == rec["moved"] < 20                     # the few points there, no others
    # and the same answer as over the whole fill at once
    whole, r = ST._straighten(X0, T0, bar)
    assert np.array_equal(whole, X1) and r["after"] == rec["after"]
    assert ST.straighten_in(gmsh, [band], bar)["moved"] == 0


def test_cells_laid_over_one_another_are_seen_by_the_space_they_fill(block):
    X, T = _read(block[0])
    assert np.isclose(FM.space(X, T), 1.0)
    assert np.isclose(FM.space(X, np.concatenate([T, T])), 2.0)


def test_an_optimiser_that_stops_or_moves_the_patchs_faces_changes_nothing(block, monkeypatch):
    band, _layers = block
    _flatten(band)
    X0, T0 = _read(band)
    n0 = HBD._flat_band(gmsh, SIZE)
    monkeypatch.setattr(FM, "optimised", lambda *a: (_ for _ in ()).throw(RuntimeError("it moved the faces round the patch")))
    rec: dict = {}
    assert HBD._mend_flat(gmsh, SIZE, [band], rec) == n0 == rec["band_flat_tets_left"]     # still counted: the stop it was
    assert all(x["stopped"] for x in rec["band_flat_mend"])
    X1, T1 = _read(band)
    assert np.array_equal(X0, X1) and np.array_equal(T0, T1)


def test_nothing_is_done_where_no_cell_is_flat(block):
    rec: dict = {}
    assert HBD._mend_flat(gmsh, SIZE, [block[0]], rec) == 0 == rec["band_flat_tets"] and "band_flat_mend" not in rec


def test_the_join_reaches_the_band_in_one_order_whatever_order_it_came_in():
    rng = np.random.default_rng(3)
    X = rng.random((40, 3))
    T = np.array([[i, (i + 1) % 40, (i + 7) % 40] for i in range(40)])
    a = HBD.canonical_join(X, T)
    p = rng.permutation(40)
    inv = np.argsort(p)
    Tp = inv[T][rng.permutation(len(T))][:, [1, 2, 0]]           # points and triangles reordered, corners turned
    b = HBD.canonical_join(X[p], Tp)
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])
    # the same surface: every triangle the same corners in the same turn
    def tri_set(P, TT):
        out = set()
        for t in TT:
            pts = [tuple(np.round(P[i], 12)) for i in t]
            m = pts.index(min(pts))
            out.add(tuple(pts[m:] + pts[:m]))
        return out
    assert tri_set(X, T) == tri_set(a[0], a[1])

