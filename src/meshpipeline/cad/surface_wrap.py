# Responsibility: THE CFD WRAP - turn a surface that no flow engine could mesh (faces that cross,
# gaps, open shells, non-manifold edges, doubled surfaces) into a clean skin: closed, manifold,
# every face the right way out, within a measured distance of the original, with every face named
# after the nearest patch of the original.
# Owns: the wrap grid, the wrap distance, the flood of the fluid side, the skin drawn from it, the
# naming of the skin's faces, and the measured deviation from the original with the bridged spots.
# Boundaries: numpy, scipy.ndimage and VTK over triangles in metres. It never touches the
# customer's file and never runs a mesher. No OpenCASCADE, no storage, no model, never a file name.
# Collaborates with: cad/triangle_solid.py (closes an open triangle file for FEA), cad/alpha_wrap (the exact
# point-to-surface distance), cad/inside_space.py (the grid's conservative raster and the exact point-to-triangle
# distance).
"""THE WRAP, IN ONE PARAGRAPH (docs/RULES.md LAD-cfd-6).

The surface is drawn into a grid of cubes. Every cube centre gets its distance to the surface
(exact near the surface). The FREE space is every point farther than the wrap distance r from the
surface; the FLUID SIDE is the free space the flow round the body reaches - the part joined to the
grid's border. The wrapped fluid is that free space grown back by r: every point within r of it.
Its boundary is the skin. Where the surface was sound the skin lies on it (the field there is the
exact distance, so the skin follows it to well under a cube); where it had a gap narrower than 2r
- a crack between faces, a seam left open, a hole in a shell - the skin spans it: a BRIDGED spot,
measured and named. Faces that cross, doubled surfaces and the inside of overlapping shells are
never reached by the flood, so they simply are not part of the skin. A sheet with flow on both
sides (a zero-thickness fin) is kept as a slab about one cube thick.

The skin is then named face by face after the nearest face of the original, and measured against
it both ways: how far the skin lies from the original (its largest and 95th-percentile distance,
and the spots where it bridged), and how far the wetted original lies from the skin (a feature
smaller than a cube the skin smoothed over).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

logger = logging.getLogger(__name__)

#: The most cubes one wrap grid holds (about 1.5 GB of working arrays at the peak). A finer wrap
#: than this allows is held to it, and the wrap distance grows with the cube (WRAP_CUBES_PER_R).
WRAP_GRID_CUBES = 32_000_000
#: The wrap distance spans at least this many cubes: the skin is drawn from the exact distance, and
#: below 2.5 cubes the grid cannot tell a gap of 2r from a wall.
WRAP_CUBES_PER_R = 2.5
#: The wrap distance from the part's own size: the diagonal of the surface over this - about half
#: the wall cell a standard plan puts on a part (a gap narrower than a wall cell or so is closed).
WRAP_DIAG_SHARE = 500.0
#: The wrap is drawn again at most this many times (INSIDE_PROBE below).
WRAP_RETRIES = 3
#: Flow round a body must stay outside it. The space a wrap of INSIDE_PROBE times the distance seals
#: off from the open air, that the flow at the distance still reaches, is the body's inside reached
#: through a gap; when it is more than INSIDE_REACHED_SHARE of the body at that wider wrap, the wrap
#: is drawn again closing gaps twice as wide, never wider than the diagonal over WRAP_MAX_DIAG_SHARE.
#: A sheet the flow wets on both sides seals nothing off, so it is never taken for a hollow body.
INSIDE_PROBE = 4.0
INSIDE_REACHED_SHARE = 0.25
WRAP_MAX_DIAG_SHARE = 60.0
#: A point of the skin farther than this many cubes from the original lies across a gap it bridged.
BRIDGE_CUBES = 1.5
#: A piece of the skin enclosing fewer than this many cubes is grid noise, not a body, and is dropped.
MIN_PIECE_CUBES = 8
#: The spots listed by name and place (the widest first); the rest are counted.
MAX_SPOTS = 20
#: The skin is coarsened (VTK's topology-preserving decimation) to about the triangles of edge
#: SKIN_EDGE_SHARE x r its area holds - the wrap cannot place a detail finer than r anyway - never fewer than
#: MIN_SKIN_TRIANGLES, never more than MAX_SKIN_TRIANGLES; a coarsening that would leave it open is
#: not kept. The drawn skin has a few triangles per grid cube, so it is several times finer.
MAX_SKIN_TRIANGLES = 600_000
MIN_SKIN_TRIANGLES = 20_000
SKIN_EDGE_SHARE = 0.7

RULE_DISTANCE = "LAD-cfd-6"
#: the most rows of samples a triangle gets across it (_samples)
SAMPLE_ROWS = 64


class WrapError(RuntimeError):
    """The wrap could not make a skin the flow can use (the words say why); the run then ends on
    the failure it already had."""


@dataclass
class WrapResult:
    verts: np.ndarray                 # (n, 3) metres
    faces: np.ndarray                 # (m, 3) indices into verts, outward from the fluid
    labels: np.ndarray                # (m,) patch name per face
    report: dict = field(default_factory=dict)


# ------------------------------------------------------------------- the distance to a surface --
class SurfaceDistance:
    """The exact distance from points to a fixed set of triangles. Every triangle is covered by balls no wider than about
    `spacing` (`_balls`); a point's distance is the exact one (inside_space._closest_on_triangles) to every triangle one of
    whose balls could hold anything nearer than what it has already found, so none is missed whatever the triangles' sizes;
    of triangles equally near (a point on their shared edge) it gets the first, so points along an edge get one side
    (22 Dec, an elbow's flat inlet, two triangles 400 mm wide beside 9 mm ones: the 8 nearest samples were all the small
    ones', and points lying on the inlet were given the wall as nearest, up to 26 mm off)."""

    def __init__(self, T: np.ndarray, spacing: float, *, k: int = 8) -> None:
        from scipy.spatial import cKDTree
        self.T = np.asarray(T, dtype=np.float64).reshape(-1, 3, 3)
        self.k = int(max(1, k))
        n = np.cross(self.T[:, 1] - self.T[:, 0], self.T[:, 2] - self.T[:, 0])
        area = np.linalg.norm(n, axis=1)
        longest = np.linalg.norm(self.T - np.roll(self.T, 1, axis=1), axis=2).max(axis=1, initial=0.0)
        # (a needle's plane is not known well enough to rule anything out by: none is given)
        self.normal = np.where((area > 1e-7 * longest ** 2)[:, None], n / np.maximum(area[:, None], 1e-300), 0.0)
        C, r, own = _balls(self.T, spacing)
        half = np.floor(np.log2(np.maximum(r, 1e-300))).astype(np.int64)
        #: the balls by size, the most common size first (it gives nearly every point its nearest triangle at once)
        self.sizes = []
        for c in sorted(np.unique(half).tolist(), key=lambda c: -int((half == c).sum())):
            m = half == c
            self.sizes.append((float(r[m].max()), cKDTree(C[m]), C[m], r[m], own[m]))
        self.groups: list[list[tuple[np.ndarray, ...]] | None] = [None] * len(self.sizes)

    def query(self, P: np.ndarray, *, chunk: int = 50_000, within: float = np.inf) -> tuple[np.ndarray, np.ndarray]:
        """(distance, nearest triangle index) for every point of P (n, 3). Chunks run on the
        machine's threads (numpy and the tree release the interpreter); each point's answer is the
        same whatever the split, so the result is identical on any number of threads. `within`: a
        point farther than this may come back as inf (22 Dec, a file of pipes: 1.1 million points,
        most far from the few sheets asked about, would have taken 1.7 hours; bounded, seconds)."""
        from concurrent.futures import ThreadPoolExecutor
        P = np.asarray(P, dtype=np.float64).reshape(-1, 3)
        starts = list(range(0, len(P), chunk))
        if len(starts) <= 1:
            got = [self._nearest(P, within)] if starts else []
        else:
            with ThreadPoolExecutor(max_workers=_threads()) as pool:
                got = list(pool.map(lambda i: self._nearest(P[i:i + chunk], within), starts))
        if not got:
            return np.zeros(0), np.zeros(0, np.int64)
        return np.concatenate([g[0] for g in got]), np.concatenate([g[1] for g in got])

    def _nearest(self, p: np.ndarray, within: float) -> tuple[np.ndarray, np.ndarray]:
        from meshpipeline.cad.inside_space import _closest_on_triangles
        best, arg = np.full(len(p), np.inf), np.zeros(len(p), np.int64)
        same = 1e-9 * max(float(np.abs(self.T).max(initial=0.0)), 1e-300)

        def measure(at: np.ndarray, t: np.ndarray) -> None:
            d = np.linalg.norm(_closest_on_triangles(p[at], self.T[t]) - p[at], axis=1)
            better = (d < best[at] - same) | ((d <= best[at] + same) & (t < arg[at]))
            arg[at[better]] = t[better]
            best[at] = np.minimum(best[at], d)

        for reach, tree, _C, _r, own in self.sizes:
            nn = tree.query(p, distance_upper_bound=(within + reach) * (1.0 + 1e-9))[1]
            got = np.flatnonzero(nn < len(own))         # (past that the tree names none, and no triangle is within reach)
            measure(got, own[nn[got]])
        found = np.flatnonzero(np.isfinite(best))

        def nearer(part: np.ndarray, row: np.ndarray, t: np.ndarray, bound: np.ndarray) -> None:
            """Triangles t measured from the points part[row], each point's likeliest first, while they could be nearer."""
            o = np.lexsort((bound, row))
            row, t, bound = row[o], t[o], bound[o]
            while len(row):
                keep = bound <= np.minimum(best[part[row]], within) + same
                row, t, bound = row[keep], t[keep], bound[keep]
                first = np.r_[True, row[1:] != row[:-1]] if len(row) else np.zeros(0, bool)
                measure(part[row[first]], t[first])
                row, t, bound = row[~first], t[~first], bound[~first]

        for i, (reach, tree, C, r, own) in enumerate(self.sizes):
            k, far = min(self.k, len(own)), []
            for part in np.array_split(found, max(1, len(found) * k // LOOK_ROWS)):
                dn, nn = tree.query(p[part], k=k)
                dn, nn = np.asarray(dn).reshape(len(part), k), np.asarray(nn).reshape(len(part), k)
                row, col = np.nonzero(dn < np.minimum(best[part], within)[:, None] + r[nn])
                b = nn[row, col]
                nearer(part, row, own[b], _no_nearer(p[part[row]], C[b], self.normal[own[b]], r[b], 0.0))
                if k < len(own):
                    far.append(part[dn[:, -1] < np.minimum(best[part], within) + reach])
            # a point far from everything has more balls about as near than were looked at: whole groups are ruled out at once
            at = np.concatenate(far) if far else found[:0]
            if not len(at):
                continue
            if self.groups[i] is None:
                self.groups[i] = _groups(C, self.normal[own], r, tree.indices)
            levels = self.groups[i]
            for part in np.array_split(at, max(1, len(at) * GROUP_OF ** 2 * 8 // LOOK_ROWS)):
                row = np.repeat(np.arange(len(part)), len(levels[-1][0]))
                b = np.tile(np.arange(len(levels[-1][0])), len(part))
                for level in range(len(levels) - 1, -1, -1):
                    c, nc, wide, thick = levels[level]
                    bound = _no_nearer(p[part[row]], c[b], nc[b], wide[b], thick[b])
                    keep = bound <= np.minimum(best[part[row]], within) + same
                    row, b, bound = row[keep], b[keep], bound[keep]
                    if level:
                        row = np.repeat(row, GROUP_OF)
                        b = (b[:, None] * GROUP_OF + np.arange(GROUP_OF)).ravel()
                        inside = b < len(levels[level - 1][0])
                        row, b = row[inside], b[inside]
                nearer(part, row, own[tree.indices[b]], bound)
        return best, arg


def _no_nearer(p: np.ndarray, c: np.ndarray, n: np.ndarray, wide: np.ndarray, thick: np.ndarray | float
               ) -> np.ndarray:
    """A distance nothing of a flat piece is nearer to p than: the piece reaches `wide` from its middle c along the plane
    of n and `thick` out of it (n zero: `wide` every way)."""
    v = p - c
    high = np.abs(np.einsum("ij,ij->i", v, n))
    out = np.sqrt(np.maximum(np.einsum("ij,ij->i", v, v) - high ** 2, 0.0))
    return np.hypot(np.maximum(high - thick, 0.0), np.maximum(out - wide, 0.0)) * (1.0 - 1e-9)


#: SurfaceDistance's groups hold this many pieces each, level over level, until so many are left
GROUP_OF = 8


def _groups(C: np.ndarray, n: np.ndarray, r: np.ndarray, order: np.ndarray) -> list[tuple[np.ndarray, ...]]:
    """The balls (middle, plane, radius), in the tree's own order, and over them groups of GROUP_OF neighbours, groups of
    those and so on: each (middles, normals, how wide, how thick) as _no_nearer reads them."""
    levels: list[tuple[np.ndarray, ...]] = [(C[order], n[order], r[order], np.zeros(len(r)))]
    while len(levels[-1][0]) > GROUP_OF:
        c, m, wide, thick = levels[-1]
        at = np.arange(0, len(c), GROUP_OF)
        of = np.arange(len(c)) // GROUP_OF
        middle = np.add.reduceat(c, at) / np.diff(np.r_[at, len(c)])[:, None]
        up = np.add.reduceat(m * np.where(np.einsum("ij,ij->i", m, m[at][of]) < 0, -1.0, 1.0)[:, None], at)
        size = np.linalg.norm(up, axis=1)[:, None]
        up = np.where(size > 1e-6, up / np.maximum(size, 1e-300), 0.0)
        v, cos = c - middle[of], np.minimum(np.abs(np.einsum("ij,ij->i", m, up[of])), 1.0)
        high, sin = np.abs(np.einsum("ij,ij->i", v, up[of])), np.sqrt(1.0 - cos ** 2)
        out = np.sqrt(np.maximum(np.einsum("ij,ij->i", v, v) - high ** 2, 0.0))
        levels.append((middle, up, np.maximum.reduceat(out + wide + thick * sin, at) * (1.0 + 1e-9),
                       np.maximum.reduceat(high + wide * sin + thick * cos, at) * (1.0 + 1e-9)))
    return levels


def _threads() -> int:
    """The threads the wrap's distance queries use: the machine's cores, at most 8 (the answer does
    not depend on it)."""
    import os
    return max(1, min(8, os.cpu_count() or 1))


#: SurfaceDistance looks up at most this many (point, ball) pairs at a time (memory)
LOOK_ROWS = 1_000_000
#: a triangle wider than the spacing is cut into at most this many rows, a sliver into at most this many slices
BALL_ROWS, BALL_SLICES = 64, 20_000


def _balls(T: np.ndarray, spacing: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Balls (centres, radii, the triangle of each) that together hold every point of every triangle, each about `spacing`
    across: one round a small triangle; one round each of the small copies a wide one is cut into; one round each slice of
    a sliver (longer than the spacing, narrower than it), cut across its longest side."""
    sp = max(float(spacing), 1e-30)
    side = np.linalg.norm(np.roll(T, -1, axis=1) - T, axis=2)                # corner k to the next
    k = np.argmax(side, axis=1)
    n = np.arange(len(T))
    edge = side[n, k]
    width = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1) / np.maximum(edge, 1e-300)
    mid = T.mean(axis=1)
    round_ = np.linalg.norm(T - mid[:, None], axis=2).max(axis=1)
    rows = np.where(width > sp, np.clip(np.ceil(edge / sp), 1, BALL_ROWS), 1).astype(np.int64)
    cut = np.where((width <= sp) & (edge > sp), np.clip(np.ceil(edge / sp), 1, BALL_SLICES), 1).astype(np.int64)
    out = [(mid[one], round_[one], one) for one in [np.flatnonzero((rows == 1) & (cut == 1))]]
    for m in np.unique(rows[rows > 1]).tolist():
        sel = np.flatnonzero(rows == m)
        ij = np.array([(i + s, j + s) for s, top in ((1 / 3, m), (2 / 3, m - 1)) for i in range(top) for j in range(top - i)]) / m
        a, b, c = T[sel, 0][:, None], T[sel, 1][:, None], T[sel, 2][:, None]
        out.append(((a + ij[None, :, :1] * (b - a) + ij[None, :, 1:] * (c - a)).reshape(-1, 3),
                    np.repeat(round_[sel] / m, len(ij)), np.repeat(sel, len(ij))))
    sel = np.flatnonzero(cut > 1)
    if len(sel):
        own = np.repeat(sel, cut[sel])
        i = np.arange(len(own)) - np.repeat(np.cumsum(cut[sel]) - cut[sel], cut[sel])
        a, b, c = T[own, k[own]], T[own, (k[own] + 1) % 3], T[own, (k[own] + 2) % 3]
        along = (b - a) / edge[own][:, None]
        off = (c - a) - np.einsum("ij,ij->i", c - a, along)[:, None] * along
        out.append((a + ((i + 0.5) / cut[own])[:, None] * (b - a) + 0.5 * off,
                    0.5 * np.hypot(edge[own] / cut[own], width[own]), own))
    C, r, own = (np.concatenate([o[j] for o in out]) for j in range(3))
    return C, r * (1.0 + 1e-9), own


def _samples(T: np.ndarray, spacing: float) -> tuple[np.ndarray, np.ndarray]:
    """Points on every triangle, with the triangle each belongs to, so that every point of every
    triangle lies within about `spacing` of one of its own samples: the corners and the centre;
    points no farther apart than `spacing` along each side (a long sliver - a CAD face's fan
    triangle - is covered by its sides, every point of it being within its width of one); and a
    barycentric lattice over a triangle wider than `spacing`. Deterministic."""
    n = len(T)
    sp = max(float(spacing), 1e-30)
    pts = [T.reshape(-1, 3), T.mean(axis=1)]
    owner = [np.repeat(np.arange(n), 3), np.arange(n)]
    for k in range(3):
        a, b = T[:, k], T[:, (k + 1) % 3]
        steps = np.clip(np.ceil(np.linalg.norm(b - a, axis=1) / sp), 1, 20_000).astype(np.int64)
        for st in np.unique(steps[steps > 1]).tolist():
            sel = np.flatnonzero(steps == st)
            w = (np.arange(1, st, dtype=np.float64) / st)[None, :, None]
            pts.append((a[sel][:, None, :] + w * (b[sel] - a[sel])[:, None, :]).reshape(-1, 3))
            owner.append(np.repeat(sel, st - 1))
    # the lattice: as many rows as the triangle is WIDE (twice its area over its longest side) in
    # samples, never more than 64 - its sides are sampled above
    area2 = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    edge = np.max(np.linalg.norm(T - np.roll(T, 1, axis=1), axis=2), axis=1)
    width = area2 / np.maximum(edge, 1e-300)
    m = np.where(width > sp, np.clip(np.ceil(edge / sp), 1, SAMPLE_ROWS), 1).astype(np.int64)
    for mm in np.unique(m[m > 1]).tolist():
        sel = np.flatnonzero(m == mm)
        ij = np.array([(i, j) for i in range(mm + 1) for j in range(mm + 1 - i)], dtype=np.float64) / mm
        a = T[sel, 0][:, None, :]
        ab = (T[sel, 1] - T[sel, 0])[:, None, :]
        ac = (T[sel, 2] - T[sel, 0])[:, None, :]
        lat = a + ij[None, :, 0:1] * ab + ij[None, :, 1:2] * ac
        pts.append(lat.reshape(-1, 3))
        owner.append(np.repeat(sel, len(ij)))
    return np.concatenate(pts), np.concatenate(owner)


# ------------------------------------------------------------------------------- the grid ----
@dataclass
class WrapGrid:
    origin: np.ndarray                # the centre of cube (0, 0, 0)
    h: float
    shape: tuple[int, int, int]

    @property
    def n(self) -> int:
        return int(np.prod(self.shape))

    def centres(self, flat: np.ndarray) -> np.ndarray:
        ijk = np.stack(np.unravel_index(flat, self.shape), axis=1).astype(np.float64)
        return self.origin + ijk * self.h

    def index_of(self, P: np.ndarray) -> np.ndarray:
        q = np.rint((np.asarray(P, dtype=np.float64).reshape(-1, 3) - self.origin) / self.h)
        q = np.clip(q.astype(np.int64), 0, np.asarray(self.shape) - 1)
        return np.ravel_multi_index(q.T, self.shape)


def grid_for(lo, hi, r: float, *, cubes: int = WRAP_GRID_CUBES,
             per_r: float = WRAP_CUBES_PER_R) -> tuple[WrapGrid, float]:
    """The wrap's grid round the box lo..hi for a wrap distance r: cubes of r / 2.5, a border of
    r + 4 cubes all round, never more than `cubes` cubes. Returns (grid, r) - r grown to `per_r`
    cubes when the cap holds the grid coarser than r asks for."""
    lo, hi = np.asarray(lo, dtype=np.float64), np.asarray(hi, dtype=np.float64)
    size = np.maximum(hi - lo, 1e-12)
    h = float(r) / WRAP_CUBES_PER_R
    for _ in range(12):
        pad = r + 4.0 * h
        n = np.ceil((size + 2.0 * pad) / h) + 1
        if float(np.prod(n)) <= cubes:
            break
        h *= (float(np.prod(n)) / cubes) ** (1.0 / 3.0) * 1.01
        r = max(r, per_r * h)
    pad = r + 4.0 * h
    shape = tuple(int(v) for v in np.ceil((size + 2.0 * pad) / h) + 1)
    return WrapGrid(origin=lo - pad, h=h, shape=shape), float(r)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- the distance ----
def wrap_distance(diag: float) -> float:
    """THE WRAP DISTANCE (LAD-cfd-6), from the geometry alone: the surface's diagonal over
    WRAP_DIAG_SHARE (about half a standard wall cell)."""
    return float(diag) / WRAP_DIAG_SHARE


# ------------------------------------------------------------------------------ the wrap ----
def wrap_surface(T: np.ndarray, labels: np.ndarray, *, distance: float | None = None,
                 cubes: int | None = None) -> WrapResult:
    """Wrap the triangles T (n, 3, 3, metres), each named by `labels`, from outside: the flow is round
    the body, reached from the grid's border. `distance` overrides the rule; None = LAD-cfd-6."""
    T = np.asarray(T, dtype=np.float64).reshape(-1, 3, 3)
    labels = np.asarray(labels, dtype=object).reshape(-1)
    if len(T) < 4 or len(labels) != len(T):
        raise WrapError("the surface holds too few triangles to wrap")
    cubes = int(cubes or WRAP_GRID_CUBES)
    lo, hi = T.reshape(-1, 3).min(axis=0), T.reshape(-1, 3).max(axis=0)
    diag = float(np.linalg.norm(hi - lo))
    r = float(distance) if distance else wrap_distance(diag)
    how = "rule" if not distance else "given"
    tries: list[dict] = []
    for attempt in range(WRAP_RETRIES + 1):
        grid, r = grid_for(lo, hi, r, cubes=cubes)
        field_ = _Field(T, grid)
        reached, why = field_.flood(r)
        row = {"distance_m": r, "cube_m": grid.h, "cubes": grid.n, "reached": reached,
               **({"why": why} if why else {})}
        tries.append(row)
        if reached:
            # FLOW ROUND A BODY MUST STAY OUTSIDE IT: when the flood went in through a gap wider
            # than 2r, the space a wider wrap seals off is reached. Most of the body reached so is
            # a body whose inside the flow reached: the wrap closes twice as wide a gap and tries again
            share = field_.inside_reached_share(r, min(INSIDE_PROBE * r, diag / WRAP_MAX_DIAG_SHARE))
            row["inside_reached_share"] = round(share, 4)
            if share > INSIDE_REACHED_SHARE and attempt < WRAP_RETRIES \
                    and 2.0 * r <= diag / WRAP_MAX_DIAG_SHARE:
                row["why"] = (f"the flow reached the inside of the body ({share:.0%} of it, at a "
                              "wider wrap)")
                r *= 2.0
                continue
            if share > INSIDE_REACHED_SHARE:
                raise WrapError(f"the flow reaches the inside of the body through an opening wider "
                                f"than {2000.0 * r:.3g} mm ({share:.0%} of the body), so a wrap would "
                                "mesh the body hollow")
            break
        raise WrapError(why or "the flow round the body found no free space")
    verts, faces = field_.skin(r)
    verts, faces = _oriented(verts, faces, field_)
    target = _skin_target(verts, faces, r)
    # the coarsening is kept only closed; a coarsening that opened the skin is tried again a step
    # gentler (1.6 and 2.5 times the triangles), and only when every step opens it is the full skin
    # kept (and then never past MAX_SKIN_TRIANGLES x 2.5: the engines read every triangle)
    for t in (target, int(target * 1.6), int(target * 2.5)):
        if len(faces) <= t * 1.2:
            break
        v2, f2 = _decimate(verts, faces, t)
        try:
            _check_closed(v2, f2)
            verts, faces = v2, f2
            break
        except WrapError:
            logger.info("cfd wrap: the skin coarsened to %d triangles was not closed", t)
    _check_closed(verts, faces)
    named = _names(verts, faces, field_, labels)
    report = _measure(verts, faces, named, field_, r, labels)
    report.update({"distance_rule": RULE_DISTANCE, "flow": "external", "distance_m": r, "distance_from": how,
                   "cube_m": grid.h, "grid": list(grid.shape), "tries": tries, "diag_m": diag})
    import hashlib
    report["skin_sha256"] = hashlib.sha256(np.ascontiguousarray(verts, dtype=np.float64).tobytes()
                                           + np.ascontiguousarray(faces, dtype=np.int64).tobytes()).hexdigest()
    return WrapResult(verts=verts, faces=faces, labels=named, report=report)


class _Field:
    """The grid, the distance of every cube centre to the surface, the fluid side and the skin's
    field. One per (surface, grid)."""

    def __init__(self, T: np.ndarray, grid: WrapGrid) -> None:
        from scipy import ndimage

        from meshpipeline.cad.inside_space import Grid, raster
        self.T, self.grid = T, grid
        h = grid.h
        # the cubes the surface passes through (conservative: no path crosses it unmarked); the
        # raster is in cube-box terms, so a box grid whose cube CENTRES are ours is half a cube off
        box = Grid(origin=grid.origin - 0.5 * h, h=h, shape=grid.shape)
        wall = np.zeros(grid.n, dtype=bool)
        wall[raster(T, box)] = True
        self.wall = wall.reshape(grid.shape)
        # the distance of every centre: from the wall's cubes (EDT) away from the surface, and
        # EXACT within the band the wrap reads (computed once, for the widest r it may use)
        approx = ndimage.distance_transform_edt(~self.wall).astype(np.float32) * np.float32(h)
        self.approx = approx
        self.sd = SurfaceDistance(T, spacing=h)
        self.d = approx.copy()
        self._band_m = 0.0
        self.fluid: np.ndarray = np.zeros(grid.shape, dtype=bool)

    def exact_band(self, upto: float) -> None:
        """Exact distances for every centre the wall's EDT puts within `upto` (+ 2 cubes)."""
        if upto <= self._band_m:
            return
        h = self.grid.h
        sel = np.flatnonzero((self.approx.reshape(-1) <= upto + 2.0 * h)
                             & (self.approx.reshape(-1) > self._band_m + 2.0 * h
                                if self._band_m > 0 else True))
        if len(sel):
            d, _t = self.sd.query(self.grid.centres(sel))
            self.d.reshape(-1)[sel] = d.astype(np.float32)
        self._band_m = upto

    def flood(self, r: float) -> tuple[bool, str]:
        """The fluid side at wrap distance r: the free space joined to the grid's border."""
        from scipy import ndimage
        self.r = r
        self.exact_band(r)
        lab, _n = ndimage.label(self.d > r)
        border = np.unique(np.concatenate([
            lab[0].ravel(), lab[-1].ravel(), lab[:, 0].ravel(), lab[:, -1].ravel(),
            lab[:, :, 0].ravel(), lab[:, :, -1].ravel()]))
        border = border[border > 0]
        if not len(border):
            return False, "the flow round the body found no free space at the grid's border"
        self.fluid = np.isin(lab, border)
        return True, ""

    def skin(self, r: float) -> tuple[np.ndarray, np.ndarray]:
        """The skin: the zero level of the distance to the wrapped fluid's edge. The fluid side's
        own edge lies where the exact distance to the surface is r, so a point's distance to the
        nearest fluid-side cube, less that cube's own distance to the surface beyond r, is its
        distance to that edge; less r, the field is minus the exact distance to the surface on the
        fluid side wherever the surface was sound (the skin lies on it, to well under a cube), and
        positive across every gap the wrap closed. Every sheet the flow wets on both sides is kept
        as a slab about 1.5 cubes thick."""
        from scipy import ndimage
        h = self.grid.h
        dist_f, idx = ndimage.distance_transform_edt(~self.fluid, return_indices=True)
        near = np.ravel_multi_index(tuple(idx), self.grid.shape)
        del idx
        phi = (dist_f.astype(np.float32) * np.float32(h)) - self.d.reshape(-1)[near].reshape(self.grid.shape)
        del dist_f, near
        self.sheets = self._sheet_faces(r)
        if len(self.sheets):
            sd = SurfaceDistance(self.T[self.sheets], spacing=h)
            sel = np.flatnonzero(self.d.reshape(-1) <= 1.0 * h)
            if len(sel):
                # (phi is no less than minus a centre's own distance here, at most a cube: a sheet
                # farther than 1.75 cubes changes nothing)
                ds, _t = sd.query(self.grid.centres(sel), within=1.75 * h)
                flat = phi.reshape(-1)
                flat[sel] = np.maximum(flat[sel], (0.75 * h - ds).astype(np.float32))
        self.phi = phi
        return _contour(phi, self.grid)

    def inside_reached_share(self, r: float, R: float) -> float:
        """Of the body as a wrap at R reads it (all the space it does not reach from the border),
        the share that is space the wrap at R seals off but the flow at r reaches: the body's
        inside, reached through gaps between 2r and 2R wide."""
        from scipy import ndimage
        if R <= r:
            return 0.0
        free_R = self.d > R
        lab, _n = ndimage.label(free_R)
        border = np.unique(np.concatenate([
            lab[0].ravel(), lab[-1].ravel(), lab[:, 0].ravel(), lab[:, -1].ravel(),
            lab[:, :, 0].ravel(), lab[:, :, -1].ravel()]))
        outside_R = np.isin(lab, border[border > 0])
        sealed = free_R & ~outside_R & self.fluid
        body_R = int(np.count_nonzero(~outside_R))
        return float(np.count_nonzero(sealed)) / body_R if body_R else 0.0

    def _sheet_faces(self, r: float) -> np.ndarray:
        """The faces the flow wets on BOTH sides: a point just off each side is on the fluid side."""
        T = self.T
        c = T.mean(axis=1)
        n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
        nl = np.linalg.norm(n, axis=1)
        ok = nl > 0
        n[ok] /= nl[ok][:, None]
        off = r + 1.5 * self.grid.h
        flat = self.fluid.reshape(-1)
        a = flat[self.grid.index_of(c + off * n)]
        b = flat[self.grid.index_of(c - off * n)]
        return np.flatnonzero(ok & a & b)


def _contour(phi: np.ndarray, grid: WrapGrid) -> tuple[np.ndarray, np.ndarray]:
    """The zero level of phi as triangles (VTK's flying edges), points merged."""
    import vtk
    from vtk.util import numpy_support as ns
    img = vtk.vtkImageData()
    nx, ny, nz = grid.shape
    img.SetDimensions(nx, ny, nz)
    img.SetSpacing(grid.h, grid.h, grid.h)
    img.SetOrigin(*[float(v) for v in grid.origin])
    # VTK's point order runs x fastest: the (i, j, k) array is written k-major
    arr = ns.numpy_to_vtk(np.ascontiguousarray(phi.transpose(2, 1, 0)).ravel(), deep=True,
                          array_type=vtk.VTK_FLOAT)
    arr.SetName("phi")
    img.GetPointData().SetScalars(arr)
    fe = vtk.vtkFlyingEdges3D()
    fe.SetInputData(img)
    fe.SetValue(0, 0.0)
    fe.ComputeNormalsOff()
    fe.ComputeGradientsOff()
    fe.ComputeScalarsOff()
    fe.Update()
    clean = vtk.vtkCleanPolyData()
    clean.SetInputConnection(fe.GetOutputPort())
    clean.PointMergingOn()
    clean.SetTolerance(0.0)
    clean.Update()
    out = clean.GetOutput()
    V = ns.vtk_to_numpy(out.GetPoints().GetData()).astype(np.float64) if out.GetNumberOfPoints() else np.zeros((0, 3))
    polys = ns.vtk_to_numpy(out.GetPolys().GetConnectivityArray()) if out.GetNumberOfPolys() else np.zeros(0, dtype=np.int64)
    F = np.asarray(polys, dtype=np.int64).reshape(-1, 3)
    if not len(F):
        raise WrapError("the wrap found no surface between the flow and the part")
    # drop slivers of no area (two corners on one grid edge)
    a = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    F = F[a > (grid.h * 1e-6) ** 2]
    return V, F


def _pieces(F: np.ndarray, nv: int) -> np.ndarray:
    """The connected piece of every face (shared corners join faces)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    m = len(F)
    rows = np.repeat(np.arange(m), 3)
    g = coo_matrix((np.ones(3 * m), (rows, F.reshape(-1))), shape=(m, nv)).tocsr()
    adj = g @ g.T
    _n, lab = connected_components(adj, directed=False)
    return lab


def _oriented(V: np.ndarray, F: np.ndarray, fld: _Field) -> tuple[np.ndarray, np.ndarray]:
    """Every piece of the skin turned so its faces point out of the body, into the flow (the side phi
    is negative on is the fluid's), and the pieces that enclose less than MIN_PIECE_CUBES cubes
    dropped as grid noise."""
    from scipy import ndimage
    lab = _pieces(F, len(V))
    h = fld.grid.h
    keep = np.zeros(len(F), dtype=bool)
    flip = np.zeros(len(F), dtype=bool)
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    cen = (a + b + c) / 3.0
    nrm = np.cross(b - a, c - a)
    area2 = np.linalg.norm(nrm, axis=1)
    vol6 = np.einsum("ij,ij->i", a, np.cross(b, c))
    for k in np.unique(lab).tolist():
        sel = lab == k
        if abs(float(vol6[sel].sum())) / 6.0 < MIN_PIECE_CUBES * h ** 3:
            continue
        keep[sel] = True
        idx = np.flatnonzero(sel)
        big = idx[np.argsort(-area2[idx], kind="stable")[:64]]
        u = nrm[big] / np.maximum(area2[big], 1e-300)[:, None]
        fwd = ((cen[big] + 0.75 * h * u) - fld.grid.origin) / h
        back = ((cen[big] - 0.75 * h * u) - fld.grid.origin) / h
        pf = ndimage.map_coordinates(fld.phi, fwd.T, order=1, mode="nearest")
        pb = ndimage.map_coordinates(fld.phi, back.T, order=1, mode="nearest")
        # the normal points toward falling phi, out of the body into the flow (an STL body's own convention)
        rising = int(np.sum(pf > pb)) * 2 >= len(big)
        if rising:
            flip[sel] = True
    F = F[keep].copy()
    fl = flip[keep]
    F[fl] = F[fl][:, ::-1]
    used = np.unique(F)
    remap = np.full(len(V), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    return V[used], remap[F]


def _skin_target(V: np.ndarray, F: np.ndarray, r: float) -> int:
    """About the triangles of edge r the skin's area holds (an equilateral triangle of edge r is
    sqrt(3)/4 r^2), within MIN_SKIN_TRIANGLES..MAX_SKIN_TRIANGLES."""
    area = float(np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1).sum()) / 2.0
    n = int(area / (np.sqrt(3.0) / 4.0 * (SKIN_EDGE_SHARE * r) ** 2)) if r > 0 else MAX_SKIN_TRIANGLES
    return max(MIN_SKIN_TRIANGLES, min(MAX_SKIN_TRIANGLES, n))


def _decimate(V: np.ndarray, F: np.ndarray, target: int) -> tuple[np.ndarray, np.ndarray]:
    import vtk
    from vtk.util import numpy_support as ns
    pd = _polydata(V, F)
    # VTK's topology-preserving decimation: it never splits the surface or opens it (its quadric
    # decimation left open and shared edges on a pipe's wrap, lab 2 Nov)
    dec = vtk.vtkDecimatePro()
    dec.SetInputData(pd)
    dec.SetTargetReduction(max(0.0, min(0.95, 1.0 - target / max(len(F), 1))))
    dec.PreserveTopologyOn()
    dec.SplittingOff()
    dec.BoundaryVertexDeletionOff()
    dec.Update()
    out = dec.GetOutput()
    V2 = ns.vtk_to_numpy(out.GetPoints().GetData()).astype(np.float64)
    F2 = np.asarray(ns.vtk_to_numpy(out.GetPolys().GetConnectivityArray()), dtype=np.int64).reshape(-1, 3)
    return V2, F2


def _polydata(V: np.ndarray, F: np.ndarray):
    import vtk
    from vtk.util import numpy_support as ns
    pts = vtk.vtkPoints()
    pts.SetData(ns.numpy_to_vtk(np.ascontiguousarray(V), deep=True))
    cells = vtk.vtkCellArray()
    off = np.arange(0, 3 * len(F) + 1, 3, dtype=np.int64)
    cells.SetData(ns.numpy_to_vtkIdTypeArray(off, deep=True),
                  ns.numpy_to_vtkIdTypeArray(np.ascontiguousarray(F.reshape(-1), dtype=np.int64), deep=True))
    pd = vtk.vtkPolyData()
    pd.SetPoints(pts)
    pd.SetPolys(cells)
    return pd


def _edge_keys(F: np.ndarray, *, directed: bool) -> np.ndarray:
    a = np.concatenate([F[:, 0], F[:, 1], F[:, 2]]).astype(np.int64)
    b = np.concatenate([F[:, 1], F[:, 2], F[:, 0]]).astype(np.int64)
    if not directed:
        a, b = np.minimum(a, b), np.maximum(a, b)
    n = int(F.max()) + 1 if len(F) else 1
    return a * n + b


def edge_counts(F: np.ndarray) -> tuple[int, int, int]:
    """(edges on one face, edges on two, edges on three or more), undirected."""
    _u, cnt = np.unique(_edge_keys(F, directed=False), return_counts=True)
    return int(np.sum(cnt == 1)), int(np.sum(cnt == 2)), int(np.sum(cnt > 2))


def _check_closed(V: np.ndarray, F: np.ndarray) -> None:
    """Closed and manifold: every edge on exactly two faces, and the two run it opposite ways."""
    one, _two, many = edge_counts(F)
    if one or many:
        raise WrapError(f"the wrapped surface is not closed ({one} open and {many} shared edges)")
    _u, cnt = np.unique(_edge_keys(F, directed=True), return_counts=True)
    if int(np.sum(cnt > 1)):
        raise WrapError("the wrapped surface's faces do not all turn the same way")


# --------------------------------------------------------------------------- names, measures --
def _names(V: np.ndarray, F: np.ndarray, fld: _Field, labels: np.ndarray) -> np.ndarray:
    """Each face of the skin named after the face of the original nearest its centre."""
    cen = V[F].mean(axis=1)
    _d, t = fld.sd.query(cen)
    return labels[t]


def _measure(V: np.ndarray, F: np.ndarray, named: np.ndarray, fld: _Field, r: float,
             labels: np.ndarray) -> dict:
    """THE DEVIATION (LAD-cfd-6): how far the skin lies from the original, at every corner of the
    skin - the largest and the 95th percentile, over the skin where it lies on the original and
    over all of it - and the BRIDGED spots: connected stretches of skin farther than
    BRIDGE_CUBES cubes from the original, each with its place, size, widest distance and the
    patch it was named after. Then the other way: the wetted original's distance from the skin."""
    h = fld.grid.h
    dv, _t = fld.sd.query(V)
    tol = BRIDGE_CUBES * h
    on = dv <= tol
    out: dict = {"rule": RULE_DISTANCE, "skin_triangles": int(len(F)), "skin_points": int(len(V)),
                 "max_m": float(dv.max()) if len(dv) else 0.0,
                 "p95_m": float(np.percentile(dv, 95)) if len(dv) else 0.0,
                 "max_on_cad_m": float(dv[on].max()) if on.any() else 0.0,
                 "p95_on_cad_m": float(np.percentile(dv[on], 95)) if on.any() else 0.0,
                 "bridge_threshold_m": float(tol)}
    far = ~on
    spots: list[dict] = []
    if far.any():
        fbad = np.flatnonzero(far[F].any(axis=1))
        sub = F[fbad]
        lab = _pieces(sub, len(V))
        a = np.linalg.norm(np.cross(V[sub[:, 1]] - V[sub[:, 0]], V[sub[:, 2]] - V[sub[:, 0]]), axis=1) / 2.0
        for k in np.unique(lab).tolist():
            sel = lab == k
            pv = np.unique(sub[sel])
            worst = float(dv[pv].max())
            if worst <= tol:
                continue
            names, counts = np.unique(named[fbad[sel]], return_counts=True)
            spots.append({"centre_m": [round(float(x), 6) for x in V[pv].mean(axis=0)],
                          "area_m2": float(a[sel].sum()), "max_m": worst,
                          "patch": str(names[int(np.argmax(counts))])})
        spots.sort(key=lambda s: (-s["max_m"], -s["area_m2"]))
    out["bridged_spots"] = len(spots)
    out["spots"] = spots[:MAX_SPOTS]
    out["bridged_area_m2"] = float(sum(s["area_m2"] for s in spots))
    out["skin_area_m2"] = float(np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]),
                                               axis=1).sum() / 2.0)
    # the other way: the wetted original (a sample off either side on the fluid side) from the skin
    T = fld.T
    c = T.mean(axis=1)
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    nl = np.linalg.norm(n, axis=1)
    ok = nl > 0
    n[ok] /= nl[ok][:, None]
    flat = fld.fluid.reshape(-1)
    off = r + 1.5 * h
    wet = ok & (flat[fld.grid.index_of(c + off * n)] | flat[fld.grid.index_of(c - off * n)])
    if wet.any():
        skin = SurfaceDistance(V[F], spacing=h)
        dw, _t2 = skin.query(c[wet])
        out["cad_to_skin_max_m"] = float(dw.max())
        out["cad_to_skin_p95_m"] = float(np.percentile(dw, 95))
        out["smoothed_faces"] = int(np.sum(dw > tol))
    out["wetted_faces"] = int(wet.sum())
    out["dry_faces"] = int(len(T) - wet.sum())
    out["sheet_faces"] = int(len(getattr(fld, "sheets", ())))
    out["patches"] = {str(k): int(v) for k, v in zip(*np.unique(named, return_counts=True))}
    one, two, many = edge_counts(F)
    out["closed"] = one == 0 and many == 0
    out["pieces"] = int(len(np.unique(_pieces(F, len(V)))))
    return out


# ---------------------------------------------------------------------------- the words ----
def _mm(m: float) -> str:
    mm = float(m) * 1000.0
    if mm >= 100:
        return f"{mm:.0f} mm"
    if mm >= 10:
        return f"{mm:.1f} mm"
    return f"{mm:.2g} mm"


__all__ = ["MAX_SPOTS", "RULE_DISTANCE", "SurfaceDistance", "WrapError", "WrapResult",
           "edge_counts", "grid_for", "wrap_distance", "wrap_surface"]
