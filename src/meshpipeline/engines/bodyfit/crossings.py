# Responsibility: Find the triangles of a surface that cross another triangle of it, on every core, and again only where the surface changed since it was last asked.
# Owns: the pair search by boxes on a grid (box_pairs), the crossing test of two triangles (seg_hits_tri, crossing_pairs), and the search kept from one asking to the next (Crossings).
# Boundaries: numpy and threads on (points, triangles); what a crossing means and what is done about it are the caller's.
# Collaborates with: engines/in_order.py (the cores), engines/vec3.py (the products), engines/bodyfit/prism_layers.py (the filler surface over the layers), engines/bodyfit/bodyfit_mesh.py (the wall as meshed), engines/bodyfit/internal_mesh.py (the surface with its caps).
from __future__ import annotations

from collections.abc import Callable, Iterator

import numpy as np

from meshpipeline.engines.in_order import at_once, in_order
from meshpipeline.engines.vec3 import cross, dot, length

#: a share of a length or an angle (rad) under which two corners, or a segment and a plane, are one to rounding
ROUNDING = 1e-9
#: candidate pairs judged at once (its memory: about 0.4 KB a pair)
CROSS_BLOCK = 100_000
#: a core takes at least this many triangles of the search
SLAB_ROWS = 4_000
#: cells a side of the coarse grid that tells which triangles are near a change
NEAR_CELLS = 128


def seg_hits_tri(A, B, P0, P1, P2) -> np.ndarray:
    """(k,) whether segment A-B crosses triangle (P0, P1, P2) strictly inside both (Moller-Trumbore, vectorised). A segment
    in the triangle's own plane to ROUNDING does not go through it, whatever the size and the unit: against a fixed 1e-14
    two neighbours of 5 mm on one flat blade face "crossed", their corners 1e-16 mm off its plane, and the fan's wall was
    stopped for it (22 Dec). Triangles lying on each other are flat_overlaps'."""
    d = B - A
    e1, e2 = P1 - P0, P2 - P0
    h = cross(d, e2)
    det = dot(e1, h)
    n = length(cross(e1, e2))
    # (a triangle no wider than rounding is a line: nothing goes through it)
    flat = n <= ROUNDING * np.maximum(dot(e1, e1), dot(e2, e2))
    ok = ~flat & (np.abs(det) > ROUNDING * length(d) * n)
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = A - P0
    u = inv * dot(s, h)
    q = cross(s, e1)
    v = inv * dot(d, q)
    w = inv * dot(e2, q)
    return ok & (u > ROUNDING) & (v > ROUNDING) & (u + v < 1 - ROUNDING) & (w > ROUNDING) & (w < 1 - ROUNDING)


def _grid_cells(lo, hi, origin, s, dims) -> tuple[np.ndarray, np.ndarray]:
    """(cell key, row) of every cell of the grid (origin, cell size s, dims cells a side) that the boxes cover."""
    i0 = np.floor((lo - origin) / s).astype(np.int64)
    n = np.floor((hi - origin) / s).astype(np.int64) - i0 + 1
    keys = ((i0[:, 0] * dims[1]) + i0[:, 1]) * dims[2] + i0[:, 2]
    who = np.arange(len(lo))
    for ax, step in ((2, 1), (1, int(dims[2])), (0, int(dims[1] * dims[2]))):
        # (each box once, then again a cell further for as long as it reaches: most boxes reach none)
        more_k, more_w, left = [keys], [who], n[who, ax]
        k, w = keys, who
        while True:
            go = left > 1
            if not go.any():
                break
            k, w, left = k[go] + step, w[go], left[go] - 1
            more_k.append(k)
            more_w.append(w)
        keys, who = np.concatenate(more_k), np.concatenate(more_w)
    return keys, who


def box_pairs(lo: np.ndarray, hi: np.ndarray, block: int = CROSS_BLOCK) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """Every pair (a, b), a < b, of boxes (lo, hi per row) that meet - and some that only nearly meet - in blocks of
    about `block` pairs, each pair once. Boxes go into size classes (largest side within a power of two of the
    median's); a class's boxes and every smaller box go into a grid of that class's size, where a box covers at most
    three cells a side, and a pair is told in the one cell that holds the low corner of the two boxes' overlap."""
    n = len(lo)
    if n < 2:
        return
    span = float(np.max(hi.max(axis=0) - lo.min(axis=0))) or 1.0
    tol = 1e-9 * span
    lo = lo - tol
    hi = hi + tol
    origin = lo.min(axis=0)
    ext = (hi - lo).max(axis=1)
    s0 = max(float(np.median(ext)), span * 1e-6)
    level = np.ceil(np.log2(np.maximum(ext, s0) / s0)).astype(np.int64)
    pend_a: list = []
    pend_b: list = []
    pend_n = 0
    for lev in np.unique(level):
        s = s0 * 2.0 ** int(lev)
        while (span / s + 4) ** 3 > 2.0 ** 62:     # a cell's key fits an int64
            s *= 2.0
        dims = np.floor((hi.max(axis=0) - origin) / s).astype(np.int64) + 3
        cls = np.where(level == lev)[0]
        kc, wc = _grid_cells(lo[cls], hi[cls], origin, s, dims)
        rest = np.where(level < lev)[0]
        kr, wr = (_grid_cells(lo[rest], hi[rest], origin, s, dims) if len(rest)
                  else (np.zeros(0, np.int64), np.zeros(0, np.int64)))
        if len(kr):
            # only the cells the class's own boxes are in
            uk = np.unique(kc)
            pos = np.minimum(np.searchsorted(uk, kr), len(uk) - 1)
            m = uk[pos] == kr
            kr, wr = kr[m], wr[m]
        mem = np.concatenate([cls, rest])
        # within a cell: the class's own boxes first, then the smaller ones; a box of the class pairs with every box
        # after it in its cell
        key = np.concatenate([2 * kc, 2 * kr + 1])
        w = np.concatenate([wc, wr + len(cls)])
        del kc, wc, kr, wr
        o = np.argsort(key, kind="stable")
        key, w = key[o], w[o]
        big = (key & 1) == 0
        key >>= 1
        start = np.ones(len(key), bool)
        start[1:] = key[1:] != key[:-1]
        st = np.flatnonzero(start)
        gend = np.repeat(np.append(st[1:], len(key)), np.diff(np.append(st, len(key))))
        cnt = np.where(big, gend - np.arange(len(key)) - 1, 0)
        cum = np.cumsum(cnt)
        lm, hm = lo[mem], hi[mem]
        p0 = 0
        while p0 < len(key):
            base = cum[p0 - 1] if p0 else 0
            p1 = int(np.searchsorted(cum, base + block, side="right"))
            p1 = max(p1, p0 + 1)
            c_ = cnt[p0:p1]
            tot = int(c_.sum())
            if tot:
                p = np.repeat(np.arange(p0, p1), c_)
                q = p + 1 + (np.arange(tot) - np.repeat(np.cumsum(c_) - c_, c_))
                wa, wb = w[p], w[q]
                # the boxes meet (an axis at a time: most pairs are gone after the first)
                for ax in range(3):
                    keep = np.flatnonzero((lm[wa, ax] <= hm[wb, ax]) & (lm[wb, ax] <= hm[wa, ax]))
                    wa, wb, p = wa[keep], wb[keep], p[keep]
                corner = np.floor((np.maximum(lm[wa], lm[wb]) - origin) / s).astype(np.int64)
                ck = ((corner[:, 0] * dims[1]) + corner[:, 1]) * dims[2] + corner[:, 2]
                keep = np.flatnonzero((ck == key[p]) & (wa != wb))
                a_, b_ = mem[wa[keep]], mem[wb[keep]]
                pend_a.append(np.minimum(a_, b_))
                pend_b.append(np.maximum(a_, b_))
                pend_n += len(keep)
                if pend_n >= block:
                    yield np.concatenate(pend_a), np.concatenate(pend_b)
                    pend_a, pend_b, pend_n = [], [], 0
            p0 = p1
    if pend_n:
        yield np.concatenate(pend_a), np.concatenate(pend_b)


def _through(X: np.ndarray, x: np.ndarray, e0, e1, y: np.ndarray) -> np.ndarray:
    """(k,) whether triangle x's edge from its corner e0 to its corner e1 goes through triangle y's inside."""
    A, B = X[x, e0], X[x, e1]
    P0, P1, P2 = X[y, 0], X[y, 1], X[y, 2]
    # an edge with both ends on one side of y's plane, by more than rounding, goes through nothing: most pairs
    n = cross(P1 - P0, P2 - P0)
    da, db = dot(A - P0, n), dot(B - P0, n)
    out = np.zeros(len(x), bool)
    k = np.flatnonzero(da * db <= 0.0)
    if len(k):
        out[k] = seg_hits_tri(A[k], B[k], P0[k], P1[k], P2[k])
    return out


def _judge(X: np.ndarray, F: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The pairs (a, b) of triangles that cross, (k, 2)."""
    eq = F[a][:, :, None] == F[b][:, None, :]
    nshare = eq.sum(axis=(1, 2))
    out = []
    one = np.flatnonzero(nshare == 1)
    if len(one):
        a1, b1, e1 = a[one], b[one], eq[one]
        ka = e1.any(axis=2).argmax(axis=1)            # the shared corner's place in each row
        kb = e1.any(axis=1).argmax(axis=1)
        hit = _through(X, a1, (ka + 1) % 3, (ka + 2) % 3, b1) | _through(X, b1, (kb + 1) % 3, (kb + 2) % 3, a1)
        out.append(np.stack([a1[hit], b1[hit]], axis=1))
    none = np.flatnonzero(nshare == 0)
    if len(none):
        a0, b0 = a[none], b[none]
        hit = np.zeros(len(a0), bool)
        for x, y in ((a0, b0), (b0, a0)):
            for i, j in ((0, 1), (1, 2), (2, 0)):
                hit |= _through(X, x, i, j, y)
        out.append(np.stack([a0[hit], b0[hit]], axis=1))
    return np.concatenate(out) if out else np.zeros((0, 2), dtype=np.int64)


def crossing_pairs(X: np.ndarray, F: np.ndarray, changed: np.ndarray | None = None, judge: Callable[..., np.ndarray] = _judge) -> np.ndarray:
    """The pairs of triangles of a surface (corners X (n, 3, 3), corner ids F (n, 3)) that cross, (k, 2): two that share no
    corner (an edge of one through the other's inside), or two that share a single corner where the edge away from it goes
    through the other's inside (a step side over a knife edge through the bare wall triangle beside it, which gmsh's HXT
    stops on as "segment and facet intersect"). `changed` (bool per triangle): only the pairs with one of these in it.
    Each core takes a slab of the surface; a pair is its slab's where the two boxes first overlap. `judge` (X, F, a, b): another
    test of the pairs whose boxes meet, giving those it takes, (k, 2)."""
    n = len(F)
    if n < 2:
        return np.zeros((0, 2), dtype=np.int64)
    lo, hi = X.min(axis=1), X.max(axis=1)
    rows = np.arange(n) if changed is None else np.flatnonzero(changed | _near(lo, hi, changed))
    if len(rows) < 2:
        return np.zeros((0, 2), dtype=np.int64)
    ax = int(np.argmax(np.ptp(lo[rows], axis=0)))
    first = lo[rows, ax]
    parts = max(1, min(2 * at_once(1.0, float("inf")), len(rows) // SLAB_ROWS))
    cuts = np.unique(np.quantile(first, np.arange(1, parts) / parts, method="nearest")) if parts > 1 else first[:0]
    # the slab a triangle's box begins in and the one it ends in
    s0, s1 = np.searchsorted(cuts, first, side="right"), np.searchsorted(cuts, hi[rows, ax], side="right")

    def slab(k: int) -> np.ndarray:
        r = rows[(s0 <= k) & (s1 >= k)]
        out = [np.zeros((0, 2), dtype=np.int64)]
        for i, j in box_pairs(lo[r], hi[r]):
            a, b = r[i], r[j]
            mine = np.searchsorted(cuts, np.maximum(lo[a, ax], lo[b, ax]), side="right") == k
            if changed is not None:
                mine &= changed[a] | changed[b]
            if mine.any():
                out.append(judge(X, F, a[mine], b[mine]))
        return np.concatenate(out)
    return np.concatenate(list(in_order(slab, range(len(cuts) + 1), piece_bytes=400.0 * CROSS_BLOCK,
                                        room_bytes=float("inf"))))


def _near(lo: np.ndarray, hi: np.ndarray, changed: np.ndarray) -> np.ndarray:
    """(n,) whether a triangle's box reaches a cell of a coarse grid that a changed triangle's box reaches: no triangle
    that meets a changed one is left out."""
    origin = lo.min(axis=0)
    s = float((hi.max(axis=0) - origin).max()) / NEAR_CELLS or 1.0
    i0 = np.clip(((lo - origin) / s).astype(np.int64) - 1, 0, NEAR_CELLS - 1)
    i1 = np.clip(((hi - origin) / s).astype(np.int64) + 1, 0, NEAR_CELLS - 1)
    m = NEAR_CELLS + 1
    # how many changed boxes hold each cell: counted at the boxes' corners and summed along the axes
    held = np.zeros((m, m, m), np.int64)
    a, b = i0[changed], i1[changed] + 1
    for i, u in enumerate((a, b)):
        for j, v in enumerate((a, b)):
            for k, w in enumerate((a, b)):
                np.add.at(held, (u[:, 0], v[:, 1], w[:, 2]), 1 if (i + j + k) % 2 == 0 else -1)
    for ax in range(3):
        np.cumsum(held, axis=ax, out=held)
    # how many held cells there are in every box, the same way round
    full = np.zeros((m, m, m), np.int64)
    full[1:, 1:, 1:] = held[:-1, :-1, :-1] > 0
    for ax in range(3):
        np.cumsum(full, axis=ax, out=full)
    a, b = i0, i1 + 1
    got = np.zeros(len(lo), np.int64)
    for i, u in enumerate((a, b)):
        for j, v in enumerate((a, b)):
            for k, w in enumerate((a, b)):
                got += (-1) ** (i + j + k + 1) * full[u[:, 0], v[:, 1], w[:, 2]]
    return got > 0


def crossing_triangles(P, F) -> np.ndarray:
    """Indices of the triangles of surface (P, F) that cross another triangle (crossing_pairs)."""
    F = np.asarray(F, dtype=np.int64)
    return np.unique(crossing_pairs(np.asarray(P, dtype=float)[F], F))


class Crossings:
    """The crossing triangles of a surface that is asked for again after each change: a triangle whose corners stand where
    one stood before was judged against every other that did, so only the pairs with a new one in them are judged."""

    def __init__(self) -> None:
        self.X: np.ndarray | None = None
        self.key = np.zeros(0, np.uint64)
        self.row = np.zeros(0, np.int64)
        self.pairs = np.zeros((0, 2), dtype=np.int64)
        self._odd = np.random.default_rng(0).integers(1, 2 ** 63, 9, dtype=np.uint64) * np.uint64(2) + np.uint64(1)

    def __call__(self, P, F) -> np.ndarray:
        F = np.asarray(F, dtype=np.int64)
        X = np.asarray(P, dtype=float)[F]
        h = (np.ascontiguousarray(X).reshape(len(X), 9).view(np.uint64) * self._odd)
        h ^= h >> np.uint64(29)
        key = h.sum(axis=1, dtype=np.uint64)
        old, at = self.X, np.full(len(X), -1, dtype=np.int64)
        if old is not None and len(old) and len(X):
            pos = np.minimum(np.searchsorted(self.key, key), len(self.key) - 1)
            hit = np.flatnonzero(self.key[pos] == key)
            was = self.row[pos[hit]]
            same = (X[hit] == old[was]).all(axis=(1, 2))
            at[hit[same]] = was[same]
        got = [crossing_pairs(X, F, None if old is None else at < 0)]
        if len(self.pairs):
            now = np.full(len(old) if old is not None else 0, -1, dtype=np.int64)
            k = np.flatnonzero(at >= 0)
            now[at[k]] = k
            kept = now[self.pairs]
            got.append(kept[(kept >= 0).all(axis=1)])
        o = np.argsort(key, kind="stable")
        self.X, self.key, self.row, self.pairs = X, key[o], o, np.concatenate(got)
        return np.unique(self.pairs)


__all__ = ["CROSS_BLOCK", "Crossings", "ROUNDING", "box_pairs", "crossing_pairs", "crossing_triangles", "seg_hits_tri"]
