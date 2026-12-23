# Responsibility: OPUS'S OWN SCRIPT ON THE CELLS OF A FINISHED MESH (Areen, 22 Dec: a bad spot the review finds has the same
#   tools and the same script as a stop): what the script is given of the mesh round the spot, and what it leaves put
#   together with the cells it kept.
# Owns: the one shape every volume mesh takes for it (cells by their faces: tetrahedra, hexahedra, prisms, polyhedra), and
#   what is wrong with what came back, said with its place: a cell that does not close or is inside out, a face of a kept
#   cell left bare, a wall that ends off the wall round it or off the part, room left empty or filled twice.
# Boundaries: numbers only; it knows no mesher and no file. Whether the new cells are good enough is each route's own check
#   (checkMesh: engines/bodyfit/spot_script; the element limits: engines/gmsh/cell_script). The script runs in the jail alone.
# Collaborates with: sandbox/picture_jail.run_cells (the box), engineer/finished_spot.py (what Opus reads of it).
from __future__ import annotations

import io
import json
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

#: a new wall face stands on the part when it is off it by less than this share of its own longest edge (an edge on a
#: curve it follows is off by an eighth of its angle), or by no more than the wall there was
OFF = 0.1
#: numbers read and written again differ by this much of the mesh across, no more
ROUNDING = 1e-9


class NotTaken(ValueError):
    """What the script left cannot be put in the mesh; the words say what and where. `looked`: it left all as it was."""

    looked = False


class Looked(NotTaken):
    looked = True


def told(why: str, printed: str, looked: bool) -> str:
    """Why nothing of the mesh changed, with all the script printed; one that only looked in the words of a stop's look."""
    from meshpipeline.sandbox import picture_jail as JAIL
    said = JAIL.Run(ok=False, printed=printed).print_out(JAIL.PRINTED)
    return JAIL.look_words(why, said) if looked else "\n".join(x for x in (why, said) if x)


@dataclass
class Cells:
    """A mesh by its faces, mm: face k is verts[start[k]:start[k] + size[k]], seen from outside `owner[k]`; `neighbour` -1
    where nothing is behind it; `label` which wall it lies on, -1 for none (a face between two bodies has both)."""

    P: np.ndarray
    verts: np.ndarray
    start: np.ndarray
    size: np.ndarray
    owner: np.ndarray
    neighbour: np.ndarray
    label: np.ndarray
    n: int
    #: the walls' names, by label
    names: dict[int, str] = field(default_factory=dict)
    #: nodes that cells outside hold too (rows): they stay where they are
    fixed: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))


@dataclass
class Taken:
    """The change: every point (the old rows first, a moved one with its new place), the cells `gone`, and the new cells'
    faces seen from outside each: `cell` numbers the new cells from 0. `inner`: pairs of new faces that are one; `meets`:
    (new face, the kept cell, the old face) where a new cell is on a kept one; `split`: (new triangle, the kept cell, the
    old face) where triangles cover an old face; `wall`: (new face, label)."""

    P: np.ndarray
    gone: np.ndarray
    moved: np.ndarray
    verts: np.ndarray
    start: np.ndarray
    size: np.ndarray
    cell: np.ndarray
    n_new: int
    inner: np.ndarray
    meets: np.ndarray
    split: np.ndarray
    wall: np.ndarray
    #: the old wall faces that are gone, and how far the new wall stands off the part at most (mm; None: no new wall)
    wall_gone: np.ndarray
    off_mm: float | None = None

    def face(self, k: int) -> np.ndarray:
        return self.verts[self.start[k]:self.start[k] + self.size[k]]


def _at(p: np.ndarray) -> str:
    return "(" + ", ".join(f"{float(v):.4g}" for v in p) + ")"


def _first(P: np.ndarray, V: np.ndarray, start: np.ndarray, size: np.ndarray, rows: np.ndarray, most: int = 3) -> str:
    """Where the first of these faces are."""
    return ", ".join(_at(P[V[start[k]:start[k] + size[k]]].mean(axis=0)) for k in rows[:most].tolist()) \
        + (f" and {len(rows) - most} more" if len(rows) > most else "")


def _rows_of(start: np.ndarray, size: np.ndarray) -> np.ndarray:
    size = size.astype(np.int64)
    return np.repeat(start.astype(np.int64), size) + np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)


def _some(V: np.ndarray, start: np.ndarray, size: np.ndarray, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """These faces as lists of their own."""
    sz = size[rows].astype(np.int64)
    return V[_rows_of(start[rows], sz)], np.cumsum(sz) - sz, sz


def _keys(V: np.ndarray, start: np.ndarray, size: np.ndarray, wide: int) -> np.ndarray:
    """Every face by its nodes whatever their order, as rows of `wide` numbers."""
    out = np.full((len(size), wide), -1, np.int64)
    out[np.repeat(np.arange(len(size)), size), np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)] = V[_rows_of(start, size)]
    return np.sort(out, axis=1)


def _areas(P: np.ndarray, V: np.ndarray, start: np.ndarray, size: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the middle of each face, its area as a vector), fanned round its nodes' mean."""
    at = _rows_of(start, size)
    face = np.repeat(np.arange(len(size)), size)
    X = P[V[at]]
    ahead = np.arange(len(at)) + 1
    ends = np.cumsum(size) - 1
    ahead[ends] = np.cumsum(size) - size
    mid = np.stack([np.bincount(face, X[:, i], len(size)) for i in range(3)], axis=1) / size[:, None]
    A = 0.5 * np.cross(X - mid[face], X[ahead] - mid[face])
    return mid, np.stack([np.bincount(face, A[:, i], len(size)) for i in range(3)], axis=1)


def _volumes(mid: np.ndarray, A: np.ndarray, cell: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """(volume, middle) of `n` cells from their faces seen from outside."""
    count = np.maximum(np.bincount(cell, minlength=n), 1)
    c = np.stack([np.bincount(cell, mid[:, i], n) for i in range(3)], axis=1) / count[:, None]
    return np.bincount(cell, np.einsum("ij,ij->i", mid - c[cell], A), n) / 3.0, c


def faces_of(m: Cells, cells: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the faces of these cells (one bool a cell), whether each is seen from inside its cell there), a face between two
    of them twice."""
    has_n = m.neighbour >= 0
    a = np.flatnonzero(cells[m.owner])
    b = np.flatnonzero(has_n & cells[np.where(has_n, m.neighbour, 0)])
    return np.concatenate([a, b]), np.concatenate([np.zeros(len(a), bool), np.ones(len(b), bool)])


def _turned(V: np.ndarray, start: np.ndarray, size: np.ndarray, turn: np.ndarray) -> np.ndarray:
    """The nodes of faces laid end to end, the `turn`ed ones the other way round."""
    at = np.arange(len(V)) - np.repeat(start, size)
    return V[np.repeat(start, size) + np.where(np.repeat(turn, size), np.repeat(size, size) - 1 - at, at)]


def _own_cells(m: Cells, cells: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """These cells as a script would give them: (nodes, start, size, cell of each face), numbered from 0."""
    rows, turn = faces_of(m, cells)
    of = np.where(turn, m.neighbour[rows], m.owner[rows])
    order = np.argsort(of, kind="stable")
    rows, turn, of = rows[order], turn[order], of[order]
    v, s, z = _some(m.verts, m.start, m.size, rows)
    return _turned(v, s, z, turn), s, z, (np.cumsum(cells) - 1)[of]


def _out_of(P: np.ndarray, v: np.ndarray, s: np.ndarray, z: np.ndarray, cell: np.ndarray, n: int) -> np.ndarray:
    """The faces' nodes, each face seen from outside its cell. NotTaken when a cell is not closed."""
    mid, A = _areas(P, v, s, z)
    count = np.maximum(np.bincount(cell, minlength=n), 1)
    c = np.stack([np.bincount(cell, mid[:, i], n) for i in range(3)], axis=1) / count[:, None]
    v = _turned(v, s, z, np.einsum("ij,ij->i", mid - c[cell], A) < 0)
    ahead = np.arange(len(v)) + 1
    ahead[np.cumsum(z) - 1] = s
    of, a, b = np.repeat(cell, z), v, v[ahead]
    # (closed: every edge of a cell is walked once each way)
    there, back = np.column_stack([of, a, b]), np.column_stack([of, b, a])
    there, back = there[np.lexsort(there.T)], back[np.lexsort(back.T)]
    if not np.array_equal(there, back) or len(np.unique(there, axis=0)) != len(there):
        both = np.concatenate([np.unique(there, axis=0), np.unique(back, axis=0)])
        u, k = np.unique(both, axis=0, return_counts=True)
        bad = np.unique(u[k == 1][:, 0]) if (k == 1).any() else np.unique(there[:-1][(there[1:] == there[:-1]).all(axis=1)][:, 0])
        rows = np.flatnonzero(cell == bad[0])
        raise NotTaken(f"{len(bad)} of the {n} new cells are not closed: their faces do not share every edge, or a cell folds "
                       f"back over itself. The first is NEW[{int(bad[0])}], near {_at(mid[rows].mean(axis=0))} mm")
    return v


def _covered(P: np.ndarray, V: np.ndarray, s: np.ndarray, z: np.ndarray, loose: np.ndarray, m: Cells,
             bare: np.ndarray) -> tuple[list[tuple[int, int]], set[int]]:
    """Old faces of more than three nodes covered by new triangles on their own nodes: ([(triangle, old face)], those faces)."""
    tri = loose[z[loose] == 3]
    big = [f for f in bare.tolist() if m.size[f] > 3]
    if not len(tri) or not big:
        return [], set()
    on: dict[int, set[int]] = {}
    for f in big:
        for p in m.verts[m.start[f]:m.start[f] + m.size[f]].tolist():
            on.setdefault(p, set()).add(f)
    mine: dict[int, list[int]] = {}
    none: set[int] = set()
    for t in tri.tolist():
        a, b, c = V[s[t]:s[t] + 3].tolist()
        for f in on.get(a, none) & on.get(b, none) & on.get(c, none):
            mine.setdefault(f, []).append(t)
    rows, done = [], set()
    for f, ts in mine.items():
        if len(ts) == m.size[f] - 2:
            rows += [(t, f) for t in ts]
            done.add(f)
    return rows, done


def _rim(V: np.ndarray, s: np.ndarray, z: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """The edges only one of these faces has."""
    v, st, sz = _some(V, s, z, rows)
    ahead = np.arange(len(v)) + 1
    ahead[np.cumsum(sz) - 1] = st
    e, k = np.unique(np.sort(np.column_stack([v, v[ahead]]), axis=1), axis=0, return_counts=True)
    return e[k == 1]


def taken(m: Cells, got: Mapping[str, np.ndarray], *, split: bool,
          wall: Callable[[np.ndarray, list[np.ndarray], np.ndarray], tuple[np.ndarray, np.ndarray]] | None = None,
          dent: Callable[[list[np.ndarray]], float] | None = None) -> Taken:
    """What the script left (P, gone, V, size, cell) put together with the cells it kept. `split`: an old face may be
    covered by triangles (an OpenFOAM mesh; an element with a midpoint face is none). `wall`: the new wall faces, as (all
    points, each face's nodes, the walls that went) -> (the wall of each, how far it is off the part, mm). `dent`: how far
    faces of the old wall are off the part, where `wall` holds a face against them too. NotTaken when it does not fit."""
    n0 = len(m.P)
    P, V, z, cell = np.asarray(got["P"], float).reshape(-1, 3), np.asarray(got["V"], np.int64), \
        np.asarray(got["size"], np.int64), np.asarray(got["cell"], np.int64)
    gone = np.zeros(m.n, bool)
    gone[np.asarray(got["gone"], np.int64)] = True
    if len(P) < n0:
        raise NotTaken(f"NODES came back with {len(P)} rows where it had {n0}: add nodes at the end, and leave the ones no "
                       "cell uses any more")
    if not np.isfinite(P).all():
        raise NotTaken("NODES holds places that are not numbers")
    across = float(np.linalg.norm(np.ptp(m.P, axis=0))) or 1.0
    moved = np.append(np.linalg.norm(P[:n0] - m.P, axis=1) > ROUNDING * across, np.zeros(len(P) - n0, bool))
    P[:n0][~moved[:n0]] = m.P[~moved[:n0]]
    if moved[m.fixed].any():
        at = m.fixed[moved[m.fixed]]
        raise NotTaken(f"{len(at)} node(s) of FIXED moved, the first at {_at(m.P[at[0]])} mm: cells outside what you were given "
                       "stand on them")
    n_new = int(cell.max()) + 1 if len(cell) else 0
    if not gone.any() and not n_new and not moved.any():
        raise Looked("it took out no cell, put none in and moved no node")
    s = np.cumsum(z) - z
    # a kept cell on a node that moved is a cell taken out and put in again as it was joined
    if moved.any():
        hit = moved[m.verts]
        face = np.logical_or.reduceat(hit, m.start) if len(m.start) else np.zeros(0, bool)
        again = np.zeros(m.n, bool)
        again[m.owner[face]] = True
        behind = m.neighbour[face]
        again[behind[behind >= 0]] = True
        again &= ~gone
        if again.any():
            v2, _s2, z2, c2 = _own_cells(m, again)
            V, z, cell = np.concatenate([V, v2]), np.concatenate([z, z2]), np.concatenate([cell, n_new + c2])
            n_new += int(again.sum())
            gone |= again
            s = np.cumsum(z) - z
    if len(V) and (V.min() < 0 or V.max() >= len(P)):
        raise NotTaken(f"a new cell names node {int(V.max() if V.max() >= len(P) else V.min())}, and NODES has {len(P)} rows")
    if len(z) and z.min() < 3:
        raise NotTaken("a new cell has a face of fewer than three nodes")
    V = _out_of(P, V, s, z, cell, n_new) if n_new else V
    # the old faces round the hole
    has = m.neighbour >= 0
    go, gn = gone[m.owner], has & gone[np.where(has, m.neighbour, 0)]
    rim = np.flatnonzero(has & (go ^ gn))
    skin = np.flatnonzero(~has & go)
    between = np.flatnonzero(has & go & gn & (m.label >= 0))
    old = np.concatenate([rim, skin, between])
    wide = int(max(z.max(initial=3), m.size[old].max(initial=3)))
    kn = _keys(V, s, z, wide)
    ko = _keys(m.verts, m.start[old], m.size[old], wide)
    _u, inv, count = np.unique(np.concatenate([kn, ko]), axis=0, return_inverse=True, return_counts=True)
    inv = np.asarray(inv).ravel()
    a, b = inv[:len(kn)], inv[len(kn):]
    times = np.bincount(a, minlength=len(count))
    if (times > 2).any():
        rows = np.flatnonzero(times[a] > 2)
        raise NotTaken(f"{int((times > 2).sum())} face(s) are on three or more new cells, near {_first(P, V, s, z, rows)} mm: "
                       "cells lie over each other there")
    old_at = np.full(len(count), -1, np.int64)
    old_at[b] = old
    at_rim, at_skin, at_between = np.isin(np.arange(len(count)), b[:len(rim)]), \
        np.isin(np.arange(len(count)), b[len(rim):len(rim) + len(skin)]), np.isin(np.arange(len(count)), b[len(rim) + len(skin):])
    twice = np.flatnonzero((times[a] == 2) & (at_rim[a] | at_skin[a]))
    if len(twice):
        raise NotTaken(f"{len(twice) // 2} face(s) have a new cell on both sides where a kept cell or the wall is, near "
                       f"{_first(P, V, s, z, twice)} mm: new cells lie over kept ones, or reach outside the part")
    order = np.argsort(a, kind="stable")
    pairs = order[np.flatnonzero(times[a[order]] == 2)].reshape(-1, 2)
    single = times[a] == 1
    meets = np.flatnonzero(single & at_rim[a])
    on_wall = np.flatnonzero(single & at_skin[a])
    lost = [int(old_at[k]) for k in np.flatnonzero(at_between & (times != 2)).tolist()]
    if lost:
        raise NotTaken(f"{len(lost)} face(s) between two parts are not between two new cells any more, near "
                       f"{_first(m.P, m.verts, m.start, m.size, np.array(lost))} mm: the parts are joined there node to node")
    loose = np.flatnonzero(single & ~at_rim[a] & ~at_skin[a])
    bare = rim[times[b[:len(rim)]] == 0]
    bare_skin = skin[times[b[len(rim):len(rim) + len(skin)]] == 0]
    cut, done = _covered(P, V, s, z, loose, m, np.concatenate([bare, bare_skin])) if split and len(loose) else ([], set())
    if done:
        used = {t for t, _f in cut}
        loose = np.array([k for k in loose.tolist() if k not in used], np.int64)
        bare, bare_skin = (x[~np.isin(x, list(done))] for x in (bare, bare_skin))
    if len(bare):
        raise NotTaken(f"{len(bare)} face(s) of the cells round the spot have no new cell on them, near "
                       f"{_first(m.P, m.verts, m.start, m.size, bare)} mm (around(GONE) gives every face the new cells must end on"
                       + ("" if split else ", each as it is, never cut in two") + ")")
    if len(loose) and not len(bare_skin):
        raise NotTaken(f"{len(loose)} face(s) of the new cells meet nothing, near {_first(P, V, s, z, loose)} mm: no other new cell, "
                       "kept cell or wall is there")
    if len(bare_skin) and not len(loose):
        raise NotTaken(f"{len(bare_skin)} face(s) of the wall have no cell on them any more, near "
                       f"{_first(m.P, m.verts, m.start, m.size, bare_skin)} mm")
    is_rim = np.zeros(len(m.size), bool)
    is_rim[rim] = True
    split_rows = np.array([(t, f) for t, f in cut if is_rim[f]], np.int64).reshape(-1, 2)
    walls = [(int(k), int(m.label[old_at[a[k]]])) for k in on_wall.tolist()] + [(t, int(m.label[f])) for t, f in cut if not is_rim[f]]
    far: float | None = None
    if len(loose):
        r0, r1 = _rim(m.verts, m.start, m.size, bare_skin), _rim(V, s, z, loose)
        if not np.array_equal(r0, r1):
            raise NotTaken(f"{len(loose)} face(s) of the new cells lie on nothing there was, near {_first(P, V, s, z, loose)} mm. They "
                           "are a new wall only when they end on the same edges as the wall they replace, and they do not")
    # the wall that is new or stands on moved nodes, against the part itself
    here = loose.tolist() + [k for k, _l in walls if moved[V[s[k]:s[k] + z[k]]].any()]
    if here:
        faces = [V[s[k]:s[k] + z[k]] for k in here]
        # (the very faces they take the place of: a dent is a few faces off the part among many that lie on it)
        was = np.union1d(bare_skin, skin[np.logical_or.reduceat(moved[m.verts], m.start)[skin]])
        labels, off = wall(P, faces, np.unique(m.label[was])) if wall is not None else (np.full(len(here), int(m.label[was[0]])), np.zeros(len(here)))
        old_off = 0.0
        if wall is not None:
            there = [m.verts[m.start[f]:m.start[f] + m.size[f]] for f in was.tolist()]
            old_off = dent(there) if dent is not None else float(wall(m.P, there, np.unique(m.label[was]))[1].max(initial=0.0))
        longest = np.array([np.linalg.norm(P[f] - P[np.roll(f, -1)], axis=1).max() for f in faces])
        bad = np.flatnonzero(off > np.maximum(OFF * longest, old_off + ROUNDING * across))
        if len(bad):
            k = int(bad[np.argmax(off[bad])])
            raise NotTaken(f"{len(bad)} face(s) of the new wall stand off the part, the most {float(off[k]):.3g} mm near "
                           f"{_at(P[faces[k]].mean(axis=0))} mm: put their nodes on the part's surface")
        far = float(off.max(initial=0.0))
        walls += [(int(k), int(labels[i])) for i, k in enumerate(loose.tolist())]
    out = Taken(P=P, gone=gone, moved=moved, verts=V, start=s, size=z, cell=cell, n_new=n_new, inner=pairs,
                meets=np.column_stack([meets, np.where(go[old_at[a[meets]]], m.neighbour[old_at[a[meets]]], m.owner[old_at[a[meets]]]),
                                       old_at[a[meets]]]).astype(np.int64).reshape(-1, 3),
                split=np.array([(t, int(m.neighbour[f] if go[f] else m.owner[f]), f) for t, f in split_rows.tolist()], np.int64).reshape(-1, 3),
                wall=np.array(walls, np.int64).reshape(-1, 2), wall_gone=bare_skin, off_mm=far)
    _room(m, out, cut, loose, across)
    return out


def _round(m: Cells, gone: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the faces round these cells, for each whether it is seen from inside them as the mesh holds it). Neighbouring faces go
    round their common edge opposite ways, and a face a kept cell is on is seen from that cell; how the mesh holds the wall's
    faces counts only for a piece no kept cell touches (a broken mesh has wall faces turned the wrong way: they are among what a
    script is given to mend)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    behind = np.where(m.neighbour >= 0, m.neighbour, 0)
    has = m.neighbour >= 0
    rows = np.flatnonzero(gone[m.owner] != (has & gone[behind]))
    n = len(rows)
    if not n:
        return rows, np.zeros(0, bool)
    v, s, z = _some(m.verts, m.start, m.size, rows)
    face, ahead = np.repeat(np.arange(n), z), np.arange(len(v)) + 1
    ahead[np.cumsum(z) - 1] = s
    w = v[ahead]
    _u, e, k = np.unique(np.sort(np.column_stack([v, w]), axis=1), axis=0, return_inverse=True, return_counts=True)
    at = np.argsort(np.asarray(e).ravel(), kind="stable")
    at = at[k[np.asarray(e).ravel()[at]] == 2].reshape(-1, 2)
    i, j, turned = face[at[:, 0]], face[at[:, 1]], n * (v[at[:, 0]] == v[at[:, 1]])
    # (every face stands twice, as it is and turned: what hangs together is one way to see a piece)
    a, b = np.concatenate([i, i + n]), np.concatenate([j + turned, j + n - turned])
    way = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(2 * n, 2 * n)), directed=False)[1]
    # how each face is held: against the middle of the kept cell on it, else from its owner
    inside = ~gone[m.owner[rows]]
    kept = np.where(inside, m.owner[rows], behind[rows])
    touched = inside | has[rows]
    if touched.any():
        some = np.zeros(m.n, bool)
        some[kept[touched]] = True
        cv, cs, cz, cc = _own_cells(m, some)
        cm = _areas(m.P, cv, cs, cz)[0]
        c = np.stack([np.bincount(cc, cm[:, x]) for x in range(3)], axis=1) / np.bincount(cc)[:, None]
        mid, A = _areas(m.P, v, s, z)
        t = np.flatnonzero(touched)
        inside[t] = np.einsum("ij,ij->i", c[(np.cumsum(some) - 1)[kept[t]]] - mid[t], A[t]) < 0
    weight = np.where(touched, float(n), 1.0) * np.where(inside, -1.0, 1.0)
    says = np.bincount(way, np.concatenate([weight, -weight]), int(way.max()) + 1)
    return rows, np.where(way[:n] == way[n:], inside, says[way[:n]] < 0)


def _under(P: np.ndarray, V: np.ndarray, start: np.ndarray, size: np.ndarray, rows: np.ndarray, o: np.ndarray) -> np.ndarray:
    """The room between each of these faces and the place `o`, seen from where its nodes go round against the clock."""
    if not len(rows):
        return np.zeros(0)
    mid, A = _areas(P, *_some(V, start, size, rows))
    return np.einsum("ij,ij->i", mid - o, A) / 3.0


def _room(m: Cells, t: Taken, cut: list[tuple[int, int]], fresh: np.ndarray, across: float) -> None:
    """The new cells hold the room inside the faces round the old ones, once: none is inside out, and the volumes are the same.
    The room is never the old cells' own volumes added up: a cell that is not closed has none, and those are the ones taken out
    of a broken mesh. `fresh`: the new wall faces that stand where there was another wall (judged against the part before)."""
    if t.n_new:
        mid, A = _areas(t.P, t.verts, t.start, t.size)
        now, c = _volumes(mid, A, t.cell, t.n_new)
        bad = np.flatnonzero(now <= 0)
        if len(bad):
            raise NotTaken(f"{len(bad)} of the {t.n_new} new cells have no volume or are inside out, the first near {_at(c[bad[0]])} mm")
    else:
        now = np.zeros(0)
    slack = 0.0
    # (a face that is not flat holds a little more or less room once it is two triangles)
    for f in {f for _t, f in cut}:
        X = m.P[m.verts[m.start[f]:m.start[f] + m.size[f]]]
        slack += float(np.abs(np.einsum("ij,ij->i", np.cross(X[1:-1] - X[0], X[2:] - X[0]), X[1:-1] - X.mean(axis=0))).sum())
    rows, turn = _round(m, t.gone)
    stands = ~np.isin(rows, t.wall_gone)
    rows, turn = rows[stands], turn[stands]
    o = m.P[m.verts[m.start[rows]]].mean(axis=0) if len(rows) else m.P.mean(axis=0)
    held = np.concatenate([np.where(turn, -1.0, 1.0) * _under(t.P, m.verts, m.start, m.size, rows, o), _under(t.P, t.verts, t.start, t.size, fresh, o)])
    a, b = float(held.sum()), float(now.sum())
    room = slack + ROUNDING * float(np.abs(held).sum()) + ROUNDING * (abs(a) + across ** 3 * ROUNDING) * 1e3
    if abs(a - b) > room:
        raise NotTaken(f"the new cells hold {b:.6g} mm3 and the room they are to fill is {a:.6g} mm3: "
                       + ("some of the room is left empty" if b < a else "some of it is filled twice"))


# ------------------------------------------------------------------------------------------------ the script's room
def given(m: Cells, spot: np.ndarray, told: Mapping[str, Any]) -> dict[str, bytes]:
    """The files the script's process reads: the cells round the spot, and the stop."""
    buf = io.BytesIO()
    np.savez(buf, P=m.P, verts=m.verts, start=m.start, size=m.size, owner=m.owner, neighbour=m.neighbour, label=m.label,
             n=m.n, fixed=m.fixed, spot=np.flatnonzero(spot), labels=np.array(list(m.names), np.int64),
             names=np.array(list(m.names.values()), dtype=str))
    return {"cells.npz": buf.getvalue(), "spot.json": json.dumps(told, default=float).encode()}


def run(code: str, m: Cells, spot: np.ndarray, told: Mapping[str, Any], *, cad: str | Path = "", cores: int = 1) -> tuple[dict[str, np.ndarray], str]:
    """(what the script left, what it printed). NotTaken with its own error when it did not run through."""
    from meshpipeline.sandbox import picture_jail as JAIL
    with tempfile.TemporaryDirectory(prefix="hx-cells-") as d:
        keep = Path(d) / "mesh.npz"
        ran = JAIL.run_cells(code, given(m, spot, told), keep, cad=cad, cores=cores)
        if not ran.ok:
            said = ran.printed.strip()
            raise NotTaken(f"the script did not run through: {ran.error.strip()}" + (f"\nit printed: {said}" if said else ""))
        with np.load(keep, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}, ran.printed.strip()
