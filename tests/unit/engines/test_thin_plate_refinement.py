# Every kind=orifice shape in the baseline corpus failed; every kind=venturi passed. The
# difference is a thin plate: a 3-9 mm disc with a bore, sitting inside a 106-290 mm pipe.
# The internal plan sizes its wall cell from the PIPE BORE (bore / cells_across ~ 4.4 mm),
# so the cell is wider than the plate, castellation never captures it, the plate's faces
# never become patches and the run dies at the manifest gate. A thin region is found LOCALLY
# (cad/thin_features), so only it is refined.
from __future__ import annotations

import numpy as np

from meshpipeline.cad.thin_features import _cluster_boxes


def _plate(thickness: float, half: float = 0.05, n: int = 14):
    """Two opposing sheets `thickness` apart - the two faces of a plate. Triangles are
    small relative to the gap so the opposing-normal probe can see across it."""
    tris = []
    xs = np.linspace(-half, half, n)
    ys = np.linspace(-half, half, n)
    for z, flip in ((0.0, False), (thickness, True)):
        for i in range(n - 1):
            for j in range(n - 1):
                a = (xs[i], ys[j], z)
                b = (xs[i + 1], ys[j], z)
                c = (xs[i + 1], ys[j + 1], z)
                d = (xs[i], ys[j + 1], z)
                if flip:                      # opposite winding -> opposing normals
                    tris += [[a, c, b], [a, d, c]]
                else:
                    tris += [[a, b, c], [a, c, d]]
    return np.array(tris, dtype=float)


# ---- local and bounded: the blade-row lesson (job 3cd77f85) ------------------------------------
# Five trailing-edge strips around an annulus are thin along their whole span. One hull over all
# of them was the entire passage, refined to the finest level: 7 M cells for a 2 M budget.


def _strip(cx, cy, angle, thickness=0.002, length=0.09, width=0.012, n=12):
    """A thin plate 'length' long, 'width' wide, rotated by 'angle' about z at (cx, cy)."""
    ca, sa = np.cos(angle), np.sin(angle)
    tris = []
    us = np.linspace(-length / 2, length / 2, n)
    vs = np.linspace(-width / 2, width / 2, 3)
    for z, flip in ((0.0, False), (thickness, True)):
        for i in range(n - 1):
            for j in range(2):
                def P(u, v, z=z):
                    return (cx + u * ca - v * sa, cy + u * sa + v * ca, z)
                a, b = P(us[i], vs[j]), P(us[i + 1], vs[j])
                c, d = P(us[i + 1], vs[j + 1]), P(us[i], vs[j + 1])
                tris += ([[a, c, b], [a, d, c]] if flip else [[a, b, c], [a, c, d]])
    return np.array(tris, dtype=float)


def _blade_row_edges():
    strips = [_strip(0.2 * np.cos(t), 0.2 * np.sin(t), t + np.pi / 2)
              for t in np.linspace(0, 2 * np.pi, 5, endpoint=False)]
    return np.concatenate(strips, axis=0)


def test_scattered_thin_strips_get_tight_groups_not_one_hull():
    tris = _blade_row_edges()
    cell = 0.016
    groups = _cluster_boxes(tris, max(3.0 * cell, 4.0 * 0.002))
    assert len(groups) >= 5, "five separate strips must not collapse into one group"
    pad = 0.6 * cell
    hull_vol = float(np.prod(np.ptp(tris.reshape(-1, 3), axis=0) + 2 * pad))
    total = 0.0
    for idx in groups:
        v = tris[idx].reshape(-1, 3)
        total += float(np.prod(v.max(axis=0) - v.min(axis=0) + 2 * pad))
    assert total < 0.25 * hull_vol, f"boxes cover {total / hull_vol:.0%} of the hull - not local"
    # every thin triangle is in exactly one group
    assert sorted(np.concatenate(groups).tolist()) == list(range(len(tris)))
