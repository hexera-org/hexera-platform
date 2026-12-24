# Responsibility: The air of the CAD a finished flow mesh has no cells in: a passage or a gap the flow can reach that
#                 was left empty, place by place (where, how wide, how big, which CAD faces border it), and the air that is
#                 closed off from the flow (no way in, told as that).
# Boundaries: reads the mesh's wall triangles, sizes and openings (mesh_facts.npz) and the part's own triangles
#             (engineer/cad_gap.reference). It measures; it changes no mesh and says nothing about what to do.
# Collaborates with: engineer/session.py (every finished flow build), engines/cfd_engineer.py (a line of the build's misses
#                    each), engineer/picture_set.py (a spot to look at each), engineer/cad_gap.py (the other direction).
"""FROM THE CAD TO THE MESH.

engineer/cad_gap looks from the mesh's wall to the CAD: every wall face there is lies on the part. A passage that got no
cells at all has no wall face, so nothing was off, and nothing said so (22 Dec: a blower whose air between half of the
blades was gone; Opus found it on a picture). This looks the other way:

1. POINTS ON THE CAD, as many to a wall cell everywhere. On both sides of each one a place in the air just off the wall:
   half a wall cell away, or the middle of the gap where that is nearer - so a point in a thin gap never lands behind the wall
   across it, and the cells behind a thin blade never count for the blade's bare side.
2. IS THAT PLACE IN THE MESH? By the side of the mesh's own boundary it is on. A CAD point with no cells on either side is a
   candidate.
3. CAN THE FLOW GET THERE? The places are joined where one sees the next past the CAD, starting from those that have cells.
   No grid, so a gap of a hundredth of a millimetre and a hall of ten metres are read alike.
4. A PLACE COUNTS when the way through the air from the nearest cells to its end is longer than DEPTH_CELLS wall cells there: a
   wall that rounds off a corner is not lost air. What nothing leads to is the solid, the open round a part flown through, or
   air that is closed off (told from the solid by the CAD's crossings, read the way the meshed side reads)."""
from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

#: points on the CAD's surface (spread by the wall's cells: a wall of small cells gets as many to a cell as one of large ones)
POINTS = 60_000
#: how far off the wall the air is looked at, in wall cells there (the middle of the gap where that is nearer)
OFF_CELLS = 0.5
#: air counts as left without cells when it reaches this many wall cells past the last cells, and as many steps between the
#: points it is read at: the wall of a sound mesh rounds a corner off by less than one
DEPTH_CELLS = 2.0
#: the places each place in the air is joined to, when it sees them
NEIGHBOURS = 14
#: the wall faces round a place its cell size is read from (one odd small face says nothing)
FACES_ROUND = 16
#: the fewest points a place is told from, and the most bare ones worked on
FEWEST, MOST_BARE = 4, 20_000
#: a space is open to the flow when this many of its places see one with cells
LINES = 5
#: the ways out of the part a place's kind is read from
VOTES = 5
#: two faces nearer than this share of the part's size touch each other (the CAD's own triangles are good to a third of it)
TOUCHING_OF_DIAG = 3e-5
#: the places listed one by one, largest first (the rest is counted and added up)
LISTED = 10
#: faces named at a place, largest first
FACES_NAMED = 8
#: at most this many points all over a place's air
SPREAD = 8
HAIR_OF_DIAG = 1e-8
SEED = 20261222
KEY = "air_without_cells"
#: flow inside a part is not measured yet: near the rims of its openings the solid reads as air (22 Dec, 13 sound meshes)
INSIDE = "not measured for flow inside a part"


class _Surface:
    """Triangles rays are sent at."""

    def __init__(self, X: np.ndarray, T: np.ndarray):
        from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
        from vtkmodules.vtkCommonCore import vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkStaticCellLocator
        pts, cells = vtkPoints(), vtkCellArray()
        pts.SetDataTypeToDouble()
        pts.SetData(numpy_to_vtk(np.ascontiguousarray(X, dtype=float), deep=True))
        T = np.ascontiguousarray(T, dtype=np.int64)
        cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(T) + 1, 3, dtype=np.int64), deep=True),
                      numpy_to_vtkIdTypeArray(T.ravel(), deep=True))
        self.poly: Any = vtkPolyData()
        self.poly.SetPoints(pts)
        self.poly.SetPolys(cells)
        # (a flat face along an axis has a box of no thickness, and a way through it is missed by rounding alone: a wall has a
        # hair of thickness)
        self.hair = HAIR_OF_DIAG * float(np.linalg.norm(np.ptp(X, axis=0))) if len(X) else 0.0
        self.find: Any = vtkStaticCellLocator()
        self.find.SetDataSet(self.poly)
        self.find.BuildLocator()

    def first(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """The share of the way from each a to its b at which it meets the surface first; inf where it never does."""
        from vtkmodules.vtkCommonCore import reference
        t: Any = reference(0.0)
        sub: Any = reference(0)
        cell: Any = reference(0)
        x, pc = [0.0] * 3, [0.0] * 3
        out = np.full(len(a), np.inf)
        meet = self.find.IntersectWithLine
        for k, (p, q) in enumerate(zip(a.tolist(), b.tolist(), strict=True)):
            if meet(p, q, self.hair, t, x, pc, sub, cell):
                out[k] = float(t)
        return out

    def crossings(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        """How many triangles each segment goes through."""
        from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkGenericCell
        pts, ids, cell = vtkPoints(), vtkIdList(), vtkGenericCell()
        out = np.zeros(len(a), np.int64)
        for k, (p, q) in enumerate(zip(a.tolist(), b.tolist(), strict=True)):
            pts.Reset()
            ids.Reset()
            self.find.IntersectWithLine(p, q, self.hair, pts, ids, cell)
            out[k] = len({ids.GetId(i) for i in range(ids.GetNumberOfIds())})
        return out


def _within(X: np.ndarray, T: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Whether each place is on the fluid's side of the mesh's boundary (its faces point out of the fluid)."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkDoubleArray
    from vtkmodules.vtkFiltersCore import vtkImplicitPolyDataDistance
    far: Any = vtkImplicitPolyDataDistance()
    far.SetInput(_Surface(X, T).poly)
    out = vtkDoubleArray()
    out.SetNumberOfTuples(len(at))
    far.FunctionValue(numpy_to_vtk(np.ascontiguousarray(at, dtype=float), deep=True), out)
    return np.asarray(vtk_to_numpy(out)) < 0.0


def _joined(X: np.ndarray, T: np.ndarray, OX: np.ndarray, OT: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The wall and the openings as one surface, sharing the points they share."""
    if not len(OT):
        return X, T
    P, at = np.unique(np.vstack([X, OX]), axis=0, return_inverse=True)
    return P, at.reshape(-1)[np.vstack([T, OT + len(X)])]


def _past_rim(X: np.ndarray, T: np.ndarray, size: _Sizes) -> tuple[np.ndarray, np.ndarray]:
    """Openings with a strip a wall cell wide round their free edges, each piece of it in its own triangle's plane."""
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    third = np.concatenate([T[:, 2], T[:, 0], T[:, 1]])
    _u, first, times = np.unique(np.sort(e, axis=1), axis=0, return_index=True, return_counts=True)
    free = first[times == 1]
    if not len(free):
        return X, T
    a, b, c = X[e[free, 0]], X[e[free, 1]], X[third[free]]
    along = b - a
    along /= np.maximum(np.linalg.norm(along, axis=1), 1e-300)[:, None]
    out = (a - c) - ((a - c) * along).sum(axis=1)[:, None] * along
    out /= np.maximum(np.linalg.norm(out, axis=1), 1e-300)[:, None]
    h = size.at(0.5 * (a + b))[:, None]
    # (longer than its edge by as much, so that the pieces round a corner overlap)
    strip = np.stack([a - h * along, b + h * along, b + h * (along + out), a - h * (along - out)], axis=1).reshape(-1, 3)
    at = len(X) + 4 * np.arange(len(free))[:, None]
    return np.vstack([X, strip]), np.vstack([T, at + [0, 1, 2], at + [0, 2, 3]])


def _points_on(tri: np.ndarray, weight: np.ndarray, n: int, rng) -> tuple[np.ndarray, np.ndarray]:
    """n places on the triangles, evenly over their weights: (places, the triangle of each)."""
    c = np.cumsum(weight)
    which = np.minimum(np.searchsorted(c, (np.arange(n) + rng.random(n)) / n * c[-1]), len(tri) - 1)
    u, v = rng.random(n), rng.random(n)
    out = u + v > 1.0
    u[out], v[out] = 1.0 - u[out], 1.0 - v[out]
    t = tri[which]
    return t[:, 0] + u[:, None] * (t[:, 1] - t[:, 0]) + v[:, None] * (t[:, 2] - t[:, 0]), which


def _directions(n: np.ndarray, rng) -> np.ndarray:
    """A random way off each wall, as light leaves a matt surface: the mean length of such ways through a space, over its
    wall, is four times its volume (Cauchy)."""
    a = np.where(np.abs(n[:, :1]) < 0.7, [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]])
    e = np.cross(n, a)
    e /= np.linalg.norm(e, axis=1)[:, None]
    f = np.cross(n, e)
    r, p = np.sqrt(rng.random(len(n))), 2.0 * np.pi * rng.random(len(n))
    return (r * np.cos(p))[:, None] * e + (r * np.sin(p))[:, None] * f + np.sqrt(np.maximum(1.0 - r * r, 0.0))[:, None] * n


def measure(scene, mesh) -> dict[str, Any] | None:
    """{places, places_found, volume_mm3, wall_pct, closed_off, against, seconds} of one finished flow mesh round a part;
    {not_measured: why} when it cannot be told; None when there is nothing to measure (no wall, no CAD, a 2D mesh)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components, dijkstra
    from scipy.spatial import cKDTree

    from meshpipeline.engineer.cad_gap import reference
    t0 = time.monotonic()
    X, T = np.asarray(mesh.MX, float), np.asarray(mesh.MT, np.int64)
    ref = reference(scene)
    if ref is None or not len(T) or not len(mesh.H) or "one_cell_deep_along" in (mesh.facts or {}):
        return None
    cad, against = ref.X[ref.T], ref.what
    if "light tessellation" in against:
        # (its flat pieces may stand off a curved face by more than the cells there: air would seem lost that is not)
        return {"not_measured": "the part's surface is only at hand in a coarse drawing"}
    OX = np.asarray(getattr(mesh, "OX", np.zeros((0, 3))), float)
    OT = np.asarray(getattr(mesh, "OT", np.zeros((0, 3))), np.int64)
    if not _round_a_part(mesh, OX[OT].reshape(-1, 3), cad.reshape(-1, 3)):
        return {"not_measured": INSIDE}
    diag = float(np.linalg.norm(np.ptp(cad.reshape(-1, 3), axis=0))) or 1.0
    normal = np.cross(cad[:, 1] - cad[:, 0], cad[:, 2] - cad[:, 0])
    twice = np.linalg.norm(normal, axis=1)
    cad, normal, twice = cad[twice > 0], normal[twice > 0], twice[twice > 0]
    normal, area = normal / twice[:, None], 0.5 * twice
    rng = np.random.default_rng(SEED)
    size = _Sizes(mesh)
    weight = area / size.at(cad.mean(axis=1)) ** 2
    p, on = _points_on(cad, weight, POINTS, rng)
    n, h = normal[on], size.at(p)
    own = area[on] / np.maximum(weight[on] / weight.sum() * len(p), 1e-300)          # (the wall each point stands for)

    walls = _Surface(cad.reshape(-1, 3), np.arange(3 * len(cad)).reshape(-1, 3))
    touching = TOUCHING_OF_DIAG * diag
    off, m = 1e-3 * touching, len(p)
    P, N, H, own = np.vstack([p, p]), np.vstack([n, -n]), np.concatenate([h, h]), np.concatenate([own, own])
    start, reach = P + off * N, 2.0 * OFF_CELLS * H
    gap = walls.first(start, start + reach[:, None] * N) * reach       # (inf: nothing across from the wall within a cell)
    Q = P + np.minimum(OFF_CELLS * H, 0.5 * gap)[:, None] * N
    # (an end can only be the boundary nearest to a place when it comes as near to the part as the mesh's wall does: a far field
    # does not, and with it a search has all of the part in one corner)
    room = float(size.near.query(Q, workers=-1)[0].max())
    lo, hi = Q.min(axis=0) - room, Q.max(axis=0) + room
    ends = OX[OT]
    OT = OT[((ends.max(axis=1) >= lo) & (ends.min(axis=1) <= hi)).all(axis=1)]
    has = _within(*_joined(X, T, OX, OT), Q)
    bare = ~has[:m] & ~has[m:]
    got = np.flatnonzero(has)
    out: dict[str, Any] = {"places": [], "places_found": 0, "volume_mm3": 0.0, "wall_pct": 0.0, "closed_off": [],
                           "against": against, "points_on_the_cad": int(m)}
    if not bare.any() or not len(got):
        out["seconds"] = round(time.monotonic() - t0, 1)
        return out
    points = np.flatnonzero(bare)
    if len(points) > MOST_BARE:
        # (a part flown through: all of its outside is bare)
        own = own * len(points) / MOST_BARE
        points = np.sort(rng.choice(points, MOST_BARE, replace=False))
    lost = np.concatenate([points, points + m])
    lost = lost[gap[lost] > touching]
    # JOINED where one sees the next: the places with no cells, and those with cells they stand beside
    nodes, k = np.concatenate([lost, got]), len(lost)
    at = Q[nodes]
    tree = cKDTree(at)
    near = tree.query(at[:k], k=min(NEIGHBOURS + 1, len(nodes)), workers=-1)[1]
    # (and the nearest with cells: at the mouth of a thin gap a place's own neighbours are all in the gap)
    held = cKDTree(at[k:]).query(at[:k], k=min(NEIGHBOURS, len(got)), workers=-1)[1].reshape(k, -1) + k
    near = np.hstack([near.reshape(k, -1), held])
    # (and the wall across the room, however far)
    across = walls.first(P[lost] + off * N[lost], P[lost] + 2.0 * diag * N[lost]) * 2.0 * diag
    met = np.flatnonzero(np.isfinite(across))
    before = np.minimum(OFF_CELLS * H[lost[met]], 0.5 * across[met])
    over = tree.query(P[lost[met]] + (across[met] - before)[:, None] * N[lost[met]], workers=-1)[1]
    a, b = np.concatenate([np.repeat(np.arange(k), near.shape[1]), met]), np.concatenate([near.ravel(), over])
    pair = np.unique(np.sort(np.column_stack([a, b])[a != b], axis=1), axis=0)
    blocked = np.isfinite(walls.first(at[pair[:, 0]], at[pair[:, 1]]))
    if len(OT):
        # (an opening closes the CAD's own rim: its cells cut a round rim's corners, so it is drawn a little past it)
        blocked |= np.isfinite(_Surface(*_past_rim(OX, OT, size)).first(at[pair[:, 0]], at[pair[:, 1]]))
    pair = pair[~blocked]
    long = np.maximum(np.linalg.norm(at[pair[:, 0]] - at[pair[:, 1]], axis=1), 1e-12)
    row_of = np.full(2 * m, -1)
    row_of[lost] = np.arange(k)
    other = row_of[(lost + m) % (2 * m)]
    air, deep = np.ones(k, bool), np.full(k, np.inf)
    while True:
        # A WALL HAS AIR ON ONE SIDE: where the flow reaches one, the other is the solid, and no way goes through it
        its = pair[air[pair[:, 0]] & (air[np.minimum(pair[:, 1], k - 1)] | (pair[:, 1] >= k))]
        its = its[_well_joined(its, k)[its[:, 0]]]
        ways = np.unique(its[its >= k])                                 # (places with cells that one without sees)
        far = np.full(k, np.inf)
        if len(ways):
            long = np.maximum(np.linalg.norm(at[its[:, 0]] - at[its[:, 1]], axis=1), 1e-12)
            g = coo_matrix((long, (its[:, 0], its[:, 1])), shape=(len(nodes), len(nodes))).tocsr()
            far = dijkstra(g, directed=False, indices=ways, min_only=True)[:k]
        first, deep = not np.isfinite(deep).any(), far
        facing = np.where(other >= 0, deep[other], np.inf)
        solid = air & np.isfinite(facing) & (facing < deep)
        if first:
            shut = np.flatnonzero(~np.isfinite(deep) & ~np.isfinite(facing))
        if not solid.any():
            break
        air &= ~solid
    air &= np.isfinite(deep)
    inner, edge = pair[pair[:, 1] < k], np.unique(pair[pair[:, 1] >= k][:, 0])
    mesh_wall = _Surface(X, T)

    def told(its: np.ndarray, reached: bool) -> dict[str, Any]:
        s = lost[its]
        row = _place(scene, P[s], Q[s], own[s], across[its][np.isfinite(across[its])], H[s])
        row["volume_mm3"] = _round(_volume(walls, mesh_wall, P[s] + off * N[s], N[s], own[s], diag, rng))
        if reached:
            row["deep_mm"] = _round(float(deep[its].max()))
            mouth = across[np.intersect1d(edge, its)]
            if np.isfinite(mouth).any():
                row["way_in_mm"] = _round(float(np.median(mouth[np.isfinite(mouth)])))
        return row

    # (where fine cells meet coarse ones the coarse round the corner off; and a way is read in steps as long as the points lie
    # apart)
    least = DEPTH_CELLS * (size.largest(P[lost]) + H[lost] * float(np.sqrt(weight.sum() / m)))
    rows = [told(its, True) for its in _parted(np.flatnonzero(air), inner, deep, H[lost], least) if len(its) >= FEWEST]
    rows.sort(key=lambda r: -r["volume_mm3"])
    closed = []
    if len(shut):
        its = inner[np.isin(inner, shut).all(axis=1)]
        _c, label = connected_components(coo_matrix((np.ones(len(its)), (its[:, 0], its[:, 1])), shape=(k, k)), directed=False)
        groups = [shut[label[shut] == c] for c in np.unique(label[shut])]
        # (closed off: not one line leads out, and it is no corner the wall rounds off)
        groups = [i for i in groups if len(i) >= FEWEST and np.isfinite(across[i]).all() and not np.isin(i, edge).any()
                  and float(np.ptp(P[lost[i]], axis=0).max()) > float(np.median(least[i]))]
        if groups:
            its = np.concatenate(groups)
            airy = np.zeros(k)
            airy[its] = _is_air(walls, Q, lost[its], got, diag, rng)
            closed = [told(i, False) for i in groups if airy[i].mean() > 0.5]
        closed.sort(key=lambda r: -r["volume_mm3"])
    fluid = float(own[got].sum() + own[lost[air]].sum())
    out.update(places=rows[:LISTED], places_found=len(rows), closed_off=closed[:LISTED], closed_off_found=len(closed),
               volume_mm3=_round(sum(r["volume_mm3"] for r in rows)),
               wall_pct=round(100.0 * sum(r["wall_mm2"] for r in rows) / max(fluid, 1e-300), 2),
               seconds=round(time.monotonic() - t0, 1))
    return out


def _round_a_part(mesh, ends: np.ndarray, cad: np.ndarray) -> bool:
    """Whether the flow is round the part: the mesh ends farther out than the part along two axes or more (a part may span its
    tunnel). The openings of a part lie on it."""
    if ((mesh.facts or {}).get("cfd") or {}).get("flow") == "internal" or not len(ends):
        return False
    past = np.ptp(ends, axis=0) - np.ptp(cad, axis=0)
    return int((past > float(np.median(mesh.H))).sum()) >= 2


class _Sizes:
    """The wall's cells at any place: the size half of the wall round it is finer than."""

    def __init__(self, mesh):
        from scipy.spatial import cKDTree
        self.H = np.maximum(np.asarray(mesh.H, float), 1e-12)
        self.near = cKDTree(np.asarray(mesh.C, float))

    def largest(self, places: np.ndarray) -> np.ndarray:
        its = self.near.query(places, k=min(FACES_ROUND, len(self.H)), workers=-1)[1].reshape(len(places), -1)
        return self.H[its].max(axis=1)

    def at(self, places: np.ndarray) -> np.ndarray:
        its = self.near.query(places, k=min(FACES_ROUND, len(self.H)), workers=-1)[1].reshape(len(places), -1)
        h = np.sort(self.H[its], axis=1)
        much = np.cumsum(h ** 2, axis=1)
        return h[np.arange(len(h)), (much < 0.5 * much[:, -1:]).sum(axis=1)]


def _parted(its: np.ndarray, joined: np.ndarray, deep: np.ndarray, cell: np.ndarray, least: np.ndarray) -> list[np.ndarray]:
    """The places apart: what hangs together a cell or more past the last cells is one place (two passages whose corners alone
    lack a little are two), with its rim up to them. One that goes no deeper than `least` is none."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    k = len(deep)
    on = np.zeros(k, bool)
    on[its] = True
    core = on & (deep > cell)
    both = joined[core[joined].all(axis=1)]
    _c, label = connected_components(coo_matrix((np.ones(len(both)), (both[:, 0], both[:, 1])), shape=(k, k)), directed=False)
    rim = joined[on[joined].all(axis=1) & (core[joined].sum(axis=1) == 1)]
    rim = np.where(core[rim[:, :1]], rim, rim[:, ::-1])
    label[~core] = -1
    label[rim[:, 1]] = label[rim[:, 0]]
    return [np.flatnonzero(label == c) for c in np.unique(label[on & (deep > least)])]


def _well_joined(pair: np.ndarray, k: int) -> np.ndarray:
    """Which of the k bare places hang together with others of which LINES or more see a place with cells: one line that slips
    through a wall never opens a space."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    of = pair[pair[:, 1] < k]
    n, label = connected_components(coo_matrix((np.ones(len(of)), (of[:, 0], of[:, 1])), shape=(k, k)), directed=False)
    seen = np.unique(pair[pair[:, 1] >= k][:, 0])
    return (np.bincount(label[seen], minlength=n) >= LINES)[label]


def _is_air(walls: _Surface, Q: np.ndarray, which: np.ndarray, got: np.ndarray, diag: float, rng) -> np.ndarray:
    """Which of these places are of the same kind as the places with cells: outside a solid, or inside a CAD that is the
    fluid itself. By the crossings of ways out of the part, each its own; a CAD of open sheets says nothing: none is."""
    def inside(of: np.ndarray) -> np.ndarray:
        votes = np.zeros(len(of))
        for _ in range(VOTES):
            d = rng.normal(size=(len(of), 3))
            votes += walls.crossings(Q[of], Q[of] + 2.0 * diag * d / np.linalg.norm(d, axis=1)[:, None]) % 2
        return votes > 0.5 * VOTES
    share = float(inside(rng.choice(got, min(400, len(got)), replace=False)).mean())
    if 0.1 < share < 0.9:
        return np.zeros(len(which), bool)
    return inside(which) == (share >= 0.9)


def _volume(walls: _Surface, mesh_wall: _Surface, start: np.ndarray, n: np.ndarray, area: np.ndarray, diag: float,
            rng) -> float:
    """The space in front of these pieces of wall, from the mean length of random ways through it. A way that ends on the mesh's
    own boundary (the mouth) is met from this end only, so it counts twice."""
    total, rounds = 0.0, max(1, int(np.ceil(2000 / len(start))))
    for _ in range(rounds):
        end = start + 2.0 * diag * _directions(n, rng)
        cad, mouth = walls.first(start, end), mesh_wall.first(start, end)
        way = np.minimum(cad, mouth)
        ok = np.isfinite(way)
        total += float((area[ok] * np.where(mouth[ok] < cad[ok], 2.0, 1.0) * way[ok]).sum()) * 2.0 * diag / 4.0
    return total / rounds


def _round(v: float) -> float:
    return float(f"{float(v):.3g}")


def _place(scene, P: np.ndarray, Q: np.ndarray, area: np.ndarray, wide: np.ndarray, h: np.ndarray) -> dict[str, Any]:
    """One place in numbers: a point in its air, its box, how wide, the wall cells beside it, the CAD faces on it."""
    middle = (Q * area[:, None]).sum(axis=0) / area.sum()
    at = Q[int(np.linalg.norm(Q - middle, axis=1).argmin())]
    lo, hi = P.min(axis=0), P.max(axis=0)
    cell = float(np.median(h))
    row: dict[str, Any] = {"at_mm": [round(float(v), 4) for v in at], "all_over_it_mm": _spread(Q, at, float(np.linalg.norm(hi - lo)), wide),
                           "size_mm": [_round(v) for v in hi - lo],
                           "box_mm": [round(float(v), 4) for v in (*lo, *hi)], "wall_mm2": _round(area.sum()),
                           "cell_mm": _round(cell)}
    if len(wide):
        low, mid, high = np.percentile(wide, [10, 50, 90])
        row.update(wide_mm=_round(mid), wide_from_to_mm=[_round(low), _round(high)], cells_across=_round(mid / cell))
    faces = _faces(scene, P, area)
    if faces:
        row["faces"] = faces[:FACES_NAMED]
        if len(faces) > FACES_NAMED:
            row["more_faces"] = len(faces) - FACES_NAMED
    return row


def _spread(Q: np.ndarray, first: np.ndarray, long: float, wide: np.ndarray) -> list[list[float]]:
    """Points of its air all over a place, the farthest from the ones before each time, as many as it is wider than long."""
    many = int(min(SPREAD, max(1, round(long / float(np.median(wide)))))) if len(wide) else 1
    points, far = [first], np.linalg.norm(Q - first, axis=1)
    while len(points) < many:
        points.append(Q[int(far.argmax())])
        far = np.minimum(far, np.linalg.norm(Q - points[-1], axis=1))
    return [[round(float(v), 3) for v in p] for p in points]


def _faces(scene, P: np.ndarray, area: np.ndarray) -> list[str]:
    """The CAD faces these places lie on, the one with most of them first."""
    from meshpipeline.cad.nearest_triangle import nearest
    X, T, F = (np.asarray(getattr(scene, k, [])) for k in ("X", "T", "F"))
    if not len(T) or len(F) != len(T):
        return []
    tag = F[nearest(P, X[T].astype(float))[1]]
    its = np.unique(tag)
    much = [float(area[tag == t].sum()) for t in its]
    return [f"F{int(its[i])}" for i in np.argsort(much)[::-1]]


def words(row: dict[str, Any]) -> str:
    """One place as it is said: how wide, how big."""
    size = " x ".join(f"{v:g}" for v in row["size_mm"])
    wide = f"about {row['wide_mm']:g} mm wide, " if row.get("wide_mm") else ""
    return f"{wide}{size} mm over all"


def misses(facts: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A finished mesh's places without cells as lines of its misses (whatever took the air away, the mesher or our own code)."""
    got = facts.get(KEY) or {}
    what = "air the flow can reach got no cells, in mm3"
    out = [{"what": f"{what} ({words(v)})", "measured": v["volume_mm3"], "floor": 0, "op": "<=", "under_floor": 0,
            "where": {"at_mm": v["at_mm"], "touches": v.get("faces") or []}} for v in got.get("places") or []]
    more = int(got.get("places_found") or 0) - len(out)
    if more > 0:
        rest = _round(max(0.0, float(got["volume_mm3"]) - sum(m["measured"] for m in out)))
        out.append({"what": f"{what} ({more} more places, smaller)", "measured": rest, "floor": 0, "op": "<=", "under_floor": 0,
                    "where": {}})
    return out


def keep(facts_path: str | Path, got: dict[str, Any]) -> None:
    """The measure written into the build's mesh_facts.json, so every later read of the build has it."""
    p = Path(facts_path)
    facts = json.loads(p.read_text(encoding="utf-8"))
    facts[KEY] = got
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(facts, default=float), encoding="utf-8")
    tmp.replace(p)


def brief(got: dict[str, Any] | None) -> dict[str, Any] | None:
    """The measure as a build's numbers carry it; None when all the air has cells and none is closed off."""
    if got and got.get("not_measured"):
        return {"not_measured": f"whether all the air the flow can reach got cells: {got['not_measured']}"}
    if not got or not (got.get("places") or got.get("closed_off")):
        return None
    drop = {"against", "points_on_the_cad", "seconds"}
    return {**{k: v for k, v in got.items() if k not in drop},
            "meaning": "places: air of the CAD the flow can reach that has no cells (wide_mm: from wall to wall; way_in_mm: how "
                       "wide it is where the cells end; deep_mm: from the last cells to its end). closed_off: air inside the "
                       "part no way leads to, so it has no cells"}


__all__ = ["DEPTH_CELLS", "KEY", "brief", "keep", "measure", "misses", "words"]
