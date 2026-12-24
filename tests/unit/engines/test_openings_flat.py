"""An opening that is flat in the CAD is flat in the mesh, and one that is not is a stop with its places."""
from __future__ import annotations

import numpy as np

from meshpipeline.engines.bodyfit import internal_mesh as IM
from meshpipeline.engines.bodyfit import openings_flat as OF


def _duct(n: int, lean: float = 0.8):
    """A square duct 10 wide and 10 long, its walls opening outward from the inlet at z = 10 down: points, triangles, patch
    (1: the inlet, 0: the rest)."""
    from meshpipeline.cad.alpha_wrap.mesh_ops import weld
    g = np.linspace(-5.0, 5.0, n + 1)
    tris, patch = [], []
    for ax in range(3):
        u, v = (ax + 1) % 3, (ax + 2) % 3
        for side in (-5.0, 5.0):
            for i in range(n):
                for j in range(n):
                    q = np.zeros((4, 3))
                    q[:, ax] = side
                    q[:, u], q[:, v] = g[[i, i + 1, i + 1, i]], g[[j, j, j + 1, j + 1]]
                    q = q if side > 0 else q[::-1]
                    tris += [q[[0, 1, 2]], q[[0, 2, 3]]]
                    patch += [int(ax == 2 and side > 0)] * 2
    T = np.array(tris)
    T[:, :, :2] *= (1.0 + lean * (5.0 - T[:, :, 2:]) / 10.0)
    V, F = weld(T, tol=1e-9)
    from scipy.spatial import cKDTree
    return V, F, np.array(patch)[cKDTree(T.mean(axis=1)).query(V[F].mean(axis=1))[1]]


def test_an_openings_points_stay_on_it_when_the_wall_is_put_back():
    V, F, L = _duct(1)
    W, WF, WL = _duct(10)
    inlet, rim = np.unique(WF[WL == 1]), np.intersect1d(np.unique(WF[WL == 1]), np.unique(WF[WL == 0]))
    drawn = W.copy()
    side = rim[(np.abs(np.abs(W[rim, 0]) - 5) < 1e-9) & (np.abs(W[rim, 1]) < 4.9)]
    drawn[side, 0] += np.sign(W[side, 0]) * 0.3          # the re-mesher draws the edge a little outside it, over the wall
    loose, _r = IM.put_back(drawn, WF, V, F, 1.0)
    kept, rec = IM.put_back(drawn, WF, V, F, 1.0, (WL, L))
    assert np.abs(loose[inlet, 2] - 5).max() > 0.05 and np.abs(kept[inlet, 2] - 5).max() < 1e-9
    assert np.abs(np.abs(kept[side, 0]) - 5).max() < 1e-9 and rec["held"] == len(inlet) and rec["crossing_rounds"][-1] == 0


def test_a_dent_in_a_flat_opening_is_measured_and_named():
    V, F, L = _duct(1)
    W, WF, WL = _duct(10)
    faces = [f.tolist() for f in WF[WL == 1]]
    fine = OF.one(V[F[L == 1]], W, faces)
    assert fine["flat_in_the_cad"] and not fine["points_off"] and abs(fine["area_pct_of_cad"] - 100) < 1e-6
    W[np.unique(WF[WL == 1])[[3, 40]], 2] -= [0.4, 0.2]
    bad = OF.one(V[F[L == 1]], W, faces)
    assert bad["points_off"] == 2 and abs(bad["furthest_off_mm"] - 0.4) < 1e-9
    why, at = OF.off_words({"inlet": bad, "outlet": fine})
    assert "inlet (2 of 121 points, up to 0.4 mm)" in why and "outlet" not in why
    assert np.allclose(at[0], W[np.unique(WF[WL == 1])[3]], atol=1e-3)
    assert OF.off_words({"inlet": fine}) == ("", [])


def test_an_opening_bent_in_the_cad_is_held_to_its_own_surface():
    a = np.linspace(0.0, np.pi, 41)
    def strip(k):
        x, z = 10 * np.cos(a[::k]), 10 * np.sin(a[::k])
        P = np.vstack([np.c_[x, np.zeros(len(x)), z], np.c_[x, np.full(len(x), 5.0), z]])
        m = len(x)
        return P, [[i, i + 1, m + i + 1, m + i] for i in range(m - 1)]
    P, q = strip(1)
    cad = np.array([P[t] for f in q for t in (f[:3], [f[0], f[2], f[3]])])
    M, faces = strip(4)
    got = OF.one(cad, M, faces)
    assert not got["flat_in_the_cad"] and not got["points_off"]
    M[2, 2] -= 1.0
    assert OF.one(cad, M, faces)["points_off"] == 1
