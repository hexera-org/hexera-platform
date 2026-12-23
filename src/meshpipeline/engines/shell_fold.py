# Responsibility: Elements of a shell mesh turned over onto the element beside them (SHMESH-mh4): found by the angle
# between neighbours, and mended where they lie - the nodes inside the spot eased apart, else the spot cut again into
# triangles over its own outline.
# Boundaries: pure numpy over the clean-up's arrays. The outline of a spot, every CAD edge and every held node stay; a
# change is kept only when nothing in the spot is turned over any more. What cannot be mended is counted and told
# (engines/shell_quality.measure), never hidden.
# Collaborates with: engines/gmsh/shell_adapter.py (calls it after the faces are joined and once more at the end),
# engines/shell_quality.py (the limits, the count in the record).
from __future__ import annotations

import numpy as np

from meshpipeline.engines import shell_quality as SQ

#: two elements of one face that share an edge are folded onto each other when their normals are more than 120 degrees
#: apart: a sheet bends that far across one edge only when an element is turned over (mesh hunt, 22 Dec: 27 of 134
#: finished shell meshes held 2 to 2,368 of them, on flat plates too, and all were called valid - every figure of an
#: element is its own, so none can see it)
FOLD_COS = -0.5
#: rings of elements round a turned one tried as the spot, the smallest that can be mended is taken
RINGS = 4
#: a spot with a longer outline is eased or left, never cut again (the best cut's cost grows with the cube)
OUTLINE_MAX = 60
#: the spot is cut in its own plane: every element round it leans less than this from it
LEAN_COS = 0.5


def _rows(quads: np.ndarray, trias: np.ndarray) -> list[list[int]]:
    return np.asarray(quads, dtype=np.int64).reshape(-1, 4).tolist() \
        + np.asarray(trias, dtype=np.int64).reshape(-1, 3).tolist()


def _areas(xyz: np.ndarray, quads: np.ndarray, trias: np.ndarray) -> np.ndarray:
    """(quads + trias, 3): each element's area vector."""
    q, t = np.asarray(quads, dtype=np.int64).reshape(-1, 4), np.asarray(trias, dtype=np.int64).reshape(-1, 3)
    a = np.cross(xyz[q[:, 2]] - xyz[q[:, 0]], xyz[q[:, 3]] - xyz[q[:, 1]])
    b = np.cross(xyz[t[:, 1]] - xyz[t[:, 0]], xyz[t[:, 2]] - xyz[t[:, 0]])
    return 0.5 * np.vstack([a, b])


def turned_pairs(xyz: np.ndarray, quads: np.ndarray, trias: np.ndarray, face: np.ndarray) -> np.ndarray:
    """(k, 2) elements (quads first) of one face that share an edge no third one has and lie folded onto each other,
    whichever way each of them is wound."""
    q, t = np.asarray(quads, dtype=np.int64).reshape(-1, 4), np.asarray(trias, dtype=np.int64).reshape(-1, 3)
    n = len(q) + len(t)
    if n < 2:
        return np.zeros((0, 2), dtype=np.int64)
    a = np.concatenate([q.ravel(), t.ravel()])
    b = np.concatenate([np.roll(q, -1, axis=1).ravel(), np.roll(t, -1, axis=1).ravel()])
    own = np.concatenate([np.repeat(np.arange(len(q)), 4), np.repeat(np.arange(len(q), n), 3)])
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    order = np.lexsort((hi, lo))
    lo, hi, own, along = lo[order], hi[order], own[order], (a < b)[order]
    first = np.r_[True, (lo[1:] != lo[:-1]) | (hi[1:] != hi[:-1])]
    at = np.flatnonzero(first)
    two = at[np.diff(np.r_[at, len(lo)]) == 2]
    i, j = own[two], own[two + 1]
    same = np.asarray(face)[i] == np.asarray(face)[j]
    i, j, turn = i[same], j[same], np.where(along[two][same] == along[two + 1][same], -1.0, 1.0)
    v = _areas(np.asarray(xyz, dtype=float), q, t)
    size = np.maximum(np.linalg.norm(v, axis=1), 1e-300)
    cos = turn * np.einsum("ij,ij->i", v[i], v[j]) / (size[i] * size[j])
    return np.stack([i, j], axis=1)[cos < FOLD_COS]


def _border(rows: list[list[int]]) -> list[tuple[int, int]] | None:
    """The sides only one element of the spot has, each the way that element runs it; None when two run one side the same
    way (they cannot be wound alike: a sheet with one side, or three elements on a side)."""
    seen: set[tuple[int, int]] = set()
    for c in rows:
        for k in range(len(c)):
            side = (c[k], c[(k + 1) % len(c)])
            if side in seen:
                return None
            seen.add(side)
    return sorted((a, b) for a, b in seen if (b, a) not in seen)


def _loop(border: list[tuple[int, int]]) -> list[int] | None:
    """The border as one closed way round that meets no corner twice; None when it is not one (a hole in the spot)."""
    step = dict(border)
    if len(step) < len(border) or len(step) < 3:
        return None
    start = border[0][0]
    loop, at = [start], step[start]
    while at != start:
        loop.append(at)
        at = step.get(at, start)
        if len(loop) > len(step):
            return None
    return loop if len(loop) == len(step) else None


def _wound_alike(rows: list[list[int]], ids: list[int]) -> list[list[int]]:
    """The elements `ids` wound one way across the edges they share (the first one's)."""
    out = {ids[0]: list(rows[ids[0]])}
    by_edge: dict[tuple[int, int], list[int]] = {}
    for e in ids:
        c = rows[e]
        for k in range(len(c)):
            a, b = c[k], c[(k + 1) % len(c)]
            by_edge.setdefault((min(a, b), max(a, b)), []).append(e)
    todo = [ids[0]]
    while todo:
        e = todo.pop()
        c = out[e]
        for k in range(len(c)):
            a, b = c[k], c[(k + 1) % len(c)]
            for o in by_edge[(min(a, b), max(a, b))]:
                if o not in out:
                    d = list(rows[o])
                    sides = {(d[m], d[(m + 1) % len(d)]) for m in range(len(d))}
                    out[o] = d[::-1] if (a, b) in sides else d
                    todo.append(o)
    return [out.get(e, list(rows[e])) for e in ids]


def _cross2(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    return (b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1]) - (b[..., 1] - a[..., 1]) * (c[..., 0] - a[..., 0])


def _simple(p: np.ndarray) -> bool:
    """The closed outline `p` (n, 2) runs round once, no side of it over another."""
    n = len(p)
    q = np.roll(p, -1, axis=0)
    i, j = np.triu_indices(n, 2)
    keep = ~((i == 0) & (j == n - 1))
    i, j = i[keep], j[keep]
    eps = 1e-12 * float(np.max(np.ptp(p, axis=0))) ** 2
    d1, d2 = _cross2(p[i], q[i], p[j]), _cross2(p[i], q[i], q[j])
    d3, d4 = _cross2(p[j], q[j], p[i]), _cross2(p[j], q[j], q[i])
    if ((d1 * d2 < 0) & (d3 * d4 < 0) & (np.minimum(np.abs(d1), np.abs(d2)) > eps)
            & (np.minimum(np.abs(d3), np.abs(d4)) > eps)).any():
        return False

    def on(d: np.ndarray, at: np.ndarray, a: np.ndarray, b: np.ndarray) -> bool:
        """A corner `at` that lies on the side a-b (`d`: twice the area the three make)."""
        between = ((at >= np.minimum(a, b)) & (at <= np.maximum(a, b))).all(axis=1)
        return bool(((np.abs(d) <= eps) & between).any())
    return not (on(d1, p[j], p[i], q[i]) or on(d2, q[j], p[i], q[i]) or on(d3, p[i], p[j], q[j])
                or on(d4, q[i], p[j], q[j]))


def _cut(p: np.ndarray) -> list[tuple[int, int, int]] | None:
    """The outline `p` (n, 2), counter-clockwise, cut into triangles on its own corners: of every way there is, the one
    whose smallest angle is largest."""
    n = len(p)
    side = np.linalg.norm(p[:, None] - p[None], axis=2)
    i, j, k = np.arange(n)[:, None, None], np.arange(n)[None, :, None], np.arange(n)[None, None, :]
    area = _cross2(p[i], p[j], p[k])
    longest = np.maximum(np.maximum(side[i, j], side[j, k]), side[i, k])
    # (the sine of the smallest angle: twice the area over the two longer sides, near enough to rank by)
    good = np.where(area > 1e-9 * longest ** 2, area / np.maximum(longest ** 2, 1e-300), -1.0)
    best = np.full((n, n), -1.0)
    via = np.full((n, n), -1, dtype=np.int64)
    for m in range(n - 1):
        best[m, m + 1] = np.inf
    # (a triangle that holds another corner of the outline is no part of a cut: its own corners then cannot all be
    # reached by triangles turned the right way, so the areas' signs are enough on a simple outline)
    for span in range(2, n):
        for a in range(n - span):
            b = a + span
            ks = np.arange(a + 1, b)
            v = np.minimum(np.minimum(best[a, ks], best[ks, b]), good[a, ks, b])
            m = int(np.argmax(v))
            best[a, b], via[a, b] = v[m], ks[m]
    if best[0, n - 1] <= 0.0:
        return None
    out: list[tuple[int, int, int]] = []
    todo = [(0, n - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        c = int(via[a, b])
        out.append((a, c, b))
        todo += [(a, c), (c, b)]
    return out


def _past(xyz: np.ndarray, rows: list[list[int]], limits: SQ.InForce) -> int:
    q = np.array([c for c in rows if len(c) == 4], dtype=np.int64).reshape(-1, 4)
    t = np.array([c for c in rows if len(c) == 3], dtype=np.int64).reshape(-1, 3)
    return (int(SQ._quad_past(SQ.quad_measures(xyz, q), limits).sum()) if len(q) else 0) \
        + (int(SQ._tria_past(SQ.tria_measures(xyz, t), limits).sum()) if len(t) else 0)


def _faces_up(xyz: np.ndarray, rows: list[list[int]], up: np.ndarray) -> bool:
    """Every corner of every element of `rows` turns about `up`."""
    for c in rows:
        p = xyz[np.asarray(c, dtype=np.int64)]
        n = np.cross(np.roll(p, -1, axis=0) - p, np.roll(p, 1, axis=0) - p)
        long2 = float(np.max(np.sum((np.roll(p, -1, axis=0) - p) ** 2, axis=1)))
        if (n @ up <= 1e-6 * long2).any():
            return False
    return True


def _eased(xyz: np.ndarray, rows: list[list[int]], held: set[int], movable: np.ndarray, project) -> np.ndarray | None:
    """The nodes of the spot that are not `held` (its border) each put in the middle of its neighbours, all at once -
    over a convex border that turns nothing over; those that may not move stay. None when none may."""
    import scipy.sparse as sp
    from scipy.sparse.linalg import spsolve

    inside = sorted(v for v in {v for c in rows for v in c} - held if movable[v])
    if not inside:
        return None
    at = {v: k for k, v in enumerate(inside)}
    sides = {(c[k], c[(k + 1) % len(c)]) for c in rows for k in range(len(c))}
    near = {(a, b) for a, b in sides} | {(b, a) for a, b in sides}
    count, rhs = np.zeros(len(inside)), np.zeros((len(inside), 3))
    i, j = [], []
    for v, o in sorted(near):
        if v not in at:
            continue
        count[at[v]] += 1.0
        if o in at:
            i.append(at[v])
            j.append(at[o])
        else:
            rhs[at[v]] += xyz[o]
    n = len(inside)
    m = sp.diags(count) - sp.coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n))
    new = np.asarray(spsolve(m.tocsc(), rhs), dtype=float).reshape(n, 3)
    if not np.isfinite(new).all():
        return None
    ids = np.array(inside, dtype=np.int64)
    if project is not None:
        new = SQ.lay_on(project, ids, new, xyz[ids])
    out = np.array(xyz)
    out[ids] = new
    return out


def unfold(xyz: np.ndarray, quads: np.ndarray, trias: np.ndarray, q_face, t_face, movable: np.ndarray, *,
           project=None, limits: SQ.InForce = SQ.IN_FORCE
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int], list[int], dict]:
    """The mesh with every element turned over onto its neighbour mended where that can be done: the smallest spot round
    it whose outline lies flat and runs round once has its inside nodes eased apart, or is cut again into triangles on
    its outline, whichever leaves fewer elements past a limit (the easing when they tie: it keeps the quads). Returns
    (nodes, quads, triangles, their faces, {"found", "mended", "left": elements still turned over})."""
    X = np.asarray(xyz, dtype=float)
    face = np.asarray(list(q_face) + list(t_face), dtype=np.int64)
    pairs = turned_pairs(X, quads, trias, face)
    told = {"found": int(len(np.unique(pairs))), "mended": 0, "left": 0}
    if not len(pairs):
        return xyz, quads, trias, list(q_face), list(t_face), told
    rows = _rows(quads, trias)
    movable = np.asarray(movable, dtype=bool)
    at_node: dict[int, list[int]] = {}
    for e, c in enumerate(rows):
        for v in c:
            at_node.setdefault(v, []).append(e)
    gone: set[int] = set()
    made: list[tuple[list[int], int]] = []
    X = np.array(X)
    # (a whole row folded over the next one is one spot, not one a pair: those that share a node belong together)
    group: dict[int, set[int]] = {}
    spot_of: dict[tuple[int, int], int] = {}
    root = list(range(len(pairs)))

    def top(k: int) -> int:
        while root[k] != k:
            root[k] = root[root[k]]
            k = root[k]
        return k
    for k, pair in enumerate(pairs.tolist()):
        for e in pair:
            for v in rows[e]:
                o = spot_of.setdefault((int(face[e]), v), k)
                root[top(k)] = top(o)
    whole: dict[int, set[int]] = {}
    for k, pair in enumerate(pairs.tolist()):
        whole.setdefault(top(k), set()).update(pair)
    for es in whole.values():
        for e in es:
            group[e] = es
    done: set[int] = set()
    for first in sorted(group):
        if first in done:
            continue
        spot = set(group[first])
        done |= spot
        if spot & gone or _clear(X, [rows[e] for e in sorted(spot)], []):
            continue                                        # (mended with the spot beside it)
        for _ring in range(RINGS):
            if spot & gone:
                break
            beside = sorted({e for s in spot for v in rows[s] for e in at_node[v] if face[e] == face[first]}
                            - spot - gone)
            got = _mend(X, rows, sorted(spot), beside, movable, project, limits)
            if got is not None:
                X, new = got
                if new is not None:
                    gone |= spot
                    made += [(c, int(face[first])) for c in new]
                break
            spot |= {e for s in spot for v in rows[s] for e in at_node[v] if face[e] == face[first]}
    nq = len(quads)
    keep_q = [e for e in range(nq) if e not in gone]
    keep_t = [e for e in range(nq, len(rows)) if e not in gone]
    Q = np.array([rows[e] for e in keep_q], dtype=np.int64).reshape(-1, 4)
    T = np.array([rows[e] for e in keep_t] + [c for c, _f in made], dtype=np.int64).reshape(-1, 3)
    qf, tf = face[keep_q].tolist(), face[keep_t].tolist() + [f for _c, f in made]
    told["left"] = int(len(np.unique(turned_pairs(X, Q, T, np.asarray(qf + tf, dtype=np.int64)))))
    told["mended"] = max(told["found"] - told["left"], 0)
    if told["left"] >= told["found"]:
        return xyz, quads, trias, list(q_face), list(t_face), {**told, "mended": 0, "left": told["found"]}
    return X, Q, T, qf, tf, told


def _clear(X: np.ndarray, spot: list[list[int]], beside: list[list[int]]) -> bool:
    """No element of `spot` is folded onto another of them, or onto one `beside` it."""
    every = [(c, 1) for c in spot] + [(c, 0) for c in beside]
    every.sort(key=lambda r: -len(r[0]))                                    # (quads first, as turned_pairs counts)
    q = np.array([c for c, _o in every if len(c) == 4], dtype=np.int64).reshape(-1, 4)
    t = np.array([c for c, _o in every if len(c) == 3], dtype=np.int64).reshape(-1, 3)
    mine = np.array([o for _c, o in every], dtype=bool)
    pairs = turned_pairs(X, q, t, np.zeros(len(every)))
    return not len(pairs) or not bool(mine[pairs].any())


def _mend(X: np.ndarray, rows: list[list[int]], ids: list[int], beside: list[int], movable: np.ndarray, project,
          limits: SQ.InForce) -> tuple[np.ndarray, list[list[int]] | None] | None:
    """(the nodes, the triangles that take the spot's place - None when its nodes were only moved), or None when this
    spot cannot be mended: something in it, or between it and the elements `beside` it, would still be turned over."""
    mine = _wound_alike(rows, ids)
    border = _border(mine)
    if not border:
        return None
    ends = X[np.asarray(border, dtype=np.int64)]
    mid = ends.reshape(-1, 3).mean(axis=0)
    up = np.cross(ends[:, 0] - mid, ends[:, 1] - mid).sum(axis=0)           # (twice the area the border holds)
    size = float(np.linalg.norm(up))
    if size <= 1e-300:
        return None
    up = up / size
    before = _past(X, mine, limits)
    near = [rows[e] for e in beside]
    ways: list[tuple[int, int, np.ndarray, list[list[int]] | None]] = []
    eased = _eased(X, mine, {v for side in border for v in side}, movable, project)
    if eased is not None and _faces_up(eased, mine, up) and _clear(eased, mine, near):
        ways.append((_past(eased, mine, limits), 0, eased, None))
    loop = _loop(border)
    inside = {v for c in mine for v in c} - set(loop or [])
    if (not ways or ways[0][0] > before) and loop is not None and len(loop) <= OUTLINE_MAX \
            and all(bool(movable[v]) for v in inside):
        p = X[np.asarray(loop, dtype=np.int64)] - mid
        x = p[1] - p[0]
        x = x - (x @ up) * up
        x = x / max(float(np.linalg.norm(x)), 1e-300)
        flat = np.stack([p @ x, p @ np.cross(up, x)], axis=1)
        cut = _cut(flat) if _simple(flat) else None
        if cut is not None:
            new = [[loop[a], loop[b], loop[c]] for a, b, c in cut]
            v = _areas(X, np.zeros((0, 4), dtype=np.int64), np.asarray(new, dtype=np.int64))
            if (v @ up > LEAN_COS * np.linalg.norm(v, axis=1)).all() and _clear(X, new, near):
                ways.append((_past(X, new, limits), 1, X, new))
    if not ways:
        return None
    _n, _k, nodes, best = min(ways, key=lambda w: (w[0], w[1]))
    return nodes, best


__all__ = ["FOLD_COS", "turned_pairs", "unfold"]
