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
    assert rep["closed"] and rep["rule"] == "LAD-cfd-7" and rep["distance_m"] > 0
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
