# Responsibility: Where a finished shell mesh is not joined and the part is: the lines on which a wall lies on another one and shares no
# nodes with it (a rib whose foot hangs on its plate, a slit through a plate), and the pieces of one body that hang on nothing at all.
# A solver sees two pieces there where the part is one.
# Boundaries: numpy and scipy on the mesh alone. It mends nothing and stops nothing; engineer/routes/sheet_fea.py tells what it finds.
# Collaborates with: engines/shell_mesh.py (the mesh), engineer/routes/sheet_fea.py.
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np

#: an open edge lies ON another wall within this share of the smallest of that wall's thickness, the edge's own length and how deep its
#: element is (its element: on a curved wall two meshes that share no nodes stand off each other by a share of their elements, and
#: behind a thin element the next one of the same wall is near)
LIES = 0.1
#: ... at these places along it
ALONG = (0.25, 0.5, 0.75)
#: a line up to this many of its own elements long is no loose line (where three walls meet, one small element may be drawn round)
SHORTEST = 1.0
#: two pieces of one wall edge to edge (a slit) turn less than this between them, a wall on another more
SLIT_DEG = 20.0


def _triangles(quads: np.ndarray, trias: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The elements as triangles, and the element each is of."""
    q = np.arange(len(quads))
    t = np.arange(len(trias)) + len(quads)
    return (np.vstack([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]], trias]).astype(np.int64), np.concatenate([q, q, t]))


def _edges(quads: np.ndarray, trias: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Every element's edges (two nodes each, the smaller number first), and the element each is of."""
    edges = np.sort(np.vstack([quads[:, [k, (k + 1) % 4]] for k in range(4)] + [trias[:, [k, (k + 1) % 3]] for k in range(3)]), axis=1)
    return edges.astype(np.int64), np.concatenate([np.tile(np.arange(len(quads)), 4), np.tile(np.arange(len(trias)), 3) + len(quads)])


def _open_edges(quads: np.ndarray, trias: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The edges of one element only, and that element."""
    edges, of = _edges(quads, trias)
    _u, first, count = np.unique(edges, axis=0, return_index=True, return_counts=True)
    at = first[count == 1]
    return edges[at], of[at]


def _near(points: np.ndarray, reach: np.ndarray, middles: np.ndarray, radius: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pairs (point, triangle) that may touch: the triangles by size, so a few large ones do not make every search wide."""
    from scipy.spatial import cKDTree

    who, what = [], []
    size = np.floor(np.log2(np.maximum(radius, 1e-300))).astype(int)
    for s in np.unique(size):
        rows = np.flatnonzero(size == s)
        got = cKDTree(middles[rows]).query_ball_point(points, reach + float(radius[rows].max()))
        n = np.array([len(g) for g in got])
        if n.sum():
            who.append(np.repeat(np.arange(len(points)), n))
            what.append(rows[np.concatenate([np.asarray(g, np.int64) for g in got if len(g)])])
    none = np.zeros(0, np.int64)
    return (np.concatenate(who), np.concatenate(what)) if who else (none, none)


def _lies_on(points: np.ndarray, tris: np.ndarray, tol: np.ndarray, slack: np.ndarray) -> np.ndarray:
    """Whether each point lies on its triangle (k, 3, 3): within tol of its plane, inside its three sides or within slack of them."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    n = np.cross(b - a, c - a)
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    ok = np.abs(((points - a) * n).sum(axis=1)) <= tol
    for p, q in ((a, b), (b, c), (c, a)):
        side = np.cross(n, q - p)                                   # (into the triangle)
        ok &= ((points - p) * side).sum(axis=1) >= -slack * np.linalg.norm(side, axis=1)
    return ok


def loose_lines(xyz: np.ndarray, quads: np.ndarray, trias: np.ndarray, wall: np.ndarray, part: Sequence | None = None) -> list[dict[str, Any]]:
    """The loose lines of a shell mesh, the longest first: {"mm" long, "at_mm" (the middle of the edge nearest its own middle), "ends_mm",
    "edges", "element" and "on" (an element of the wall that ends there, one of the wall it lies on), "slit" (two pieces of one
    wall edge to edge)}. `wall`: each element's thickness; `part`: the body each is of - bodies that only touch are not joined, and
    are not looked at."""
    quads, trias = np.asarray(quads, np.int64).reshape(-1, 4), np.asarray(trias, np.int64).reshape(-1, 3)
    if not len(quads) + len(trias):
        return []
    edges, own = _open_edges(quads, trias)
    if not len(edges):
        return []
    tri, of = _triangles(quads, trias)
    P = np.asarray(xyz, float)
    wall = np.asarray(wall, float)
    a, b = P[edges[:, 0]], P[edges[:, 1]]
    long = np.linalg.norm(b - a, axis=1)
    corners = P[tri]
    middles = corners.mean(axis=1)
    radius = np.linalg.norm(corners - middles[:, None], axis=2).max(axis=1)
    who, what = _near(0.5 * (a + b), (max(ALONG) - 0.5 + LIES) * long, middles, radius)
    keep = of[what] != own[who]
    if part is not None:
        body = np.unique(np.asarray(part), return_inverse=True)[1]
        keep &= body[of[what]] == body[own[who]]
    who, what = who[keep], what[keep]
    area = np.bincount(of, 0.5 * np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1))
    small = np.minimum(long, area[own] / np.maximum(long, 1e-300))
    tol = LIES * np.minimum(small[who], np.where(wall[of[what]] > 0, wall[of[what]], np.inf))
    # (a triangle round a node of the edge is its own wall going on: beside it is not on it)
    slack = np.where((tri[what][:, :, None] == edges[who][:, None, :]).any(axis=(1, 2)), 1e-6 * long[who], tol)
    on = np.full(len(edges), -1, np.int64)
    met = np.ones(len(edges), bool)
    for s in ALONG:
        hit = _lies_on((a + s * (b - a))[who], corners[what], tol, slack)
        there = np.zeros(len(edges), bool)
        there[who[hit]] = True
        met &= there
        on[who[hit]] = of[what[hit]]
    found = np.flatnonzero(met)
    if not len(found):
        return []
    return _runs(P, edges[found], own[found], on[found], long[found], corners, of)


def loose_pieces(xyz: np.ndarray, quads: np.ndarray, trias: np.ndarray, part: np.ndarray, solids: np.ndarray | None = None,
                 ties: Sequence[np.ndarray] = (), told: int = 12) -> list[dict[str, Any]]:
    """The pieces of a body that are not joined to the rest of it, the largest first; the largest piece of each body is the rest.
    {"elements" in it, "element" (one, where it comes nearest to the rest), "at_mm" there, "gap_mm" from there to the rest's nearest
    node, "part"}. Two shell elements are joined by a whole edge: on one node alone the one turns about the other. Shell and solid are
    joined by a shared node or by `ties`, the groups of nodes the solver is told to move together. `solids`: the tetrahedra's nodes;
    `part`: the body of each element - quads, triangles, solids - 0 for none. Past the `told` largest of a body a piece has its count and
    one of its nodes as its place. A body is one solid, so any count but one is a joint that is missing."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    def joined(pairs: np.ndarray, n: int) -> np.ndarray:
        return connected_components(coo_matrix((np.ones(len(pairs)), pairs.T), shape=(n, n)), directed=False)[1]

    P, body = np.asarray(xyz, float), np.asarray(part)
    rows = [np.asarray(e, np.int64).reshape(-1, k) for e, k in ((quads, 4), (trias, 3))]
    if solids is not None and len(solids):
        rows.append(np.asarray(solids, np.int64))
    starts = np.cumsum([0] + [len(e) for e in rows])
    sheet = int(starts[2])
    if not starts[-1]:
        return []
    edges, of = _edges(*rows[:2])
    order = np.lexsort(edges.T)
    same = np.flatnonzero((edges[order[1:]] == edges[order[:-1]]).all(axis=1))
    piece = joined(np.column_stack([of[order[same]], of[order[same + 1]]]), sheet) if sheet else np.zeros(0, np.int64)
    stars = [np.column_stack([np.repeat(e[:, 0], e.shape[1] - 1), e[:, 1:].ravel()]) for e in rows[2:]]
    stars += [np.column_stack([np.full(len(t) - 1, t[0]), t[1:]]) for t in map(np.asarray, ties) if len(t) > 1]
    if stars:
        # (a shell piece is joined to what each of its nodes that a solid or a tie holds is joined to)
        shells = int(piece.max()) + 1 if sheet else 0
        held, group = np.zeros(len(P), bool), joined(np.vstack(stars), len(P)) + shells
        held[np.unique(np.vstack(stars))] = True
        met = [np.column_stack([np.repeat(piece[s:s + len(e)], e.shape[1])[held[e.ravel()]], group[e.ravel()][held[e.ravel()]]])
               for s, e in zip(starts[:2], rows[:2], strict=True)]
        whole = joined(np.vstack(met), shells + len(P))
        piece = np.concatenate([whole[piece], *(whole[group[e[:, 0]]] for e in rows[2:])])

    def nodes(els: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The nodes of these elements, and the element each is of."""
        some = [els[(els >= starts[k]) & (els < starts[k + 1])] for k in range(len(rows))]
        return (np.concatenate([conn[m - starts[k]].ravel() for k, (conn, m) in enumerate(zip(rows, some, strict=True))]),
                np.concatenate([np.repeat(m, conn.shape[1]) for conn, m in zip(rows, some, strict=True)]))

    out: list[dict[str, Any]] = []
    for p in np.unique(body[body != 0]).tolist():
        mine = np.flatnonzero(body == p)
        ids, first, count = np.unique(piece[mine], return_index=True, return_counts=True)
        smaller = np.argsort(-count, kind="stable")[1:].tolist()
        out += [{"elements": int(count[i]), "at_mm": [round(float(x), 3) for x in P[nodes(mine[first[i]:][:1])[0][0]]], "part": p}
                for i in smaller[told:]]
        for i in smaller[:told]:
            here, els = nodes(mine[piece[mine] == ids[i]])
            rest, _els = nodes(mine[piece[mine] != ids[i]])
            gap = cKDTree(P[rest]).query(P[here])[0]
            k = int(np.argmin(gap))
            out.append({"elements": int(count[i]), "element": int(els[k]), "at_mm": [round(float(x), 3) for x in P[here[k]]],
                        "gap_mm": round(float(gap[k]), 4), "part": p})
    return sorted(out, key=lambda r: -r["elements"])


#: how many places of each kind the user reads, the largest first (Opus has every one: engineer/routes/sheet_fea)
SAID_PLACES = 3


def not_joined(pieces: Sequence[Mapping[str, Any]], lines: Sequence[Mapping[str, Any]], bodies: int) -> list[dict[str, Any]]:
    """What of a finished mesh is not joined as the CAD is, a row for each kind of it: {"what", "words" (the sentence the user reads),
    "count" there are, "of" how many there should be, "at_mm" of the largest}. [] for a mesh in as many pieces as the CAD has
    bodies, with every line joined."""
    def listed(rows: Sequence[Mapping[str, Any]], size: Callable[[Mapping[str, Any]], str], more: str) -> str:
        said = [f"{size(r)} near ({', '.join(f'{round(float(x), 1):g}' for x in r['at_mm'])}) mm" for r in rows[:SAID_PLACES]]
        said += [f"{len(rows) - SAID_PLACES:,} {more}"] if len(rows) > SAID_PLACES else []
        return " and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)

    out: list[dict[str, Any]] = []
    if pieces:
        n = bodies + len(pieces)
        out.append({"what": "the mesh is in more pieces than the CAD has bodies", "count": n, "of": bodies, "at_mm": pieces[0]["at_mm"],
                    "words": f"This mesh is in {n:,} pieces, the CAD has {bodies:,} {'body' if bodies == 1 else 'bodies'}. Joined to nothing: "
                             + listed(pieces, lambda r: f"{r['elements']:,} element{'' if r['elements'] == 1 else 's'}", "more pieces") + "."})
    for slit, one, some in ((False, "joint is", "joints are"), (True, "line inside a wall is", "lines inside a wall are")):
        if mine := [r for r in lines if bool(r["slit"]) is slit]:
            out.append({"what": "a wall is slit" if slit else "walls that meet are not joined", "count": len(mine), "of": 0, "at_mm": mine[0]["at_mm"],
                        "words": f"{len(mine):,} {one if len(mine) == 1 else some} not connected, {sum(float(r['mm']) for r in mine):.3g} mm in all: "
                                 + listed(mine, lambda r: f"{float(r['mm']):.3g} mm", "more") + "."})
    return out


def _runs(P, edges, own, on, long, corners, of) -> list[dict[str, Any]]:
    """The loose edges in lines: those that share a node, of walls that turn the same way there."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n_of = np.zeros((int(of.max()) + 1, 3))
    np.add.at(n_of, of, np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]))
    n_of /= np.maximum(np.linalg.norm(n_of, axis=1), 1e-300)[:, None]
    slit = np.abs((n_of[own] * n_of[on]).sum(axis=1)) >= np.cos(np.radians(SLIT_DEG))
    nodes, at = np.unique(edges, return_inverse=True)
    at = at.reshape(-1, 2) + len(nodes) * slit[:, None]             # (a slit and a foot that meet at a node are two lines)
    # (a slit is open on both its sides: each edge with those of the element it lies on, across the slit)
    mine = np.argsort(own, kind="stable")
    lo, hi = np.searchsorted(own[mine], on, "left"), np.searchsorted(own[mine], on, "right")
    over = [(i, int(j)) for i in np.flatnonzero(slit & (hi > lo)).tolist() for j in mine[lo[i]:hi[i]] if slit[j]]
    both = np.zeros(len(edges), bool)
    both[[i for i, _j in over]] = True
    across = np.array([(at[i, 0], at[j, 0]) for i, j in over], np.int64).reshape(-1, 2)
    link = np.vstack([at, across])
    m = 2 * len(nodes)
    line = connected_components(coo_matrix((np.ones(len(link)), (link[:, 0], link[:, 1])), shape=(m, m)), directed=False)[1][at[:, 0]]
    out = []
    for k in np.unique(line):
        rows = np.flatnonzero(line == k)
        mm = float(long[rows].sum()) * (0.5 if both[rows].any() else 1.0)
        if mm <= SHORTEST * float(np.median(long[rows])) * (1 + 1e-9):
            continue
        mid = P[edges[rows]].mean(axis=1)
        centre = np.average(mid, axis=0, weights=long[rows])
        i = int(np.argmin(np.linalg.norm(mid - centre, axis=1)))
        used, count = np.unique(edges[rows], return_counts=True)
        ends = P[used[count == 1]] if (count == 1).any() else P[used[:1]]
        out.append({"mm": round(mm, 3), "at_mm": [round(float(x), 3) for x in mid[i]], "ends_mm": np.round(ends[:2], 3).tolist(),
                    "edges": int(len(rows)), "element": int(own[rows[i]]), "on": int(on[rows[i]]), "slit": bool(slit[rows[i]])})
    return sorted(out, key=lambda r: -r["mm"])
