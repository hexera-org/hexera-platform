# Responsibility: the nearest place on a surface of triangles, exact whatever their shapes.
# Owns: nearest (each point's distance and its triangle), Ready (a surface asked many times, the place itself too), into
#   (which triangles reach into a ball or a box), within (the triangles near each point), ahead (how far off a surface
#   stands along a way).
# Boundaries: geometry only; no file, no gmsh.
# Collaborates with: engineer/cad_gap.py (the gap to the CAD), engines/snappy/stages.py (which CAD face a wall face is on),
#   engines/gmsh/file_triangles.py (new surface nodes put on a triangle file).
from __future__ import annotations

from typing import Any

import numpy as np


class Ready:
    """A surface of triangles (m, 3, 3) sorted once, to be asked for the nearest place many times."""

    def __init__(self, tris: np.ndarray):
        from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
        from vtkmodules.vtkCommonCore import vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkStaticCellLocator

        X, at = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
        T = at.reshape(-1, 3).astype(np.int64)
        nodes, cells, self._surface = vtkPoints(), vtkCellArray(), vtkPolyData()
        nodes.SetDataTypeToDouble()
        nodes.SetData(numpy_to_vtk(X, deep=True))
        cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(T) + 1, 3, dtype=np.int64), deep=True),
                      numpy_to_vtkIdTypeArray(T.ravel(), deep=True))
        self._surface.SetPoints(nodes)
        self._surface.SetPolys(cells)
        self.find: Any = vtkStaticCellLocator()
        self.find.SetDataSet(self._surface)
        self.find.BuildLocator()

    def near(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Each point's distance to the nearest place on the triangles, which triangle that is, and the place."""
        from vtkmodules.vtkCommonCore import reference as ref
        from vtkmodules.vtkCommonDataModel import vtkGenericCell

        # (a corner is on six triangles, an edge middle on two: each place is measured once)
        places, back = np.unique(points, axis=0, return_inverse=True)
        near, cell = [0.0, 0.0, 0.0], vtkGenericCell()
        cid: Any = ref(0)
        sub: Any = ref(0)
        d2: Any = ref(0.0)
        out, which, on = np.empty(len(places)), np.empty(len(places), np.int64), np.empty((len(places), 3))
        for k, p in enumerate(places.tolist()):
            self.find.FindClosestPoint(p, near, cell, cid, sub, d2)
            out[k], which[k], on[k] = float(d2), int(cid), near
        back = back.reshape(-1)
        return np.sqrt(out)[back], which[back], on[back]


def nearest(points: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each point's distance to the nearest place on the triangles (m, 3, 3) and which triangle that is, exact whatever
    their shapes: a CAD kernel's triangles are long strips beside tiny ones, so the triangle nearest a point is often
    not among those whose centres are."""
    far, which, _place = Ready(tris).near(points)
    return far, which


def within(points: np.ndarray, tris: np.ndarray, reach: float) -> list[np.ndarray]:
    """The triangles (m, 3, 3) that come within `reach` of each point, the nearest first."""
    from vtkmodules.vtkCommonCore import vtkIdList
    find, ids, out = Ready(tris).find, vtkIdList(), []
    for p in np.asarray(points, float).reshape(-1, 3):
        find.FindCellsWithinBounds([v for x in p for v in (x - reach, x + reach)], ids)
        on = np.array([ids.GetId(i) for i in range(ids.GetNumberOfIds())], dtype=np.int64)
        d = _from(p, tris[on]) if len(on) else np.zeros(0)
        near = np.argsort(d, kind="stable")
        out.append(on[near][d[near] <= reach])
    return out


def ahead(points: np.ndarray, ways: np.ndarray, tris: np.ndarray, reach: float) -> np.ndarray:
    """How far each point is from the triangles (m, 3, 3) along its own unit way (inf: nothing within `reach`)."""
    from vtkmodules.vtkCommonCore import reference as ref
    find, out = Ready(tris).find, np.full(len(points), np.inf)
    hit, pc = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    t: Any = ref(0.0)
    sub: Any = ref(0)
    cid: Any = ref(0)
    for k, (p, w) in enumerate(zip(np.asarray(points, float), np.asarray(ways, float), strict=True)):
        if find.IntersectWithLine(p, p + reach * w, 0.0, t, hit, pc, sub, cid):
            out[k] = float(np.linalg.norm(np.asarray(hit) - p))
    return out


def into(tris: np.ndarray, balls: Any = (), boxes: Any = ()) -> np.ndarray:
    """Which of these triangles (n, 3, 3) reach into any of the balls [x, y, z, radius] or boxes [x0, y0, z0, x1, y1, z1].
    An edge is a triangle with a corner twice."""
    P = np.asarray(tris, float).reshape(-1, 3, 3)
    hit, low, high = np.zeros(len(P), bool), P.min(axis=1), P.max(axis=1)
    for b in balls:
        c, r = np.asarray(b[:3], float), float(b[3])
        near = np.flatnonzero(~hit & (np.linalg.norm(np.maximum(np.maximum(low - c, c - high), 0.0), axis=1) <= r))
        hit[near[_from(c, P[near]) <= r]] = True
    for b in boxes:
        lo, hi = np.asarray(b[:3], float), np.asarray(b[3:], float)
        near = np.flatnonzero(~hit & ((low <= hi) & (high >= lo)).all(axis=1))
        hit[[k for k in near if _cut(P[k], lo, hi)]] = True
    return hit


def _from(p: np.ndarray, P: np.ndarray) -> np.ndarray:
    """How far a place is from each triangle: from its plane where it stands over it, else from its nearest edge."""
    A, E = P, np.roll(P, -1, axis=1) - P
    L = np.einsum("nki,nki->nk", E, E)
    s = np.clip(np.einsum("nki,nki->nk", p - A, E) / np.where(L > 0, L, 1.0), 0.0, 1.0)
    d = np.linalg.norm(A + s[..., None] * E - p, axis=2).min(axis=1)
    n = np.cross(E[:, 0], E[:, 1])
    size = np.linalg.norm(n, axis=1)
    side = np.einsum("nki,ni->nk", np.cross(E, p - A), n)
    over = (size > 0) & (side >= 0).all(axis=1)
    h = np.abs(np.einsum("ni,ni->n", p - A[:, 0], n)) / np.where(size > 0, size, 1.0)
    return np.where(over, np.minimum(h, d), d)


def _cut(tri: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> bool:
    """Whether a triangle reaches into the box: cut by its six planes one after another."""
    poly = list(tri)
    for ax in range(3):
        for s, at in ((1.0, lo[ax]), (-1.0, -hi[ax])):
            out = []
            for p, q in zip(poly, poly[1:] + poly[:1], strict=True):
                dp, dq = s * p[ax] - at, s * q[ax] - at
                if dp >= 0:
                    out.append(p)
                if (dp >= 0) != (dq >= 0):
                    out.append(p + (q - p) * dp / (dp - dq))
            poly = out
            if not poly:
                return False
    return True


__all__ = ["Ready", "ahead", "into", "nearest", "within"]
