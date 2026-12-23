# Responsibility: Whether a solid mesh has its CAD's shape: each boundary triangle as its element really has it (curved
#                 when it is), its gap to the CAD, how much of that gap an element of its size must have on a curve
#                 like that, and what is beyond it - the boundary off its place, or a place of the CAD the mesh misses.
# Boundaries: arrays in (mesh triangles, CAD triangles), arrays out. It measures and never judges a mesh. The exact
#             nearest-place search runs over the job's cores in a process that does nothing else (ON_ITS_OWN).
# Collaborates with: engineer/cad_gap.py (the gap and the volume every build's numbers carry), engineer/gmsh_facts.py
#                    (a mesh's volume), engines/cad_fidelity.py (the check after the engineer).
"""WHAT AN ELEMENT'S SIZE EXPLAINS.

An element whose nodes lie on a curved surface still leaves it between them. How far is geometry, not a fault: over an
edge of length l whose surface turns by an angle a from end to end, a straight edge sags l/2 tan(a/4) (l^2 / 8R for a
small angle), and a quadratic one, its midside node on the surface, about a (1 - cos(a/2)) / 8 share of that. So the
gap a mesh must have at the size it was built is read from its own elements and the CAD's normals under them. Anything
past it is not the size: the boundary is off its place there, or a piece of the part is missing.

No fixed percentage can tell these apart: 4% of a ball is missing from a good mesh of flat 4 mm elements on a 12 mm
radius, and a plate that lost one small boss is off by 0.1%."""
from __future__ import annotations

import logging
from functools import cached_property
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: how far the estimate of a sag from three normals can be from the true one: on spheres and cylinders turned up to 90
#: degrees by one element, triangles of any reasonable shape, the true sag is 0.4 to 1.6 of it (tests/unit/engines/
#: test_cad_shape.py measures it)
ESTIMATE_GOOD_TO = 2.0
#: two triangles of a triangle surface belong to one smooth face when their normals are within this angle (the usual
#: feature angle of a triangulated surface): the normal at a corner is taken over those
CREASE_COS = float(np.cos(np.radians(30.0)))

#: a face faces the way a triangle does when its normal is nearer to the triangle's than to square across it
FACING = float(np.cos(np.radians(45.0)))

#: inner points of a triangle and their weights: exact for the squares a straight triangle leaves on a curve
_P3 = np.array([[4, 1, 1], [1, 4, 1], [1, 1, 4]]) / 6.0
_W3 = np.full(3, 1.0 / 3.0)
#: ...and for the fourth powers a curved one leaves (Dunavant, 6 points)
_A, _B = 0.445948490915965, 0.091576213509771
_P6 = np.array([[1 - 2 * _A, _A, _A], [_A, 1 - 2 * _A, _A], [_A, _A, 1 - 2 * _A],
                [1 - 2 * _B, _B, _B], [_B, 1 - 2 * _B, _B], [_B, _B, 1 - 2 * _B]])
_W6 = np.array([0.223381589678011] * 3 + [0.109951743655322] * 3)
_EDGES = ((0, 1), (1, 2), (2, 0))
#: the faces of an element by its corner count (gmsh's corner order; -1 fills a three-sided one)
FACES = {4: [(0, 1, 2, -1), (0, 1, 3, -1), (0, 2, 3, -1), (1, 2, 3, -1)],
         8: [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
         6: [(0, 1, 2, -1), (3, 4, 5, -1), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)],
         5: [(0, 1, 2, 3), (0, 1, 4, -1), (1, 2, 4, -1), (2, 3, 4, -1), (3, 0, 4, -1)]}
#: two nodes of a drawing nearer than this share of its extent are one place: the CAD kernel's own tolerance on a part of
#: about a unit's size (at a hundredth of it, 8 of the 19,018 edges of a sound drawing did not meet their other side)
SAME_PLACE = 1e-7
#: elements measured at a time: a chunk's arrays stay near the processor's cache
_CHUNK = 20_000
#: a part's volume is read to this share of it, %: the most left over beyond the size was 0.04% on sound meshes of 30
#: parts built four ways (22 Dec)
READ_WITHIN_PCT = 0.1
#: ...and what the size takes on each of its triangles is known to this share of it: on the 236 parts of 12 files (22 Dec)
#: what was left over was within 0.06 of what their triangles take, both ways added up, on 9 in 10 of them and 0.19 on the
#: worst, foils 0.2 mm thick - whose two sides take a lot each and nearly nothing together
LOST_KNOWN = 0.2


def midpoints(tri: np.ndarray) -> np.ndarray:
    """The middles of each triangle's straight edges, in the order its midside nodes are in: (m, 3, 3)."""
    return np.stack([(tri[:, a] + tri[:, b]) / 2.0 for a, b in _EDGES], axis=1)


def on_triangles(tri: np.ndarray, mid: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Places on each triangle as its element has it (six nodes; straight ones have their midsides on the chords), at
    the barycentric points `at` (k, 3): (m, k, 3)."""
    a, b, c = at.T
    shape = np.stack([a * (2 * a - 1), b * (2 * b - 1), c * (2 * c - 1), 4 * a * b, 4 * b * c, 4 * c * a], axis=1)
    return np.einsum("kn,mnd->mkd", shape, np.concatenate([tri, mid], axis=1))


def _area_at(tri: np.ndarray, mid: np.ndarray, at: np.ndarray) -> np.ndarray:
    """The area each barycentric point stands for before its weight: (m, k)."""
    a, b, c = at.T
    z = np.zeros_like(a)
    du = np.stack([4 * a - 1, z, 1 - 4 * c, 4 * b, -4 * b, 4 * (c - a)], axis=1)     # (moving from c towards a)
    dv = np.stack([z, 4 * b - 1, 1 - 4 * c, 4 * a, 4 * (c - b), -4 * a], axis=1)     # (moving from c towards b)
    P = np.concatenate([tri, mid], axis=1)
    return 0.5 * np.linalg.norm(np.cross(np.einsum("kn,mnd->mkd", du, P), np.einsum("kn,mnd->mkd", dv, P)), axis=2)


def node_normals(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """The surface's normal at each node: its triangles', each counted by its angle there. (By their area, a cylinder drawn
    in the usual strips turns a sixth too little along its triangles: a node has two of one strip's and one of the next's.)"""
    P = X[T]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    side = [np.linalg.norm(P[:, b] - P[:, a], axis=1) for a, b in ((1, 2), (2, 0), (0, 1))]      # (opposite each corner)
    out = np.zeros((len(X), 3))
    for c in range(3):
        a, b, o = side[(c + 1) % 3], side[(c + 2) % 3], side[c]
        angle = np.arccos(np.clip((a * a + b * b - o * o) / np.maximum(2.0 * a * b, 1e-300), -1.0, 1.0))
        for k in range(3):
            out[:, k] += np.bincount(T[:, c], weights=n[:, k] * angle, minlength=len(X))
    return out / np.maximum(np.linalg.norm(out, axis=1), 1e-300)[:, None]


class Faces:
    """A surface of triangles to look places up on: nodes X, triangles T, a group per triangle (a part's boundary is
    looked at on its own). The search and the normals are made once and kept. `by_face`: every smooth face has nodes of
    its own (a CAD drawing), so a node's normal is its triangles'; else (a triangle file) only those round it that bend
    less than a crease. `off`: how far each triangle may stand off the surface it is drawn for, as measured (none given:
    the triangles are the surface). `side`: the face each triangle is on, one number per face and group (-1: not told)."""

    def __init__(self, X: np.ndarray, T: np.ndarray, group: np.ndarray | None = None, by_face: bool = False,
                 off: np.ndarray | None = None, side: np.ndarray | None = None):
        self.X, self.T = np.asarray(X, float), np.asarray(T, np.int64).reshape(-1, 3)
        self.group = np.zeros(len(self.T), np.int64) if group is None else np.asarray(group, np.int64)
        self.by_face = by_face
        self.off = np.zeros(len(self.T)) if off is None else np.asarray(off, float)
        self.side = None if side is None else np.asarray(side, np.int64)
        self._find: dict[int, tuple[Any, np.ndarray]] = {}

    @cached_property
    def sides(self) -> Faces:
        """The same triangles, each face a group of its own."""
        return Faces(self.X, self.T, self.side, off=self.off)

    @cached_property
    def across(self) -> np.ndarray:
        """Each triangle's normal, twice its area long."""
        X, T = self.X, self.T
        return np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])

    @cached_property
    def _node_normals(self) -> np.ndarray:
        return node_normals(self.X, self.T)

    @cached_property
    def flat(self) -> np.ndarray:
        """Which triangles lie on a flat piece of it: the triangles round their corners face the same way."""
        unit = self.across / np.maximum(np.linalg.norm(self.across, axis=1), 1e-300)[:, None]
        return (np.einsum("mkd,md->mk", self._node_normals[self.T], unit) >= 1.0 - 1e-9).all(axis=1)

    @cached_property
    def _round(self) -> tuple[np.ndarray, np.ndarray]:
        order = np.argsort(self.T.ravel(), kind="stable")
        return order, np.searchsorted(self.T.ravel()[order], np.arange(len(self.X) + 1))

    def normals(self, which: np.ndarray, near: np.ndarray) -> np.ndarray:
        """The surface's unit normal at places on it (each on triangle `which`), on the side the triangles are wound
        to, taken between the normals at the triangle's corners."""
        X, T, n = self.X, self.T, self.across
        if self.by_face:
            vn = self._node_normals[T[which]]
        else:
            hit, at = np.unique(which, return_inverse=True)
            order, first = self._round
            unit = n / np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
            corner = T[hit].ravel()
            many = first[corner + 1] - first[corner]
            row = np.repeat(np.arange(len(corner)), many)
            other = order[np.repeat(first[corner], many) + np.arange(many.sum())
                          - np.repeat(np.cumsum(many) - many, many)] // 3
            keep = np.einsum("ij,ij->i", unit[np.repeat(hit, 3)[row]], unit[other]) > CREASE_COS
            vn = np.stack([np.bincount(row[keep], weights=n[other[keep], k], minlength=len(corner)) for k in range(3)], 1)
            vn = (vn / np.maximum(np.linalg.norm(vn, axis=1), 1e-300)[:, None]).reshape(-1, 3, 3)[at.reshape(-1)]
        a, b, c = (X[T[which, k]] for k in range(3))
        full = np.maximum(np.einsum("ij,ij->i", n[which], n[which]), 1e-300)
        u = np.einsum("ij,ij->i", np.cross(c - b, near - b), n[which]) / full
        v = np.einsum("ij,ij->i", np.cross(a - c, near - c), n[which]) / full
        w = np.clip(np.stack([u, v, 1.0 - u - v], axis=1), 0.0, 1.0)
        out = np.einsum("ik,ikd->id", w, vn)
        return out / np.maximum(np.linalg.norm(out, axis=1), 1e-300)[:, None]

    def find(self, g: int) -> tuple[Any, np.ndarray] | None:
        """The search over one group's triangles, and which triangles they are; None when it has none."""
        if g not in self._find:
            mine = np.nonzero(self.group == g)[0]
            if not len(mine):
                return None
            self._find[g] = (_locator(self.X[self.T[mine]]), mine)
        return self._find[g]


def off_at_borders(X: np.ndarray, T: np.ndarray, off: np.ndarray, same: float, open_to: float = 0.0) -> np.ndarray:
    """`off` with each border edge's error on both its sides: a curve drawn as a chord is off the round face beside it
    and lies in the flat one, whose drawing is missing the same sliver. Faces have nodes of their own; two closer than
    `same` are one place. `open_to`: how far the surface may go on past a border edge with nothing on its other side, a
    face that could not be drawn."""
    out = np.array(off, float)
    border, _ends, edge, met = _borders(X, T, same)
    if not len(border):
        return out
    most = np.where(met == 1, open_to, 0.0)
    np.maximum.at(most, edge, out[border // 3])
    np.maximum.at(out, border // 3, most[edge])
    return out


def _borders(X: np.ndarray, T: np.ndarray, same: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The edges with one triangle of their own face on them: which they are (three to a triangle, _EDGES), their two
    nodes, which edge each is once nodes closer than `same` are one, and how many meet at each of those."""
    def edges(nodes: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
        lo, hi = nodes.min(axis=1), nodes.max(axis=1)
        _k, back, count = np.unique(lo * n + hi, return_inverse=True, return_counts=True)
        return back.reshape(-1), count
    ends = np.asarray(T, np.int64)[:, _EDGES].reshape(-1, 2)
    back, count = edges(ends, len(X))
    border = np.nonzero(count[back] == 1)[0]
    if not len(border):
        return border, ends[border], border, border
    nodes, at = np.unique(ends[border], return_inverse=True)
    _u, place = np.unique(np.round(np.asarray(X, float)[nodes] / same).astype(np.int64), axis=0, return_inverse=True)
    return (border, ends[border], *edges(place.reshape(-1)[at.reshape(-1, 2)], len(nodes)))


def nearest(points: np.ndarray, on: Any, group: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each point's distance to the nearest place on the triangles - Faces, or (n, 3, 3) of them - which triangle that
    is and the place itself, exact whatever their shapes: a CAD kernel's triangles are long strips beside tiny ones, so
    the triangle nearest a point is often not among those whose centres are. `group`: each point's own of the faces'."""
    points = np.asarray(points, float).reshape(-1, 3)
    if not isinstance(on, Faces):
        on = Faces(np.asarray(on, float).reshape(-1, 3), np.arange(3 * len(on)).reshape(-1, 3))
    # (a corner is on six triangles, an edge middle on two: each place is looked up once - told apart by one number made
    # of its four, which sorts many times faster than the four do)
    places = np.column_stack([np.zeros(len(points)) if group is None else group, points]) + 0.0
    key = np.zeros(len(places), np.uint64)
    for k in range(4):
        key = (key ^ places[:, k].copy().view(np.uint64)) * np.uint64(0x9E3779B97F4A7C15)
        key ^= key >> np.uint64(29)
    _k, first, back = np.unique(key, return_index=True, return_inverse=True)
    places, back = places[first], back.reshape(-1)
    n = len(places)
    far, which, near = np.full(n, np.inf), np.full(n, -1, np.int64), np.full((n, 3), np.nan)
    workers = _workers() if ON_ITS_OWN and n > ONE_WORKER_PLACES else 1
    jobs = []
    for g in np.unique(places[:, 0]).astype(np.int64):
        got = on.find(int(g))
        if got is None:
            continue
        rows = np.nonzero(places[:, 0] == g)[0]
        step = max(2000, len(rows) // (4 * workers) + 1) if workers > 1 else len(rows)
        jobs += [(got[0], got[1], rows[i:i + step]) for i in range(0, len(rows), step)]
    if workers > 1 and len(jobs) > 1:
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor
        from concurrent.futures.process import BrokenProcessPool
        global _JOBS
        _JOBS = [(find, places[rows, 1:]) for find, _m, rows in jobs]
        # (a worker killed for memory ends this at once; multiprocessing's Pool waits for its answer for ever)
        try:
            with ProcessPoolExecutor(min(workers, len(jobs)), mp_context=mp.get_context("fork")) as pool:
                done = list(pool.map(_job, range(len(jobs))))
        except BrokenProcessPool as exc:
            raise MemoryError("one of the search's processes was killed, which is what running out of memory looks like") from exc
        _JOBS = []
    else:
        done = [_closest(find, places[rows, 1:]) for find, _m, rows in jobs]
    for (_f, mine, rows), (d, w, c) in zip(jobs, done, strict=True):
        far[rows], which[rows], near[rows] = d, mine[w], c
    return far[back], which[back], near[back]


#: set by a process that does nothing but this (engineer/cad_gap's own): only there may a search fork over the job's
#: cores - a fork of a server with threads can hang
ON_ITS_OWN = False
#: under this many places one worker is as fast
ONE_WORKER_PLACES = 20_000
_JOBS: list[Any] = []


def _workers() -> int:
    from meshpipeline.engines.determinism import job_cpus
    return max(1, int(job_cpus() or 1))


def _job(i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return _closest(*_JOBS[i])


def _locator(tris: np.ndarray):
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkStaticCellLocator

    n = len(tris)
    nodes, cells, surface = vtkPoints(), vtkCellArray(), vtkPolyData()
    nodes.SetDataTypeToDouble()
    nodes.SetData(numpy_to_vtk(tris.reshape(-1, 3), deep=True))
    cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * n + 1, 3, dtype=np.int64), deep=True),
                  numpy_to_vtkIdTypeArray(np.arange(3 * n, dtype=np.int64), deep=True))
    surface.SetPoints(nodes)
    surface.SetPolys(cells)
    find = vtkStaticCellLocator()
    find.SetDataSet(surface)
    find.BuildLocator()
    return find


def _closest(find: Any, places: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    from vtkmodules.vtkCommonCore import reference as ref
    from vtkmodules.vtkCommonDataModel import vtkGenericCell
    near, cell = [0.0, 0.0, 0.0], vtkGenericCell()
    cid: Any = ref(0)
    sub: Any = ref(0)
    d2: Any = ref(0.0)
    far, which, at = np.empty(len(places)), np.empty(len(places), np.int64), np.empty((len(places), 3))
    for k, p in enumerate(places.tolist()):
        find.FindClosestPoint(p, near, cell, cid, sub, d2)
        far[k], which[k], at[k] = d2.get(), cid.get(), near
    return np.sqrt(far), which, at


def _facing(on: Faces, group: int, p: np.ndarray, out: np.ndarray, from_: float, within: float
            ) -> tuple[float, int, np.ndarray] | None:
    """The nearest place to `p` on the group's triangles that face the way `out` does (FACING), nearer than `within`: its
    distance, its triangle and itself; None when there is none. No triangle at all is nearer than `from_`."""
    from vtkmodules.vtkCommonCore import vtkIdList
    got, ids = on.find(group), vtkIdList()
    if got is None:
        return None
    # (looked for near first: it is most often the face round the corner, and all there is within an element is thousands)
    reach = min(within, max(2.0 * from_, within / 8.0))
    while True:
        got[0].FindCellsWithinBounds(np.column_stack([p - reach, p + reach]).ravel().tolist(), ids)
        mine = got[1][np.array([ids.GetId(k) for k in range(ids.GetNumberOfIds())], np.int64)]
        n = on.across[mine]
        mine = mine[n @ out > FACING * np.linalg.norm(n, axis=1) * np.linalg.norm(out)]
        if len(mine):
            at = _on_each(p, on.X[on.T[mine]])
            d = np.linalg.norm(at - p, axis=1)
            k = int(d.argmin())
            if d[k] <= reach and d[k] < within:
                return float(d[k]), int(mine[k]), at[k]
        if reach >= within:
            return None
        reach = min(within, 2.0 * reach)


def _on_each(p: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """The place nearest to `p` on each of these triangles."""
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    full = np.einsum("ij,ij->i", n, n)
    best = p - (np.einsum("ij,ij->i", p - tri[:, 0], n) / np.maximum(full, 1e-300))[:, None] * n
    inside, ends = full > 0, []
    for a, b in _EDGES:
        e = tri[:, b] - tri[:, a]
        inside &= np.einsum("ij,ij->i", np.cross(e, best - tri[:, a]), n) >= 0
        s = np.clip(np.einsum("ij,ij->i", p - tri[:, a], e) / np.maximum(np.einsum("ij,ij->i", e, e), 1e-300), 0.0, 1.0)
        ends.append(tri[:, a] + s[:, None] * e)
    side = np.stack(ends, axis=1)
    near = side[np.arange(len(tri)), np.linalg.norm(side - p, axis=2).argmin(axis=1)]
    return np.where(inside[:, None], best, near)


def size_explains(tri: np.ndarray, mid: np.ndarray, inner_normals: np.ndarray) -> np.ndarray:
    """The largest gap each triangle must have at its size: its nodes on the surface, whose normals at the triangle's
    first three inner points (_P3) are `inner_normals` (m, 3, 3). An edge whose midside node follows the surface leaves
    only what a quadratic edge does; one kept straight leaves its whole sag."""
    left, sag, share = np.zeros(len(tri)), np.zeros(len(tri)), np.zeros(len(tri))
    worst = np.zeros(len(tri))
    bow = np.linalg.norm(mid - midpoints(tri), axis=2)
    for k, (a, b) in enumerate(_EDGES):
        e = tri[:, b] - tri[:, a]
        l = np.maximum(np.linalg.norm(e, axis=1), 1e-300)
        turned = np.einsum("ij,ij->i", inner_normals[:, b] - inner_normals[:, a], e) / l
        # (the inner points are half an edge apart, so the surface turns twice as far from end to end)
        half = np.minimum(2.0 * np.arcsin(np.clip(np.abs(turned) / 2.0, 0.0, 1.0)), 0.48 * np.pi)
        s = l / 2.0 * np.tan(half / 2.0)
        flat = np.maximum(s - bow[:, k], 0.0)
        left, worst = left + flat, np.maximum(worst, flat)
        sag, share = sag + s, np.maximum(share, 1.0 - np.cos(half))
    return np.maximum(worst, left * 4.0 / 9.0) + sag * share / 8.0


class Read:
    """Every boundary triangle against the CAD under it: its size, the largest gap and where, what its size explains,
    and the volume that leaves out of the mesh (CAD outside the mesh is positive).

    `side`: the CAD face each triangle is made on (the CAD's own numbers, -1 not known). THE NEAREST FACE IS NOT ALWAYS ITS
    OWN: an element that dips more than half way through a thin wall is nearest to its other side, and on the rim of a
    foil to the flat beside it, whose gap is smaller and whose normal is another - 22 Dec: tubes 1.5 mm thick read a
    quarter short of what their size leaves, a foil half, and a part of 0.5 mm3 was told its size explains 497%. A
    triangle with its corners on its own face is held to that face, and where it reaches past the face's edge the gap is
    the next face's to tell (a flat end is not off for the round edge its elements cut straight across); one without (made
    over several faces, or off its place) to the nearest. Where that one faces the other way (the far side of a thin wall or of
    a slot) it is held to the nearest that faces its own way (FACING), its own face the farthest looked at: THE NAME ALONE SAYS
    NOTHING OF WHERE IT MUST LIE - a script that joins two CAD faces of one plane leaves one name on both, and an edge's place
    is on the face round the corner too (23 Dec: a right mesh was refused for "0.39 mm off", an element's size)."""

    def __init__(self, tri: np.ndarray, mid: np.ndarray | None, cad: Faces, group: np.ndarray | None = None,
                 side: np.ndarray | None = None):
        tri = np.asarray(tri, float)
        chord = midpoints(tri)
        mid = chord if mid is None else np.asarray(mid, float)
        m = len(tri)
        self.size = sum(np.linalg.norm(tri[:, b] - tri[:, a], axis=1) for a, b in _EDGES) / 3.0
        self.curved = np.linalg.norm(mid - chord, axis=2).max(axis=1) > 1e-6 * self.size if m else np.zeros(0, bool)
        self.explained, self.lost_to_size = np.zeros(m), np.zeros(m)
        self._group, self._cad = np.zeros(m, np.int64) if group is None else np.asarray(group, np.int64), cad
        self._side = None if side is None or cad.side is None else np.asarray(side, np.int64)
        self._out: np.ndarray | None = None if self._side is None else np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        self._made: np.ndarray | None = None
        # A STRAIGHT TRIANGLE ON A FLAT PIECE OF THE CAD is settled by its corners and its centre: most of a machined part
        pts = np.concatenate([tri, on_triangles(tri, mid, np.full((1, 3), 1.0 / 3.0))], axis=1)
        self.gap, self.at, which, _near = self._far(np.arange(m), pts)
        hit = which.reshape(-1, 4)[:, 3] if m else np.zeros(0, np.int64)
        #: how far the CAD's drawing may itself be off where each triangle was held to it: nothing smaller is a fault
        self.drawn_to = self._drawn(which, 4)
        settled = (~self.curved & cad.flat[hit] & (hit >= 0)
                   & (self.gap <= np.maximum(self.drawn_to, 1e-4 * self.size)))
        rest = ~settled
        for inner, weight, rows in ((_P3, _W3, np.nonzero(rest & ~self.curved)[0]),
                                    (np.vstack([_P6, _P3]), np.concatenate([_W6, np.zeros(3)]),
                                     np.nonzero(rest & self.curved)[0])):
            if not len(rows):
                continue
            t, q = tri[rows], mid[rows]
            on = on_triangles(t, q, inner)
            pts = np.concatenate([q, on], axis=1)
            k = pts.shape[1]
            far, at, which, near = self._far(rows, pts)
            self.drawn_to[rows] = np.maximum(self.drawn_to[rows], self._drawn(which, k))
            more = far > self.gap[rows]
            self.gap[rows], self.at[rows] = np.where(more, far, self.gap[rows]), np.where(more[:, None], at, self.at[rows])
            n = np.zeros((len(rows) * k, 3))
            need = np.tile(np.arange(k) >= 3, len(rows)) & (which >= 0)
            n[need] = cad.normals(which[need], near[need])
            n = n.reshape(-1, k, 3)[:, 3:]
            must = size_explains(t, q, n[:, -3:])
            self.explained[rows] = must
            off = np.einsum("mkd,mkd->mk", np.where(np.isfinite(near), near, 0.0).reshape(-1, k, 3)[:, 3:] - on, n)
            limit = (ESTIMATE_GOOD_TO * must + self.drawn_to[rows])[:, None]
            self.lost_to_size[rows] = (np.clip(off, -limit, limit) * _area_at(t, q, inner) * weight).sum(axis=1)
        #: the gap past what the size explains (the estimate's own spread and the CAD drawing's error taken off)
        self.beyond = np.maximum(self.gap - ESTIMATE_GOOD_TO * self.explained - self.drawn_to, 0.0)
        #: how well that volume is known: the share above, and what one read as gap times area leaves out where the surface
        #: bends under the gap - gap / R of it, which is 8 (gap / l)^2 for the sag of an element l
        self.lost_known_within = np.abs(self.lost_to_size) * (LOST_KNOWN + np.minimum(
            1.0, 8.0 * (self.explained / np.maximum(self.size, 1e-300)) ** 2))

    def _drawn(self, which: np.ndarray, k: int) -> np.ndarray:
        return np.where(which >= 0, self._cad.off[which], 0.0).reshape(-1, k).max(axis=1)

    def _far(self, rows: np.ndarray, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """For the triangles `rows` with places `pts` (n, k, 3): the farthest one's distance and place, and every
        place's CAD triangle and nearest point."""
        k = pts.shape[1]
        far, which, near = nearest(pts.reshape(-1, 3), self._cad, np.repeat(self._group[rows], k))
        if self._out is not None and len(rows):
            self._own_side(np.repeat(rows, k), pts.reshape(-1, 3), far, which, near)
        far = np.where(np.isfinite(far), far, 0.0).reshape(-1, k)
        worst = far.argmax(axis=1)
        i = np.arange(len(rows))
        return far[i, worst], pts[i, worst], which, near

    def _own_side(self, row: np.ndarray, pts: np.ndarray, far: np.ndarray, which: np.ndarray, near: np.ndarray) -> None:
        """The places (each of triangle `row`) that another face is nearest to, looked up on their own instead."""
        cad, faces_of, outward = self._cad, self._side, self._out
        if faces_of is None or outward is None or cad.side is None:
            return
        side = faces_of[row]
        other = np.nonzero((side >= 0) & (which >= 0) & (cad.side[which] != side))[0]
        d, w, at = nearest(pts[other], cad.sides, side[other])
        made = self._made
        if made is None:
            # (the first look: every triangle's corners and centre) which triangles have their corners on their own face
            on, own = far.copy(), which.copy()
            on[other], own[other] = d, w
            on = np.where((side >= 0) & (own >= 0), on - np.where(own >= 0, cad.off[own], 0.0), np.inf)
            made = self._made = (on.reshape(-1, 4)[:, :3] <= 1e-4 * self.size[:, None]).all(axis=1)
            # ...and which way out of the part a face's triangles are wound: all of them the same
            use = np.isfinite(on)
            turned = np.einsum("ij,ij->i", outward[row[use]], cad.across[own[use]])
            faces, k = np.unique(faces_of, return_inverse=True)
            k = k.reshape(-1)
            outward *= np.sign(np.bincount(k[row[use]], weights=turned, minlength=len(faces)))[k][:, None]
        turned = np.einsum("ij,ij->i", outward[row[other]], cad.across[which[other]])
        # (a triangle that stands across the face it is named with is not that face's: a face joined away keeps its name on one)
        along = np.einsum("ij,ij->i", outward[row[other]], cad.across[w]) > FACING * (
            np.linalg.norm(outward[row[other]], axis=1) * np.linalg.norm(cad.across[w], axis=1))
        take = (w >= 0) & (made[row[other]] | ((turned < 0.0) & along & (d <= self.size[row[other]])))
        # (what is nearest on any face says how much there is to find: under a hundredth of the element it is not looked for)
        for i in np.nonzero(take & ~made[row[other]] & (d - far[other] > 0.01 * self.size[row[other]]))[0]:
            got = _facing(cad, int(self._group[row[other[i]]]), pts[other[i]], outward[row[other[i]]], float(far[other[i]]), float(d[i]))
            if got is not None:
                d[i], w[i], at[i] = got
        other = other[take]
        far[other], which[other], near[other] = d[take], w[take], at[take]
        own = np.nonzero(made[row] & (which >= 0) & np.isfinite(far))[0]
        n = cad.across[which[own]]
        out = np.abs(np.einsum("ij,ij->i", near[own] - pts[own], n)) / np.maximum(np.linalg.norm(n, axis=1), 1e-300)
        far[own] = np.where(2.0 * out * out < far[own] ** 2, out, far[own])


def drawn_within(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """How far each triangle of a drawing may stand off the surface it was drawn from, read from the drawing alone (as
    size_explains reads a mesh's): for a coarse drawing whose surface is not at hand."""
    own, m = Faces(X, T), len(T)
    if not m:
        return np.zeros(0)
    tri = own.X[own.T]
    mid = midpoints(tri)
    n = own.normals(np.repeat(np.arange(m), 3), on_triangles(tri, mid, _P3).reshape(-1, 3))
    return ESTIMATE_GOOD_TO * size_explains(tri, mid, n.reshape(-1, 3, 3))


def through(tri: np.ndarray, at: np.ndarray, normal: np.ndarray) -> float | None:
    """How thick what the triangles enclose is at a place on them: from it straight in (against its outward normal)
    to the next triangle. None when nothing is met."""
    d = -np.asarray(normal, float)
    a, e, f = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    p = np.cross(d, f)
    det = np.einsum("ij,ij->i", e, p)
    ok = np.abs(det) > 1e-12 * np.linalg.norm(e, axis=1) * np.linalg.norm(f, axis=1)
    inv = 1.0 / np.where(ok, det, 1.0)
    s = np.asarray(at, float) - a
    u = np.einsum("ij,ij->i", s, p) * inv
    q = np.cross(s, e)
    v, t = (q @ d) * inv, np.einsum("ij,ij->i", f, q) * inv
    # (the triangle it stands on is met at no distance)
    here = 1e-9 * float(np.ptp(tri.reshape(-1, 3), axis=0).max())
    hit = t[ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1.0 + 1e-9) & (t > here)]
    return float(hit.min()) if len(hit) else None


def tetra_volumes(P: np.ndarray) -> np.ndarray:
    """The volume of each tetrahedron as it really is: (m, 4|10, 3), midside nodes in the order 12 23 31 14 then the
    other two (either way round - gmsh's or a solver's order is told by which corner pair each sits between)."""
    c = P[:, :4]
    flat = np.einsum("ij,ij->i", np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]), c[:, 3] - c[:, 0]) / 6.0
    if P.shape[1] == 4 or not len(P):
        return np.abs(flat)
    pairs = [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)]
    # the last two are (2,4),(3,4) in a solver's order and (3,4),(2,4) in gmsh's
    d = lambda k, a, b: np.abs(np.linalg.norm(P[:, k] - (c[:, a] + c[:, b]) / 2.0, axis=1)).sum()     # noqa: E731
    if d(8, 2, 3) + d(9, 1, 3) < d(8, 1, 3) + d(9, 2, 3):
        pairs[4], pairs[5] = pairs[5], pairs[4]
    bow = P[:, 4:] - np.stack([(c[:, a] + c[:, b]) / 2.0 for a, b in pairs], axis=1)
    size = np.linalg.norm(c[:, 1] - c[:, 0], axis=1)
    curved = np.nonzero(np.abs(bow).max(axis=(1, 2)) > 1e-9 * size)[0]
    out = flat.copy()
    if len(curved):
        # the map's determinant is a cubic: a rule exact to the third degree gives the volume exactly
        at = np.array([[1 / 4] * 4] + [[1 / 2 if j == k else 1 / 6 for j in range(4)] for k in range(4)])
        w = np.array([-4 / 5] + [9 / 20] * 4)
        J = np.zeros((len(curved), 5, 3, 3))
        for axis in range(3):
            # d/d(barycentric axis+1) - d/d(barycentric 0): corners move linearly, each midside bows by 4 La Lb
            J[:, :, :, axis] += (c[curved, axis + 1] - c[curved, 0])[:, None]
            for k, (a, b) in enumerate(pairs):
                da = (a == axis + 1) - (a == 0)
                db = (b == axis + 1) - (b == 0)
                J[:, :, :, axis] += (4.0 * (da * at[:, b] + db * at[:, a]))[None, :, None] * bow[curved, k][:, None]
        out[curved] = np.linalg.det(J) @ w / 6.0
    return np.abs(out) if (flat >= 0).all() or (flat <= 0).all() else out * np.sign(np.where(flat == 0, 1.0, flat))


def straight_volumes(P: np.ndarray, faces: Any) -> np.ndarray:
    """The volume of straight-sided elements of any kind (m, corners, 3) from their faces (each a tuple of corner
    numbers): a four-sided face that is not flat is the surface half way between its two foldings."""
    mid = P.mean(axis=1)
    out = np.zeros(len(P))
    for f in faces:
        f = [j for j in f if j >= 0]
        folds = [[(0, 1, 2)]] if len(f) == 3 else [[(0, 1, 2), (0, 2, 3)], [(0, 1, 3), (1, 2, 3)]]
        for fold in folds:
            for a, b, c in fold:
                x, y, z = P[:, f[a]] - mid, P[:, f[b]] - mid, P[:, f[c]] - mid
                out += np.abs(np.einsum("ij,ij->i", np.cross(x, y), z)) / 6.0 / len(folds)
    return out


def block_volume(X: np.ndarray, nodes: np.ndarray, corners: int = 0, gmsh: Any = None, etype: int = 0, entity: int = 0,
                 scale: float = 1.0) -> float | None:
    """The volume of one block of elements (rows of `nodes`, corners first) in X's unit cubed: tetrahedra by their own
    map, other straight elements by their faces, other curved ones by gmsh's integration of its model's (`scale`: X's
    units per one of the model's). None when it cannot be read."""
    corners = corners or nodes.shape[1]
    if corners == 4 or (nodes.shape[1] == corners and corners in FACES):
        some = (nodes[i:i + _CHUNK] for i in range(0, len(nodes), _CHUNK))
        return float(sum((tetra_volumes(X[r]) if corners == 4 else straight_volumes(X[r], FACES[corners])).sum()
                         for r in some))
    try:
        at, w = gmsh.model.mesh.getIntegrationPoints(int(etype), "Gauss6")
        _j, det, _x = gmsh.model.mesh.getJacobians(int(etype), at, int(entity))
        return abs(float((np.asarray(det).reshape(-1, len(w)) @ np.asarray(w)).sum())) * float(scale) ** 3
    except Exception:      # noqa: BLE001 - a number less, never a wrong one
        logger.info("shape: the volume of element type %s was not read", etype, exc_info=True)
        return None


def bend_left(X: np.ndarray, T: np.ndarray, off: np.ndarray | None = None) -> float:
    """The volume a drawing's flat triangles leave of the smooth faces they stand for (+ left out of what they enclose),
    from its own normals: each face has nodes of its own, and a side of an edge bows out by l/8 times the turn along it.
    `off`: how far each was measured to stand off its face, which says more than its normals do - a triangle under a cap
    as high fills three quarters of it, no more (22 Dec: beside a tight bend a flat triangle 336 mm long took its corner's
    tilt, and one of them 0.14% of the part)."""
    a, b, c = (X[T[:, k]] for k in range(3))
    n = np.cross(b - a, c - a)
    vn = node_normals(X, T)
    bend = sum(np.einsum("ij,ij->i", vn[T[:, q]] - vn[T[:, p]], X[T[:, q]] - X[T[:, p]]) for p, q in _EDGES)
    mean = bend / 24.0
    if off is not None:
        mean = np.clip(mean, -0.75 * np.asarray(off), 0.75 * np.asarray(off))
    return float((np.linalg.norm(n, axis=1) / 2.0 * mean).sum())


def surface_volume(X: np.ndarray, T: np.ndarray, off: np.ndarray | None = None) -> tuple[float, float]:
    """The volume a triangle surface encloses, with what its flat triangles leave of the smooth faces they stand for
    put back, and how open it is (0 closed): the share its area vectors do not cancel by, or the share of its faces'
    edges with no other face at them, the larger. (A tube's outside cancels by itself: without it the rest still does.)
    X may hold more than these triangles' nodes: a file's places are one within a share of the whole of it, not of its
    smallest part. `off`: bend_left's."""
    same = max(float(np.ptp(X, axis=0).max()), 1e-300) * SAME_PLACE if len(X) else 1.0
    used, T = np.unique(np.asarray(T, np.int64), return_inverse=True)
    X, T = np.asarray(X, float)[used], T.reshape(-1, 3)
    a, b, c = (X[T[:, k]] for k in range(3))
    o = X[T.ravel()].mean(axis=0) if len(T) else np.zeros(3)
    n = np.cross(b - a, c - a)
    area = float(np.linalg.norm(n, axis=1).sum())
    v = float(np.einsum("ij,ij->", np.cross(a - o, b - o), c - o)) / 6.0
    v += bend_left(X, T, off)
    border, ends, edge, met = _borders(X, T, same)
    long = np.linalg.norm(X[ends[:, 1]] - X[ends[:, 0]], axis=1)
    alone = float(long[met[edge] == 1].sum()) / max(float(long.sum()), 1e-300) if len(border) else 0.0
    return v, max(float(np.linalg.norm(n.sum(axis=0))) / max(area, 1e-300), alone)

