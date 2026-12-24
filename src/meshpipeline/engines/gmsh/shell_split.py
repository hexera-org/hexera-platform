# Responsibility: A FINER PLACE ON A FINISHED SHELL, BY SPLITTING THE ELEMENTS THAT STAND THERE: each one in the place becomes
#   2 x 2 or 3 x 3, and one row round them takes up the difference, all in quads. No block of rows has to be found, no node
#   that stands is moved, and the rows that were there run on through the place: over a bend, round a hole, on any part.
# Owns: which elements round the place are cut and how (two ways: halves, where the row round the place is cut in pairs so
#   that no triangle is needed; thirds, by the nodes of the place), and where the new nodes lie (on the CAD: on the bend or
#   rim an edge runs along, else on the mid-surface).
# Boundaries: it is told the elements and the step; whether the result may be kept is engines/shell_mark's and
#   shell_region_tools.apply_tool's to judge. Geometry only, no model, no store.
# Collaborates with: engines/shell_mark.py (asks for it), engines/gmsh/shell_region_tools.py (the tool's guards).
"""SPLIT IN PLACE."""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

from meshpipeline.engines.shell_mesh import ShellMesh

#: what an edge between two elements costs when it is cut only to pair them, and one on the sheet's own rim
_PAIR, _RIM = 1.0, 1.5
#: two elements lie in one plane when their normals agree to this cosine (one degree)
_LEVEL = math.cos(math.radians(1.0))
#: a new node this much further from the straight edge than the edge is long is not put on the CAD's line (a line of
#: another feature was the nearest)
_ASTRAY = 0.25


def _key(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _sides(c: Sequence[int]) -> list[tuple[int, int]]:
    return [(c[i], c[(i + 1) % len(c)]) for i in range(len(c))]


def conn_of(mesh: ShellMesh) -> list[list[int]]:
    return [list(map(int, q)) for q in np.asarray(mesh.quads).reshape(-1, 4)] \
        + [list(map(int, t)) for t in np.asarray(mesh.trias).reshape(-1, 3)]


def linked(conn: list[list[int]], ids: Iterable[int], seed: int) -> list[int]:
    """The elements among `ids` that hang together with `seed` through one another (a place on one wall never reaches the wall
    beside it, however close it stands)."""
    ids = {int(e) for e in ids} | {int(seed)}
    at: dict[int, list[int]] = {}
    for e in ids:
        for v in conn[e]:
            at.setdefault(v, []).append(e)
    seen, todo = {int(seed)}, [int(seed)]
    while todo:
        for v in conn[todo.pop()]:
            for f in at[v]:
                if f not in seen:
                    seen.add(f)
                    todo.append(f)
    return sorted(seen)


def steps(ratio: float, most: float = 9.0, *, threes: bool = True) -> list[list[int]]:
    """The ways of cutting an element `ratio` times finer, the one that comes nearest the size asked (in mm) first: each the
    splits made one inside the other. Only those nearer than leaving it. Without `threes`, by halves alone (a sheet of triangles)."""
    ways = [w for w in ([2], [3], [2, 2], [3, 2], [2, 2, 2], [3, 3]) if threes or 3 not in w]
    asked = 1.0 / max(ratio, 1e-9)
    off = {tuple(w): abs(1.0 / math.prod(w) - asked) for w in ways}
    return [w for w in sorted(ways, key=lambda w: (off[tuple(w)], len(w)))
            if math.prod(w) <= most and off[tuple(w)] < 1.0 - asked]


# ------------------------------------------------------------------------------------------------- halves
def _pairs(ring: set[int], conn: list[list[int]], users: dict[tuple[int, int], list[int]], cut: set[tuple[int, int]]
           ) -> set[tuple[int, int]] | None:
    """The edges cut besides the place's own, so that every element round it has an even number of cut sides (then it falls into
    quads): the odd ones joined in pairs through the row round the place, or out to the sheet's rim. None when they cannot be."""
    rim = -1
    beside: dict[int, list[tuple[int, tuple[int, int], float]]] = {e: [] for e in ring}
    beside[rim] = []
    for e in ring:
        for a, b in _sides(conn[e]):
            k = _key(a, b)
            if k in cut:
                continue
            us = users[k]
            if len(us) == 1:
                beside[e].append((rim, k, _RIM))
                beside[rim].append((e, k, _RIM))
            elif len(us) == 2:
                o = us[0] if us[1] == e else us[1]
                if o in ring:
                    beside[e].append((o, k, _PAIR))
    odd = {e for e in ring if sum(_key(a, b) in cut for a, b in _sides(conn[e])) % 2}
    chosen: set[tuple[int, int]] = set()
    cost: dict[tuple[int, int], float] = {}
    done: set[int] = set()
    for root in [rim, *sorted(ring)]:
        if root in done:
            continue
        up: dict[int, tuple[int, tuple[int, int]] | None] = {root: None}
        order, extra, q = [], [], deque([root])
        while q:
            e = q.popleft()
            order.append(e)
            for o, k, w in beside[e]:
                cost[k] = w
                if o not in up:
                    up[o] = (e, k)
                    q.append(o)
                elif (back := up[e]) is None or back[1] != k:
                    extra.append((e, o, k))
        done |= set(order)
        want = {e: e in odd for e in order}
        for e in reversed(order):                       # (in a tree the pairing is the only one)
            back = up[e]
            if back is not None and want[e]:
                chosen ^= {back[1]}
                want[back[0]] = not want[back[0]]
        if root != rim and want[root]:
            return None
        # ... and round a closed row there are two: the one that cuts less
        def way(e: int, up=up) -> list[tuple[int, int]]:
            out = []
            while (back := up[e]) is not None:
                out.append(back[1])
                e = back[0]
            return out
        better = True
        while better:
            better = False
            for e, o, k in extra:
                loop = {k}
                for x in (*way(e), *way(o)):
                    loop ^= {x}
                if sum(-cost[x] if x in chosen else cost[x] for x in loop) < -1e-9:
                    chosen ^= loop
                    better = True
    return chosen


def halves(conn: list[list[int]], place: Iterable[int], mids) -> tuple[list, list, list, list] | str:
    """(quads, triangles, each one's old element, the elements gone) with the place's elements cut 2 x 2. `mids(edges)` gives a
    new node per edge; `mids.inside(weights)` one inside an element."""
    users = _users(conn)
    place = set(place)
    all_tris = all(len(c) == 3 for c in conn)          # (a sheet of triangles stays one: nothing to pair)
    while True:
        cut = {_key(a, b) for e in place for a, b in _sides(conn[e])}
        near = {f for v in {v for e in place for v in conn[e]} for f in mids.at[v]} - place
        more = {e for e in near if (at := [_key(a, b) in cut for a, b in _sides(conn[e])]).count(True) >= 3
                or at in ([True, False, True, False], [False, True, False, True])}
        if not more:
            break
        place |= more                                   # (nearly shut in by it: part of it)
    # (a triangle in the row round the place takes any number of cut sides by turning into triangles, so none may be there)
    chosen = set() if all_tris else _pairs(near, conn, users, cut)
    if chosen is None:
        return "the row round it cannot be paired"
    cut |= chosen
    quads: list[list[int]] = []
    tris: list[list[int]] = []
    of_q: list[int] = []
    of_t: list[int] = []
    gone: list[int] = []
    for e in sorted(place | near):
        c = conn[e]
        on = [_key(a, b) in cut for a, b in _sides(c)]
        n = sum(on)
        if not n:
            continue
        gone.append(e)
        m: list[int] = [mids(_key(a, b)) if o else -1 for (a, b), o in zip(_sides(c), on, strict=True)]
        q: list[list[int]] = []
        t: list[list[int]] = []
        if all_tris and n == 3:
            t = [[c[0], m[0], m[2]], [m[0], c[1], m[1]], [m[2], m[1], c[2]], [m[0], m[1], m[2]]]
        elif len(c) == 4 and n == 4 or len(c) == 3 and n == 3:
            i = mids.inside(e, [1.0 / len(c)] * len(c))
            q = [[c[j], m[j], i, m[j - 1]] for j in range(len(c))]
        elif len(c) == 4 and n == 2:
            j = next(j for j in range(4) if on[j] and (on[(j + 1) % 4] or on[(j + 2) % 4]))
            a, b, d, f = (c[(j + x) % 4] for x in range(4))
            if on[(j + 1) % 4]:                         # two sides that meet at b: three quads round a node inside
                w = [0.0] * 4
                for x, v in zip(range(4), (0.25, 0.25, 0.25, 0.25), strict=True):
                    w[(j + x) % 4] = v
                i, p, s = mids.inside(e, w), m[j], m[(j + 1) % 4]
                q = [[p, b, s, i], [a, p, i, f], [i, s, d, f]]
            else:
                p, s = m[j], m[(j + 2) % 4]
                q = [[a, p, s, f], [p, b, d, s]]
        elif len(c) == 3 and n == 1:
            j = on.index(True)
            a, b, d = (c[(j + x) % 3] for x in range(3))
            t = [[a, m[j], d], [m[j], b, d]]
        elif len(c) == 3 and n == 2:
            j = next(j for j in range(3) if on[j] and on[(j + 1) % 3])
            a, b, d = (c[(j + x) % 3] for x in range(3))
            p, s = m[j], m[(j + 1) % 3]
            q, t = ([], [[p, b, s], [a, p, d], [p, s, d]]) if all_tris else ([[a, p, s, d]], [[p, b, s]])
        else:
            return "the row round it cannot be cut into quads"
        quads += q
        tris += t
        of_q += [e] * len(q)
        of_t += [e] * len(t)
    return quads, tris, [*of_q, *of_t], gone


# ------------------------------------------------------------------------------------------------- thirds
def thirds(conn: list[list[int]], place: Iterable[int], mids) -> tuple[list, list, list, list] | str:
    """The same with the place's elements cut 3 x 3. Every node of the place is marked; an edge between two marked nodes has two
    new nodes, one with a marked end has one, a third along from it: what an element becomes follows from its marked
    corners alone, so any row round any place falls into quads."""
    marked = {v for e in place for v in conn[e]}
    while True:                                          # (three corners, or two across: the element is part of the place)
        more = set()
        for v in list(marked):
            for e in mids.at[v]:
                on = [x in marked for x in conn[e]]
                if len(on) == 4 and not all(on) and (sum(on) == 3 or on in ([True, False, True, False], [False, True, False, True])):
                    more |= set(conn[e]) - marked
        if not more:
            break
        marked |= more
    quads: list[list[int]] = []
    tris: list[list[int]] = []
    of_q: list[int] = []
    of_t: list[int] = []
    gone = sorted({e for v in marked for e in mids.at[v]})
    for e in gone:
        c = conn[e]
        on = [v in marked for v in c]
        n, k = sum(on), len(c)
        first = next(j for j in range(k) if on[j] and not on[j - 1]) if n < k else 0
        c = [c[(first + x) % k] for x in range(k)]

        def at(*w: float, e=e, first=first, k=k) -> int:
            out = [0.0] * k
            for x, share in enumerate(w):
                out[(first + x) % k] = share
            return mids.inside(e, out)

        def by(a: int, b: int) -> int:                  # the new node a third along from a to b
            return mids(_key(a, b), 1.0 / 3.0 if a < b else 2.0 / 3.0)
        q: list[list[int]] = []
        t: list[list[int]] = []
        if k == 4:
            a, b, d, f = c

            def grid(x: float, y: float) -> int:
                return at((1 - x) * (1 - y), x * (1 - y), x * y, (1 - x) * y)
            lo, hi = 1.0 / 3.0, 2.0 / 3.0
            i1 = grid(lo, lo)
            if n == 1:
                p, r = by(a, b), by(a, f)
                q = [[a, p, i1, r], [p, b, d, i1], [i1, d, f, r]]
            elif n == 2:
                p1, p2, s, r, i2, j1, j2 = by(a, b), by(b, a), by(b, d), by(a, f), grid(hi, lo), grid(lo, hi), grid(hi, hi)
                q = [[a, p1, i1, r], [p1, p2, i2, i1], [p2, b, s, i2], [r, i1, j1, f], [i1, i2, j2, j1], [i2, s, d, j2],
                     [j1, j2, d, f]]
            else:
                i2, j1, j2 = grid(hi, lo), grid(lo, hi), grid(hi, hi)
                rows = [[a, by(a, b), by(b, a), b], [by(a, f), i1, i2, by(b, d)], [by(f, a), j1, j2, by(d, b)],
                        [f, by(f, d), by(d, f), d]]
                q = [[rows[y][x], rows[y][x + 1], rows[y + 1][x + 1], rows[y + 1][x]] for y in range(3) for x in range(3)]
        else:
            a, b, d = c
            if n == 1:
                p, r = by(a, b), by(a, d)
                q, t = [[p, b, d, r]], [[a, p, r]]
            elif n == 2:
                p1, p2, s, r, i = by(a, b), by(b, a), by(b, d), by(a, d), at(0.4, 0.4, 0.2)
                q, t = [[a, p1, i, r], [p2, b, s, i], [i, s, d, r]], [[p1, p2, i]]
            else:
                ia, ib, id_ = at(0.6, 0.2, 0.2), at(0.2, 0.6, 0.2), at(0.2, 0.2, 0.6)
                q = [[a, by(a, b), ia, by(a, d)], [b, by(b, d), ib, by(b, a)], [d, by(d, a), id_, by(d, b)],
                     [by(a, b), by(b, a), ib, ia], [by(b, d), by(d, b), id_, ib], [by(d, a), by(a, d), ia, id_]]
                t = [[ia, ib, id_]]
        quads += q
        tris += t
        of_q += [e] * len(q)
        of_t += [e] * len(t)
    return quads, tris, [*of_q, *of_t], gone


def in_triangles(mesh: ShellMesh) -> ShellMesh:
    """The mesh with every four-sided element cut in two along the diagonal that leaves the better pair."""
    X, Q = np.asarray(mesh.xyz, dtype=float), np.asarray(mesh.quads, np.int64).reshape(-1, 4)
    if not len(Q):
        return mesh
    ways = [np.stack([Q[:, a], Q[:, b]], axis=1) for a, b in (([0, 1, 2], [0, 2, 3]), ([0, 1, 3], [1, 2, 3]))]
    loads = [_load(X, w.reshape(-1, 3), "tria").reshape(-1, 2).max(axis=1) for w in ways]
    cut = np.where((loads[0] <= loads[1])[:, None, None], ways[0], ways[1]).reshape(-1, 3)
    of = np.concatenate([np.repeat(np.arange(len(Q)), 2), np.arange(len(Q), mesh.n_elements)])

    def carried(v):
        return None if v is None else np.asarray(v)[of]
    out = ShellMesh(xyz=X, quads=np.zeros((0, 4), np.int64), trias=np.vstack([cut, np.asarray(mesh.trias, np.int64).reshape(-1, 3)]),
                    wall=carried(mesh.wall), mid=[mesh.mid[e] for e in of], part=[mesh.part[e] for e in of],
                    groups={g: np.flatnonzero(np.isin(of, np.asarray(es).ravel())) for g, es in mesh.groups.items()},
                    node_wall=mesh.node_wall, varies=carried(mesh.varies), zoffs=carried(mesh.zoffs), notes=list(mesh.notes),
                    part_names=dict(mesh.part_names))
    if (flip := getattr(mesh, "_flip", None)) is not None:
        vars(out)["_flip"] = np.asarray(flip, dtype=bool)[of]
    return out


# ------------------------------------------------------------------------------------------------- the new nodes
def _users(conn: list[list[int]]) -> dict[tuple[int, int], list[int]]:
    out: dict[tuple[int, int], list[int]] = {}
    for e, c in enumerate(conn):
        for a, b in _sides(c):
            out.setdefault(_key(a, b), []).append(e)
    return out


class _Nodes:
    """The nodes a split makes: one per edge and share along it, one per place inside an element."""

    def __init__(self, xyz: np.ndarray, conn: list[list[int]]):
        self.X, self.conn, self.n0 = xyz, conn, len(xyz)
        self.edge: dict[tuple[tuple[int, int], float], int] = {}
        self.pts: list[np.ndarray] = []
        #: per new node: (its edge, None) or (None, its element), and the old nodes and shares it is made of
        self.on: list[tuple[tuple[int, int] | None, int | None]] = []
        self.of: list[list[tuple[int, float]]] = []
        self.at: dict[int, list[int]] = {}
        #: the mid-surface face each cut element lies on (set where the nodes are put on the CAD)
        self.faces: dict[int, int] = {}
        for e, c in enumerate(conn):
            for v in c:
                self.at.setdefault(v, []).append(e)

    def _new(self, parts: list[tuple[int, float]], edge: tuple[int, int] | None, e: int | None) -> int:
        self.pts.append(np.sum([w * self.X[v] for v, w in parts], axis=0))
        self.on.append((edge, e))
        self.of.append(parts)
        return self.n0 + len(self.pts) - 1

    def __call__(self, k: tuple[int, int], share: float = 0.5) -> int:
        got = self.edge.get((k, round(share, 6)))
        if got is None:
            got = self.edge[(k, round(share, 6))] = self._new([(k[0], 1.0 - share), (k[1], share)], k, None)
        return got

    def inside(self, e: int, weights: Sequence[float]) -> int:
        return self._new([(v, w) for v, w in zip(self.conn[e], weights, strict=True) if w], None, e)

    def placed(self, cad: Any) -> np.ndarray:
        """Where they lie on the CAD: on the line an edge runs along (a bend between two faces, the sheet's rim), else on the
        mid-surface; as laid with no CAD."""
        P = np.asarray(self.pts, dtype=float).reshape(-1, 3)
        if cad is None or not len(P):
            return P
        out = np.asarray(cad.project(P), dtype=float).reshape(-1, 3)
        users = _users(self.conn)
        edges = [(i, k) for i, (k, _e) in enumerate(self.on) if k is not None]
        near = sorted({e for _i, k in edges for e in users[k]})
        if near:
            face = self.faces = dict(zip(near, (int(f) for f in cad.faces_at(np.asarray([self.X[self.conn[e]].mean(axis=0) for e in near]))),
                            strict=True))
            for i, k in edges:
                fs = sorted({face[e] for e in users[k]})
                if len(users[k]) == 2 and len(fs) == 1:
                    continue                            # (inside one face)
                got = cad.to_line(P[i:i + 1], fs[0], fs[-1])
                if got is not None and float(np.linalg.norm(got[0] - P[i])) <= _ASTRAY * float(np.linalg.norm(self.X[k[0]] - self.X[k[1]])):
                    out[i] = got[0]
        return out


#: a square's and an even triangle's own figures, what each measure is counted from towards the solver's limit
_IDEAL = {("quad", ">="): 90.0, ("quad", "max_angle_quad"): 90.0, ("tria", ">="): 60.0, ("tria", "max_angle_tria"): 60.0}
#: rounds, and steps as shares of the node's own edges
_ROUNDS, _STEPS = 6, (0.2, 0.08, 0.03)


def _load(X: np.ndarray, conn: np.ndarray, shape: str) -> np.ndarray:
    """Each element's worst figure as a share of the way from a square (an even triangle) to the solver's limit: 1 is at it."""
    from meshpipeline.engines import shell_quality as SQ
    m = (SQ.quad_measures if shape == "quad" else SQ.tria_measures)(X, conn)
    out = np.zeros(len(conn))
    for el, key, op, limit, _card in SQ.NASTRAN_LIMITS:
        if el == shape and key in m:
            z = _IDEAL.get((el, key), _IDEAL.get((el, op), 0.0) if op == ">=" else 0.0)
            out = np.maximum(out, (np.asarray(m[key], dtype=float) - z) / (limit - z))
    return np.where(np.asarray(m["min_jacobian"], dtype=float) <= 0, 9.0, out) if "min_jacobian" in m else out


def settled(X: np.ndarray, quads: np.ndarray, tris: np.ndarray, free: Iterable[int]) -> np.ndarray:
    """The nodes moved within the elements round them, each to where the worst of those stands furthest inside the solver's limits
    (a skewed element cut by halves is not best cut at its middle)."""
    X = X.copy()
    at: dict[int, tuple[list[int], list[int]]] = {int(v): ([], []) for v in free}
    for j, table in enumerate((quads, tris)):
        for e, c in enumerate(table.tolist()):
            for v in c:
                if v in at:
                    at[v][j].append(e)
    for r in range(_ROUNDS):
        moved = False
        for v, (qs, ts) in at.items():
            Q, T = quads[qs], tris[ts]
            around = np.unique(np.concatenate([Q.ravel(), T.ravel()]))
            D = X[around] - X[v]
            L = np.linalg.norm(D, axis=1)
            size = float(np.min(L[L > 0]))
            _u, _s, vt = np.linalg.svd(D)
            t = np.linspace(0, 2 * math.pi, 8, endpoint=False)
            step = size * _STEPS[min(r // 2, len(_STEPS) - 1)]
            tries = np.vstack([X[v][None], X[v] + step * (np.cos(t)[:, None] * vt[0] + np.sin(t)[:, None] * vt[1])])
            worst = np.zeros((len(tries), 2))
            for table, shape in ((Q, "quad"), (T, "tria")):
                if not len(table):
                    continue
                k = len(tries)
                P = np.vstack([np.where((np.arange(len(around)) == np.searchsorted(around, v))[:, None], p, X[around]) for p in tries])
                local = np.searchsorted(around, table)
                load = _load(P, np.vstack([local + i * len(around) for i in range(k)]), shape).reshape(k, len(table))
                worst[:, 0] = np.maximum(worst[:, 0], load.max(axis=1))
                worst[:, 1] += (load ** 2).sum(axis=1)
            j = int(np.lexsort((worst[:, 1], np.round(worst[:, 0], 3)))[0])
            if j and worst[j, 0] < worst[0, 0] - 1e-3:
                X[v] = tries[j]
                moved = True
        if not moved and r >= 2 * len(_STEPS) - 2:
            break
    return X


def split(mesh: ShellMesh, cad: Any, place: Iterable[int], by: int) -> ShellMesh | str:
    """The mesh with these elements cut `by` x `by` (2 or 3) and the row round them fitted to it; why not, in words. Every node
    that stood stands; each new element keeps its old one's wall, face, part and groups."""
    conn = conn_of(mesh)
    place = sorted({int(e) for e in place})
    if not place:
        return "no element stands there"
    nodes = _Nodes(np.asarray(mesh.xyz, dtype=float), conn)
    got = (halves if by == 2 else thirds)(conn, place, nodes)
    if isinstance(got, str):
        return got
    quads, tris, parents, gone = got
    return _made(mesh, nodes, cad, quads, tris, parents, set(gone))


def _made(mesh: ShellMesh, nodes: _Nodes, cad: Any, quads: list, tris: list, parents: list[int], gone: set[int]) -> ShellMesh:
    nq = len(mesh.quads)
    keep_q = [e for e in range(nq) if e not in gone]
    keep_t = [e for e in range(nq, mesh.n_elements) if e not in gone]
    of = [*keep_q, *parents[:len(quads)], *keep_t, *parents[len(quads):]]      # each element's old one
    new_at: dict[int, list[int]] = {}
    for i, e in enumerate(of):
        new_at.setdefault(e, []).append(i)

    def carried(v):
        return None if v is None else np.asarray(v)[of]
    node_wall = None
    if mesh.node_wall is not None:
        w = np.asarray(mesh.node_wall, dtype=float)
        node_wall = np.concatenate([w, [sum(s * w[v] for v, s in parts) for parts in nodes.of]])
    X = np.vstack([np.asarray(mesh.xyz, dtype=float), nodes.placed(cad)])
    users = _users(nodes.conn)
    faces = nodes.faces if cad is not None else {}
    # (free to settle: a new node inside an element, or on an edge between two of one face - of one plane, with no CAD to ask)
    def level(a: int, b: int) -> bool:
        if faces:
            return faces.get(a) == faces.get(b)
        m, n = (np.cross(nodes.X[c[2]] - nodes.X[c[0]], nodes.X[c[-1]] - nodes.X[c[1]]) for c in (nodes.conn[a], nodes.conn[b]))
        return abs(float(m @ n)) > _LEVEL * float(np.linalg.norm(m) * np.linalg.norm(n))
    free = [nodes.n0 + i for i, (k, _e) in enumerate(nodes.on) if k is None or len(users[k]) == 2 and level(*users[k])]
    settle = settled(X, np.asarray(quads, np.int64).reshape(-1, 4), np.asarray(tris, np.int64).reshape(-1, 3), free)
    if cad is not None and free:
        settle[free] = np.asarray(cad.project(settle[free]), dtype=float).reshape(-1, 3)
    out = ShellMesh(
        xyz=settle,
        quads=np.vstack([np.asarray(mesh.quads, np.int64).reshape(-1, 4)[keep_q], np.asarray(quads, np.int64).reshape(-1, 4)]),
        trias=np.vstack([np.asarray(mesh.trias, np.int64).reshape(-1, 3)[[e - nq for e in keep_t]],
                         np.asarray(tris, np.int64).reshape(-1, 3)]),
        wall=carried(mesh.wall), mid=[mesh.mid[e] for e in of], part=[mesh.part[e] for e in of],
        groups={g: np.asarray(sorted(i for e in np.asarray(es).ravel().tolist() for i in new_at.get(int(e), [])), dtype=np.int64)
                for g, es in mesh.groups.items()},
        node_wall=node_wall, varies=carried(mesh.varies), zoffs=carried(mesh.zoffs), notes=list(mesh.notes),
        part_names=dict(mesh.part_names))
    flip = getattr(mesh, "_flip", None)
    if flip is not None:
        vars(out)["_flip"] = np.asarray(flip, dtype=bool)[of]
    return out


def split_to(mesh: ShellMesh, cad: Any, centre: Sequence[float] | None, reach_mm: float, region: Iterable[int],
             todo: Sequence[int]) -> ShellMesh | str:
    """The mesh with a place cut by each split of `todo`, one inside the other: the elements within `reach_mm` of `centre` that
    hang together (or `region`, where the place is a face), each split wide enough for the next one's row to lie in it."""
    cur = mesh
    region = {int(e) for e in region}
    for i, by in enumerate(todo):
        conn = conn_of(cur)
        left = len(todo) - 1 - i
        if centre is not None:
            d = np.linalg.norm(np.asarray([cur.xyz[c].mean(axis=0) for c in conn]) - np.asarray(centre, dtype=float), axis=1)
            seed = int(np.argmin(d))
            size = float(np.mean([np.linalg.norm(cur.xyz[a] - cur.xyz[b]) for a, b in _sides(conn[seed])]))
            # (each further split needs its own row, and one between, inside this one)
            room = sum(2.0 * size / math.prod(todo[i:i + 1 + j]) for j in range(left))
            place = linked(conn, np.nonzero(d <= reach_mm + room)[0].tolist(), seed)
        else:
            place = sorted(region)
        got = split(cur, cad, place, by)
        if isinstance(got, str):
            return got
        if centre is None and left:
            region = _inside(cur, got, region)
        cur = got
    return cur


def _inside(before: ShellMesh, after: ShellMesh, region: set[int]) -> set[int]:
    """The elements of `after` that lie where `region` lay, less its outermost row (the next split's own row goes there)."""
    from scipy.spatial import cKDTree
    a, b = conn_of(after), conn_of(before)
    _d, i = cKDTree(np.asarray([before.xyz[c].mean(axis=0) for c in b])).query(np.asarray([after.xyz[c].mean(axis=0) for c in a]))
    own = {k for k, j in enumerate(i.tolist()) if int(j) in region}
    rim = {v for k, c in enumerate(a) if k not in own for v in c}
    return {k for k in own if not rim & set(a[k])} or own


__all__ = ["conn_of", "halves", "in_triangles", "linked", "split", "split_to", "steps", "thirds"]
