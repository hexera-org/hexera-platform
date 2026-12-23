# Responsibility: what a surface of triangles needs kept when it is meshed again, measured on it: the size wanted at every
#   point, how far each face may be stood off, which folds are edges, and whether a feature was lost.
# Boundaries: numpy and scipy only, no gmsh, no file; every length comes from the surface or from the sizes asked, never
#   from the part's overall size, so a small hole counts the same on a 10 mm part and on a 10 m one.
# Collaborates with: engineer/surface_remesh and engineer/kernel_surface (the callers), cad/alpha_wrap/remesh (the turn
#   between triangles read over their neighbours).
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

#: the size wanted at points lying on faces: (points (n, 3), the face of each) -> mm
Sizes = Callable[[np.ndarray, np.ndarray], np.ndarray]


@dataclass(frozen=True)
class NamedSizes:
    """Sizes, and the faces someone sized by name: those are that size, however round they are."""
    at: Sizes
    faces: frozenset[int]

    def __call__(self, points: np.ndarray, faces: np.ndarray) -> np.ndarray:
        return self.at(points, faces)


#: a place is lost when the new surface is farther from it than this many times the distance it may stand off
LOST = 2.0
#: ... or than this share of the wall there
LOST_WALL = 0.5
#: two skins that each move by this share of the wall between them keep apart
WALL_SHARE = 0.1
#: a face is held as closely as its finest part needs, a few pinched triangles (this share of its area) aside
FINEST_SHARE = 0.05
#: what a face shows is lost by the wall half its area has: a face that runs out to nothing has a thin edge, not a thin
#: wall (22 Dec: a dome whose edge tapers to zero). Where two skins met, they are held by the thinnest there is between them
WALL_OF = 0.5
#: no element is made shorter than this share of the finest one the part or the sizes need
SHORTEST = 0.1
#: a face is held closer, where a try went wrong on it, until its elements are this many times as many
CLOSEST = 10.0
#: lengths below this share of the surface's size are rounding: a triangle no higher has no direction to turn from
RESOLUTION = float(np.finfo(np.float32).eps)
#: a fold is an edge when it turns at least this many times more than the facets of the round faces do
APART = 2.0


def sag(points_per_circle: float) -> float:
    """How far a circle stands off the edges of a mesh with so many points round it, as a share of such an edge."""
    return 0.5 * math.tan(math.pi / (2.0 * max(points_per_circle, 3.0)))


def folds(xyz: np.ndarray, tri: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(pairs of triangles that share an edge, the turn between them in radians, how far apart they stand across it, the
    edge's length)."""
    e = np.stack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]], axis=1).reshape(-1, 2)
    e = np.sort(e, axis=1)
    order = np.lexsort((e[:, 1], e[:, 0]))
    same = np.flatnonzero((e[order[1:]] == e[order[:-1]]).all(axis=1))
    a, b = order[same], order[same + 1]
    pair = np.column_stack([a // 3, b // 3])
    p = xyz[tri]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    twice = np.linalg.norm(n, axis=1)
    n = n / np.maximum(twice, 1e-300)[:, None]
    turn = np.arccos(np.clip(np.einsum("ij,ij->i", n[pair[:, 0]], n[pair[:, 1]]), -1.0, 1.0))
    long = np.linalg.norm(xyz[e[a, 0]] - xyz[e[a, 1]], axis=1)
    across = 0.5 * (twice[pair[:, 0]] + twice[pair[:, 1]]) / np.maximum(long, 1e-300)
    return pair, turn, across, long


def edge_folds(turn: np.ndarray, long: np.ndarray, points_per_circle: float) -> tuple[float, ...]:
    """The turn (degrees) past which a fold of THIS surface is an edge, best first. The facets of its round faces turn a
    little, its edges a lot: the line is drawn in the widest gap between the two. Where there is no such gap (a scan) an
    edge is what turns more than two elements of a circle do."""
    circle = 360.0 / max(points_per_circle, 3.0)
    deg = np.degrees(turn)
    real = deg > 1.0
    if not real.any():
        return (circle,)
    bins = np.floor(np.log(deg[real]) / 0.05).astype(int)
    held = np.bincount(bins, weights=long[real])
    there = np.flatnonzero(held > 1e-3 * held.sum())
    low, high = np.exp(0.05 * (there[:-1] + 1)), np.exp(0.05 * there[1:])
    ok = (high >= circle) & (high >= APART * low)
    if not ok.any():
        return (circle,)
    k = int(np.argmax(np.where(ok, high / low, 0.0)))
    found = float(np.sqrt(low[k] * high[k]))
    return (found,) if abs(found - circle) < 1.0 else (found, circle)


def _patches(n: int, pair: np.ndarray, joined: np.ndarray) -> np.ndarray:
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    k = pair[joined]
    return connected_components(coo_matrix((np.ones(len(k)), (k[:, 0], k[:, 1])), shape=(n, n)), directed=False)[1]


def _least(values: np.ndarray, weight: np.ndarray, group: np.ndarray, share: float) -> np.ndarray:
    """Per group (0..k-1) the value that `share` of its weight lies under."""
    k = int(group.max()) + 1
    out = np.full(k, np.inf)
    order = np.lexsort((values, group))
    g, v, w = group[order], values[order], weight[order]
    start = np.flatnonzero(np.concatenate([[True], g[1:] != g[:-1]]))
    total = np.add.reduceat(w, start)
    run = np.cumsum(w) - np.repeat(np.cumsum(w)[start] - w[start], np.diff(np.append(start, len(g))))
    past = run >= share * np.repeat(total, np.diff(np.append(start, len(g))))
    first = np.flatnonzero(past)
    gg, at = np.unique(g[first], return_index=True)
    out[gg] = v[first[at]]
    return out


class Detail:
    """What a surface needs kept. `size` per point (mm); `off` {face: how far the new surface may stand off it, mm};
    `folds` the turns past which a fold is an edge, best first; `lost_at` per triangle, how far the new surface may be
    from it before what it shows counts as lost; `wall` {face: how closely a skin next to another is held when they meet};
    `least` the shortest edge; `closest` {face: how closely it is ever held}: on a round face the elements grow shorter
    with the distance, and this makes them CLOSEST times as many; a flat one costs nothing at any."""

    def __init__(self, xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, sizes: Sizes, *, points_per_circle: float,
                 walls: np.ndarray | None = None, whole: tuple[Detail, np.ndarray] | None = None) -> None:
        """`walls`: how thick the part is at each triangle (mm). `whole`: this surface is another's, its triangles cut
        smaller - that one's Detail and the triangle each was cut from: how round a face is is read on the triangles as
        they came (cut, a facet is flat and its fold turns all at once, which reads as far too tight a curve)."""
        corner = np.asarray(sizes(xyz[tri].reshape(-1, 3), np.repeat(face, 3)), dtype=float)
        self.size = np.full(len(xyz), np.inf)
        np.minimum.at(self.size, tri.ravel(), corner)
        self.size[~np.isfinite(self.size)] = float(corner.max())
        here = corner.reshape(-1, 3).min(axis=1)                    # the size wanted at each triangle
        p = xyz[tri]
        area = np.maximum(0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1), 1e-300)
        if whole is None:
            self.folds, self.patch, self.radius, self.extent = _shape(xyz, tri, face, here, area, points_per_circle)
            self.walls = None if walls is None else np.where(np.isfinite(walls) & (walls > 0), walls, np.inf)
        else:
            was, of = whole
            self.folds, self.patch, self.radius, self.extent = was.folds, was.patch[of], was.radius[of], was.extent[of]
            self.walls = None if was.walls is None else was.walls[of]
        named = np.isin(face, list(sizes.faces)) if isinstance(sizes, NamedSizes) else np.zeros(len(tri), dtype=bool)
        round_ = np.where(named, np.inf, 2.0 * math.pi * self.radius / points_per_circle)
        natural = np.maximum(np.minimum(np.minimum(round_, here), self.extent),
                             RESOLUTION * _across(xyz, tri))
        self.area, self.natural = area, natural
        held = sag(points_per_circle) * natural
        self.finest = float(min(natural.min(), self.size.min()))
        self.least = SHORTEST * self.finest
        self.lost_at = LOST * held
        names, on = np.unique(face, return_inverse=True)
        on = np.asarray(on).ravel()
        self.off = dict(zip(names.tolist(), _least(held, area, on, FINEST_SHARE).tolist(), strict=True))
        # (an edge h of a circle of radius R stands h * h / 8R off it)
        self.closest = dict(zip(names.tolist(), _least(natural ** 2 / (8.0 * CLOSEST * np.maximum(self.radius, 1e-300)), area,
                                                       on, WALL_OF).tolist(), strict=True))
        self.wall = dict.fromkeys(names.tolist(), math.inf)
        if self.walls is not None:
            wall = _least(self.walls, area, on, WALL_OF)
            self.lost_at = np.minimum(self.lost_at, np.maximum(LOST_WALL * wall[on], sag(points_per_circle) * self.least))
            self.wall = dict(zip(names.tolist(), (WALL_SHARE * _least(self.walls, area, on, FINEST_SHARE)).tolist(),
                                 strict=True))


def _across(xyz: np.ndarray, tri: np.ndarray) -> float:
    return float(np.linalg.norm(np.ptp(xyz[np.unique(tri)], axis=0)))


def _shape(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, here: np.ndarray, area: np.ndarray,
           points_per_circle: float) -> tuple[tuple[float, ...], np.ndarray, np.ndarray, np.ndarray]:
    """(the folds that are edges, the patch between them each triangle lies on, its radius, how far across it is)."""
    from meshpipeline.cad.alpha_wrap import remesh as MMG

    pair, turn, across, long = folds(xyz, tri)
    edges = edge_folds(turn, long, points_per_circle)
    smooth = (turn < math.radians(edges[0])) & (face[pair[:, 0]] == face[pair[:, 1]])
    patch = _patches(len(tri), pair, smooth)
    k = int(patch.max()) + 1
    p = xyz[tri]
    lo, hi = np.full((k, 3), np.inf), np.full((k, 3), -np.inf)
    np.minimum.at(lo, patch, p.min(axis=1))
    np.maximum.at(hi, patch, p.max(axis=1))
    extent = np.linalg.norm(hi - lo, axis=1)[patch]
    # how round it is: on a patch no larger than its elements from facet to facet, on a larger one read over the
    # neighbours (a scan's own bumps are not its shape)
    high = 2.0 * area / np.maximum(np.linalg.norm(p - p[:, [1, 2, 0]], axis=2).max(axis=1), 1e-300)
    s = np.flatnonzero(smooth & (turn > 1e-3) & (high[pair].min(axis=1) > RESOLUTION * _across(xyz, tri)))
    even, dist, _rings = MMG.smoothed_turn(xyz, tri, pair, turn, area, scale=0.5 * float(np.median(here)))
    big = extent[pair[:, 0]] > 2.0 * here[pair[:, 0]]
    if dist is not None:
        big &= np.asarray(dist) > 0                 # (none where it had no neighbours to read it over)
        turn, across = np.where(big, even, turn), np.where(big, dist, across)
    r = across[s] / np.maximum(turn[s], 1e-6)
    radius = np.full(len(tri), np.inf)
    np.minimum.at(radius, pair[s, 0], r)
    np.minimum.at(radius, pair[s, 1], r)
    return edges, patch, _least(radius, area, patch, FINEST_SHARE)[patch], extent


def beyond(points: np.ndarray, limit: np.ndarray, xyz: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """Which of the points stand farther than their own `limit` from every triangle."""
    from scipy.spatial import cKDTree

    p = xyz[tri]
    c = p.mean(axis=1)
    r = np.linalg.norm(p - c[:, None], axis=2).max(axis=1)
    far = np.ones(len(points), dtype=bool)
    kind = np.floor(np.log2(np.maximum(r, 1e-300))).astype(int)
    for k in np.unique(kind)[::-1]:
        mine = np.flatnonzero(kind == k)
        todo = np.flatnonzero(far)
        if not len(todo):
            break
        tree = cKDTree(c[mine])
        for some in np.array_split(todo, max(1, len(todo) // 20_000)):
            hits = tree.query_ball_point(points[some], limit[some] + r[mine].max())
            n = np.fromiter((len(h) for h in hits), dtype=np.int64, count=len(hits))
            if not n.sum():
                continue
            q = np.repeat(some, n)
            t = mine[np.concatenate([np.asarray(h, dtype=np.int64) for h in hits if len(h)])]
            near = _apart(points[q], p[t]) <= limit[q]
            far[q[near]] = False
    return far


def _apart(q: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Each point's distance to its own triangle."""
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    size = np.linalg.norm(n, axis=1)
    n = n / np.maximum(size, 1e-300)[:, None]
    inside, out = size > 0, np.full(len(q), np.inf)
    for k in range(3):
        a, e = t[:, k], t[:, (k + 1) % 3] - t[:, k]
        inside &= np.einsum("ij,ij->i", np.cross(e, q - a), n) >= 0
        s = np.clip(np.einsum("ij,ij->i", q - a, e) / np.maximum(np.einsum("ij,ij->i", e, e), 1e-300), 0, 1)
        out = np.minimum(out, np.linalg.norm(q - a - s[:, None] * e, axis=1))
    return np.where(inside, np.abs(np.einsum("ij,ij->i", q - t[:, 0], n)), out)


def lost(xyz: np.ndarray, tri: np.ndarray, detail: Detail, p: np.ndarray, t: np.ndarray) -> np.ndarray:
    """The triangles of (xyz, tri) whose feature the surface (p, t) no longer shows. A place is gone when a corner or the
    middle of its triangle is farther than `lost_at`; a feature is a patch between edges, and it is lost when more than
    FINEST_SHARE of it is gone - a hair off the thin end of a face that runs out to nothing is no feature lost (22 Dec) -
    or when any of it is a whole element away."""
    corner = np.full(len(xyz), -np.inf)
    np.maximum.at(corner, tri.ravel(), np.repeat(detail.lost_at, 3))       # (a corner is held as its loosest triangle asks)
    used = np.unique(tri)
    gone = np.zeros(len(xyz), dtype=bool)
    gone[used] = beyond(xyz[used], corner[used], p, t)
    mid = xyz[tri].mean(axis=1)
    bad = np.flatnonzero(gone[tri].all(axis=1) | beyond(mid, detail.lost_at, p, t))
    if not len(bad):
        return bad
    n = int(detail.patch.max()) + 1
    share = np.bincount(detail.patch[bad], detail.area[bad], n) / np.bincount(detail.patch, detail.area, n).clip(1e-300)
    away = beyond(mid[bad], np.maximum(detail.natural[bad], detail.lost_at[bad]), p, t)
    return bad[(share[detail.patch[bad]] > FINEST_SHARE) | away]
