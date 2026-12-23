# Responsibility: One area of a built flow mesh as a small mesh of its own, with room round it, and that small mesh put back where it came from once something was done to it: every cell outside keeps its place in the order and its points.
# Boundaries: numpy only, and no file: what is done to the small mesh, how it is checked and what is written are the caller's (engines/bodyfit/local_rework.on_spot). A small mesh whose cut faces came back changed is not put back (EdgeReached): the caller gives the area more room.
# Collaborates with: engines/cfd_cell_measures.py (a mesh as it reads one), engines/polymesh_edit.py (writes the mesh put_back gives over the old one).
"""WHY (22 Dec, lab, a 2.9 M-cell hex core mesh): a rework of 103 cells took 172 s, because every step of it - the shape of
the hole, the volumes, the worst face, the proof that nothing outside changed - went over all 2.9 M cells, the mesh was
written whole for it, and checkMesh read it whole twice. An area with room round it holds everything those steps look at.

THE NUMBERS STAY IN ORDER. The small mesh's cells, faces and points are the whole one's in the whole one's order, so a tool
does the same to it as it would to the whole mesh, and what comes back lands where the whole mesh's own rework puts it: the
kept cells in their order, then the new ones; the inner faces by owner and neighbour; each patch's kept faces, then its new
ones; the points still used, then the new ones."""
from __future__ import annotations

import numpy as np

#: the patch the cut faces make on the small mesh, its last
EDGE = "hexera_spot_edge"
#: the room round an area, in the longest edges its cells have: a rework looks a few cells past what it changes (the cells
#: taken in where the area touches itself, the stack over a wall cell, the rings its edge is measured in). Where it needs
#: more, its cut faces come back changed, and it gets twice this
ROOM_CELLS = 10.0


class EdgeReached(ValueError):
    """What was done to the small mesh reached its cut faces: the area needs more room."""


def _corners(start: np.ndarray, size: np.ndarray, turned: np.ndarray | None = None) -> np.ndarray:
    """The places of the faces' corners end to end; a `turned` face keeps its first corner and goes round the other way."""
    size = size.astype(np.int64)
    loc = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
    if turned is not None and turned.any():
        loc = np.where(np.repeat(turned, size) & (loc > 0), np.repeat(size, size) - loc, loc)
    return np.repeat(start.astype(np.int64), size) + loc


def _cells_on(m: dict, points: np.ndarray) -> np.ndarray:
    """The cells with a corner among `points` (one bool a point), one bool a cell."""
    hit = np.append(0, np.cumsum(points[m["verts"]], dtype=np.int64))
    first = m["start"].astype(np.int64)
    face = hit[first + m["size"]] > hit[first]
    out = np.zeros(int(m["n_cells"]), bool)
    out[m["owner"][face]] = True
    out[m["neighbour"][face[:len(m["neighbour"])]]] = True
    return out


def with_room(m: dict, lo_m, hi_m, room: float = ROOM_CELLS) -> np.ndarray:
    """The cells of the box lo_m .. hi_m with `room` of the longest edges they have round it, one bool a cell."""
    P = m["points"]
    lo, hi = np.asarray(lo_m, float), np.asarray(hi_m, float)
    inside = np.all((P >= lo) & (P <= hi), axis=1)
    # (a box smaller than its cell holds no corner: the corners nearest its middle are that cell's)
    d = np.linalg.norm(P - 0.5 * (lo + hi), axis=1)
    near = min(8, len(d))
    inside[np.argpartition(d, near - 1)[:near]] = True
    mine = _cells_on(m, inside)
    ni = len(m["neighbour"])
    f = np.flatnonzero(mine[m["owner"]] | np.append(mine[m["neighbour"]], np.zeros(len(m["owner"]) - ni, bool)))
    V = m["verts"][_corners(m["start"][f], m["size"][f])]
    size = m["size"][f].astype(np.int64)
    ahead = np.arange(len(V)) + 1
    ahead[np.cumsum(size) - 1] = np.cumsum(size) - size                          # (the last corner back to the first)
    pad = room * float(np.linalg.norm(P[V[ahead]] - P[V], axis=1).max(initial=0.0))
    return mine | _cells_on(m, np.all((P >= lo - pad) & (P <= hi + pad), axis=1))


def take(m: dict, patches: list[dict], cells: np.ndarray) -> dict:
    """The cells `cells` (one bool a cell) of `m` as a mesh of their own: "mesh" (as local_rework.write takes one, the cut
    faces its last patch), and where its "cells", "points" and "cut" faces are in `m`."""
    own, nei, size, start, verts = m["owner"], m["neighbour"], m["size"], m["start"], m["verts"]
    ni = len(nei)
    has_o, has_n = cells[own], cells[nei]
    cut = np.flatnonzero(has_o[:ni] ^ has_n)
    parts = [np.flatnonzero(has_o[:ni] & has_n)]
    rows, at = [], len(parts[0])
    for p in patches:
        a = int(p["startFace"])
        mine = a + np.flatnonzero(has_o[a:a + int(p["nFaces"])])
        rows.append({**p, "startFace": at, "nFaces": len(mine)})
        at += len(mine)
        parts.append(mine)
    rows.append({"name": EDGE, "type": "patch", "startFace": at, "nFaces": len(cut),
                 "body": " type patch; nFaces 0; startFace 0; "})
    faces = np.concatenate([*parts, cut])
    n_in = len(parts[0])
    turned = np.zeros(len(faces), bool)
    turned[len(faces) - len(cut):] = ~has_o[cut]                 # (its owner stayed outside: it looks the other way here)
    sz = size[faces].astype(np.int64)
    v = verts[_corners(start[faces], sz, turned)]
    used = np.zeros(len(m["points"]), bool)
    used[v] = True
    cell, point = np.cumsum(cells, dtype=np.int64) - 1, np.cumsum(used, dtype=np.int64) - 1
    of = own[faces].astype(np.int64)
    of[turned] = nei[faces[turned]]
    return {"mesh": {"points": m["points"][used], "verts": point[v], "start": np.cumsum(sz) - sz, "size": sz,
                     "owner": cell[of], "neighbour": cell[nei[faces[:n_in]]], "n_cells": int(cells.sum()),
                     "n_internal": n_in, "patches": rows},
            "cells": np.flatnonzero(cells), "points": np.flatnonzero(used), "cut": cut}


def _same_points(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """For each point of `b`, the number of the point of `a` it is (the same three numbers), or -1 for a new one. Points of
    `a` at one place are told apart by their order; EdgeReached when some of those are gone and it cannot be told which."""
    X = np.concatenate([a, b]) + 0.0                                             # (-0.0 and 0.0 are one number)
    order = np.lexsort(X.T)                                                      # (stable: at one place a's come first)
    s = X[order]
    first = np.append(True, np.any(s[1:] != s[:-1], axis=1)) if len(s) else np.zeros(0, bool)
    group = np.cumsum(first) - 1
    of_b = order >= len(a)
    n = int(group[-1]) + 1 if len(group) else 0
    na, nb = np.bincount(group[~of_b], minlength=n), np.bincount(group[of_b], minlength=n)
    if np.any((na > 1) & (nb > 0) & (nb < na)):
        raise EdgeReached("points at one place, and some of them gone")
    begin = np.flatnonzero(first)
    at = np.flatnonzero(of_b)
    g = group[at]
    rank = at - begin[g] - na[g]
    out = np.full(len(b), -1, np.int64)
    old = rank < na[g]
    out[order[at[old]] - len(a)] = order[begin[g[old]] + rank[old]]
    return out


def _merge(o1: np.ndarray, n1: np.ndarray, o2: np.ndarray, n2: np.ndarray, cells: int) -> np.ndarray:
    """The order (owner, then neighbour) of two lists of faces end to end, the first already in it or not; the first's
    before the second's where both are the same."""
    k1, k2 = o1.astype(np.int64) * cells + n1, o2.astype(np.int64) * cells + n2
    if np.any(k1[1:] < k1[:-1]) or np.any(k2[1:] < k2[:-1]):
        return np.lexsort((np.concatenate([n1, n2]), np.concatenate([o1, o2])))
    return np.insert(np.arange(len(k1)), np.searchsorted(k1, k2, side="right"), len(k1) + np.arange(len(k2)))


def put_back(m: dict, patches: list[dict], S: dict, R: dict, r_patches: list[dict], gone_s: np.ndarray) -> dict:
    """The mesh `m` with the small mesh `S` (take) come back as `R` in its place. `gone_s`: the small mesh's cells taken
    out; R holds the others in their order, then the new ones. The result is as read() gives a mesh, with "patches",
    "n_internal", "gone" (the old cells taken out), "made" (the new ones), "kept_points" (the old points still used) and
    "new_points". EdgeReached when a cut face or its cell is not what it was."""
    own, nei, size, start, verts, P = m["owner"], m["neighbour"], m["size"], m["start"], m["verts"], m["points"]
    ni, n_cells, nP = len(nei), int(m["n_cells"]), len(P)
    small = S["mesh"]
    kept_s = np.flatnonzero(~gone_s)
    ks, nr = len(kept_s), int(R["n_cells"])
    if nr < ks or [p["name"] for p in r_patches] != [p["name"] for p in small["patches"]]:
        raise ValueError("the small mesh came back with fewer cells than it kept, or other patches")
    gone = np.zeros(n_cells, bool)
    gone[S["cells"][gone_s]] = True
    cell = np.cumsum(~gone, dtype=np.int64) - 1
    kept = n_cells - int(gone.sum())
    to_cell = np.concatenate([cell[S["cells"][kept_s]], kept + np.arange(nr - ks)])
    old = _same_points(small["points"], R["points"])
    fresh = old < 0
    to_point = np.where(fresh, nP + np.cumsum(fresh) - 1, S["points"][old])
    # the cut faces: the same corners in the same order, each on the cell it was on
    a, b = r_patches[-1], small["patches"][-1]
    na, nb = int(a["startFace"]), int(b["startFace"])
    n_cut = len(S["cut"])
    if int(a["nFaces"]) != n_cut or not np.array_equal(R["size"][na:na + n_cut], small["size"][nb:nb + n_cut]):
        raise EdgeReached("the cut faces are not the ones they were")
    va = to_point[R["verts"][_corners(R["start"][na:na + n_cut], R["size"][na:na + n_cut])]]
    vb = S["points"][small["verts"][_corners(small["start"][nb:nb + n_cut], small["size"][nb:nb + n_cut])]]
    of_a, of_b = R["owner"][na:na + n_cut], small["owner"][nb:nb + n_cut]
    if not np.array_equal(va, vb) or np.any(of_a >= ks) or not np.array_equal(kept_s[np.minimum(of_a, ks - 1)], of_b):
        raise EdgeReached("a cut face, or the cell it is on, is not what it was")
    # every face by its number: the old mesh's, then R's
    here = np.zeros(n_cells, bool)
    here[S["cells"]] = True
    out_o = ~here[own]
    left = np.flatnonzero(out_o[:ni] | ~here[nei])               # (the inner faces outside, and the cut ones)
    nr_in = len(R["neighbour"])
    o1, n1 = cell[own[left]], cell[nei[left]]
    o2, n2 = to_cell[R["owner"][:nr_in]], to_cell[R["neighbour"]]
    order = _merge(o1, n1, o2, n2, kept + nr - ks)
    nf = len(own)
    faces = [np.concatenate([left, nf + np.arange(nr_in)])[order]]
    owners = [np.concatenate([o1, o2])[order]]
    rows, at = [], len(order)
    for p, r in zip(patches, r_patches[:-1], strict=True):       # (the cut faces' patch is none of the whole mesh's)
        f = int(p["startFace"]) + np.arange(int(p["nFaces"]))
        rest = f[out_o[f]]
        was = f[~out_o[f] & ~gone[own[f]]]                       # (the small mesh's, on a cell it kept)
        fr = int(r["startFace"]) + np.arange(int(r["nFaces"]))
        stayed = R["owner"][fr] < ks
        # a kept cell's faces stand where they stood; the new cells' come after the patch's old ones
        key = np.concatenate([rest, was if len(was) == int(stayed.sum()) else np.full(int(stayed.sum()), nf)])
        mine = np.concatenate([np.concatenate([rest, nf + fr[stayed]])[np.argsort(key, kind="stable")], nf + fr[~stayed]])
        faces.append(mine)
        owners.append(np.where(mine < nf, cell[own[np.minimum(mine, nf - 1)]],
                               to_cell[R["owner"][np.maximum(mine - nf, 0)]]))
        rows.append({**p, "startFace": at, "nFaces": len(mine)})
        at += len(mine)
    F = np.concatenate(faces)
    sz = np.concatenate([size.astype(np.int64), R["size"].astype(np.int64)])[F]
    st = np.concatenate([start.astype(np.int64), len(verts) + R["start"].astype(np.int64)])[F]
    V = np.concatenate([verts.astype(np.int64), to_point[R["verts"]]])[_corners(st, sz)]
    X = np.concatenate([P, R["points"][fresh]])
    used = np.zeros(len(X), bool)
    used[V] = True
    point = np.cumsum(used, dtype=np.int64) - 1
    made = np.zeros(kept + nr - ks, bool)
    made[kept:] = True
    return {"points": X[used], "verts": point[V].astype(verts.dtype), "start": (np.cumsum(sz) - sz).astype(start.dtype),
            "size": sz.astype(size.dtype), "owner": np.concatenate(owners).astype(own.dtype),
            "neighbour": np.concatenate([n1, n2])[order].astype(nei.dtype), "n_cells": kept + nr - ks,
            "patches": rows, "n_internal": len(order), "gone": gone, "made": made,
            "kept_points": used[:nP], "new_points": X[nP:][used[nP:]]}
