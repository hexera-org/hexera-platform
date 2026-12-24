# Responsibility: A surface mesh that passes through itself is mended before the volume is filled: the triangles that
#   cross are found, the surface is meshed again with a finer size at those spots only, a bounded number of times.
# Boundaries: runs inside a gmsh child, between the surface and the volume mesh. It never changes the CAD: it only sizes.
#   A surface with no crossing is left exactly as it was made.
# Collaborates with: cad/crossings (the search), engineer/routes/gmsh_fea (the volume step), which says the words.
"""Why: every volume mesher needs a surface that does not cross itself. gmsh meshes each face on its own, so where two
faces run closer together than a facet's own chord error (a thin wall round a bend, a shaft in its bore, a blade root)
the facets of one pass through the other. HXT then ends in "HXT 3D mesh failed" and Delaunay in "PLC Error: A segment
and a facet intersect", whatever 3D algorithm is picked: the volume is never the cause (mesh hunt, 21 Dec: the largest
class of real FEA failures). The chord error falls with the square of the size, so a few halvings at the spot clear it.
Faces that cross in the CAD itself keep crossing at any size: that is said, with the faces and the place."""
from __future__ import annotations

from contextlib import suppress
from typing import Any

import numpy as np

from meshpipeline.engineer.gmsh_sizes import use
from meshpipeline.engines.gmsh import as_one

#: the most times the surface is meshed again. Each round halves the size at the spots, so the chord error there falls
#: 4x a round: 5 rounds is 1000x, past any gap a mesh of the part could resolve
MAX_ROUNDS = 5
#: the size asked at a crossing, as a share of the longest edge of the triangles that cross there
SHRINK = 0.5
#: the model attribute the route leaves its own growth in (a ratio from one cell to the next)
GROWTH_ATTRIBUTE = "Build growth"
#: a spot's finer size is never asked under this share of the part's diagonal: two faces that still cross there cross
#: in the CAD (or touch), and a finer mesh only costs
FLOOR_SHARE = 1e-5
#: two triangles across a shared edge lie on each other under this angle: gmsh's own bar
#: (Mesh.AngleToleranceFacetOverlap, 0.1 degree), past which its volume meshers refuse the surface
FLAT_RAD = float(np.radians(0.1))
#: the most balls of finer size asked at once (every size the mesher asks for reads all of them)
MAX_BALLS = 300
#: a round is not made when it would bring the surface past this many times the triangles it began with (mesh hunt, 21 Dec:
#: every mend that worked asked for under 4.8 times; assemblies whose parts cross in the CAD went from 30 thousand nodes to
#: 1.8 million, one would have needed 474 million triangles, and the surface mesher ran out the clock) ...
MAX_TIMES = 5.0
#: ... and this many triangles are always allowed: a part meshed coarsely costs little to refine (a hose in its fitting,
#: walls 0.1 mm thick: 16,000 triangles, 2,121 crossings, needed 91,000; the assemblies above wanted over a million)
FREE_TRIANGLES = 150_000
#: a facet's sag over a curved wall is kept under this share of the wall's own thickness (two skins facet against each
#: other, so half would just touch)
SAG_SHARE = 0.4
#: places looked at per pair of faces for the thickness between them
WALL_PLACES = 12
#: the most triangles round one edge looked at (a sheet edge shared by many bodies has a few)
MAX_ROUND_EDGE = 12


#: a body whose skin was cut and closed again keeps its volume to this share
VOLUME_SHARE = 0.01


def surface(gmsh) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points, triangles, the face each triangle lies on) of the linear surface mesh, nodes shared as gmsh shares
    them."""
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    X = np.asarray(xyz, dtype=float).reshape(-1, 3)
    idx = np.full(int(tags.max()) + 1 if len(tags) else 1, -1, dtype=np.int64)
    idx[np.asarray(tags, dtype=np.int64)] = np.arange(len(tags))
    tris, own = [], []
    for _d, s in gmsh.model.getEntities(2):
        up, _down = gmsh.model.getAdjacencies(2, s)
        if not len(up):
            continue                     # a face that bounds no volume is not in the volume mesher's way
        for et, _e, nodes in zip(*gmsh.model.mesh.getElements(2, s), strict=True):
            if int(et) != 2:
                continue
            t = idx[np.asarray(nodes, dtype=np.int64).reshape(-1, 3)]
            tris.append(t)
            own.append(np.full(len(t), s, dtype=np.int64))
    if not tris:
        return X, np.zeros((0, 3), dtype=np.int64), np.zeros(0, dtype=np.int64)
    return X, np.vstack(tris), np.concatenate(own)


def folded(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """(n, 2) triangles that share an edge and lie on each other: the angle between them round that edge is under
    FLAT_RAD. Two faces that meet at a shallow angle do it: near the edge both make the very same triangle of its
    nodes, and the wedge between them holds nothing."""
    m = len(T)
    e = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    apex = np.concatenate([T[:, 2], T[:, 0], T[:, 1]])
    tri = np.tile(np.arange(m), 3)
    e = np.sort(e, axis=1)
    order = np.lexsort((e[:, 1], e[:, 0]))
    e, apex, tri = e[order], apex[order], tri[order]
    a = X[e[:, 0]]
    u = X[e[:, 1]] - a
    u /= np.maximum(np.linalg.norm(u, axis=1), 1e-300)[:, None]
    w = X[apex] - a
    w -= np.einsum("ij,ij->i", w, u)[:, None] * u
    w /= np.maximum(np.linalg.norm(w, axis=1), 1e-300)[:, None]
    out = []
    for k in range(1, MAX_ROUND_EDGE):
        same = np.flatnonzero((e[k:] == e[:-k]).all(axis=1)) if len(e) > k else np.zeros(0, dtype=np.int64)
        if not len(same):
            break
        # (the sine by the difference of unit vectors: a cosine near 1 cannot tell a thousandth of a radian)
        flat = np.linalg.norm(w[same] - w[same + k], axis=1) < FLAT_RAD
        out.append(np.column_stack([tri[same[flat]], tri[same[flat] + k]]))
    return np.unique(np.sort(np.vstack(out), axis=1), axis=0) if out else np.zeros((0, 2), dtype=np.int64)


def through_a_corner(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """(n, 2) triangles that share exactly one corner and pass through each other: the far edge of one pierces the
    other (cad/crossings leaves out every pair that shares a corner)."""
    m = len(T)
    v = T.ravel()
    tri = np.repeat(np.arange(m), 3)
    order = np.argsort(v, kind="stable")
    v, tri = v[order], tri[order]
    found = []
    k = 1
    while k < len(v):
        same = np.flatnonzero(v[k:] == v[:-k])
        if not len(same):
            break
        i, j, at = tri[same], tri[same + k], v[same]
        one = (T[i][:, :, None] == T[j][:, None, :]).sum(axis=(1, 2)) == 1
        i, j, at = i[one], j[one], at[one]
        for a, b in ((i, j), (j, i)):
            found.append(np.column_stack([a, b])[_pierces(X, T, a, b, at)])
        k += 1
    return np.unique(np.sort(np.vstack(found), axis=1), axis=0) if found else np.zeros((0, 2), dtype=np.int64)


def _pierces(X: np.ndarray, T: np.ndarray, a: np.ndarray, b: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Whether the edge of triangle a facing the corner `at` goes through the inside of triangle b."""
    ta, tb = T[a], T[b]
    far = ta[ta != at[:, None]].reshape(-1, 2)
    p, q = X[far[:, 0]], X[far[:, 1]]
    o, r, s = X[tb[:, 0]], X[tb[:, 1]] - X[tb[:, 0]], X[tb[:, 2]] - X[tb[:, 0]]
    d = q - p
    h = np.cross(d, s)
    det = np.einsum("ij,ij->i", r, h)
    size = np.linalg.norm(d, axis=1) * np.linalg.norm(r, axis=1) * np.linalg.norm(s, axis=1)
    ok = np.abs(det) > 1e-9 * np.maximum(size, 1e-300)
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    f = p - o
    g = np.cross(f, r)
    uu = np.einsum("ij,ij->i", f, h) * inv
    vv = np.einsum("ij,ij->i", d, g) * inv
    tt = np.einsum("ij,ij->i", s, g) * inv
    e = 1e-9
    return ok & (uu > e) & (vv > e) & (uu + vv < 1 - e) & (tt > e) & (tt < 1 - e)


def _meshed_together(gmsh, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Whether the volumes of faces a[i] and b[i] are filled in the same step (gmsh_prep.mesh_groups). Bodies filled on
    their own never see each other's faces: two that overlap in the CAD cross at any size, and it harms nothing."""
    from meshpipeline.engineer.gmsh_prep import mesh_groups

    groups = mesh_groups(gmsh)
    if len(groups) < 2:
        return np.ones(len(a), dtype=bool)
    of = {v: i for i, g in enumerate(groups) for v in g}
    face = {int(s): {of.get(int(v)) for v in gmsh.model.getAdjacencies(2, int(s))[0]} for s in np.unique([a, b])}
    return np.array([bool(face[int(x)] & face[int(y)]) for x, y in zip(a, b, strict=True)], dtype=bool)


def find(gmsh, leave: frozenset[tuple[int, int]] = frozenset()) -> dict[str, Any]:
    """The crossings of the surface mesh now that a volume step meets: {"count", "at" (n, 3) the middle of each crossing
    triangle, "edge" (n,) its longest edge, "pairs": {(face, face): [count, a place]}, "between": how many are between
    faces of two different bodies, and per crossing "rows" its two faces, "mid" a place, "long" its longest edge}.
    Crossing: triangles that pass through each other, or lie on each other across an
    edge they share. `leave`: pairs of faces not looked at."""
    from meshpipeline.cad.crossings import find_crossings

    X, T, own = surface(gmsh)
    pairs_ = np.unique(np.vstack([find_crossings(X, T).pairs, folded(X, T), through_a_corner(X, T)]), axis=0) \
        if len(T) else np.zeros((0, 2), dtype=np.int64)
    if len(pairs_):
        pairs_ = pairs_[_meshed_together(gmsh, own[pairs_[:, 0]], own[pairs_[:, 1]])]
    if len(pairs_) and leave:
        on = np.sort(own[pairs_], axis=1)
        pairs_ = pairs_[[(a, b) not in leave for a, b in on.tolist()]]
    if not len(pairs_):
        return {"count": 0, "at": np.zeros((0, 3)), "edge": np.zeros(0), "pairs": {}, "between": 0,
                "rows": np.zeros((0, 2), dtype=np.int64), "mid": np.zeros((0, 3)), "long": np.zeros(0)}
    hit = np.unique(pairs_)
    P = X[T[hit]]
    edge = np.max(np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2), axis=1)
    at = P.mean(axis=1)
    i, j = np.searchsorted(hit, pairs_[:, 0]), np.searchsorted(hit, pairs_[:, 1])
    pairs: dict[tuple[int, int], list[Any]] = {}
    for a, b in pairs_:
        key = (int(min(own[a], own[b])), int(max(own[a], own[b])))
        row = pairs.setdefault(key, [0, X[T[a]].mean(axis=0)])
        row[0] += 1
    of = {s: set(gmsh.model.getAdjacencies(2, s)[0].tolist()) for key in pairs for s in key}
    between = sum(row[0] for (a, b), row in pairs.items() if not of[a] & of[b])
    return {"count": len(pairs_), "at": at, "edge": edge, "pairs": pairs, "between": between,
            "rows": np.sort(own[pairs_], axis=1), "mid": at[i], "long": np.maximum(edge[i], edge[j])}


def drop_twins(gmsh, tips: bool = True) -> int:
    """Triangles made twice, by two faces that meet at a shallow angle (or by one face folded on its own edge), taken
    out in pairs: the two lie on each other node for node, so the wedge between them holds no volume and the skin
    closes without them. Only where both faces bound the same volumes and every edge stays shared by an even number of
    triangles; undone pairs stay for the finer size. tips=False leaves the pairs one face makes with itself: that is a
    sharp tip meshed flat, and taking it out cuts the tip off (a missile lost the last 10 mm of its nose). Returns how
    many pairs were taken out."""
    rows: dict[tuple[int, int, int], list[tuple[int, int, tuple[int, ...]]]] = {}
    edges: dict[tuple[int, int], int] = {}
    for _d, s in gmsh.model.getEntities(2):
        up = tuple(sorted(int(v) for v in gmsh.model.getAdjacencies(2, s)[0]))
        if not up:
            continue
        for et, els, nodes in zip(*gmsh.model.mesh.getElements(2, s), strict=True):
            if int(et) != 2:
                continue
            for e, t in zip(els, np.sort(np.asarray(nodes, dtype=np.int64).reshape(-1, 3), axis=1).tolist(),
                            strict=True):
                rows.setdefault(tuple(t), []).append((s, int(e), up))
                for k in ((t[0], t[1]), (t[1], t[2]), (t[0], t[2])):
                    edges[k] = edges.get(k, 0) + 1
    out: dict[int, list[int]] = {}
    n = 0
    for t, on in rows.items():
        if len(on) != 2 or on[0][2] != on[1][2]:
            continue
        if any(edges[k] % 2 for k in ((t[0], t[1]), (t[1], t[2]), (t[0], t[2]))):
            continue
        if not tips and on[0][0] == on[1][0]:
            continue
        n += 1
        for k in ((t[0], t[1]), (t[1], t[2]), (t[0], t[2])):
            edges[k] -= 2
        for s, e, _up in on:
            out.setdefault(s, []).append(e)
    for s, els in out.items():
        gmsh.model.mesh.removeElements(2, s, els)
    if n:
        _drop_bare_segments(gmsh, edges)
    return n


def _drop_bare_segments(gmsh, edges: dict[tuple[int, int], int], curves: set[int] | None = None) -> None:
    """A curve's segments that lost both their triangles go too: a segment with no triangle is still a line the volume
    mesher has to put in, through tets that have no reason to hold it. `edges`: how many triangles each edge has, of
    every edge that had one; with `curves`, of those still there, and only these curves are looked at."""
    gone = -1 if curves is None else 0
    for _d, c in gmsh.model.getEntities(1):
        if curves is not None and c not in curves:
            continue
        for et, els, nodes in zip(*gmsh.model.mesh.getElements(1, c), strict=True):
            if int(et) != 1:
                continue
            ends = np.sort(np.asarray(nodes, dtype=np.int64).reshape(-1, 2), axis=1).tolist()
            bare = [int(e) for e, k in zip(els, ends, strict=True) if edges.get(tuple(k), gone) == 0]
            if bare:
                gmsh.model.mesh.removeElements(1, c, bare)


def drop_bare(gmsh) -> tuple[int, float, list[int]]:
    """After the fill: the triangles of a solid's faces that no element of it stands behind, taken out - how many, their
    area and the faces they were on. A film thinner than the elements is cut off where its two sides get the same nodes
    (drop_twins), and the mesher leaves what is left of it empty; its triangles would stand in every file as a surface
    with nothing under it, and be read as the part being there. So would those of a part that came out empty."""
    from meshpipeline.engines.cad_shape import FACES

    most = int(gmsh.model.mesh.getMaxNodeTag()) + 1
    skin = np.zeros(most, dtype=bool)
    on: list[tuple[int, np.ndarray, np.ndarray]] = []
    for _d, s in gmsh.model.getEntities(2):
        if not len(gmsh.model.getAdjacencies(2, s)[0]):
            continue            # (a sheet of its own, no solid's face)
        for et, els, nodes in zip(*gmsh.model.mesh.getElements(2, s), strict=True):
            if int(et) in (2, 3):
                on.append((s, np.asarray(els), np.asarray(nodes, dtype=np.int64).reshape(-1, int(et) + 1)))
                skin[on[-1][2]] = True
    if not on:
        return 0, 0.0, []

    def key(f: np.ndarray) -> np.ndarray:
        f = np.sort(f, axis=1).astype(np.uint64)
        k = np.zeros(len(f), np.uint64)
        for c in range(f.shape[1]):
            k = (k ^ f[:, c]) * np.uint64(0x9E3779B97F4A7C15)
            k ^= k >> np.uint64(29)
        return k
    behind = []
    for et in gmsh.model.mesh.getElementTypes(3):
        _n, _d, _o, many, _l, corners = gmsh.model.mesh.getElementProperties(int(et))
        conn = np.asarray(gmsh.model.mesh.getElementsByType(int(et))[1], dtype=np.int64).reshape(-1, many)[:, :corners]
        for face in FACES.get(corners, ()):
            on_it = [c for c in face if c >= 0]
            hit = np.logical_and.reduce([skin[conn[:, c]] for c in on_it])
            behind.append(key(conn[hit][:, on_it]))
    has = np.unique(np.concatenate(behind)) if behind else np.zeros(0, np.uint64)
    if not len(has):
        return 0, 0.0, []       # (nothing filled: that is another fault, told where it is)
    n, area, faces = 0, 0.0, []
    for s, els, conn in on:
        bare = ~np.isin(key(conn), has)
        if not bare.any():
            continue
        P = np.asarray([gmsh.model.mesh.getNode(int(t))[0] for t in conn[bare].ravel()]).reshape(-1, conn.shape[1], 3)
        area += sum(float(_area(P[:, [0, k, k + 1]]).sum()) for k in range(1, conn.shape[1] - 1))
        gmsh.model.mesh.removeElements(2, s, els[bare].tolist())
        n += int(bare.sum())
        faces.append(int(s))
    if n:
        curves = {abs(int(c)) for s in faces for _d, c in gmsh.model.getBoundary([(2, s)], oriented=False)}
        left: dict[tuple[int, int], int] = {}
        for s in {int(f) for c in curves for f in gmsh.model.getAdjacencies(1, c)[0]}:
            for et, _e, nodes in zip(*gmsh.model.mesh.getElements(2, s), strict=True):
                if int(et) in (2, 3):
                    c = np.asarray(nodes, dtype=np.int64).reshape(-1, int(et) + 1)
                    sides = np.vstack([c[:, [k, (k + 1) % c.shape[1]]] for k in range(c.shape[1])])
                    left.update(((a, b), 1) for a, b in np.sort(sides, axis=1).tolist())
        _drop_bare_segments(gmsh, left, curves)
    return n, area, faces


class Walls:
    """The sizes asked of whole faces: two curved faces a wall apart (a pipe's inside and outside) cross all along when
    their facets sag more than the wall is thick, so refining where they happen to cross only moves the crossing on.
    The size that holds the wall follows from its thickness and its curvature."""

    def __init__(self, floor: float) -> None:
        self.floor = floor
        self.size: dict[int, float] = {}

    def add(self, gmsh, got: dict[str, Any]) -> np.ndarray:
        """Which crossings (of got["rows"]) are between two such faces, whose sizes are now asked. A pair already sized
        is not such a pair any more: it is for the spots."""
        rows = got["rows"]
        mine = np.zeros(len(rows), dtype=bool)
        asked: dict[int, float] = {}
        for a, b in np.unique(rows, axis=0).tolist():
            on = np.flatnonzero((rows[:, 0] == a) & (rows[:, 1] == b))
            if a == b or (a in self.size and b in self.size) or _meet(gmsh, a, b):
                continue
            size = _wall_size(gmsh, a, b, got["mid"][on[np.linspace(0, len(on) - 1, min(len(on), WALL_PLACES)).astype(int)]],
                              self.floor)
            if size is None or size > 0.9 * float(np.median(got["long"][on])):
                continue
            mine[on] = True
            for f in (a, b):
                asked[f] = min(size, asked.get(f, np.inf))
        for f, h in asked.items():
            self.size[f] = min(h, self.size.get(f, np.inf))
        return mine

    def fields(self, gmsh, factor: float, far: float) -> list[int]:
        out = []
        for h in sorted(set(self.size.values())):
            i = gmsh.model.mesh.field.add("Constant")
            gmsh.model.mesh.field.setNumbers(i, "SurfacesList", [f for f, x in self.size.items() if x == h])
            gmsh.model.mesh.field.setNumber(i, "VIn", h / factor)
            gmsh.model.mesh.field.setNumber(i, "VOut", far)
            out.append(i)
        return out


def _meet(gmsh, a: int, b: int) -> bool:
    """Whether two faces share an edge (a wedge between them, not a wall)."""
    ca, cb = ({abs(c) for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)} for f in (a, b))
    return bool(ca & cb)


def _wall_size(gmsh, a: int, b: int, places: np.ndarray, floor: float) -> float | None:
    """The size whose facets sag SAG_SHARE of the distance between faces a and b at most, over the places; None when
    they touch, or neither is curved there."""
    try:
        pa, ua = gmsh.model.getClosestPoint(2, a, places.ravel().tolist())
        pb, ub = gmsh.model.getClosestPoint(2, b, list(pa))
        bend = np.maximum(np.abs(gmsh.model.getCurvature(2, a, ua)), np.abs(gmsh.model.getCurvature(2, b, ub)))
    except Exception:  # noqa: BLE001 - a surface gmsh cannot measure: the spots do it
        return None
    gap = np.linalg.norm((np.asarray(pa) - np.asarray(pb)).reshape(-1, 3), axis=1)
    ok = (gap > floor) & np.isfinite(bend) & (bend > 0)
    if not ok.any():
        return None
    # (a chord h on a radius 1/bend sags h^2 bend / 8)
    return float(np.sqrt(8.0 * SAG_SHARE * gap[ok] / bend[ok]).min())


#: a triangle or segment is meshed again when it is this much coarser than the size asked there
STALE = 1.2
#: with more than this share of the surface's triangles to make again, keeping the rest saves nothing
WHOLE_SHARE = 0.5


def _area(P: np.ndarray) -> np.ndarray:
    return 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)


def growth_rate(gmsh) -> float:
    """How much sizes grow a unit of distance away from a spot: the growth this build's own sizes have."""
    from meshpipeline.engineer.gmsh_sizes import DEFAULT_GROWTH
    try:
        said = gmsh.model.getAttribute(GROWTH_ATTRIBUTE)
    except Exception:  # noqa: BLE001 - this route left none
        said = []
    return max(float(said[0]) if len(said) else DEFAULT_GROWTH, 1.0 + 1e-2) - 1.0


class Spots:
    """The finer sizes asked at the crossings, as gmsh's own Ball fields under the size field the route set: each spot
    its size inside a ball, growing away from it at the build's own `rate`."""

    def __init__(self, floor: float, rate: float) -> None:
        self.floor, self.rate = floor, rate
        self.at = np.zeros((0, 3))
        self.h = np.zeros(0)
        self.r = np.zeros(0)

    def add(self, at: np.ndarray, edge: np.ndarray) -> bool:
        """Ask SHRINK times the crossing triangles' own edge at each spot; False when every spot is at the floor."""
        h = np.maximum(SHRINK * edge, self.floor)
        if not np.any(h < 0.99 * edge):
            return False
        self.at = np.vstack([self.at, at])
        self.h = np.concatenate([self.h, h])
        self.r = np.concatenate([self.r, edge])
        return True

    def balls(self) -> list[tuple[np.ndarray, float, float]]:
        """(centre, radius, size) of at most MAX_BALLS balls that hold every spot: spots in one cell of a grid share a
        ball with the finest size among them, the cell doubled until they are few enough."""
        if not len(self.r):
            return []
        cell = 2.0 * float(np.median(self.r))
        while True:
            key = np.floor((self.at - self.at.min(axis=0)) / cell).astype(np.int64)
            _u, which = np.unique(key, axis=0, return_inverse=True)
            which = np.asarray(which).ravel()
            if which.max() < MAX_BALLS:
                break
            cell *= 2.0
        out = []
        for k in range(int(which.max()) + 1):
            m = which == k
            c = self.at[m].mean(axis=0)
            out.append((c, float(np.max(np.linalg.norm(self.at[m] - c, axis=1) + self.r[m])), float(self.h[m].min())))
        return out

    def triangles(self, X: np.ndarray, T: np.ndarray, own: np.ndarray, walls: Walls) -> float:
        """How many triangles the surface X, T would have at the sizes asked: each triangle's area over that of an
        equilateral one of the size asked there (one triangle where it is already as fine)."""
        P = X[T]
        size = self.asked(P.mean(axis=1), own, walls)
        return float(np.maximum(_area(P) / (0.433 * size ** 2), 1.0).sum())

    def asked(self, at: np.ndarray, own: np.ndarray | None, walls: Walls) -> np.ndarray:
        """The size asked at each point (on face `own`), infinite where nothing finer is asked."""
        size = np.full(len(at), np.inf)
        if own is not None:
            for f, h in walls.size.items():
                size[own == f] = h
        for c, r, h in self.balls():
            size = np.minimum(size, h + self.rate * np.maximum(np.linalg.norm(at - c, axis=1) - r, 0.0))
        return size

    def stale(self, gmsh, X: np.ndarray, T: np.ndarray, own: np.ndarray, walls: Walls,
              crossing: set[int]) -> list[tuple[int, int]] | None:
        """What must be meshed again at the sizes asked: the faces that cross or hold a triangle coarser than asked, the curves
        with such a segment, and every face on such a curve (faces first, as gmsh clears them). None: that is most of the surface, so all
        of it."""
        P = X[T]
        coarse = np.sqrt(_area(P) / 0.433) > STALE * self.asked(P.mean(axis=1), own, walls)
        faces = set(np.unique(own[coarse]).tolist()) | crossing
        curves: set[int] = set()
        # (a segment's nodes are looked up in the whole mesh)
        tags, xyz, _u = gmsh.model.mesh.getNodes()
        p = np.zeros((int(max(tags, default=0)) + 1, 3))
        p[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
        for _d, c in gmsh.model.getEntities(1):
            on = {int(f) for f in gmsh.model.getAdjacencies(1, c)[0]}
            _e, _n, nodes = gmsh.model.mesh.getElements(1, c)
            if not on or not len(nodes):
                continue
            s = p[np.asarray(nodes[0], dtype=np.int64).reshape(-1, 2)]
            mid = s.mean(axis=1)
            want = self.asked(mid, None, walls)
            wall = min((walls.size[f] for f in on if f in walls.size), default=np.inf)
            if np.any(np.linalg.norm(s[:, 1] - s[:, 0], axis=1) > STALE * np.minimum(want, wall)):
                curves.add(int(c))
                faces |= on
        if np.isin(own, sorted(faces)).mean() > WHOLE_SHARE:
            return None
        return [(2, f) for f in sorted(faces)] + [(1, c) for c in sorted(curves)]

    def ask(self, gmsh, base: int | None, far: float, walls: Walls) -> None:
        """The balls, the walls' sizes and the route's own field `base`, the smallest of them, as the mesh's sizes."""
        f = gmsh.model.mesh.field
        factor = float(gmsh.option.getNumber("Mesh.MeshSizeFactor")) or 1.0
        ids = ([base] if base is not None else []) + walls.fields(gmsh, factor, far)
        for c, r, h in self.balls():
            i = f.add("Ball")
            for name, value in (("XCenter", c[0]), ("YCenter", c[1]), ("ZCenter", c[2]), ("Radius", r),
                                ("VIn", h / factor), ("VOut", far), ("Thickness", (far - h) / self.rate)):
                f.setNumber(i, name, float(value))
            ids.append(i)
        top = f.add("Min")
        f.setNumbers(top, "FieldsList", ids)
        use(gmsh, top)


#: two edges are one line drawn twice within this share of the part's size: the CAD kernel's own tolerance on a part of a unit's size
SAME_LINE = 1e-6
#: the model's own mark that Opus had what crosses itself cut out of its surface: it stays in force for what is meshed again there
CUT_OUT_ATTRIBUTE = "Hexera crossings cut out"


def cut_out_stays(gmsh) -> None:
    gmsh.model.setAttribute(CUT_OUT_ATTRIBUTE, ["yes"])


def _cut_out_said(gmsh) -> bool:
    try:
        return bool(gmsh.model.getAttribute(CUT_OUT_ATTRIBUTE))
    except Exception:  # noqa: BLE001 - never set
        return False


def _with_it(gmsh, redo: set[int], curves: set[int]) -> tuple[set[int], set[int], set[int]]:
    """(the faces, the curves to mesh again, the faces among them that a cut-out had changed) when these are: FOLLOWED TO THE END.
    After a cut-out a face's triangles stand on points of the faces and curves beside it, and a curve beside it lost its segments.
    A point that goes takes every face that stands on it, a face made again takes the whole of its edge, and an edge the faces on
    both its sides and the edge that lies on it (23 Dec: one step of this was taken, a face two steps on kept a point that was gone, and "Unknown
    node" ended a fix that asked for the right thing)."""
    mesh = gmsh.model.mesh
    ids = lambda v: np.asarray(v, dtype=np.int64)      # noqa: E731
    faces = [f for _d, f in gmsh.model.getEntities(2)]
    stand = {f: np.unique(np.concatenate([ids(n) for n in mesh.getElements(2, f)[2]] or [ids([])])) for f in faces}
    beside = {c: {int(f) for f in gmsh.model.getAdjacencies(1, c)[0]} for _d, c in gmsh.model.getEntities(1)}
    edge_of: dict[int, set[int]] = {f: set() for f in faces}
    for c, on in beside.items():
        for f in on & set(faces):
            edge_of[f].add(c)
    inner = {**{(2, f): ids(mesh.getNodes(2, f)[0]) for f in faces}, **{(1, c): ids(mesh.getNodes(1, c)[0]) for c in beside}}
    torn = {c for c in beside if len(n := inner[(1, c)]) and sum(len(e) for e in mesh.getElements(1, c)[1]) <= len(n)}
    redo, curves = set(redo), set(curves)
    cut: set[int] = set()
    # (the two edges of a slit that was joined are one line drawn twice, and only the points of one of them are in the mesh)
    twin: dict[int, set[int]] = {}
    for a, b in _on_each_other(gmsh, beside) if torn else []:
        if a in torn or b in torn:
            twin.update({a: {b}, b: {a}})
    while True:
        gone = [inner[(2, f)] for f in redo if (2, f) in inner] + [inner[(1, c)] for c in curves if (1, c) in inner]
        lost = np.unique(np.concatenate(gone)) if gone else ids([])
        own = {f for c in curves for f in beside.get(c, set())} & set(faces)
        far = {f for f in set(faces) - redo - own if np.isin(stand[f], lost, assume_unique=True).any()} if len(lost) else set()
        broken = {c for f in redo | own | far for c in edge_of.get(f, set()) if c in torn} - curves
        broken |= {k for c in curves | broken for k in twin.get(c, set())} - curves
        more = (own | far) - redo
        if not more and not broken:
            return redo, curves, cut
        cut |= far | {f for c in broken for f in beside[c]}
        redo, curves = redo | more, curves | broken


def _on_each_other(gmsh, curves: Any) -> list[tuple[int, int]]:
    """The pairs of these curves that are one line drawn twice: the edges of a slit of no width."""
    from scipy.spatial import cKDTree
    occ, rows = gmsh.model.occ, {}
    x = gmsh.model.getBoundingBox(-1, -1)
    near = SAME_LINE * (float(np.linalg.norm(np.subtract(x[3:], x[:3]))) or 1.0)
    for c in sorted(curves):
        with suppress(Exception):       # (an edge with no CAD behind it has no twin to look for)
            # (its two ends whichever way it runs, its middle, its length)
            a, b = np.reshape(gmsh.model.getValue(1, c, [float(v[0]) for v in gmsh.model.getParametrizationBounds(1, c)]), (2, 3))
            rows[c] = [*(a + b), *np.abs(a - b), *occ.getCenterOfMass(1, c), occ.getMass(1, c)]
    if len(rows) < 2:
        return []
    name, out = list(rows), []
    used: set[int] = set()
    for i, k in sorted(cKDTree(np.array(list(rows.values()))).query_pairs(near, p=np.inf)):
        if not {i, k} & used:
            used |= {i, k}
            out.append((name[i], name[k]))
    return out


def _same_points(gmsh, curves: set[int], first: set[int]) -> None:
    """Of these curves, two that are one line drawn twice get the same points, those of the one in `first`: a slit of no width
    can be joined only where the points round its two walls are one to one. (No face holds a mesh meanwhile. gmsh's own periodic
    curves lost a point of one the first time the two had other numbers of points.)"""
    mesh, line = gmsh.model.mesh, 1
    for a, b in _on_each_other(gmsh, curves):
        a, b = (b, a) if b in first and a not in first else (a, b)
        at = np.reshape(mesh.getNodes(1, a)[1], (-1, 3))
        u = np.asarray(gmsh.model.getParametrization(1, b, at.ravel()) if len(at) else [], dtype=float)
        at, u = at[np.argsort(u)], np.sort(u)
        begin = np.asarray(gmsh.model.getValue(1, b, [float(gmsh.model.getParametrizationBounds(1, b)[0][0])]))
        ends = [int(mesh.getNodes(0, abs(p))[0][0]) for _d, p in gmsh.model.getBoundary([(1, b)], combined=False, oriented=False)]
        ends.sort(key=lambda n: float(np.linalg.norm(np.asarray(mesh.getNode(n)[0]) - begin)))
        mesh.clear([(1, b)])
        new = np.arange(int(mesh.getMaxNodeTag()) + 1, int(mesh.getMaxNodeTag()) + 1 + len(at), dtype=np.int64)
        if len(at):
            mesh.addNodes(1, b, new, at.ravel(), u)
        run = np.array([ends[0], *new.tolist(), ends[-1]], dtype=np.int64)
        mesh.addElementsByType(b, line, [], np.column_stack([run[:-1], run[1:]]).ravel())


def same_rims(gmsh) -> list[int]:
    """The faces of one part that lie on each other and cross, whose edges have not the same points: these edges are meshed again
    with the same ones, and the faces on them; which faces lie so."""
    from scipy.spatial import cKDTree

    from meshpipeline.engineer.spot import touching
    of = lambda f: {abs(int(c)) for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)}      # noqa: E731
    points = lambda cs: np.concatenate([np.reshape(gmsh.model.mesh.getNodes(1, c, True)[1], (-1, 3)) for c in cs])      # noqa: E731
    x = gmsh.model.getBoundingBox(-1, -1)
    near = SAME_LINE * (float(np.linalg.norm(np.subtract(x[3:], x[:3]))) or 1.0)
    apart = lambda p, q: len(p) != len(q) or bool((cKDTree(p).query(q)[0] > near).any() or (cKDTree(q).query(p)[0] > near).any())      # noqa: E731
    faces: set[int] = set()
    curves: set[int] = set()
    pairs = [k for k in find(gmsh)["pairs"] if k[0] != k[1] and set(gmsh.model.getAdjacencies(2, k[0])[0]) & set(gmsh.model.getAdjacencies(2, k[1])[0])]
    for (a, b), on in touching(gmsh, pairs).items():
        own = of(a) ^ of(b)
        twins = {c for k in _on_each_other(gmsh, own) for c in k} if on else set()
        if twins and twins == own and apart(points(of(a)), points(of(b))):
            faces, curves = faces | {a, b}, curves | own
    if curves:
        again(gmsh, [*((2, f) for f in sorted(faces)), *((1, c) for c in sorted(curves))])
    return sorted(faces)


def again(gmsh, what: list[tuple[int, int]] | None) -> str:
    """The faces and curves of `what` meshed again (Spots.stale) with all that stands on them (_with_it), every other face put
    back triangle for triangle; the whole surface when None. Where Opus had crossings cut out of what is made again, they are cut
    out of the new triangles too: that is said, else "". (gmsh drops the mesh of every face when it meshes a curve, so the kept
    ones are held here meanwhile.)"""
    from meshpipeline.engineer.gmsh_prep import counted_as_made, from_triangles, make_surface, surfaces
    if not what:
        # (the corner points of a part read from triangles are its mesh's own nodes: cleared, they are gone. gmsh makes
        # those faces again as they are asked for)
        if not from_triangles(gmsh):
            gmsh.model.mesh.clear()
        make_surface(gmsh)
        return _cut_again(gmsh, None)
    mesh, asked = gmsh.model.mesh, set(what)
    redo, curves, cut = _with_it(gmsh, {f for d, f in what if d == 2}, {c for d, c in what if d == 1})
    what = [*what, *(e for e in [*((2, f) for f in sorted(redo)), *((1, c) for c in sorted(curves))] if e not in asked)]
    # (a curve whose segments went with a cut-out stays without: made again it takes new points, and the faces beside it
    # keep the old ones)
    bare = [(1, c) for _d, c in gmsh.model.getEntities(1)
            if c not in curves and not any(len(e) for e in mesh.getElements(1, c)[1]) and len(mesh.getNodes(1, c)[0])]
    kept = [(f, mesh.getNodes(2, f, False, True), mesh.getElements(2, f))
            for _d, f in gmsh.model.getEntities(2) if f not in redo]
    was = {name: gmsh.option.getNumber(name) for name in ("Mesh.MeshOnlyEmpty", "Mesh.MeshOnlyVisible", "Mesh.Renumber")}
    mesh.clear(what)
    try:
        gmsh.option.setNumber("Mesh.MeshOnlyEmpty", 1)
        gmsh.option.setNumber("Mesh.Renumber", 0)           # (the kept triangles name their curves' nodes)
        if bare:
            gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
            gmsh.model.setVisibility(bare, 0)
        as_one.curves(gmsh)
        mesh.clear(gmsh.model.getEntities(2))
        if _cut_out_said(gmsh):
            _same_points(gmsh, curves, {c for d, c in asked if d == 1})
        nxt = int(max(mesh.getMaxNodeTag(), max((int(n[0].max()) for _f, n, _e in kept if len(n[0])), default=0))) + 1
        olds, news = [np.zeros(0, np.int64)], [np.zeros(0, np.int64)]
        for f, (tags, xyz, uv), _elements in kept:
            olds.append(np.asarray(tags, dtype=np.int64))
            news.append(np.arange(nxt, nxt + len(tags), dtype=np.int64))
            nxt += len(tags)
            if len(tags):
                mesh.addNodes(2, f, news[-1], xyz, uv)
        order = np.argsort(np.concatenate(olds))
        old, new = np.concatenate(olds)[order], np.concatenate(news)[order]
        for f, _nodes, (types, _els, nodes) in kept:
            for et, on in zip(types, nodes, strict=True):
                on = np.asarray(on, dtype=np.int64)
                if len(old):
                    at = np.minimum(np.searchsorted(old, on), len(old) - 1)
                    on = np.where(old[at] == on, new[at], on)
                mesh.addElementsByType(f, int(et), [], on)
        # (only the faces to make are visible: gmsh makes the curves, and with them every face, again when a visible
        # curve does not carry its own "done" mark - one put back from a stopped build does not, engineer/spot)
        gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
        gmsh.model.setVisibility([(2, f) for f in sorted(redo)], 1)
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
        had, given = {f for f, _n, (_t, els, _nodes) in kept if any(len(e) for e in els)} | redo, set(redo)
        with counted_as_made(gmsh):
            surfaces(gmsh, curves=False)
            # A FACE IT CANNOT MESH TAKES ITS NEIGHBOURS' MESH (22 Dec: a torus of a 122-part assembly; four parts beside it
            # then held nothing): gmsh refines that face's edges and empties every other face on them, to be made with
            # them - the hidden ones too, which it then passes over. Each is shown to it once
            while emptied := {f for f in had if not any(len(e) for e in mesh.getElements(2, f)[1])} - given:
                given |= emptied
                gmsh.model.setVisibility([(2, f) for f in sorted(emptied)], 1)
                surfaces(gmsh, curves=False)
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        for name, value in was.items():
            gmsh.option.setNumber(name, value)
    mesh.renumberNodes()
    mesh.renumberElements()
    return _cut_again(gmsh, redo) if cut else ""


def _cut_again(gmsh, on: set[int] | None) -> str:
    """What Opus had cut out where these faces (None: any) were, cut out of their new triangles, in words."""
    from meshpipeline.engineer.spot import cut_out_words
    if not _cut_out_said(gmsh):
        return ""
    did = refill(gmsh, on)
    return "" if not did else "; what was cut out there before was cut out of the new triangles too: " + (
        cut_out_words(did) if did["bodies"] else did["refused"])


def _faces_now(gmsh) -> dict[int, int]:
    return {int(t): sum(len(e) for e in gmsh.model.mesh.getElements(2, t)[1]) for _d, t in gmsh.model.getEntities(2)}


def mend(gmsh, remesh, base: int | None = None, finer: bool = True, undo: Any = None,
         leave: frozenset[tuple[int, int]] = frozenset()) -> dict[str, Any] | None:
    """The surface mesh made free of crossings, or as near as the rounds allow. `remesh(what)` makes the faces and curves
    named again at the sizes in force, everything when None (21 Dec: four small faces of an assembly crossed, and two
    minutes went on its beam's two big ones every round; the four alone take about a second); `base` is the size field the route set (None: it set none);
    `undo` puts the surface back as it was: given, no whole surface is ever made again here - rounds that made it worse are
    undone, and what is left is Opus's next spot (engineer/spot). `leave`: pairs of faces no size frees (they touch in the
    CAD), left out of it all. None when nothing crossed; else {"rounds", "first", "left", "words"}."""
    got = find(gmsh, leave)
    if not got["count"]:
        return None
    first = got
    had = _faces_now(gmsh)
    twins = drop_twins(gmsh, tips=False)
    if twins:
        got = find(gmsh, leave)
    x = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(x[3:], x[:3]))) or 1.0
    spots, walls = Spots(FLOOR_SHARE * diag, growth_rate(gmsh)), Walls(FLOOR_SHARE * diag)

    def finer_sizes() -> bool:
        """The next round's sizes, from the crossings now; False when nothing finer is left to ask."""
        # (the walls first, on their own: most of the other crossings beside them go with them)
        return bool(walls.add(gmsh, got).any()) or spots.add(got["at"], got["edge"])

    rounds, best, local = 0, got["count"], False
    stuck = begun = 0
    edge = float(got["edge"].max()) if got["count"] else 0.0
    while finer and got["count"] and rounds < MAX_ROUNDS and stuck < 2 and finer_sizes():
        X, T, own = surface(gmsh)
        begun = begun or len(T)
        ahead = spots.triangles(X, T, own, walls)
        print(f"surface_cross round {rounds + 1}: {got['count']} crossing(s), {len(T)} triangles, about {ahead:.0f} at "
              "the finer sizes" + (f", {len(walls.size)} whole face(s) of thin walls" if walls.size else ""))
        if ahead > max(MAX_TIMES * begun, FREE_TRIANGLES):
            break
        # (the finer sizes stay for the volume, which grows away from the finer faces at the same rate)
        # (a face that lost twins is made again with them; every other face is kept)
        cut = [(2, f) for f, n in _faces_now(gmsh).items() if twins and n < had.get(f, n)]
        what = spots.stale(gmsh, X, T, own, walls, {int(f) for k in got["pairs"] for f in k})
        spots.ask(gmsh, base, diag, walls)
        if what is not None:
            what = [*what, *(c for c in cut if c not in what)]
        remesh(what)
        local = local or what is not None
        had = _faces_now(gmsh)
        rounds += 1
        twins = drop_twins(gmsh, tips=False)
        got = find(gmsh, leave)
        was, edge = edge, float(got["edge"].max()) if got["count"] else 0.0
        # (a tip stays two flat triangles at any size: what is lost of it halves each round, which is getting on)
        stuck = 0 if got["count"] < best or got["count"] == best and edge < 0.75 * was else stuck + 1
        if got["count"] > 4 * best + 5:
            # (half the size makes four triangles of one, so a crossing patch may count four times over on the way to
            # none: 33 -> 89 -> 12 -> 0 on a thin tube. Past that the crossings are in the CAD: 113 -> 1,101 on a cabinet)
            break
        best = min(best, got["count"])
    back = 0                            # (how many crossed when the finer triangles were put back)
    if undo is not None and rounds and got["count"] > first["count"]:
        undo()
        back = got["count"]
        twins, rounds, got = 0, 0, find(gmsh, leave)
    elif rounds and base is not None and got["count"] > first["count"]:
        # (a pipe fitting's faces cross in the CAD itself: finer triangles only crossed more often, 712 -> 4,061)
        use(gmsh, base)
        remesh(None)
        twins, rounds = drop_twins(gmsh), 0
        got = find(gmsh, leave)
    elif got["count"] and local and undo is None:
        # (the faces mended one patch at a time did not come free: the whole surface once, at the sizes asked by now)
        remesh(None)
        twins = drop_twins(gmsh, tips=False)
        got = find(gmsh, leave)
    if got["count"]:
        # (the last of a sharp tip, by now as short as the finest size: left out, rather than fail the volume)
        more = drop_twins(gmsh)
        if more:
            twins, got = twins + more, find(gmsh, leave)
    # (`undo`: Opus asked for finer sizes there and nothing else; cutting them out is a way of his own, spot's cut_out)
    filled = refill(gmsh) if got["count"] and undo is None else None
    if filled and filled["bodies"]:
        got = find(gmsh, leave)
    return {"rounds": rounds, "first": first["count"], "left": got["count"], "pairs": len(first["pairs"]),
            "twins": twins, "between": got["between"], "put_back_at": back,
            "words": words(first, got, rounds, twins, filled, back)}


def refill(gmsh, only: set[int] | None = None) -> dict[str, Any] | None:
    """The last crossings, those one body has with itself, cut out of its surface mesh and closed again between the same
    points (engineer/surface_refill); a face two bodies share stays, their meshes meet on it. A body is changed only when
    its skin closes, crosses itself at fewer places and holds the volume it held (VOLUME_SHARE). {"spots", "bodies",
    "share" the largest part of a body's skin that was cut, "slits" the faces of each slit of no width that was joined, "gone" the
    other faces cut away whole, "off_mm" how far the new triangles stand off the skin that was there, "volume" what they added to the
    parts, in all, "refused" why a body stayed as it was}; None when no body crosses itself (`only`: between those faces)."""
    from meshpipeline.cad.ingest.surface import _consistent_flips
    from meshpipeline.engineer import surface_refill as FILL
    from meshpipeline.engineer.spot import touching

    X, T, own = surface(gmsh)
    tags = np.asarray(gmsh.model.mesh.getNodes()[0], dtype=np.int64)
    pairs = FILL.crossing_pairs(X, T) if len(T) else np.zeros((0, 2), dtype=np.int64)
    if only is not None and len(pairs):
        pairs = pairs[np.isin(own[pairs], sorted(only)).all(axis=1)]
    if not len(pairs):
        return None
    lying = {k for k, on in touching(gmsh, sorted({tuple(sorted(k)) for k in own[pairs].tolist()})).items() if on}
    spots, bodies, share, gone = 0, 0, 0.0, []
    refused: list[str] = []
    slits: list[list[int]] = []
    off = grown = 0.0
    for _d, v in gmsh.model.getEntities(3):
        on = [abs(int(s)) for _f, s in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)]
        faces = [s for s in set(on) if on.count(s) == 1]
        mine = np.isin(own, faces)
        if not (mine[pairs[:, 0]] & mine[pairs[:, 1]]).any():
            continue
        t, f = T[mine], own[mine]
        # (wound one way by its own edges: gmsh's signs of a body's faces do not always agree with their triangles)
        turned = np.asarray(_consistent_flips(t)).astype(bool)
        t[turned] = t[turned][:, [0, 2, 1]]
        back = {s: bool(turned[f == s].mean() > 0.5) for s in faces if (f == s).any()}
        shared = np.array([s for s in faces if len(gmsh.model.getAdjacencies(2, s)[0]) > 1], dtype=np.int64)
        if only is None:
            t2, f2, did = FILL.mend(X, t, f, locked=shared, lying=lying)
        else:
            at = np.full(len(T), -1)
            at[mine] = np.arange(int(mine.sum()))
            t2, f2, did = FILL.mend(X, t, f, at[pairs[(at[pairs] >= 0).all(axis=1)]], locked=shared, lying=lying)
        was, now = _enclosed(X, t), _enclosed(X, t2)
        if not (did["spots"] or did.get("slits")) or len(FILL.open_edges(t2)) or abs(now - was) > VOLUME_SHARE * abs(was):
            print(f"surface_cross: body {v} not closed again: {did}, volume {was:.6g} -> {now:.6g}")
            refused.append(f"P{v}: " + ("its skin did not close again" if len(FILL.open_edges(t2)) else
                                        f"closed without the crossings it holds {abs(now):.6g} mm3 in place of {abs(was):.6g} "
                                        f"({100 * (now / was - 1):+.2g}%; it is left as it was past {100 * VOLUME_SHARE:g}%)"
                                        if (did["spots"] or did.get("slits")) and was else
                                        "no opening round the crossings could be closed again"))
            continue
        # A SLIT OF NO WIDTH GOES WITH BOTH ITS FACES, and each keeps one triangle, the nearest (22 Dec, a hinge: left empty they
        # were meshed again, and with none at all no volume mesher fills the part)
        for s in sorted(set(f.tolist()) - set(f2.tolist())):
            many = np.isin(f2, [k for k in set(f2.tolist()) - set(shared.tolist()) if (f2 == k).sum() > 1])
            far = np.linalg.norm(X[t2].mean(axis=1) - X[t[f == s]].mean(axis=(0, 1)), axis=1)
            f2[int(np.argmin(np.where(many, far, np.inf)))] = s
            gone += [] if any(s in k for k in did.get("slits") or []) else [int(s)]
        slits += did.get("slits") or []
        off, grown = max(off, _off(X, t, t2)), grown + (now - was) * (1 if was >= 0 else -1)
        old = {tuple(e) for e in np.sort(np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1).tolist()}
        new = {tuple(e) for e in np.sort(np.vstack([t2[:, [0, 1]], t2[:, [1, 2]], t2[:, [2, 0]]]), axis=1).tolist()}
        for s in sorted(set(faces) - set(shared.tolist())):
            a, b = t[f == s], t2[f2 == s]
            if len(a) == len(b) and (a == b).all():
                continue
            gmsh.model.mesh.removeElements(2, s)
            if len(b):
                b = b[:, [0, 2, 1]] if back.get(s) else b
                gmsh.model.mesh.addElementsByType(s, 2, [], tags[b].ravel().tolist())
        _drop_bare_segments(gmsh, {tuple(sorted(tags[list(e)].tolist())): 0 for e in old - new})
        spots, bodies, share = spots + did["spots"], bodies + 1, max(share, did["cut_share"])
    return {"spots": spots, "bodies": bodies, "share": share, "gone": gone, "slits": slits, "off_mm": off, "volume": grown,
            "refused": "; ".join(refused)} if bodies or refused else None


def _off(X: np.ndarray, was: np.ndarray, now: np.ndarray) -> float:
    """How far the triangles of `now` that are not in `was` stand off it: by their corners, the middles of their edges and their own."""
    from meshpipeline.engines import cad_shape as SHAPE
    n = len(X)
    key = lambda t: (np.sort(t, axis=1) @ np.array([n * n, n, 1], dtype=object)).astype(object)      # noqa: E731
    new = X[now[~np.isin(key(now), key(was))]]
    if not len(new):
        return 0.0
    at = np.concatenate([new.reshape(-1, 3), SHAPE.midpoints(new).reshape(-1, 3), new.mean(axis=1)])
    return float(SHAPE.nearest(at, SHAPE.Faces(X, was))[0].max())


def _enclosed(X: np.ndarray, T: np.ndarray) -> float:
    p = X[T]
    return float(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])).sum() / 6.0)


def _where(pairs: dict[tuple[int, int], list[Any]], n: int = 3) -> str:
    top = sorted(pairs.items(), key=lambda kv: -kv[1][0])[:n]
    said = "; ".join(f"faces {a} and {b} near ({p[0]:.4g}, {p[1]:.4g}, {p[2]:.4g}) mm" if a != b else
                     f"face {a} with itself near ({p[0]:.4g}, {p[1]:.4g}, {p[2]:.4g}) mm" for (a, b), (_c, p) in top)
    return said + (f"; and {len(pairs) - n} more" if len(pairs) > n else "")


def slits_words(slits: list[list[int]]) -> str:
    return ("joined across " + "; ".join(" and ".join(f"F{f}" for f in k) for k in slits[:3]) + (f" and {len(slits) - 3} more" if len(slits) > 3 else "")
            + ", which lie on each other: the mesh goes through there, and neither is a wall of it any more")


def words(first: dict[str, Any], left: dict[str, Any], rounds: int, twins: int,
          filled: dict[str, Any] | None = None, back: int = 0) -> str:
    """The one line Opus reads."""
    did = [f"meshed finer at those spots only ({rounds} round{'s' if rounds != 1 else ''})"] if rounds else []
    if twins:
        did.append(f"freed of {twins} pair{'s' if twins != 1 else ''} of triangles that lay on each other in the "
                   "shallow corners (no volume between them)")
    if back:
        did = [f"meshed finer there, crossed at {back} triangles instead of {first['count']} and was put back as it was"]
    if filled and filled.get("slits"):
        did.append(slits_words(filled["slits"]))
    if filled and filled.get("spots"):
        did.append(f"cut open at {filled['spots']} spot{'s' if filled['spots'] != 1 else ''} it still crossed "
                   f"({100 * filled['share']:.2g}% of that body's skin at most) and closed again across them")
    done = " and ".join(did) or "left as it was"
    if not left["count"]:
        return (f"the surface mesh crossed itself where faces run close together ({_where(first['pairs'])}); it was "
                f"{done}, and no longer crosses")
    return (f"the surface mesh still crosses itself at {_where(left['pairs'])}, after it was {done}: these faces cross "
            "or lie on each other in the CAD, or run closer than this mesh can hold")
