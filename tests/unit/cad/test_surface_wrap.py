"""The CFD wrap (cad/surface_wrap, LAD-cfd-6/7): a dirty surface becomes a closed, manifold skin that
follows the original, names every face after it, and says how far it lies from the original and where
it bridged."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.cad import surface_wrap as sw

CUBES = 400_000          # small grids: the rules are the same at any size


def _box(lo, hi):
    from meshpipeline.cad.stl_io import _box_triangles
    return np.asarray(_box_triangles(lo, hi), dtype=np.float64)


def _subdivide(T, n=3):
    for _ in range(n):
        a, b, c = T[:, 0], T[:, 1], T[:, 2]
        ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
        T = np.concatenate([np.stack(x, axis=1) for x in
                            ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
    return T


def test_a_dirty_body_wraps_into_a_closed_named_skin():
    # two halves with a 2 mm crack between them (a seam left open), a box that crosses one, and a
    # doubled stretch of skin
    left = _subdivide(_box((0, 0, 0), (0.499, 0.4, 0.3)))
    right = _subdivide(_box((0.501, 0, 0), (1.0, 0.4, 0.3)))
    other = _subdivide(_box((0.8, 0.1, 0.1), (1.2, 0.3, 0.4)))
    T = np.concatenate([left, right, other, left[:40] + 1e-6])
    labels = np.full(len(T), "body", dtype=object)
    res = sw.wrap_surface(T, labels, cubes=CUBES)
    one, _two, many = sw.edge_counts(res.faces)
    assert one == 0 and many == 0
    assert set(res.labels.tolist()) == {"body"}
    rep = res.report
    assert rep["closed"] and rep["rule"] == "LAD-cfd-6" and rep["distance_m"] > 0
    # it lies on the original wherever the original was sound, to under 1.5 cubes
    assert rep["max_on_cad_m"] <= 1.5 * rep["cube_m"] + 1e-12
    # the body's own volume, out of the body (an STL body's convention)
    V, F = res.verts, res.faces
    vol = np.einsum("ij,ij->i", V[F[:, 0]], np.cross(V[F[:, 1]], V[F[:, 2]])).sum() / 6.0
    union = 1.0 * 0.4 * 0.3 + 0.4 * 0.2 * 0.3 - 0.2 * 0.2 * 0.2
    assert vol > 0 and abs(vol - union) / union < 0.08
    # the crack is bridged, and said
    assert rep["bridged_spots"] >= 1 or rep["max_m"] <= 1.5 * rep["cube_m"]


def test_the_distance_comes_from_the_geometry():
    assert sw.wrap_distance(5.0) == pytest.approx(5.0 / sw.WRAP_DIAG_SHARE)
    grid, r = sw.grid_for((0, 0, 0), (10, 10, 10), 0.001, cubes=100_000)
    assert grid.n <= 100_000 * 1.05 and r >= sw.WRAP_CUBES_PER_R * grid.h * 0.999


def test_a_sheet_is_kept_the_same_when_only_the_points_near_it_are_asked(monkeypatch):
    # a body with one thin sheet standing far off it, at two sizes of part; one sheet triangle is far larger than a cube
    for scale in (1.0, 0.02):
        body = _subdivide(_box((0, 0, 0), (0.5, 0.4, 0.3)), 2)
        sheet = np.array([[[1.2, 0.0, 0.0], [1.2, 0.4, 0.0], [1.2, 0.4, 0.3]], [[1.2, 0.0, 0.0], [1.2, 0.4, 0.3], [1.2, 0.0, 0.3]]])
        T = scale * np.concatenate([body, sheet])
        labels = np.array(["body"] * len(body) + ["sheet"] * len(sheet), dtype=object)
        asked = []
        query = sw.SurfaceDistance.query

        def watched(self, P, *, chunk=100_000, within=np.inf, _query=query, _asked=asked):
            got = _query(self, P, chunk=chunk, within=within)
            if np.isfinite(within):
                full = _query(self, P, chunk=chunk)
                _asked.append((within, got, full))
            return got
        monkeypatch.setattr(sw.SurfaceDistance, "query", watched)
        near = sw.wrap_surface(T, labels, cubes=CUBES)
        monkeypatch.setattr(sw.SurfaceDistance, "query", lambda self, P, *, chunk=100_000, within=np.inf, _q=query: _q(self, P, chunk=chunk))
        every = sw.wrap_surface(T, labels, cubes=CUBES)
        monkeypatch.setattr(sw.SurfaceDistance, "query", query)
        assert near.report["skin_sha256"] == every.report["skin_sha256"] and "sheet" in set(near.labels.tolist())
        within, (d, _t), (full, _u) = asked[0]
        close = full <= within
        assert close.any() and not np.isfinite(d).all()
        assert np.array_equal(d[close], full[close]) and (d[~close] > within).all()


def test_the_nearest_triangle_is_never_missed_beside_much_smaller_ones():
    # 22 Dec, an elbow: points on a flat inlet of two triangles were given the finely drawn wall beside it as nearest
    import numpy as np

    from meshpipeline.cad.inside_space import _closest_on_triangles
    from meshpipeline.cad.surface_wrap import SurfaceDistance
    rng = np.random.default_rng(3)
    big = np.array([[[0, 0, 0], [400, 0, 0], [400, 250, 0]], [[0, 0, 0], [400, 250, 0], [0, 250, 0]]], float)
    x = np.linspace(0, 400, 90)
    fine = np.array([t for a, b in zip(x[:-1], x[1:], strict=True) for t in
                     ([[a, 0, 0], [b, 0, 0], [a, 0, 9]], [[b, 0, 0], [b, 0, 9], [a, 0, 9]])], float)
    sliver = np.array([[[0, 251, 1], [400, 251, 1], [200, 251.5, 1.2]]], float)
    T = np.concatenate([big, fine, sliver])
    P = np.vstack([np.c_[rng.uniform(0, 400, 300), rng.uniform(0, 8, 300), np.zeros(300)],
                   rng.uniform([-50, -50, -50], [450, 300, 60], (700, 3))])
    every = np.stack([np.linalg.norm(_closest_on_triangles(P, np.repeat(t[None], len(P), 0)) - P, axis=1) for t in T], 1)
    for spacing in (1.0, 20.0, 150.0, 5000.0):
        d, j = SurfaceDistance(T, spacing).query(P)
        assert np.abs(d - every.min(axis=1)).max() < 1e-9 and np.abs(every[np.arange(len(P)), j] - d).max() < 1e-9


def test_the_distance_is_the_true_one_for_triangles_of_every_size():
    # needles, big triangles beside small ones and points, against every triangle measured one by one
    from meshpipeline.cad.inside_space import _closest_on_triangles
    r = np.random.default_rng(2)
    a, e = r.random((120, 3)) * 10, 10 ** r.uniform(-9, 1, 120)
    b, c = a + r.normal(size=(120, 3)) * e[:, None], a + r.normal(size=(120, 3)) * e[:, None]
    c[:40] = a[:40] + (b[:40] - a[:40]) * r.random((40, 1)) + r.normal(size=(40, 3)) * 1e-3
    T, P = np.stack([a, b, c], axis=1), r.random((400, 3)) * 14 - 2
    true = np.min([np.linalg.norm(_closest_on_triangles(P, np.broadcast_to(t, (len(P), 3, 3))) - P, axis=1) for t in T], axis=0)
    for spacing in (0.05, 0.5, 5.0):
        assert np.allclose(sw.SurfaceDistance(T, spacing).query(P)[0], true, rtol=0, atol=1e-12)
        near, _t = sw.SurfaceDistance(T, spacing).query(P, within=1.0)
        assert np.allclose(near[true <= 1.0], true[true <= 1.0], rtol=0, atol=1e-12) and (near[true > 1.0] > 1.0).all()
    # and far from a finely drawn sheet, where every triangle is about as near
    x = np.linspace(0, 1, 13)
    X, Y = np.meshgrid(x, x, indexing="ij")
    Q = np.stack([X, Y, 0.02 * np.sin(9 * X) * np.cos(7 * Y)], -1)
    S = np.concatenate([np.stack([Q[:-1, :-1], Q[1:, :-1], Q[1:, 1:]], 2), np.stack([Q[:-1, :-1], Q[1:, 1:], Q[:-1, 1:]], 2)]).reshape(-1, 3, 3)
    F = r.random((200, 3)) + [0, 0, 5]
    true = np.min([np.linalg.norm(_closest_on_triangles(F, np.broadcast_to(t, (len(F), 3, 3))) - F, axis=1) for t in S], axis=0)
    assert np.allclose(sw.SurfaceDistance(S, 0.02).query(F)[0], true, rtol=0, atol=1e-12)
