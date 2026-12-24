# Responsibility: test the hex core's band as gmsh fills it - a volume for each room, and a filler that made nothing is a stop.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import hexcore_band as HB


def _box(lo, hi, n=3):
    """A box's wall as welded triangles facing out."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    tris = []
    for ax in range(3):
        u, v = (ax + 1) % 3, (ax + 2) % 3
        for side in (0, 1):
            for i in range(n):
                for j in range(n):
                    q = np.zeros((4, 3))
                    q[:, ax] = side
                    q[:, u] = np.array([i, i + 1, i + 1, i]) / n
                    q[:, v] = np.array([j, j, j + 1, j + 1]) / n
                    q = lo + q * (hi - lo)
                    tris += [t if side else t[::-1] for t in (q[[0, 1, 2]], q[[0, 2, 3]])]
    X, inv = np.unique(np.array(tris).reshape(-1, 3).round(9), axis=0, return_inverse=True)
    return X, inv.reshape(-1, 3)


def _joined(*surfaces):
    X, T, n = [], [], 0
    for x, t in surfaces:
        X.append(x)
        T.append(t + n)
        n += len(x)
    return np.vstack(X), T


def test_a_band_is_one_room_for_each_closed_piece_of_the_join():
    X, parts = _joined(_box((0, 0, 0), (10, 10, 10)), _box((20, 0, 0), (30, 10, 10)))
    inside = [np.array([25.0, 5.0, 5.0]), np.array([5.0, 5.0, 5.0]), np.array([4.0, 5.0, 5.0])]
    assert HB.rooms(X, parts, inside) == [([0], [1, 2]), ([1], [0])]
    # cubes standing free inside a band are a hole of it
    X, parts = _joined(_box((0, 0, 0), (10, 10, 10)), _box((20, 0, 0), (30, 10, 10)), _box((6, 6, 6), (8, 8, 8)))
    assert HB.rooms(X, parts, inside[:2]) == [([0, 2], [1]), ([1], [0])]
    # a body outside every piece: nothing is guessed, all in one volume as before
    assert HB.rooms(X, parts, [np.array([15.0, 5.0, 5.0])]) == [([0, 1, 2], [0])]
    assert HB.rooms(X, parts[:1], inside) == [([0], [0, 1, 2])]


@pytest.mark.parametrize("route", ["T", "P1"])
def test_two_bodies_each_with_its_own_band_are_both_filled(tmp_path, route):
    gmsh = pytest.importorskip("gmsh")
    X, parts = _joined(_box((0, 0, 0), (10, 10, 10)), _box((30, 0, 0), (40, 10, 10)))
    np.savez(tmp_path / HX.JOIN_FILE, points=X, tris=np.vstack(parts), cube_min_mm=3.3, band_max_mm=3.3)
    spec = {"wall_m": 0.002, "min_m": 0.0005, "growth_rate": 0.2, "wall_name": "wall", "layers": 0, "first_m": 0.0002}
    W, walls = _joined(_box((4, 4, 4), (6, 6, 6), 1), _box((34, 4, 4), (36, 6, 6), 1))
    rec: dict = {}
    gmsh.initialize(["-v", "0"])
    try:
        gmsh.model.add("band")
        base = [(2, t) for t in BM.add_bodies(gmsh, W, np.vstack(walls))]
        inner = [t for _d, t in base]
        assert HB.close_on_join(gmsh, tmp_path, spec, route, rec, base=base, inner=inner, layer_vols=[]) == 0
        full = [sum(len(e) for e in gmsh.model.mesh.getElements(3, v)[1]) for _d, v in gmsh.model.getEntities(3)]
    finally:
        gmsh.finalize()
    assert rec["band_rooms"] == 2 and len(full) == 2 and min(full) > 20


class _Mesh:
    def __init__(self, kinds):
        self.kinds = kinds

    def getElementTypes(self, _d, v):
        return self.kinds[v]


def test_a_filler_that_made_nothing_has_failed():
    class G:
        class model:
            mesh = _Mesh({1: [4], 2: []})

            @staticmethod
            def getEntities(_d):
                return [(3, 1), (3, 2)]

            @staticmethod
            def getPhysicalGroups(_d):
                return [(3, k) for k in range(len(named))]

            @staticmethod
            def getEntitiesForPhysicalGroup(_d, k):
                return [named[k]]
    named: list[int] = []
    with pytest.raises(RuntimeError, match="no cells in 1 of the 2 volumes"):
        BM._all_filled(G)
    G.model.mesh = _Mesh({1: [4], 2: [4, 6]})
    BM._all_filled(G)
    # the wall's own file can bring a volume nothing is asked of: only the named one is judged
    named.append(1)
    G.model.mesh = _Mesh({1: [4], 2: []})
    BM._all_filled(G)
    G.model.mesh = _Mesh({1: [], 2: [4]})
    with pytest.raises(RuntimeError, match="no cells in 1 of the 1 volumes"):
        BM._all_filled(G)
