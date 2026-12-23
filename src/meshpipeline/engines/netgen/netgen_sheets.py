# Responsibility: Part the places where the fluid's skin touches itself along a line or at a point, so that every edge Netgen reads belongs to two triangles.
# Owns: which triangles about such an edge bound the same fluid, and how far each side is drawn back.
# Boundaries: runs inside the netgen interpreter beside netgen_mesh.py - it imports only numpy and scipy, never meshpipeline. It closes no hole and joins nothing.
# Collaborates with: engines/netgen/netgen_mesh.py (calls it on the welded surface).
"""Netgen stops on an edge four triangles share ("Get neighbourpoints failed"): two round bodies that touch along a line
leave the fluid with one, and so does a cut whose two sides end at one line (mesh hunt, 22 Dec: a part and a pneumatic
shaper with no mesh at all). The triangles about the edge are read in order: two that follow each other with fluid between
them are one side of the contact. Each side gets corners of its own, drawn a little back into its fluid."""
from __future__ import annotations

import numpy as np

#: how far a side is drawn back, in lengths of the weld that joins corners (a few times it would be joined again)
BACK = 20.0
#: two triangles about an edge stand at one angle within this many radians
SAME_TURN = 1e-6
#: a stretch of fluid all round an edge but for this much (radians) is two sheets folded past each other: it is none
FOLDED = 0.5


def _corner_sides(F: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(the edge number of every triangle side, the edges, how many triangles use each); row 3 t + k is side k of t."""
    e = np.sort(np.stack([F, np.roll(F, -1, axis=1)], axis=2).reshape(-1, 2), axis=1)
    edges, of, uses = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    return np.asarray(of).ravel(), edges, uses


def _in_turn(turn: np.ndarray, opens: np.ndarray) -> list[int] | None:
    """The triangles in the order they stand about the edge, one that opens fluid first, opening and closing by turns -
    those at one angle in whichever order that takes. None when there is no such order."""
    left, row, last = np.argsort(turn, kind="stable").tolist(), [], None
    while left:
        level = [i for i in left if turn[i] - turn[left[0]] <= SAME_TURN]
        pick = next((i for i in level if last is not None and opens[i] != last), level[0])
        left.remove(pick)
        row.append(pick)
        last = opens[pick]
    if not opens[row[0]]:
        row = row[1:] + row[:1]
    return row if all(bool(opens[i]) == (n % 2 == 0) for n, i in enumerate(row)) else None


def _pairs_about(X: np.ndarray, F: np.ndarray, rows: np.ndarray, a: int, b: int
                 ) -> list[tuple[int, int, np.ndarray]]:
    """The sides `rows` that meet at the edge a-b, paired: the two of a pair have fluid between them (the normals point
    out of it), with the direction from the edge into the middle of that fluid. Nothing when fluid and metal do not
    alternate about the edge."""
    axis = (X[b] - X[a]) / max(float(np.linalg.norm(X[b] - X[a])), 1e-300)
    t, k = rows // 3, rows % 3
    third = X[F[t, (k + 2) % 3]] - X[a]
    out = third - (third @ axis)[:, None] * axis
    u = out[0] / max(float(np.linalg.norm(out[0])), 1e-300)
    v = np.cross(axis, u)
    turn = np.arctan2(out @ v, out @ u) % (2.0 * np.pi)
    # a triangle that runs b -> a has its normal toward falling angles, so the fluid lies at the rising ones: it opens a
    # stretch of fluid, and one that runs a -> b closes it
    opens = F[t, k] == b
    if 2 * int(opens.sum()) != len(opens):
        return []
    row = _in_turn(turn, opens)
    if row is not None:
        two = list(zip(row[::2], row[1::2]))
    else:
        # sheets a weld has folded through one another by a hair: each closes the last stretch opened before it
        row, two, held = np.argsort(turn, kind="stable").tolist() * 2, [], []
        for i in row:
            if opens[i] and i not in held and all(i != q[0] for q in two):
                held.append(i)
            elif not opens[i] and held and all(i != q[1] for q in two):
                two.append((held.pop(), i))
    got = []
    for i, j in two:
        wide = (turn[j] - turn[i]) % (2.0 * np.pi)
        half = turn[i] + (0.5 * wide if wide < 2.0 * np.pi - FOLDED else 0.0)
        got.append((int(rows[i]), int(rows[j]), np.cos(half) * u + np.sin(half) * v))
    return got


def _halved(X: np.ndarray, F: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points, triangles, the triangle each came from) with every edge of more than two triangles halved: a line of
    contact one edge long has both its ends on both sides, and only its middle can be parted."""
    of, edges, uses = _corner_sides(F)
    many = np.flatnonzero(uses > 2)
    at = np.full(len(edges), -1, np.int64)
    at[many] = len(X) + np.arange(len(many))
    X = np.concatenate([X, X[edges[many]].mean(axis=1)])
    m = at[of].reshape(-1, 3)
    cut = (m >= 0).any(axis=1)
    rows, own = [F[~cut]], [np.flatnonzero(~cut)]
    for t in np.flatnonzero(cut):
        ring = [int(v) for k in range(3) for v in (F[t, k], m[t, k]) if v >= 0]
        k = next(i for i, v in enumerate(ring) if v == m[t][m[t] >= 0][0])         # (a fan from a middle: none is flat)
        ring = ring[k:] + ring[:k]
        fan = [(ring[0], ring[i], ring[i + 1]) for i in range(1, len(ring) - 1)]
        rows.append(np.array(fan, F.dtype))
        own.append(np.full(len(fan), t))
    return X, np.concatenate(rows), np.concatenate(own)


def sheets_apart(X: np.ndarray, F: np.ndarray, weld: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """(points, triangles, the triangle each came from, contacts parted). `X`, `F`: a closed skin with its normals out of
    the fluid, corners closer than `weld` already one. As given when every edge has two triangles and every corner one
    side."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    as_given = X, F, np.arange(len(F)), 0
    if not len(F) or (_corner_sides(F)[2] % 2).any():
        return as_given                                             # (an open skin: which side is which is not known)
    X, F, own = _halved(X, F)
    of, edges, uses = _corner_sides(F)
    order = np.argsort(of, kind="stable")
    at = np.concatenate([[0], np.cumsum(uses)])
    two = order[at[:-1][uses == 2][:, None] + np.arange(2)] if (uses == 2).any() else np.zeros((0, 2), np.int64)
    pairs, inward = [two], np.zeros((F.size, 3))                     # (inward: at a corner, into its own fluid)

    def corner(row: np.ndarray, v: np.ndarray) -> np.ndarray:
        t = row // 3
        return 3 * t + np.argmax(F[t] == v[:, None], axis=1)
    for e in np.flatnonzero(uses > 2):
        rows = order[at[e]:at[e + 1]]
        got = _pairs_about(X, F, rows, int(edges[e, 0]), int(edges[e, 1]))
        for r, _r, into in got:
            inward[corner(np.array([r, r]), edges[e])] += into
        pairs.append(np.array([g[:2] for g in got] if got else [(rows[0], r) for r in rows[1:]], np.int64).reshape(-1, 2))
    p = np.concatenate(pairs)
    ends = edges[of[p[:, 0]]]
    link = np.concatenate([np.column_stack([corner(p[:, 0], ends[:, k]), corner(p[:, 1], ends[:, k])]) for k in (0, 1)])
    n, side = connected_components(coo_matrix((np.ones(len(link)), (link[:, 0], link[:, 1])), shape=(F.size, F.size)),
                                   directed=False)
    point = np.zeros(n, np.int64)
    point[side] = F.ravel()
    many = np.bincount(point, minlength=len(X))[point] > 1
    if not many.any():
        return as_given
    new, G = X[point].copy(), side.reshape(-1, 3)
    T = new[G]
    normal = 0.5 * np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    out, into = np.zeros((n, 3)), np.zeros((n, 3))
    np.add.at(into, side, inward)
    for k in range(3):
        np.add.at(out, G[:, k], normal)
    # (at a corner that only touches at a point there is no edge to read: against its faces' normals)
    back = np.where((np.linalg.norm(into, axis=1) > 1e-3)[:, None], into, -out)
    back /= np.maximum(np.linalg.norm(back, axis=1), 1e-300)[:, None]
    new[many] += BACK * weld * back[many]
    # a side with no fluid in it (a film whose two faces are each cut the other way) is now a piece of its own
    _n, piece = connected_components(coo_matrix((np.ones(2 * len(G)), (G[:, [0, 1]].ravel(), G[:, [1, 2]].ravel())),
                                                shape=(n, n)), directed=False)
    piece = piece[G[:, 0]]
    size = np.bincount(piece, np.linalg.norm(normal, axis=1), _n)
    holds = np.bincount(piece, np.einsum("ij,ij->i", T[:, 0] - T[0, 0], np.cross(T[:, 1] - T[0, 0], T[:, 2] - T[0, 0])),
                        _n) / 6.0
    full = (np.abs(holds) > weld * size)[piece]
    if full.any():
        G, own = G[full], own[full]
    return new, G, own, int(len(np.unique(point[many])))


def inside(X: np.ndarray, F: np.ndarray, p: np.ndarray) -> bool:
    """Whether the point lies in what the closed skin bounds (the solid angle its triangles fill, seen from there)."""
    a, b, c = (X[F[:, k]] - p for k in range(3))
    la, lb, lc = (np.linalg.norm(q, axis=1) for q in (a, b, c))
    up = np.einsum("ij,ij->i", a, np.cross(b, c))
    down = la * lb * lc + np.einsum("ij,ij->i", a, b) * lc + np.einsum("ij,ij->i", b, c) * la \
        + np.einsum("ij,ij->i", c, a) * lb
    return bool(abs(np.arctan2(up, down).sum()) > np.pi)            # (half the solid angle: 2 pi inside, 0 outside)
