# Responsibility: a closed triangle surface that crosses or lies on itself at a few spots is mended there only: a slit of
#   no width is joined (its two walls go, the metal beside them is one), and the triangles round each other spot are cut out
#   and the opening closed again with triangles between its own edge points.
# Boundaries: numpy only, no gmsh; no point is added, and none moves but along the edge of a slit onto the one it lies on;
#   everything outside the spots stays as it was. A spot
#   that does not come right with a small opening gets a wider one, up to a limit; what is still wrong after that is the
#   caller's to see (it checks the surface before using it).
# Collaborates with: cad/crossings and engineer/surface_cross (where it crosses), engineer/surface_remesh (the caller).
from __future__ import annotations

from typing import Any

import numpy as np

#: rounds of cutting and closing; each spot still wrong is opened one ring wider than the last time
ROUNDS = 10
#: an opening's edge longer than this many points is not closed (the fill's cost grows with its cube)
LOOP_MAX = 600
#: the triangles cut out may be this share of the surface's area together: past it, this is no local mend
AREA_SHARE = 0.10
#: a mend stops after so many rounds that left no fewer faults (22 Dec: a radiator of 250,000 triangles was mended for
#: over seven minutes, its later rounds for nothing); it has no clock
NO_GAIN_ROUNDS = 3


def crossing_pairs(xyz: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """(n, 2) triangles that pass through or lie on each other."""
    from meshpipeline.cad.crossings import find_crossings
    from meshpipeline.engineer import surface_cross as CROSS

    got = [np.asarray(find_crossings(xyz, tri).pairs), CROSS.folded(xyz, tri), CROSS.through_a_corner(xyz, tri)]
    return np.unique(np.sort(np.vstack([np.asarray(g, dtype=np.int64).reshape(-1, 2) for g in got]), axis=1), axis=0)


#: more openings than this at once: the whole surface is searched instead of round each
SPOTS_MAX = 200


def _pairs_after(xyz: np.ndarray, tri: np.ndarray, was: np.ndarray, pairs: np.ndarray) -> np.ndarray:
    """crossing_pairs of a surface changed at a few spots, searched there only (22 Dec: 11 crossings among 240,000 triangles
    were mended in 84 s, nearly all of it searches of the whole surface after each round). `was`: the row each triangle
    had before, -1 for a new one; `pairs`: what crossed then. Two triangles that both were there cross as they did."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    now = np.full(int(max(was.max(initial=-1), pairs.max(initial=-1))) + 1, -1, dtype=np.int64)
    kept = np.flatnonzero(was >= 0)
    now[was[kept]] = kept
    old = now[pairs]
    old = old[(old >= 0).all(axis=1)]
    new = np.flatnonzero(was < 0)
    if not len(new):
        return np.unique(np.sort(old, axis=1), axis=0)
    ends = tri[new]
    n = len(xyz)
    _k, of = connected_components(coo_matrix((np.ones(2 * len(new)), (ends[:, [0, 0]].ravel(), ends[:, [1, 2]].ravel())),
                                             shape=(n, n)), directed=False)
    spots = np.unique(of[ends[:, 0]])
    if len(spots) > SPOTS_MAX:
        return crossing_pairs(xyz, tri)
    lo, hi = xyz[tri].min(axis=1), xyz[tri].max(axis=1)
    near = np.zeros(len(tri), dtype=bool)
    for k in spots.tolist():
        mine = new[of[ends[:, 0]] == k]
        near |= (lo <= hi[mine].max(axis=0)).all(axis=1) & (hi >= lo[mine].min(axis=0)).all(axis=1)
    rows = np.flatnonzero(near)
    got = rows[crossing_pairs(xyz, tri[rows])]
    got = got[(was[got] < 0).any(axis=1)]
    return np.unique(np.sort(np.vstack([old, got]), axis=1), axis=0)


def _faults(xyz: np.ndarray, tri: np.ndarray, pairs: np.ndarray | None = None) -> tuple[np.ndarray, int]:
    """The triangles at fault, and how many faults: crossings, and edges that are not between two triangles."""
    pairs = crossing_pairs(xyz, tri) if pairs is None else pairs
    e = np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    _u, inv, count = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    odd = np.flatnonzero(count[np.asarray(inv).ravel()] != 2) % max(len(tri), 1)
    return np.unique(np.concatenate([pairs.ravel(), odd])).astype(np.int64), len(pairs) + int((count != 2).sum())


def open_edges(tri: np.ndarray) -> np.ndarray:
    """The edges, as the triangles run, that no triangle runs back along."""
    he = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    n = int(tri.max()) + 1
    k, back = he[:, 0] * n + he[:, 1], he[:, 1] * n + he[:, 0]
    keys, inv = np.unique(np.concatenate([k, back]), return_inverse=True)
    net = np.zeros(len(keys), dtype=np.int64)
    np.add.at(net, np.asarray(inv).ravel(), np.repeat([1, -1], len(k)))
    left = np.repeat(np.arange(len(keys)), np.maximum(net, 0))
    return np.column_stack([keys[left] // n, keys[left] % n])


#: two walls of a slit are one place where they stand off each other by less than this share of the part's size: any width
#: the part was drawn with is more, and a slit that has one stays open
NO_WIDTH = 1e-6


def join_slits(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, pairs: np.ndarray, held: np.ndarray,
               lying: set[tuple[int, int]] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[list[int]]]:
    """(triangles, the face of each, the row each had before (-1: a corner of it moved), the faces of each slit joined).
    A SLIT OF NO WIDTH IS JOINED, NOT CUT OPEN (22 Dec: its two walls lie on each other, so any triangles between the
    points round them do too; the opening grew past the slit and took 1 mm off the part): the points round one wall become
    those of the other, and both walls go. Nothing is between them, so the part keeps its shape. Only where those points
    are the same places one to one, and close the rest. `lying`: the pairs of faces that lie on each other in the CAD (None:
    there is none, their triangles say it); `held`: faces that stay."""
    was, done = np.arange(len(tri)), []
    near = NO_WIDTH * float(np.linalg.norm(np.ptp(xyz[np.unique(tri)], axis=0))) if len(tri) else 0.0
    of = face[pairs]
    of = np.unique(np.sort(of[of[:, 0] != of[:, 1]], axis=1), axis=0)
    if lying is not None:
        of = of[[tuple(k) in lying for k in of.tolist()]] if len(of) else of
    beside: dict[int, set[int]] = {}
    for a, b in of.tolist():
        beside.setdefault(a, set()).add(b)
        beside.setdefault(b, set()).add(a)
    while beside:
        side, todo = {(first := next(iter(beside))): 0}, [first]
        while todo:
            for g in beside.pop(f := todo.pop(), ()):
                if g not in side:
                    side[g] = 1 - side[f]
                    todo.append(g)
        walls = [[f for f in side if side[f] == k] for k in (0, 1)]
        if np.isin(held, sorted(side)).any() or any(side[a] == side[b] for a, b in of.tolist() if a in side):
            continue
        on = [np.isin(face, w) for w in walls]
        rim = _open(tri[on[0] | on[1]])
        ends = [np.intersect1d(rim, tri[k]) for k in on]
        a, b = np.setdiff1d(ends[0], ends[1]), np.setdiff1d(ends[1], ends[0])
        if len(a) != len(b):
            continue
        to = np.arange(len(xyz))
        if len(a):
            far = np.linalg.norm(xyz[b][:, None] - xyz[a][None], axis=2)
            pick = far.argmin(axis=1)
            if len(np.unique(pick)) < len(a) or far.min(axis=1).max() > near or np.isin(tri[np.isin(face, held)], b).any():
                continue
            if lying is None and any(_distance(p, xyz[tri[w]]).min() > near for k, w in ((0, on[1]), (1, on[0])) for p in xyz[np.unique(tri[on[k]])]):
                continue
            to[b] = a[pick]
        new = to[tri]
        keep = ~(on[0] | on[1])
        t = new[keep]
        if len(_open(new[~keep])) or (t[:, 0] == t[:, 1]).any() or (t[:, 1] == t[:, 2]).any() or (t[:, 0] == t[:, 2]).any():
            continue
        was = np.where((t != tri[keep]).any(axis=1), -1, was[keep])
        tri, face = t, face[keep]
        done.append(sorted(int(f) for f in side))
    return tri, face, was, done


def _open(tri: np.ndarray) -> np.ndarray:
    """The edges of these triangles, as they run, that none of them runs back along."""
    he = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    n = int(tri.max(initial=0)) + 1
    return he[~np.isin(he[:, 0] * n + he[:, 1], he[:, 1] * n + he[:, 0])]


def mend(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, pairs: np.ndarray | None = None,
         locked: np.ndarray | None = None, lying: set[tuple[int, int]] | None = None) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """(triangles, the face of each, {spots, cut_share, left, slits}) of the surface with its slits of no width joined and
    its other crossings cut out and closed. `slits`: the faces of each one joined (`lying`: join_slits). `locked`: the faces whose
    triangles stay (another body's mesh stands on them too)."""
    held = np.zeros(0, dtype=np.int64) if locked is None else np.asarray(locked)
    tri, face = np.asarray(tri, dtype=np.int64).copy(), np.asarray(face).copy()
    area = _areas(xyz, tri)
    total, cut, spots = float(area.sum()), 0.0, 0
    ring = np.zeros(len(xyz), dtype=np.int64)          # how wide the last opening round each point was
    pairs = crossing_pairs(xyz, tri) if pairs is None else np.asarray(pairs, dtype=np.int64).reshape(-1, 2)
    tri, face, was, slits = join_slits(xyz, tri, face, pairs, held, lying)
    if slits:
        pairs = _pairs_after(xyz, tri, was, pairs)
    bad, wrong = _faults(xyz, tri, pairs)
    best = (wrong, tri, face, 0, 0.0)
    no_gain = 0
    for _round in range(ROUNDS):
        if not wrong or no_gain >= NO_GAIN_ROUNDS:
            break
        # the opening: the triangles at fault and as many rings round them as this place has had already, plus one
        take = np.zeros(len(tri), dtype=bool)
        take[bad] = True
        want = int(ring[tri[bad]].max()) + 1
        need = np.zeros(len(xyz), dtype=np.int64)
        np.maximum.at(need, tri[bad].ravel(), np.repeat(ring[tri[bad]].max(axis=1) + 1, 3))
        for _ in range(want):
            at = need > 0
            hit = at[tri].any(axis=1)
            take |= hit
            nxt = np.zeros_like(need)
            np.maximum.at(nxt, tri[hit].ravel(), np.repeat(need[tri[hit]].max(axis=1) - 1, 3))
            need = nxt
        take &= ~np.isin(face, held)
        if not take.any():
            break
        cut += float(_areas(xyz, tri[take]).sum())
        if cut > AREA_SHARE * total:
            break
        tri, face, n, done, was = _reclose(xyz, tri, face, take)
        spots = max(spots, n)
        ring[done] += 1
        pairs = _pairs_after(xyz, tri, was, pairs)
        bad, wrong = _faults(xyz, tri, pairs)
        no_gain += 1
        if wrong < best[0]:
            best, no_gain = (wrong, tri, face, spots, cut), 0
    left, tri, face, spots, cut = best
    return tri, face, {"spots": spots, "cut_share": cut / max(total, 1e-300), "left": left, "slits": slits}


def mend_at(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, places: np.ndarray
            ) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """The surface opened and closed again round each of `places`, points where the volume mesher said two of its
    pieces meet that no crossing test sees (a sliver lying a hair over its neighbour)."""
    did: dict[str, Any] = {"spots": 0, "cut_share": 0.0, "left": 0, "slits": []}
    for at in np.asarray(places, dtype=float).reshape(-1, 3):
        d = _distance(at, xyz[tri])
        near = np.argsort(d, kind="stable")[:4]
        near = near[d[near] <= max(2.0 * float(d[near[0]]), 1e-9)]
        t2, f2, one = mend(xyz, tri, face, np.column_stack([near, np.roll(near, 1)]))
        if (one["spots"] or one["slits"]) and one["left"] == 0:
            tri, face = t2, f2
            did = {"spots": did["spots"] + one["spots"], "cut_share": did["cut_share"] + one["cut_share"], "left": 0,
                   "slits": [*did["slits"], *one["slits"]]}
    return tri, face, did


def _distance(at: np.ndarray, q: np.ndarray) -> np.ndarray:
    """How far the point `at` lies from each triangle (n, 3, 3)."""
    n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
    size = np.linalg.norm(n, axis=1)
    n = n / np.maximum(size, 1e-300)[:, None]
    h = np.einsum("ij,ij->i", at - q[:, 0], n)
    inside = size > 0
    out = np.full(len(q), np.inf)
    for k in range(3):
        a, e = q[:, k], q[:, (k + 1) % 3] - q[:, k]
        inside &= np.einsum("ij,ij->i", np.cross(e, at - a), n) >= 0
        s = np.clip(np.einsum("ij,ij->i", at - a, e) / np.maximum(np.einsum("ij,ij->i", e, e), 1e-300), 0, 1)
        out = np.minimum(out, np.linalg.norm(at - a - s[:, None] * e, axis=1))
    return np.where(inside, np.abs(h), out)


def _areas(xyz: np.ndarray, tri: np.ndarray) -> np.ndarray:
    p = xyz[tri]
    return 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)


def _reclose(xyz: np.ndarray, tri: np.ndarray, face: np.ndarray, take: np.ndarray
             ) -> tuple[np.ndarray, np.ndarray, int, np.ndarray, np.ndarray]:
    """The surface with the taken triangles gone and every opening closed; the openings; the points of their edges; the
    row each triangle had before (-1: new)."""
    gone, mine = tri[take], face[take]
    # the opening's edges, the way the triangles cut out had them (the fill goes the same way round)
    he = np.vstack([gone[:, [0, 1]], gone[:, [1, 2]], gone[:, [2, 0]]])
    own = np.tile(np.arange(len(gone)), 3)
    n = len(xyz)
    key, back = he[:, 0] * n + he[:, 1], he[:, 1] * n + he[:, 0]
    rim = ~np.isin(key, back)
    new_t, new_f = close_rims(xyz, he[rim], own[rim], strict=False)
    loops = count_loops(he[rim])
    keep = ~take
    out_t = np.vstack([tri[keep], new_t])
    out_f = np.concatenate([face[keep], mine[new_f]])
    # two triangles on the same three points, back to back, close nothing between them: both go
    s = np.sort(out_t, axis=1)
    _u, inv, count = np.unique(s, axis=0, return_inverse=True, return_counts=True)
    twin = count[np.asarray(inv).ravel()] == 2
    was = np.concatenate([np.flatnonzero(keep), np.full(len(new_t), -1, dtype=np.int64)])
    return out_t[~twin], out_f[~twin], loops, np.unique(gone), was[~twin]


def _loops(rim: np.ndarray) -> list[tuple[list[int], list[int]]]:
    """The directed edges `rim` as closed loops: (their points in order, the row of each point's edge). A rim that
    touches itself at a point gives several; an edge on no loop is left out."""
    nxt: dict[int, list[tuple[int, int]]] = {}
    for row, (a, b) in enumerate(rim.tolist()):
        nxt.setdefault(a, []).append((b, row))
    out: list[tuple[list[int], list[int]]] = []
    while nxt:
        path = [next(iter(nxt))]
        rows: list[int] = []
        place = {path[0]: 0}
        while path:
            a = path[-1]
            outs = nxt.get(a)
            if not outs:                                    # a dead end: this edge is on no loop
                del place[path.pop()]
                if rows:
                    rows.pop()
                continue
            b, row = outs.pop()
            if not outs:
                del nxt[a]
            rows.append(row)
            if b in place:
                k = place[b]
                out.append((path[k:], rows[k:]))
                for q in path[k + 1:]:
                    del place[q]
                path, rows = path[:k + 1], rows[:k]
            else:
                place[b] = len(path)
                path.append(b)
    return out


def count_loops(rim: np.ndarray) -> int:
    return len(_loops(rim))


def close_rims(xyz: np.ndarray, rim: np.ndarray, own: np.ndarray | None = None, *, strict: bool = True,
               only_rings: bool = False) -> tuple[Any, np.ndarray]:
    """(triangles closing every loop of the open edges `rim` (as the triangles beside them, now there or cut out, ran),
    what `own` holds for the edge each belongs to). `strict`: the triangles beside the rim are still there, so the
    closing runs the other way round, a loop too long to close gives (None, ...), and two loops whose closings pass
    through each other (the inside and the outside edge of a pipe's end) are closed as the ring between them. `only_rings`: those rings alone."""
    own = np.arange(len(rim)) if own is None else np.asarray(own)
    loops = [(np.array(p), np.array(r)) for p, r in _loops(rim) if len(p) >= 3]
    fills = []
    for points, rows in loops:
        got = _fill(xyz, points)
        if got is None and strict and not only_rings:
            return None, np.zeros(0, dtype=np.int64)
        fills.append(None if got is None else (got[0], own[rows[got[1]]]))
    done: set[int] = set()
    if strict and sum(x is not None for x in fills) > 1:
        of = np.concatenate([np.full(len(x[0]), i) for i, x in enumerate(fills) if x is not None])
        hit = of[_through(xyz, np.vstack([x[0] for x in fills if x is not None]))]
        for i, j in np.unique(np.sort(hit, axis=1), axis=0).tolist() if len(hit) else []:
            if i == j or i in done or j in done or _faces(xyz, loops[i][0]) @ _faces(xyz, loops[j][0]) >= 0:
                continue
            ring = _ring(xyz, *loops[i], *loops[j])
            if ring is not None:
                fills[i], fills[j] = (ring[0], own[ring[1]]), None
                done |= {i, j}
    if only_rings:
        fills = [x if i in done else None for i, x in enumerate(fills)]
    kept = [x for x in fills if x is not None]
    tris = np.vstack([np.zeros((0, 3), dtype=np.int64), *(t for t, _o in kept)])
    return tris[:, ::-1] if strict else tris, np.concatenate([own[:0], *(o for _t, o in kept)])


def _faces(xyz: np.ndarray, loop: np.ndarray) -> np.ndarray:
    """The way a loop faces, as long as the area it goes round."""
    c = xyz[loop] - xyz[loop].mean(axis=0)
    return np.cross(c, np.roll(c, -1, axis=0)).sum(axis=0) / 2.0


def _through(xyz: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """(n, 2) closings that pass through each other, or lie over each other in one plane: a point just over and just
    under each triangle is looked for past the others' planes."""
    q = xyz[tri]
    n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
    size = np.linalg.norm(n, axis=1)
    big = np.sqrt(np.maximum(size, 1e-300))
    n = n / np.maximum(size, 1e-300)[:, None]
    mid = q.mean(axis=1)
    out = [crossing_pairs(xyz, tri)]
    lo, hi = q.min(axis=1), q.max(axis=1)
    for i in range(len(tri)):
        near = np.flatnonzero((lo <= mid[i]).all(axis=1) & (hi >= mid[i]).all(axis=1)
                              | (np.abs(n @ n[i]) > 0.999))
        near = near[near != i]
        d = np.einsum("ij,ij->i", mid[i] - q[near, 0], n[near])
        near = near[np.abs(d) <= 1e-3 * np.maximum(big[near], big[i])]
        if not len(near):
            continue
        p = mid[i]
        side = np.array([np.einsum("ij,ij->i", np.cross(q[near, (k + 1) % 3] - q[near, k], p - q[near, k]), n[near])
                         for k in range(3)])
        over = near[(side > 0).all(axis=0)]
        out.append(np.column_stack([np.full(len(over), i), over]))
    return np.vstack(out)


def _ring(xyz: np.ndarray, p: np.ndarray, pr: np.ndarray, q: np.ndarray, qr: np.ndarray
          ) -> tuple[np.ndarray, np.ndarray] | None:
    """Two loops closed by the band between them: one line that goes round the first, over to the second where they
    are nearest, round it and back, filled as any loop is. (triangles, the row each belongs to)."""
    d = np.linalg.norm(xyz[p][:, None, :] - xyz[q][None, :, :], axis=2)
    i, j = np.unravel_index(int(np.argmin(d)), d.shape)
    p, pr, q, qr = np.roll(p, -i), np.roll(pr, -i), np.roll(q, -j), np.roll(qr, -j)
    got = _fill(xyz, np.concatenate([p, p[:1], q, q[:1]]))
    if got is None:
        return None
    t = got[0]
    flat = (t[:, 0] == t[:, 1]) | (t[:, 1] == t[:, 2]) | (t[:, 0] == t[:, 2])
    return t[~flat], np.concatenate([pr, pr[:1], qr, qr[:1]])[got[1]][~flat]


def _fill(xyz: np.ndarray, loop: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """The closed line of points `loop` filled with triangles between them: the choice with the least area plus the
    least folding (dynamic programming over the line's parts). ((n-2, 3) points, the loop edge each belongs to)."""
    n = len(loop)
    if n < 3 or n > LOOP_MAX:
        return None
    if n == 3:
        return loop[None, :], np.array([0])
    p = xyz[loop]
    # the way the opening faces, for a fill that does not turn over
    c = p - p.mean(axis=0)
    out = np.cross(c, np.roll(c, -1, axis=0)).sum(axis=0)
    size = float(np.linalg.norm(out))
    out = out / size if size > 0 else out
    cost = np.zeros((n, n))
    pick = np.zeros((n, n), dtype=np.int64)
    for span in range(2, n):
        i = np.arange(0, n - span)
        k = i + span
        m = i[:, None] + np.arange(1, span)[None, :]
        a, b, d = p[i][:, None, :], p[m], p[k][:, None, :]
        nv = np.cross(b - a, d - a)
        ar = np.linalg.norm(nv, axis=2)
        e2 = ((b - a) ** 2).sum(2) + ((d - b) ** 2).sum(2) + ((d - a) ** 2).sum(2)
        sliver = np.where(ar < 1e-6 * e2, e2, 0.0)       # a flat triangle is worse than any fold
        w = ar * 2.0 - nv @ out + sliver + cost[i[:, None], m] + cost[m, k[:, None]]
        j = np.argmin(w, axis=1)
        cost[i, k] = w[np.arange(len(i)), j]
        pick[i, k] = m[np.arange(len(i)), j]
    tris, edge, todo = [], [], [(0, n - 1)]
    while todo:
        lo, hi = todo.pop()
        if hi - lo < 2:
            continue
        mid = int(pick[lo, hi])
        tris.append((loop[lo], loop[mid], loop[hi]))
        edge.append(lo if mid - lo == 1 else (mid if hi - mid == 1 else lo))
        todo += [(lo, mid), (mid, hi)]
    return np.array(tris, dtype=np.int64), np.array(edge, dtype=np.int64)
