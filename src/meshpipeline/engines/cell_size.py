# Responsibility: THE ONE MEASURE OF A MESH'S SIZE, for every kind of element and every reader (Opus, the checklist, the card, the report, the result's page): how big one element is, and the size a place has.
# Boundaries: numpy on corner coordinates, faces and volumes; it reads no file, meshes nothing and judges nothing.
# Collaborates with: engineer/gmsh_facts.py and engineer/fluid_cells.py (a build's facts), engineer/asked_places.py (a size where it was asked), engines/cfd_cell_measures.py, engines/cfd_picked.py, engines/fea_requirements.py and render/face_quality.py (the report's and the page's figures).
"""HOW BIG AN ELEMENT IS: the spacing its size was asked as, so an even mesh asked at 3 mm measures 3 mm whatever it is made of.

- a triangle, a quadrangle, a tetrahedron, a pyramid: the mean of its edges.
- a prism: the mean of its two triangles' edges. Its height is a direction of its own (a wall layer's thickness, a sweep's
  step), asked and measured by itself.
- a hexahedron: the middle one of its three directions, each the mean of its four edges: the same rule for a flat cell of a
  layer, a long one of a sweep and a cube.
- a polyhedron, whose edges are cut by its neighbours' corners: the cube of its volume (a polygon: the square of its area).

Corners only: a curved element measures as the straight one on the same corners. Until 22 Dec 2026 the cells of a flow mesh were
read as the cube of their volume, which is 0.49 of a tetrahedron's edge: a manifold built at the 2.5 mm asked was told as 1.47,
"not met".

THE SIZE OF A PLACE: the size half of it, by volume, area or length, is finer than. Counted one by one the many small elements
of a corner speak for a whole wall."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

#: the edges of a solid element by its corner count (gmsh's, Nastran's and VTK's corner order)
EDGES = {
    4: ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)),                                                      # tetrahedron
    5: ((0, 1), (1, 2), (2, 3), (3, 0), (0, 4), (1, 4), (2, 4), (3, 4)),                                      # pyramid
    6: ((0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3)),                                                      # prism: its triangles
}
#: a hexahedron's three directions, four edges each
DIRECTIONS = (((0, 1), (3, 2), (4, 5), (7, 6)), ((0, 3), (1, 2), (4, 7), (5, 6)), ((0, 4), (1, 5), (2, 6), (3, 7)))
#: engines/cell_census.KINDS as cfd_cell_measures.kind_of_cells numbers them
HEX, PRISM, TET, PYRAMID, POLY = range(5)
#: faces and cells handled at a time (the working set of cfd_cell_measures.measure stays its own)
_BLOCK = 1 << 17
#: two sizes that meet at the middle of a place are both its middle: which of them a sum of areas reaches first is rounding
_TIE = 1e-4


def _mean(X: np.ndarray, conn: np.ndarray, pairs) -> np.ndarray:
    return sum(np.linalg.norm(X[conn[:, a]] - X[conn[:, b]], axis=1) for a, b in pairs) / len(pairs)


def of_solids(X: np.ndarray, conn: np.ndarray) -> np.ndarray:
    """Each solid element's size from its corners (rows of `conn` into X, corners alone)."""
    conn = np.asarray(conn, np.int64)
    if conn.shape[1] == 8:
        return np.median([_mean(X, conn, d) for d in DIRECTIONS], axis=0) if len(conn) else np.zeros(0)
    return _mean(X, conn, EDGES[conn.shape[1]])


def of_plane(X: np.ndarray, conn: np.ndarray) -> np.ndarray:
    """Each triangle's or quadrangle's size: the mean of its sides."""
    n = np.asarray(conn).shape[1]
    return _mean(X, np.asarray(conn, np.int64), [(i, (i + 1) % n) for i in range(n)])


def of_corners(X: np.ndarray) -> np.ndarray:
    """Each solid element's size from its own corners (elements, corners, 3)."""
    return of_solids(X.reshape(-1, 3), np.arange(X.shape[0] * X.shape[1]).reshape(X.shape[:2]))


def plane_area(X: np.ndarray, conn: np.ndarray) -> np.ndarray:
    """Each triangle's or quadrangle's area."""
    p = X[np.asarray(conn, np.int64)]
    return 0.5 * np.linalg.norm(np.cross(p - p[:, :1], np.roll(p, -1, axis=1) - p[:, :1]).sum(axis=1), axis=1)


def on_surface(X: np.ndarray, tris: np.ndarray) -> float:
    """The size of a surface: its triangles', by area."""
    t = np.asarray(tris, np.int64)[:, :3]
    return middle(of_plane(X, t), plane_area(X, t))


def _round(points: np.ndarray, verts: np.ndarray, start: np.ndarray, count: np.ndarray) -> np.ndarray:
    """The length round each polygon (its corners end to end in `verts`)."""
    out = np.empty(len(count))

    def of(a: int) -> None:
        b = min(len(count), a + _BLOCK)
        if (start[a:b][1:] == start[a:b][:-1] + count[a:b][:-1]).all():
            v = verts[int(start[a]):int(start[b - 1]) + int(count[b - 1])]
        else:
            n = count[a:b].astype(np.int64)
            v = verts[np.repeat(start[a:b] - (np.cumsum(n) - n), n) + np.arange(int(n.sum()))]
        n = count[a:b].astype(np.int64)
        at = np.cumsum(n) - n
        after = np.arange(1, len(v) + 1)
        after[at + n - 1] = at
        p = points[v]
        out[a:b] = np.add.reduceat(np.linalg.norm(p[after] - p, axis=1), at)
    _on_every_core(of, len(count))
    return out


def _on_every_core(fn: Callable[[int], Any], rows: int) -> list[Any]:
    """fn(first row) of every _BLOCK of `rows`, on this process's cores (engines/in_order), its results in the blocks' order."""
    if rows <= _BLOCK:
        return [fn(0)] if rows else []
    from meshpipeline.engines.in_order import in_order
    return list(in_order(fn, range(0, rows, _BLOCK), piece_bytes=1000.0 * _BLOCK, room_bytes=float("inf")))


#: hexahedra whose six faces are gathered in one pass over the mesh's faces
_BOXES = 1 << 23


def _middle_directions(side: np.ndarray, own: np.ndarray, nei: np.ndarray, boxes: np.ndarray, nc: int) -> np.ndarray:
    """The size of each hexahedron of `boxes` (cells, ascending) from the lengths round its six faces (`side`). The lengths round
    the three pairs of opposite faces are 2(b + c), 2(a + c), 2(a + b): the middle pair's is short of their sum by the middle
    direction."""
    from meshpipeline.engines.in_order import in_order
    out, row = np.empty(len(boxes)), np.full(nc, -1, np.int32)
    faces = [(cells, a) for cells in (own, nei) for a in range(0, len(cells), _BLOCK)]
    for first in range(0, len(boxes), _BOXES):
        some = boxes[first:first + _BOXES]
        row[some] = np.arange(len(some), dtype=np.int32)
        six, filled = np.empty((len(some), 6)), np.zeros(len(some), np.int64)

        def of(piece: tuple[np.ndarray, int], row=row) -> tuple[np.ndarray, ...]:
            cells, a = piece
            its = row[cells[a:a + _BLOCK]]
            f = np.flatnonzero(its >= 0)
            f = f[np.argsort(its[f], kind="stable")]
            its = its[f]
            starts = np.flatnonzero(np.r_[True, its[1:] != its[:-1]]) if len(its) else f
            many = np.diff(np.r_[starts, len(its)])
            return its, side[a + f], np.arange(len(its)) - np.repeat(starts, many), its[starts], many
        for its, long, nth, cells, many in in_order(of, faces, piece_bytes=60.0 * _BLOCK, room_bytes=float("inf")):
            six[its, filled[its] + nth] = long
            filled[cells] += many

        def sizes(a: int, six=six, first=first) -> None:
            s = np.sort(six[a:a + _BLOCK], axis=1)
            out[first + a:first + a + len(s)] = s.sum(axis=1) / 8.0 - (s[:, 2] + s[:, 3]) / 4.0
        _on_every_core(sizes, len(some))
        row[some] = -1
    return out


def of_faces(points: np.ndarray, verts: np.ndarray, start: np.ndarray, count: np.ndarray, area: np.ndarray) -> np.ndarray:
    """Each polygon's size: a triangle's or a quadrangle's mean side; more corners, the square of its area."""
    count = np.asarray(count)
    if not len(count):
        return np.zeros(0)
    return np.where(count <= 4, _round(points, np.asarray(verts), np.asarray(start), count) / count, np.sqrt(np.abs(area)))


def of_cells(mesh: Mapping, volume: np.ndarray, kind: np.ndarray) -> np.ndarray:
    """Every cell's size of a mesh made of faces (engines/cfd_cell_measures.read), in its own unit, from the lengths round its
    faces: each edge of a cell is on two of them. `kind`: cfd_cell_measures.kind_of_cells."""
    own, nei, count = mesh["owner"], mesh["neighbour"], np.asarray(mesh["size"])
    nc, ni = len(volume), len(nei)
    out = np.cbrt(np.abs(np.asarray(volume, float)))
    if not (kind != POLY).any():
        return out
    side = _round(mesh["points"], mesh["verts"], mesh["start"], count)

    def summed(v: np.ndarray) -> np.ndarray:
        return np.bincount(own, v, nc) + np.bincount(nei, v[:ni], nc)
    round_ = summed(side)
    for k, edges in ((TET, 12.0), (PYRAMID, 16.0)):
        out[kind == k] = round_[kind == k] / edges
    if (kind == PRISM).any():
        out[kind == PRISM] = summed(np.where(count == 3, side, 0.0))[kind == PRISM] / 6.0
    boxes = np.flatnonzero(kind == HEX)
    if len(boxes):
        out[boxes] = _middle_directions(side, own, nei, boxes, nc)
    return out


def middle(size: np.ndarray, amount: np.ndarray, share: float = 0.5) -> float:
    """The size `share` of a place (by its elements' volumes, areas or lengths) is finer than."""
    size, amount = np.asarray(size, float), np.asarray(amount, float)
    k = np.argsort(size, kind="stable")
    return _at(size[k], np.cumsum(amount[k] if amount.sum() > 0 else np.ones(len(k))), share)


def _at(size: np.ndarray, upto: np.ndarray, share: float) -> float:
    """The size (sorted) up to which `share` of the whole goes (`upto`: how much is as fine or finer)."""
    lo, hi = np.minimum(np.searchsorted(upto, np.array([share - _TIE, share + _TIE]) * upto[-1]), len(size) - 1)
    return float(size[lo] + size[hi]) / 2.0


def spread(size: np.ndarray, amount: np.ndarray | None = None) -> dict[str, float | int]:
    """What is told of a place's sizes: {count, median, mean, min, max, p10, p90}, all but the count and the ends by how much
    of the place each element is (`amount`; None: they are alike)."""
    size = np.asarray(size, float)
    if not len(size):
        return {"count": 0}
    w = np.ones(len(size)) if amount is None else np.asarray(amount, float)
    if not w.sum() > 0:
        w = np.ones(len(size))
    r = lambda x: float(f"{float(x):.4g}")      # noqa: E731
    k = np.argsort(size, kind="stable")
    c, s = np.cumsum(w[k]), size[k]
    at = lambda q: r(_at(s, c, q))      # noqa: E731
    return {"count": int(len(s)), "median": at(0.5), "mean": r(np.average(size, weights=w)), "min": r(s[0]), "max": r(s[-1]),
            "p10": at(0.1), "p90": at(0.9)}


__all__ = ["middle", "of_cells", "of_corners", "of_faces", "of_plane", "of_solids", "on_surface", "plane_area", "spread"]
