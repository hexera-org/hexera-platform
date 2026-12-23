# Responsibility: ONE PLACE CHANGED ON A FINISHED 2D FLOW MESH (CFD-flat1): the cells there cut in four, merged four into one, or
#   their points moved to better shapes. The wall layers keep their count and their heights (under finer cells they are halved
#   along the wall, never in height), and every other cell stays what it was, to the last digit.
# Owns: the mesh as its section (one polygon a cell) and back; which cells a place takes; how they are cut, merged and evened
#   out; the wall layers walked out from the wall; the checks that keep a change or undo it, and its words.
# Boundaries: no mesher is run and no CAD is read. Lengths are metres inside, mm in what is asked and said.
# Collaborates with: engines/cfmesh/native.py (runs it beside the mesher), engineer/routes/foam_cfd.py (asks for it),
#   engines/bodyfit/local_rework.py (the file that asks, the writer, the check), engines/cfd_cell_measures.py (the reader).
"""A PLACE ON A FLAT FLOW MESH."""
from __future__ import annotations

import json
import logging
import math
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)
RULE = "CFD-flat1"
#: a cell's outline turns by more than the first at a corner (degrees); by less than the second it runs straight on. Between them
#: a point is a corner only while the cell has fewer than four (the mesher leaves a finer neighbour's point a little off the side)
_CORNER, _STRAIGHT = 45.0, 10.0
#: a layer cell is no taller than this many times its planned height
_TALL = 2.0
#: a new point on the wall lies on the part's own surface when that is within this share of the wall edge it halves
_ASTRAY = 0.25
#: evening out: rounds, and steps as shares of the shortest side at a point; better by less than this many degrees is not
_ROUNDS, _STEPS, _BETTER = 6, (0.2, 0.08, 0.03), 0.1
#: where checkMesh calls a face skewed (its own default), what a shape's skewness is counted against
_SKEW = 4.0

Edge = tuple[int, int]


def _key(a: int, b: int) -> Edge:
    return (a, b) if a < b else (b, a)


class Section:
    """A one-cell-deep mesh as its section: `X` the front points (n, 2) in the two axes across it, `cells` one polygon each
    (counter-clockwise), `rim` each outer edge's patch."""

    def __init__(self, X: np.ndarray, cells: list[list[int]], rim: dict[Edge, int]):
        self.X, self.cells, self.rim = X, cells, rim

    def users(self) -> dict[Edge, list[int]]:
        out: dict[Edge, list[int]] = {}
        for c, p in enumerate(self.cells):
            for a, b in zip(p, [*p[1:], p[0]], strict=True):
                out.setdefault(_key(a, b), []).append(c)
        return out

    def measures(self, ids: Iterable[int] | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(area, centre) of the cells."""
        rows = range(len(self.cells)) if ids is None else ids
        A, C = [], []
        for c in rows:
            a, g = _measure(self.X[self.cells[c]])
            A.append(a)
            C.append(g)
        return np.asarray(A, float), np.asarray(C, float).reshape(-1, 2)


def _measure(p: np.ndarray) -> tuple[float, np.ndarray]:
    o = p[0]
    q = p - o
    x, y = q[:, 0], q[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    w = x * y1 - x1 * y
    a = float(w.sum()) / 2.0
    if abs(a) < 1e-300:
        return a, p.mean(axis=0)
    return a, o + np.array([((x + x1) * w).sum(), ((y + y1) * w).sum()]) / (6.0 * a)


# ------------------------------------------------------------------------------------------------- the section and back
def read(m: Mapping[str, Any], patches: list[dict]) -> tuple[Section, dict[str, Any]] | str:
    """(the section, what puts it back: {axis, across, low (each front point's old id), high (the point behind it)}) of a mesh
    as cfd_cell_measures.read gives it; why it is not one section, in words."""
    empty = next((p for p in patches if str(p.get("type") or "") == "empty"), None)
    if empty is None:
        return "it is not a 2D mesh"
    P, V, S, Z, own = m["points"], m["verts"], m["start"], m["size"], m["owner"]
    ends = range(int(empty["startFace"]), int(empty["startFace"]) + int(empty["nFaces"]))
    first = P[V[S[ends[0]]:S[ends[0]] + Z[ends[0]]]]
    axis = int(np.argmin(np.ptp(first, axis=0)))
    low = P[:, axis] < (P[:, axis].min() + P[:, axis].max()) / 2.0
    i, j = (axis + 1) % 3, (axis + 2) % 3
    cells: list[list[int]] = [[] for _ in range(int(m["n_cells"]))]
    for f in ends:
        v = V[S[f]:S[f] + Z[f]]
        if low[v[0]]:
            cells[int(own[f])] = v.tolist()
    if not all(cells) or len(ends) != 2 * len(cells):
        return "its cells are not one deep"
    behind = np.full(len(P), -1, np.int64)
    rim: dict[Edge, int] = {}
    n_in = len(m["neighbour"])
    side_of = {f: k for k, p in enumerate(patches) if p is not empty
               for f in range(int(p["startFace"]), int(p["startFace"]) + int(p["nFaces"]))}
    for f in [*range(n_in), *side_of]:
        v = V[S[f]:S[f] + Z[f]].tolist()
        e = [x for x in v if low[x]]
        if len(v) != 4 or len(e) != 2:
            return "one of its sides is not a plain strip"
        for k in range(4):
            a, b = v[k], v[(k + 1) % 4]
            if low[a] != low[b]:
                behind[a if low[a] else b] = b if low[a] else a
        if f in side_of:
            rim[_key(e[0], e[1])] = side_of[f]
    ids = np.flatnonzero(low)
    if (behind[ids] < 0).any():
        return "a point of its front has none behind it"
    at = np.full(len(P), -1, np.int64)
    at[ids] = np.arange(len(ids))
    X = P[ids][:, [i, j]]
    polys = []
    for c in cells:
        q = at[c].tolist()
        polys.append(q if _measure(X[q])[0] > 0 else q[::-1])
    return Section(X, polys, {_key(int(at[a]), int(at[b])): k for (a, b), k in rim.items()}), \
        {"axis": axis, "across": (i, j), "low": ids, "high": behind[ids]}


def back(sec: Section, put: Mapping[str, Any], m: Mapping[str, Any], patches: list[dict]) -> dict[str, Any]:
    """The section as a whole mesh again (what local_rework.write takes): the old points' own numbers, every face in
    OpenFOAM's order."""
    P, axis, (i, j) = m["points"], put["axis"], put["across"]
    used = np.unique(np.concatenate([np.asarray(c, np.int64) for c in sec.cells]))
    n0 = len(put["low"])
    lo, hi = float(P[put["low"], axis][0]), float(P[put["high"], axis][0])
    front, behind = np.empty((len(used), 3)), np.empty((len(used), 3))
    was = used < n0
    front[was], behind[was] = P[put["low"][used[was]]], P[put["high"][used[was]]]
    moved = np.flatnonzero(was)[np.any(front[was][:, [i, j]] != sec.X[used[was]], axis=1)]
    for rows in (np.flatnonzero(~was), moved):
        for side, z in ((front, lo), (behind, hi)):
            side[np.ix_(rows, [i, j])] = sec.X[used[rows]]
            side[rows, axis] = z
    new = np.full(len(sec.X), -1, np.int64)
    new[used] = np.arange(len(used))
    pts = np.empty((2 * len(used), 3))
    pts[0::2], pts[1::2] = front, behind                 # (front and back in pairs, as the mesher numbers them)
    half: dict[Edge, list[tuple[int, int, int]]] = {}
    for c, p in enumerate(sec.cells):
        for a, b in zip(p, [*p[1:], p[0]], strict=True):
            half.setdefault(_key(a, b), []).append((c, a, b))
    inner: list[tuple[int, int, list[int]]] = []
    outer: dict[int, list[tuple[int, list[int]]]] = {k: [] for k, p in enumerate(patches) if str(p.get("type") or "") != "empty"}
    for e, us in half.items():
        c, a, b = min(us)
        quad = [2 * int(new[a]), 2 * int(new[b]), 2 * int(new[b]) + 1, 2 * int(new[a]) + 1]
        if len(us) == 2:
            inner.append((c, max(us)[0], quad))
        elif len(us) == 1 and e in sec.rim:
            outer[sec.rim[e]].append((c, quad))
        else:
            raise ValueError("the changed section does not close")
    inner.sort(key=lambda r: (r[0], r[1]))
    faces = [q for _c, _d, q in inner]
    owner = [c for c, _d, _q in inner]
    out_patches = []
    for k, patch in enumerate(patches):
        if k in outer:
            rows = sorted(outer[k], key=lambda r: r[0])
        else:
            fronts = [(c, [2 * int(new[v]) for v in reversed(poly)]) for c, poly in enumerate(sec.cells)]
            rows = [*fronts, *((c, [2 * int(new[v]) + 1 for v in poly]) for c, poly in enumerate(sec.cells))]
        out_patches.append({**patch, "startFace": len(faces), "nFaces": len(rows)})
        faces += [q for _c, q in rows]
        owner += [c for c, _q in rows]
    size = np.asarray([len(f) for f in faces], np.int64)
    return {"points": pts, "verts": np.concatenate([np.asarray(f, np.int64) for f in faces]),
            "start": np.concatenate([[0], np.cumsum(size)[:-1]]).astype(np.int64), "size": size,
            "owner": np.asarray(owner, np.int64), "neighbour": np.asarray([d for _c, d, _q in inner], np.int64),
            "n_cells": len(sec.cells), "n_internal": len(inner), "patches": out_patches}


# ------------------------------------------------------------------------------------------------- a cell's sides
def sides(X: np.ndarray, p: Sequence[int]) -> list[list[int]]:
    """A cell's sides, each from corner to corner with the points a finer neighbour left on it."""
    q = X[list(p)]
    a, b = q - np.roll(q, 1, axis=0), np.roll(q, -1, axis=0) - q
    turn = np.abs(np.degrees(np.arctan2(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0], (a * b).sum(axis=1))))
    most = np.argsort(-turn, kind="stable")
    at = sorted(int(k) for r, k in enumerate(most) if turn[k] > _CORNER or (r < 4 and turn[k] > _STRAIGHT))
    if len(at) < 3:
        at = list(range(len(p)))
    n = len(p)
    return [[p[(s + k) % n] for k in range((e - s) % n + 1)] for s, e in zip(at, [*at[1:], at[0]], strict=True)]


class Column:
    """The wall layers standing on one wall edge, from the wall out: each layer's (cell, side towards the wall, side away)."""

    def __init__(self, wall: float, cell: int):
        self.wall, self.cell, self.height = wall, cell, 0.0     # (the edge's length; the first cell and its height, layer or not)
        self.layers: list[tuple[int, list[int], list[int]]] = []


def stacks(sec: Section, walls: Iterable[int], count: int, growth: float, first: float | None = None) -> list[Column]:
    """The wall layers, walked out from every wall edge through the cells stacked on it. A cell taller than _TALL times its
    planned height is no layer."""
    users, walls = sec.users(), set(walls)
    out = []
    for e, k in sec.rim.items():
        if k not in walls or not count:
            continue
        side, nxt = set(e), users[e][0]
        col = Column(float(np.linalg.norm(sec.X[e[0]] - sec.X[e[1]])), nxt)
        for n in range(count):
            ss = sides(sec.X, sec.cells[nxt])
            i = next((i for i, s in enumerate(ss) if side <= set(s)), None)
            if len(ss) != 4 or i is None:
                break
            near, far = ss[i], ss[(i + 2) % 4]
            tall = float(np.linalg.norm(sec.X[[near[0], near[-1]]].mean(axis=0) - sec.X[[far[0], far[-1]]].mean(axis=0)))
            col.height = col.height or tall
            if tall > _TALL * float(first or col.height) * growth ** n:
                break
            col.layers.append((nxt, near, far))
            beyond = [c for c in users[_key(far[0], far[1])] if c != nxt] if len(far) == 2 else []
            if not beyond:
                break
            side, nxt = {far[0], far[-1]}, beyond[0]
        out.append(col)
    # (a cell between two walls that two stacks reach is the first one's)
    had: set[int] = set()
    for col in out:
        n = next((n for n, (c, _a, _b) in enumerate(col.layers) if c in had), len(col.layers))
        del col.layers[n:]
        had |= {c for c, _a, _b in col.layers}
    return out


# ------------------------------------------------------------------------------------------------- finer
def _edges(s: Sequence[int]) -> list[Edge]:
    return [_key(a, b) for a, b in zip(s, s[1:], strict=False)]


def _middle(X: np.ndarray, s: Sequence[int]) -> int:
    """Which point of a side that has some is nearest its middle."""
    L = np.cumsum([0.0, *np.linalg.norm(np.diff(X[list(s)], axis=0), axis=1)])
    return 1 + int(np.argmin(np.abs(L[1:-1] - L[-1] / 2.0)))


def cut(sec: Section, place: set[int], columns: Sequence[Column], on_wall: Callable[[Edge, np.ndarray], np.ndarray]
        ) -> tuple[Section, dict[int, list[int]], set[int]]:
    """(the section with these cells cut in four, each cell's new ones: {old: [new]}, the cells that only took a point on a
    side). A cell beside them never gets more than two cells on a side: it is cut too. The layers under a cut cell are halved
    along the wall, each new point as far from the wall as the ones beside it."""
    users = sec.users()
    S: dict[int, list[list[int]]] = {}

    def of(c: int) -> list[list[int]]:
        if c not in S:
            S[c] = sides(sec.X, sec.cells[c])
        return S[c]
    of_col = {c: k for k, col in enumerate(columns) for c, _a, _b in col.layers}
    cols = {of_col[c] for c in place if c in of_col}
    place = {c for c in place if c not in of_col}
    while True:
        # (a column and the cells on top of it go together)
        for k in cols:
            top, _near, far = columns[k].layers[-1]
            if len(far) == 2:
                place |= {c for c in users[_key(far[0], far[1])] if c != top and c not in of_col}
        halved = {_key(s[0], s[1]) for c in place for s in of(c) if len(s) == 2}
        halved |= {_key(s[0], s[1]) for k in cols for _c, a, b in columns[k].layers for s in (a, b) if len(s) == 2}
        more: set[int] = set()
        more_cols: set[int] = set()
        for c in {c for e in halved for c in users[e]} - place:
            k = of_col.get(c, -1)
            if k in cols:
                continue
            for s in of(c):
                es = _edges(s)
                n = len(es) + sum(e in halved for e in es)
                if k < 0:
                    if n > 2:
                        more.add(c)
                elif n > len(es) and set(s) == set(columns[k].layers[-1][2]) and c == columns[k].layers[-1][0]:
                    more_cols.add(k)
        if not more and not more_cols:
            break
        place, cols = place | more, cols | more_cols
    X = list(sec.X)
    mid: dict[Edge, int] = {}
    rim = dict(sec.rim)

    def new_mid(e: Edge, p: np.ndarray) -> None:
        mid[e] = len(X)
        X.append(p)
        if e in rim:
            k = rim.pop(e)
            rim[_key(e[0], mid[e])] = rim[_key(mid[e], e[1])] = k
    for k in sorted(cols):
        rows = columns[k].layers
        e = _key(*rows[0][1][:2])
        p = (sec.X[e[0]] + sec.X[e[1]]) / 2.0
        shift, n = on_wall(e, p) - p, len(rows)
        free = len(rows[-1][2]) == 2                    # (a point that stands on top stays: the shift dies out on the way)
        for r, s in enumerate([rows[0][1], *(far for _c, _near, far in rows)]):
            if len(s) == 2 and _key(s[0], s[1]) not in mid:
                new_mid(_key(s[0], s[1]), (sec.X[s[0]] + sec.X[s[1]]) / 2.0 + shift * (1.0 if free else 1.0 - r / n))
    for e in sorted(halved):
        if e not in mid:
            p = (sec.X[e[0]] + sec.X[e[1]]) / 2.0
            new_mid(e, on_wall(e, p) if e in rim else p)

    def pointed(p: Sequence[int]) -> list[int]:
        q = []
        for a, b in zip(p, [*p[1:], p[0]], strict=True):
            q.append(a)
            if (i := mid.get(_key(a, b))) is not None:
                q.append(i)
        return q

    def halves(s: list[int]) -> tuple[list[int], list[int]]:
        if len(s) == 2:
            s, at = [s[0], mid[_key(s[0], s[1])], s[1]], 1
        else:
            at = _middle(sec.X, s)
        return s[:at + 1], s[at:]
    along = {c: (a, b) for k in cols for c, a, b in columns[k].layers}
    cells: list[list[int]] = []
    now: dict[int, list[int]] = {}
    took = set()
    for c, p in enumerate(sec.cells):
        if c in along:
            (a0, a1), (b0, b1) = halves(along[c][0]), halves(along[c][1])
            ss = of(c)
            i = ss.index(along[c][0])
            parts = [[*a0, *b1, *ss[i - 1][1:-1]], [*a1, *ss[(i + 1) % 4][1:-1], *b0]]
        elif c in place:
            centre = len(X)
            X.append(_measure(sec.X[p])[1])
            two = [halves(s) for s in of(c)]
            parts = [[*two[i - 1][1][:-1], *head, centre] for i, (head, _tail) in enumerate(two)]
        else:
            parts = [list(p)]
        parts = [pointed(q) for q in parts]
        if len(parts) == 1 and len(parts[0]) > len(p):
            took.add(c)
        now[c] = list(range(len(cells), len(cells) + len(parts)))
        cells += parts
    return Section(np.asarray(X), cells, rim), now, took


# ------------------------------------------------------------------------------------------------- coarser
def merge(sec: Section, place: set[int]) -> tuple[Section, dict[int, list[int]], set[int]]:
    """(the section with the place's cells merged four into one where four square cells meet, {old: [new]}, the cells outside
    that lost a point on a side). A merged cell never gets more than two cells on a side."""
    users = sec.users()
    round_: dict[int, list[int]] = {}
    for c in place:
        for v in sec.cells[c]:
            round_.setdefault(v, []).append(c)
    square: dict[int, set[int]] = {}                    # (each four-sided cell's corners between two plain sides)
    for c in place:
        ss = sides(sec.X, sec.cells[c])
        square[c] = {s[0] for k, s in enumerate(ss) if len(s) == 2 and len(ss[k - 1]) == 2} if len(ss) == 4 else set()
    whole = {v for v, cs in round_.items() if len(cs) == 4 and all(v in square[c] for c in cs)
             and len(near := _next_to(sec, cs, v)) == 4 and all(len(users[_key(v, w)]) == 2 for w in near)}
    # (the middles of the new cells: from one, every second point straight on, so that they tile)
    mids: list[int] = []
    taken: set[int] = set()
    centre = sec.X[sorted(whole)].mean(axis=0) if whole else np.zeros(2)
    for seed in sorted(whole, key=lambda v: (float(np.linalg.norm(sec.X[v] - centre)), v)):
        todo = deque([seed])
        while todo:
            v = todo.popleft()
            if v not in whole or taken & set(round_[v]):
                continue
            mids.append(v)
            taken |= set(round_[v])
            for w in _next_to(sec, round_[v], v):
                if len(round_.get(w, [])) == 4:
                    beyond = [x for x in _next_to(sec, round_[w], w) if not any(x in sec.cells[c] and v in sec.cells[c] for c in round_[w])]
                    todo.extend(beyond)
    while True:
        out = _merged(sec, {v: round_[v] for v in mids})
        bad = set()
        for v, c in zip(mids, out[3], strict=True):
            if any(len(s) > 3 for s in sides(out[0].X, out[0].cells[c])) or _measure(out[0].X[out[0].cells[c]])[0] <= 0:
                bad.add(v)
        if not bad:
            return out[0], out[1], out[2]
        mids = [v for v in mids if v not in bad]


def _next_to(sec: Section, cells: Iterable[int], v: int) -> list[int]:
    out = set()
    for c in cells:
        p = sec.cells[c]
        i = p.index(v)
        out |= {p[i - 1], p[(i + 1) % len(p)]}
    return sorted(out)


def _merged(sec: Section, four: Mapping[int, list[int]]) -> tuple[Section, dict[int, list[int]], set[int], list[int]]:
    gone = {c for cs in four.values() for c in cs}
    cells: list[list[int]] = []
    now: dict[int, list[int]] = {}
    for c, p in enumerate(sec.cells):
        if c not in gone:
            now[c] = [len(cells)]
            cells.append(list(p))
    ids = []
    for cs in four.values():
        runs = {(a, b) for c in cs for a, b in zip(sec.cells[c], [*sec.cells[c][1:], sec.cells[c][0]], strict=True)}
        half = {a: b for a, b in runs if (b, a) not in runs}
        start = min(half)
        ring, a = [start], half[start]
        while a != start:
            ring.append(a)
            a = half[a]
        for c in cs:
            now[c] = [len(cells)]
        ids.append(len(cells))
        cells.append(ring)
    # (a point left in the middle of a side of both its cells goes)
    at: dict[int, set[int]] = {}
    for c, p in enumerate(cells):
        for v in p:
            at.setdefault(v, set()).add(c)
    on_rim = {v for e in sec.rim for v in e}
    lost: set[int] = set()
    fresh = set(ids)
    for c in ids:
        for v in list(cells[c]):
            if v in on_rim or len(at[v]) != 2 or any(d not in fresh and not _straight(sec.X, cells[d], v) for d in at[v]):
                continue
            for d in at[v]:
                cells[d] = [x for x in cells[d] if x != v]
            lost |= at[v] - fresh
            at[v] = set()
    return Section(sec.X, cells, dict(sec.rim)), now, {c for c, ns in now.items() if ns[0] in lost}, ids


def _straight(X: np.ndarray, p: Sequence[int], v: int) -> bool:
    """The cell's side runs straight on through this point, to rounding: without it the cell is the same shape."""
    i = p.index(v)
    a, b = X[v] - X[p[i - 1]], X[p[(i + 1) % len(p)]] - X[v]
    return abs(float(a[0] * b[1] - a[1] * b[0])) <= 1e-6 * float(np.linalg.norm(a) * np.linalg.norm(b))


# ------------------------------------------------------------------------------------------------- shapes
def shapes(sec: Section, ids: Iterable[int], centres: np.ndarray, users: Mapping[Edge, list[int]]) -> tuple[float, float, float]:
    """(worst non-orthogonality, its mean, worst skewness) over the sides of these cells that lie between two."""
    no, sk = [], []
    seen: set[Edge] = set()
    for c in ids:
        p = sec.cells[c]
        for a, b in zip(p, [*p[1:], p[0]], strict=True):
            e = _key(a, b)
            us = users[e]
            if e not in seen and len(us) == 2:
                seen.add(e)
                n, s = _side(sec.X[a], sec.X[b], centres[us[0]], centres[us[1]])
                no.append(n)
                sk.append(s)
    return (max(no), float(np.mean(no)), max(sk)) if no else (0.0, 0.0, 0.0)


def _side(a: np.ndarray, b: np.ndarray, p: np.ndarray, q: np.ndarray) -> tuple[float, float]:
    """(non-orthogonality in degrees, skewness as checkMesh counts it) of the side a-b between cells centred at p and q."""
    dx, dy, tx, ty = q[0] - p[0], q[1] - p[1], b[0] - a[0], b[1] - a[1]
    d, t = math.hypot(dx, dy), math.hypot(tx, ty)
    if d <= 0 or t <= 0:
        return 180.0, 1e9
    cross = abs(dx * ty - dy * tx) / (d * t)
    no = math.degrees(math.acos(min(1.0, cross)))
    if cross < 1e-9:
        return no, 1e9
    mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
    s = ((mx - p[0]) * ty - (my - p[1]) * tx) / (dx * ty - dy * tx)
    ox, oy = mx - (p[0] + s * dx), my - (p[1] + s * dy)
    return no, math.hypot(ox, oy) / max(0.2 * d, t / 2.0)


def evened(sec: Section, place: set[int], held: set[int]) -> np.ndarray:
    """The place's own points each moved to where the worst side round it is best; a point on the rim, on a layer or in the
    middle of a side stays."""
    users = sec.users()
    X = sec.X.copy()
    at: dict[int, list[int]] = {}
    for c, p in enumerate(sec.cells):
        for v in p:
            at.setdefault(v, []).append(c)
    still = {v for e in sec.rim for v in e} | {v for c in held for v in sec.cells[c]}
    corner: dict[int, int] = {}
    for c in {c for p in place for v in sec.cells[p] for c in at[v]}:
        for s in sides(X, sec.cells[c]):
            still |= set(s[1:-1])
            corner[s[0]] = corner.get(s[0], 0) + 1
    free = [v for v in sorted({v for c in place for v in sec.cells[c]}) if v not in still and set(at[v]) <= place]
    work = Section(X, sec.cells, sec.rim)
    A, C = work.measures()

    def load(v: int) -> tuple[float, float]:
        worst, total = 0.0, 0.0
        for c in at[v]:
            if A[c] <= 0:
                return 1e9, 1e9
            p = sec.cells[c]
            for a, b in zip(p, [*p[1:], p[0]], strict=True):
                us = users[_key(a, b)]
                if len(us) == 2:
                    n, s = _side(X[a], X[b], C[us[0]], C[us[1]])
                    w = max(n / 90.0, s / _SKEW)
                    worst, total = max(worst, w), total + w * w
        return worst, total
    turns = [(math.cos(t), math.sin(t)) for t in np.linspace(0, 2 * math.pi, 8, endpoint=False)]
    for r in range(_ROUNDS):
        moved = False
        for v in free:
            was, best = X[v].copy(), load(v)
            keep = [(c, A[c], C[c].copy()) for c in at[v]]
            size = min(float(np.linalg.norm(X[w] - was)) for w in _next_to(sec, at[v], v))
            step, win = size * _STEPS[min(r // 2, len(_STEPS) - 1)], None
            for x, y in turns:
                X[v] = was + step * np.array([x, y])
                for c in at[v]:
                    A[c], C[c] = _measure(X[sec.cells[c]])
                got = load(v)
                if got[0] < best[0] - 1e-3 or (got[0] <= best[0] and got[1] < best[1] - 1e-3):
                    best, win = got, X[v].copy()
            X[v] = was if win is None else win
            moved |= win is not None
            for c, a, g in keep:
                A[c], C[c] = (a, g) if win is None else _measure(X[sec.cells[c]])
        if not moved:
            break
    return X


def _mended(sec: Section, new: set[int], held: set[int], limit: float) -> tuple[Section, float]:
    """The new cells' points moved where a side came out worse than `limit` (degrees), and only round it, so that the rows
    stand everywhere else; and the worst there then."""
    _a, C = sec.measures()
    users = sec.users()
    bad = {c for c in new if shapes(sec, [c], C, users)[0] > limit}
    if bad:
        near = _rows_round(sec, _rows_round(sec, bad, set()), set()) & new - held
        sec = Section(evened(sec, near, held), sec.cells, sec.rim)
        _a, C = sec.measures()
    return sec, shapes(sec, new, C, users)[0]


# ------------------------------------------------------------------------------------------------- the rework
def _wall_line(case: Path, across: tuple[int, int]) -> np.ndarray | None:
    """The part's surface as the segments of its outline across the section (n, 2, 2), metres; None: not read."""
    from meshpipeline.cad.stl_io import read_stl_solids
    try:
        T = np.concatenate([np.asarray(t, float).reshape(-1, 3, 3) for t in read_stl_solids(case / "geom.stl").values()])
    except Exception:  # noqa: BLE001 - without it a new wall point stays where the edge has it
        return None
    Q = T[:, :, list(across)]
    far = np.stack([np.linalg.norm(Q[:, k] - Q[:, (k + 1) % 3], axis=1) for k in range(3)], axis=1).argmax(axis=1)
    rows = np.arange(len(Q))
    return np.stack([Q[rows, far], Q[rows, (far + 1) % 3]], axis=1)


def _onto(line: np.ndarray | None, X: np.ndarray, walls: set[Edge]) -> Callable[[Edge, np.ndarray], np.ndarray]:
    def put(e: Edge, p: np.ndarray) -> np.ndarray:
        if line is None or e not in walls:
            return p
        a, d = line[:, 0], line[:, 1] - line[:, 0]
        t = np.clip(((p - a) * d).sum(axis=1) / np.maximum((d * d).sum(axis=1), 1e-300), 0.0, 1.0)
        q = a + t[:, None] * d
        off = np.linalg.norm(q - p, axis=1)
        k = int(np.argmin(off))
        return q[k] if off[k] <= _ASTRAY * float(np.linalg.norm(X[e[0]] - X[e[1]])) else p
    return put


def _rows_round(sec: Section, ids: set[int], held: set[int]) -> set[int]:
    """These cells and the row round them, less the ones held."""
    at: dict[int, list[int]] = {}
    for c, p in enumerate(sec.cells):
        for v in p:
            at.setdefault(v, []).append(c)
    return set(ids) | ({c for d in ids for v in sec.cells[d] for c in at[v]} - held)


#: what each tool takes at a place; anything else asked is refused, never dropped
TAKES = {"remesh_size": ("size_mm", "factor", "reach_mm"), "improve_quality": ("reach_mm",)}


def rework(case: Path, item: Mapping[str, Any], layers: Mapping[str, Any], limit_deg: float = 65.0) -> dict[str, Any]:
    """One rework on case/constant/polyMesh; the mesh is written only when it finished. Returns its record."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import local_rework as LRW
    from meshpipeline.engines.bodyfit.hexcore_block import read_boundary
    t0 = time.monotonic()
    where, tool, args = dict(item.get("where") or {}), str(item.get("tool") or ""), dict(item.get("args") or {})
    rec: dict[str, Any] = {"rule": RULE, "tool": tool, "where": where, "ok": False, "changed": False}
    if tool not in TAKES:
        rec["why"] = "a 2D flow mesh takes " + " or ".join(TAKES) + f" at a place, not {tool or 'nothing'}"
        return rec
    if other := sorted(set(args) - set(TAKES[tool])):
        rec["why"] = f"{tool} on a 2D flow mesh takes {', '.join(TAKES[tool])}, not {', '.join(other)}"
        return rec
    try:
        m = CM.read(case)
        pm = case / "constant" / "polyMesh"
        patches = read_boundary(pm) if m is not None else []
        got = read(m, patches) if m is not None else "the mesh could not be read"
        if m is None or isinstance(got, str):
            rec["why"] = str(got)
            return rec
        sec, put = got
        i, j = put["across"]
        walls = {k for k, p in enumerate(patches) if str(p.get("type") or "") == "wall"}

        count = int(layers.get("count") or 0)

        def standing(on: Section) -> list[Column]:
            return stacks(on, walls, count, float(layers.get("growth") or 1.0), layers.get("first_m"))
        columns = standing(sec)
        held = {c for col in columns for c, _a, _b in col.layers}
        A, C = sec.measures()
        middle = float((m["points"][put["low"][0], put["axis"]] + m["points"][put["high"][0], put["axis"]]) / 2.0)

        def picked_in(centres: np.ndarray) -> set[int]:
            P3 = np.full((len(centres), 3), middle)
            P3[:, [i, j]] = centres
            w = dict(where)
            if w.get("point") is not None:               # (a point marked on the part's end is a point of the section)
                w["point"] = [middle * 1e3 if k == put["axis"] else float(v) for k, v in enumerate(w["point"])]
            if w.get("box") is not None:
                b = np.asarray(w["box"], float).reshape(2, 3)
                b[:, put["axis"]] = [-math.inf, math.inf]
                w["box"] = b.ravel().tolist()
            wp = item.get("wall_points_mm")
            if wp is not None:
                wp = np.asarray(wp, float)
                wp[:, put["axis"]] = middle * 1e3
            return set(np.flatnonzero(LRW.area_cells({}, w, cc=P3, wall_points_mm=wp, reach_mm=item.get("reach_mm"))).tolist())
        picked = picked_in(C)
        if not picked and where.get("point") is not None:
            # (a place smaller than the cell it is in is that cell)
            picked = {int(np.argmin(np.linalg.norm(C - np.asarray(where["point"], float)[[i, j]] / 1e3, axis=1)))}
        area = picked - held
        rec["area"] = {"cells_picked": len(picked), "layer_cells": len(picked & held)}
        if not area and picked and tool == "remesh_size":
            # (only layers there: the cells on top of them are what is made finer or coarser)
            area = _rows_round(sec, {col.layers[-1][0] for col in columns if picked & {c for c, _a, _b in col.layers}}, held) - held
        if not area:
            rec["why"] = "the area holds only wall layer cells, which keep their shape" if picked else "no cell of the mesh is there"
            return rec
        have = _typical(A, area)
        users = sec.users()
        rec["before"] = {"cells": len(sec.cells), "size_mm": round(have, 4), **_shape_record(sec, area, C, users)}
        cur, kept_from = sec, {c: [c] for c in range(len(sec.cells))}
        came = dict(kept_from)                       # (every cell of the base -> what stands in its place)
        took: set[int] = set()
        if tool == "improve_quality":
            X = evened(sec, area, held)
            cur = Section(X, sec.cells, sec.rim)
            changed = {c for c in range(len(sec.cells)) if np.any(X[sec.cells[c]] != sec.X[sec.cells[c]])}
            _a, C1 = cur.measures()
            was, now = _shape_record(sec, changed, C, users), _shape_record(cur, changed, C1, users)
            better = was["area_worst_non_ortho"] - now["area_worst_non_ortho"] > _BETTER or \
                was["mean_non_ortho"] - now["mean_non_ortho"] > _BETTER
            if not changed or not better or now["area_worst_non_ortho"] > was["area_worst_non_ortho"] + _BETTER:
                rec.update(ok=True, why=f"the cells there are as even as their points can make them (worst non-orthogonality "
                                        f"{rec['before']['area_worst_non_ortho']:.1f} degrees)")
                return rec
            if (_a[sorted(changed)] <= 0).any():
                rec["why"] = "a cell would turn inside out"
                return rec
            new = set(changed)
            for c in changed:
                kept_from[c] = []
        else:
            asked_m, factor = float(args.get("size_mm") or 0.0) / 1e3, float(args.get("factor") or 0.0)
            if asked_m <= 0 and factor <= 0:
                rec["why"] = "remesh_size takes size_mm, or factor x the size there"
                return rec
            rec["asked_mm"] = round(asked_m * 1e3, 4) if asked_m else None
            # (each cell its own aim: the size asked, or the factor x its own, so that a place keeps its grading)
            aim = {c: asked_m or factor * math.sqrt(A[c]) for c in area}
            off = {c: _halvings(math.sqrt(A[c]) / aim[c]) for c in area}
            # (one way at a time, the way most of the place's extent goes: cells already past the size asked stay)
            finer = sum(A[c] for c, v in off.items() if v > 0) >= sum(A[c] for c, v in off.items() if v < 0)
            if not any(off.values()):
                rec.update(ok=True, why=f"the cells there are about {have:.3g} mm, and half or twice that is no nearer "
                                        f"{float(np.median(list(aim.values()))) * 1e3:.3g} mm")
                return rec
            line = _wall_line(case, put["across"]) if finer else None
            least = min(aim.values())
            worst_ok = max(float(limit_deg), rec["before"]["area_worst_non_ortho"])
            for k in range(max(abs(v) for v in off.values())):
                stood = cur, kept_from, took
                Ak = np.sqrt(cur.measures()[0])
                left = {n: _halvings(Ak[n] / aim[c]) * (1 if finer else -1) for c in area for n in kept_from[c]}
                here = {n for n, v in left.items() if v > 0}
                if not here:
                    break
                if finer:
                    cols = [b for _a, b in _descended(cur, columns, walls, count, kept_from)] if k else columns
                    stay = {c for col in cols for c, _a, _b in col.layers}
                    deep = {n for n in here if left[n] > 1}
                    # (the row round a cell that will be cut again is cut too: two rows of each size on the way)
                    here |= {n for n in _rows_round(cur, deep, stay) if Ak[n] > 2 * math.sqrt(2) * least}
                    onto = _onto(line, cur.X, {e for e, w in cur.rim.items() if w in walls})
                    cur, step, side = cut(cur, here, cols, onto)
                else:
                    before = len(cur.cells)
                    cur, step, side = merge(cur, here)
                    if len(cur.cells) == before:
                        break
                kept_from = {c: [x for n in ns for x in step[n]] for c, ns in kept_from.items()}
                took = {x for n in took for x in step[n]} | {x for n in side for x in step[n]}
                fresh = set(range(len(cur.cells))) - {ns[0] for ns in kept_from.values() if len(ns) == 1}
                layered = {c for _a, col in _descended(cur, columns, walls, count, kept_from) for c, _n, _f in col.layers}
                cur, got_to = _mended(cur, fresh, layered, worst_ok)
                if k and got_to > worst_ok:
                    # (the step before stands: the nearest to the size asked that is good enough)
                    cur, kept_from, took = stood
                    rec["stopped"] = f"once more would take the worst non-orthogonality there to {got_to:.0f} degrees (limit {limit_deg:.0f})"
                    break
            came = dict(kept_from)
            many: dict[int, int] = {}
            for ns in kept_from.values():
                for n in set(ns):
                    many[n] = many.get(n, 0) + 1
            kept_from = {c: sorted(set(ns)) if len(set(ns)) == 1 and many[ns[0]] == 1 else [] for c, ns in kept_from.items()} \
                if not finer else {c: ns if len(ns) == 1 else [] for c, ns in kept_from.items()}
            old = {n for ns in kept_from.values() for n in ns}
            new = set(range(len(cur.cells))) - old
            if not new:
                rec["why"] = "no four square cells meet there to be merged into one"
                return rec
        kept_layers = _descended(cur, columns, walls, count, came)
        A1, C1 = cur.measures()
        if (A1 <= 0).any():
            rec["why"] = "a cell would turn inside out"
            return rec
        inside = new - {c for col in standing(cur) for c, _a, _b in col.layers} or new
        inside = picked_in(C1) & inside or inside
        users1 = cur.users()
        rec["after"] = {"cells": len(cur.cells), "size_mm": round(_typical(A1, inside), 4),
                        **_shape_record(cur, new, C1, users1)}
        gone = {c for c, ns in kept_from.items() if not ns}
        rec["area"]["cells_redone"] = len(gone)
        rec["area"]["cells_made"] = len(new)
        if tool == "remesh_size" and not finer:
            rec["before"]["size_mm"] = round(_typical(A, gone), 4)
            rec["area"]["cells_left"] = len({c for c, v in off.items() if v < 0} - gone)
        same = _same_outside(sec, cur, kept_from)
        rec["outside"] = {"kept_cells_after": len(sec.cells) - len(gone), "with_a_side_point": len(took - new), "same": same}
        lost = False
        if held:
            rec["layers"] = [_layer_record(x) for x in (columns, standing(cur))]
            lost = _layer_lost(sec, cur, kept_layers)
        if not same:
            rec["why"] = "a cell outside the area changed: not written"
            return rec
        if LRW._worse(rec, limit_deg):
            return rec
        if lost:
            rec["why"] = "the wall layers there would not keep their count and heights"
            return rec
        M = back(cur, put, m, patches)
        LRW.write(pm, M)
        lo, hi = C1[sorted(new)].min(axis=0) * 1e3, C1[sorted(new)].max(axis=0) * 1e3
        at = [0.0, 0.0, 0.0]
        at[i], at[j] = ((lo + hi) / 2.0).tolist()
        at[put["axis"]] = middle * 1e3
        rec["views"] = [{"what": "the whole redone area", "at_mm": np.round(at, 3).tolist(),
                         "radius_mm": round(float(np.linalg.norm(hi - lo)) * 0.55 + 1e-3, 3)}]
        rec.update(ok=True, changed=True, _kept=kept_from)
        return rec
    except Exception as exc:  # noqa: BLE001 - one bad place never ends a build: the mesh stays as it was
        logger.warning("flat rework: not applied", exc_info=True)
        rec.update(ok=False, changed=False, why=f"{type(exc).__name__}: {str(exc)[:300]}")
        return rec
    finally:
        rec["seconds"] = round(time.monotonic() - t0, 2)


#: a layer under a changed place keeps its height within this share
LAYERS_KEPT = 0.02


def _descended(now: Section, columns: Sequence[Column], walls: Iterable[int], count: int,
               came: Mapping[int, Sequence[int]]) -> list[tuple[Column, Column]]:
    """The layers a changed mesh still has: (the base's column, what stands on its wall now), told by where the cells came from,
    one for one from the wall out, not by their height against the plan (the last layer is as high as the mesher left it)."""
    of = {n: c for c, ns in came.items() for n in ns}
    stood, out = {col.cell: col for col in columns}, []
    for col in stacks(now, walls, count, 1.0, math.inf):
        had = stood[of[col.cell]]
        n = next((n for n, (a, b) in enumerate(zip(had.layers, col.layers, strict=False)) if of[b[0]] != a[0]),
                 min(len(had.layers), len(col.layers)))
        del col.layers[n:]
        out.append((had, col))
    return out


def _layer_lost(was: Section, now: Section, pairs: Iterable[tuple[Column, Column]]) -> bool:
    """Whether a wall edge misses a layer it had, or one is no longer as high as it was between its two ends."""
    def high(s: Section, near: Sequence[int], far: Sequence[int]) -> tuple[float, float, float]:
        a, b, c, d = s.X[[near[0], near[-1], far[-1], far[0]]]
        ends = float(np.linalg.norm(a - c)), float(np.linalg.norm(b - d))
        mid = float(np.linalg.norm((a + b - c - d) / 2.0))
        return min(*ends, mid), mid, max(*ends, mid)
    for had, col in pairs:
        if len(col.layers) < len(had.layers):
            return True
        for (_c, n0, f0), (_d, n1, f1) in zip(had.layers, col.layers, strict=True):
            low, _m, top = high(was, n0, f0)
            if not low * (1 - LAYERS_KEPT) <= high(now, n1, f1)[1] <= top * (1 + LAYERS_KEPT):
                return True
    return False


def _layer_record(columns: Sequence[Column]) -> dict[str, float]:
    """The layers over the wall's length: the mean count, the mean first height."""
    w = np.asarray([c.wall for c in columns])
    return {"mean": round(float(np.average([len(c.layers) for c in columns], weights=w)), 3), "wall_edges": len(columns),
            "first_mm": round(float(np.average([c.height for c in columns], weights=w)) * 1e3, 6)}


def _halvings(ratio: float) -> int:
    """How many times to halve (below 0: to double) a cell `ratio` times the size asked, to come nearest that size in mm."""
    k = math.floor(math.log2(ratio))
    return min((k, k + 1), key=lambda n: abs(ratio / 2.0 ** n - 1.0))


def _typical(A: np.ndarray, ids: Iterable[int]) -> float:
    """The cell size (mm) of a place as it is seen: half of its extent is in cells smaller than this."""
    a = np.sort(A[sorted(ids)])
    return float(np.sqrt(a[int(np.searchsorted(np.cumsum(a), a.sum() / 2.0))])) * 1e3


def _shape_record(sec: Section, ids: Iterable[int], C: np.ndarray, users: Mapping[Edge, list[int]]) -> dict[str, float]:
    worst, mean, skew = shapes(sec, ids, C, users)
    return {"area_worst_non_ortho": round(worst, 3), "mean_non_ortho": round(mean, 3), "area_worst_skew": round(skew, 3)}


def _same_outside(before: Section, after: Section, kept: Mapping[int, list[int]]) -> bool:
    """Every kept cell the same shape on the same numbers: its own corners unmoved, points only added or left out in the
    middle of a side."""
    for c, ns in kept.items():
        if not ns:
            continue
        a, b = before.cells[c], after.cells[ns[0]]
        if a == b:
            if np.any(before.X[a] != after.X[a]):
                return False
            continue
        both = set(a) & set(b)
        ca = {s[0] for s in sides(before.X, a)}
        if not ca <= both or np.any(before.X[sorted(both)] != after.X[sorted(both)]):
            return False
    return True


def words(c: Mapping[str, Any], rec: Mapping[str, Any], base: str) -> str:
    """A rework's row, in plain words with its numbers."""
    if not rec.get("changed"):
        return f"not done: {rec.get('why') or 'nothing to change'}; the mesh there is as it was in {base}"
    b, a, o, r = rec["before"], rec["after"], rec["outside"], rec["area"]
    if rec["tool"] == "improve_quality":
        said = "better shapes there"
    else:
        said = f"cells of about {b['size_mm']:.3g} mm -> {a['size_mm']:.3g} mm there"
        if rec.get("asked_mm") and f"{rec['asked_mm']:.2g}" != f"{a['size_mm']:.2g}":
            said += f" ({rec['asked_mm']:.3g} mm asked; {rec.get('stopped') or 'a cell is halved or doubled'})"
        elif rec.get("stopped"):
            said += f" (as near as it goes: {rec['stopped']})"
        said += f": {r['cells_redone']:,} cells are {r['cells_made']:,} now"
    if r.get("cells_left"):
        said += f", and {r['cells_left']:,} stay as they are: no four of them meet in a square"
    said += f"; worst non-orthogonality there {b['area_worst_non_ortho']:.1f} -> {a['area_worst_non_ortho']:.1f} degrees"
    if r.get("layer_cells") and rec.get("layers"):
        was, now = rec["layers"]
        said += "; the wall layers there keep their count and heights" + (
            ", halved along the wall" if now["wall_edges"] > was["wall_edges"] else "")
    said += f"; the other {o['kept_cells_after']:,} cells are {base}'s, untouched"
    if o.get("with_a_side_point"):
        said += f" ({o['with_a_side_point']:,} of them took or lost a point in the middle of a side, their shape the same)"
    return said


def asked(ws: Path) -> bool:
    """This case is a finished 2D mesh sent back with places to change."""
    from meshpipeline.engines.bodyfit import local_rework as LRW
    return (ws / LRW.REWORK_FILE).is_file() and (ws / "constant" / "polyMesh" / "owner").is_file()


def run(ws: Path, *, bashrc: str, check: Callable[..., dict]) -> tuple[list[str], dict]:
    """Every rework the case asks for, one after another, each kept only when checkMesh finds no error it did not find before:
    (each one's words, the mesh's own check as it stands). The rows are left beside the mesh, with which rework made each cell."""
    import shutil

    from meshpipeline.engines.bodyfit import local_rework as LRW
    spec = json.loads((ws / LRW.REWORK_FILE).read_text(encoding="utf-8"))
    base, pm, keep = str(spec.get("base") or "the base build"), ws / "constant" / "polyMesh", ws / "_rework_keep"
    (ws / "mesh_quality.json").unlink(missing_ok=True)     # (the base's own record: read, it would stand for a check)
    (ws / LRW.MADE_FILE).unlink(missing_ok=True)
    base_check = LRW._start_check(ws, bashrc, check)
    now: dict | None = None
    made: np.ndarray | None = None
    rows, views = [], []
    for k, c in enumerate(spec.get("reworks") or [], start=1):
        shutil.rmtree(keep, ignore_errors=True)
        shutil.copytree(pm, keep)
        rec = rework(ws, c, spec.get("layers") or {}, float(spec.get("limit_deg") or 65.0))
        if now is None:
            now = base_check()
        if rec.get("changed"):
            q = check(ws, bashrc=bashrc) if now.get("cells") else {}
            new = LRW._new_errors(now, q) if q else LRW.NO_CHECK
            if new:
                shutil.rmtree(pm, ignore_errors=True)
                shutil.copytree(keep, pm)
                rec.update(ok=False, changed=False, why=f"checkMesh found what it did not before ({new}), so it was undone"
                           if q else new)
            else:
                now = q
                views += [{**v, "rework": c.get("id"), "rework_index": k, "tool": c.get("tool")} for v in rec.get("views") or []]
                was, made = made, np.full(rec["after"]["cells"], k, np.int16)
                for old, ns in rec["_kept"].items():
                    if ns:
                        made[ns[0]] = was[old] if was is not None else 0
        shutil.rmtree(keep, ignore_errors=True)
        rows.append({"id": c.get("id"), "op": "rework", "done": bool(rec.get("changed")), "note": words(c, rec, base),
                     "record": {x: rec[x] for x in ("tool", "area", "before", "after", "outside", "layers", "asked_mm", "seconds", "why")
                                if rec.get(x) is not None}})
    now = now if now is not None else base_check()
    if made is not None:
        np.save(ws / LRW.MADE_FILE, made)
    (ws / LRW.RESULTS_FILE).write_text(json.dumps({"base": base, "rows": rows, "views": views}, default=str), encoding="utf-8")
    return [str(r["note"]) for r in rows], now


__all__ = ["RULE", "Column", "Section", "asked", "back", "cut", "evened", "merge", "read", "rework", "run", "sides", "stacks", "words"]
