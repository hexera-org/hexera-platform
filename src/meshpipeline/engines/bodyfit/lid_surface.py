"""An opening's lid as a surface the wall's layers run into (prism_layers.build `meets`), flat or curved.

A flat lid is its plane. One on a round pipe's outside, or across a mouth that is not cut square, is a height over its
mean plane: the layers beside it lie along the lid itself, and the lid is meshed anew inside the ring of their tops, each
new point at the height of the staged lid there. A lid that folds back over its mean plane is no such height (`of` gives
None): the layers come down to its rim, as before.
"""
from __future__ import annotations

import numpy as np


class Lid:
    """The staged lid (X, tri: turned into the fluid) over the plane of `normal` (out of the fluid) through `origin`."""

    def __init__(self, X: np.ndarray, tri: np.ndarray, normal, origin) -> None:
        from meshpipeline.engines.bodyfit.prism_layers import _plane_frame
        self.nn, self.u, self.v = _plane_frame(normal)
        self.origin = np.asarray(origin, float)
        self.nodes = np.unique(tri)
        self.P = np.asarray(X, float)[self.nodes]
        cr = np.cross(X[tri[:, 1]] - X[tri[:, 0]], X[tri[:, 2]] - X[tri[:, 0]])
        N = np.zeros((len(self.nodes), 3))
        at = np.searchsorted(self.nodes, tri)
        for k in range(3):
            np.add.at(N, at[:, k], -cr)
        self.normals = N / np.maximum(np.linalg.norm(N, axis=1)[:, None], 1e-300)

    @classmethod
    def of(cls, X: np.ndarray, tri: np.ndarray, normal, origin) -> Lid | None:
        """The lid, or None where it is no height over its plane: a triangle leaning past the visibility cone."""
        from meshpipeline.engines.bodyfit.prism_layers import VISIBLE_COS
        cr = np.cross(X[tri[:, 1]] - X[tri[:, 0]], X[tri[:, 2]] - X[tri[:, 0]])
        cos = -(cr @ np.asarray(normal, float)) / np.maximum(np.linalg.norm(cr, axis=1), 1e-300)
        return cls(X, tri, normal, origin) if len(tri) and float(cos.min()) >= VISIBLE_COS else None

    def uv(self, P) -> np.ndarray:
        return np.c_[(P - self.origin) @ self.u, (P - self.origin) @ self.v]

    def _heights(self, q: np.ndarray, P: np.ndarray) -> np.ndarray:
        """Heights at q (k, 2) of the surface through the points P (linear between them, the nearest one's outside)."""
        from scipy.interpolate import LinearNDInterpolator
        from scipy.spatial import cKDTree
        p, h = self.uv(P), (P - self.origin) @ self.nn
        got = LinearNDInterpolator(p, h)(q).ravel()
        out = np.isnan(got)
        if out.any():
            got[out] = h[cKDTree(p).query(q[out])[1]]
        return got

    def past(self, P) -> np.ndarray:
        """How far each point stands past the lid, out of the fluid (negative: inside)."""
        P = np.asarray(P, float).reshape(-1, 3)
        return (P - self.origin) @ self.nn - self._heights(self.uv(P), self.P)

    def along(self, V: np.ndarray, D: np.ndarray, nodes: np.ndarray, reach: float) -> np.ndarray:
        """The rim nodes' directions laid along the lid (k, 3), zero where a node's own direction leaves no such one: in
        the lid's own slope at the node, aimed at the lid `reach` further on."""
        from scipy.spatial import cKDTree
        nrm = self.normals[cKDTree(self.P).query(V[nodes])[1]]
        d = D[nodes] - np.einsum("ij,ij->i", D[nodes], nrm)[:, None] * nrm
        ln = np.linalg.norm(d, axis=1)
        good = ln > 1e-6
        d[good] /= ln[good, None]
        d[~good] = 0.0
        if reach > 0 and good.any():
            to = V[nodes[good]] + reach * d[good]
            to = to - self.past(to)[:, None] * self.nn - V[nodes[good]]
            d[good] = to / np.maximum(np.linalg.norm(to, axis=1)[:, None], 1e-300)
        return d

    def bend(self, V: np.ndarray, D: np.ndarray, reach: float) -> np.ndarray:
        """(k, 2, 3) what the columns V + h D move per h and per h squared to lie on the lid half way up and at `reach`: a
        straight column stands off a round lid by its sag."""
        half, full = self.past(V + 0.5 * reach * D), self.past(V + reach * D)
        per_h, per_h2 = (4.0 * half - full) / reach, 2.0 * (full - 2.0 * half) / reach ** 2
        return -np.stack([per_h, per_h2], axis=1)[:, :, None] * self.nn

    def lift(self, pts: np.ndarray, ring: list[np.ndarray]) -> np.ndarray:
        """New points of the cap (cap_inside_rings), moved along the plane's normal onto the lid that now ends on `ring`
        (its loops, (m, 3) each): the ring's own heights at the ring, the staged lid's inside it."""
        from scipy.spatial import cKDTree

        from meshpipeline.engines.bodyfit.prism_layers import _inside_2d
        if not len(pts):
            return pts
        loops = [self.uv(r) for r in ring]
        on = np.vstack(ring)
        seg = np.concatenate([np.linalg.norm(q - np.roll(q, -1, axis=0), axis=1) for q in loops])
        mine = self.uv(self.P)
        d, near = cKDTree(np.vstack(loops)).query(mine)
        keep = _inside_2d(mine, loops) & (d > seg[near])
        h = self._heights(self.uv(pts), np.vstack([on, self.P[keep]]))
        return pts + (h - (pts - self.origin) @ self.nn)[:, None] * self.nn
