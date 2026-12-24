# Responsibility: cfMesh's wall layers at the heights the plan asks for (first layer, growth, count), on the mesh cartesianMesh made.
# Owns: walking each stack corner by corner, the height every corner's stack can have, moving the layer points and the few rings of points over them, the checks that take a move back where it would harm a cell, and the record of what was asked and what stands.
# Boundaries: moves points only - no cell, face or patch is added, removed or renamed; no point leaves its wall, its opening or an edge. It asks nothing and decides no height itself: they are the meshDict's.
# Collaborates with: engines/cfmesh/native.py (runs it after cartesianMesh), engines/layer_census.py (the mesh, the step through a layer cell), engines/cfd_cell_measures.py and engines/bodyfit/band_mend.py (the checks), engines/foam_write.py (the points).
"""THE HEIGHT ASKED IS THE HEIGHT BUILT. cfMesh puts one layer cell on every wall face, as tall as its own smoothing leaves
it, and splits that cell into the count asked. Its one setting for a height, maxFirstLayerThickness, is an upper limit: it can
make a first layer thinner and never thicker. On 2 mm wall cells the one cell came out 0.445 mm tall, so three layers from 0.2 mm
growing 1.2 (0.728 mm in all) were built from 0.122 mm (22 Dec, a plate). The room is there: the cells over the layers are
2 mm tall. So the stack is stretched, or pressed, to the heights asked and the points over it follow, less with every ring.
Where a stack has no such room - two walls close together, a tight corner - that stack alone is lower: its first layer is
kept as long as it fits, by growing less, and what stands there is told."""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: what was asked and what stands, beside the mesh
RECORD = "layer_heights.json"
#: how much of the cells over a stack the stack may take, and the steepest a stack that had to stay lower rises again to its
#: neighbours (height over distance along the wall)
ROOM, SLOPE = 0.5, 0.3
#: two stacks that meet share the cells between them
ROOM_SHARED = 0.3
#: the rings of points over a stack that follow it: at least, and at most where one stack needs the room of more cells
RINGS, RINGS_MOST = 4, 16
#: a height this near the one asked is the one asked
NEAR = 0.05
#: OpenFOAM's own limits (checkMesh): a move may bring no cell past them, nor make one that is past them worse
NON_ORTHO, SKEW = 70.0, 4.0
#: times a move is halved where it harms a cell before it is taken back there, the tries in all (each takes back more), and
#: the times what was taken back is then raised half way again, where at least this share of the wall is off its height
HALVED, TRIES, RAISED, ENOUGH = 4, 12, 3, 0.01
#: a face normal this far off its neighbours' (radians) is a bend: a point of the fluid's boundary moves in a flat face
#: or along a straight edge, else it stays
FLAT = 0.01
#: a stack edge that rises less than this share of its length (it lies along its wall) is left as cfMesh made it
LEAN = 0.2


def asked(meshdict: str) -> dict[str, dict[str, float]]:
    """{wall: {n, growth, first}} of a meshDict whose layers have a height ("first" in metres)."""
    block = re.search(r"patchBoundaryLayers\s*\{(.*)", meshdict, re.S)
    out = {}
    for name, body in re.findall(r"([\w.:-]+)\s*\{([^{}]*)\}", block.group(1)) if block else ():
        got = {k: re.search(rf"\b{k}\s+([-+0-9.eE]+)\s*;", body) for k in ("nLayers", "thicknessRatio", "maxFirstLayerThickness")}
        if got["nLayers"] and got["maxFirstLayerThickness"]:
            out[name] = {"n": int(got["nLayers"].group(1)), "first": float(got["maxFirstLayerThickness"].group(1)),
                         "growth": float(got["thicknessRatio"].group(1)) if got["thicknessRatio"] else 1.0}
    return {k: v for k, v in out.items() if v["n"] > 0 and v["first"] > 0}


def heights(first: Any, growth: Any, n: int) -> np.ndarray:
    """The top of each of `n` layers over the wall, (stacks, n)."""
    first, growth = np.atleast_1d(np.asarray(first, float)), np.atleast_1d(np.asarray(growth, float))
    return np.cumsum(first[:, None] * growth[:, None] ** np.arange(n), axis=1)


def growth_for(first: np.ndarray, total: np.ndarray, n: int, most: float) -> np.ndarray:
    """The growth (1 to `most`) with which `n` layers from `first` are `total` tall together."""
    lo, hi = np.ones(len(first)), np.full(len(first), max(float(most), 1.0))
    for _ in range(40):
        mid = (lo + hi) / 2
        low = heights(first, mid, n)[:, -1] < total
        lo, hi = np.where(low, mid, lo), np.where(low, hi, mid)
    return (lo + hi) / 2


# #
# the stacks, corner by corner
# #

def _corners(geo, faces: np.ndarray, width: int = 4) -> np.ndarray:
    """The corners of faces of at most `width` corners, -1 past the last."""
    size = geo.offs[faces + 1] - geo.offs[faces]
    at = np.minimum(geo.offs[faces][:, None] + np.arange(width), len(geo.dat) - 1)
    return np.where(np.arange(width) < size[:, None], geo.dat[at], -1)


def _step(mesh, cells: np.ndarray, entered: np.ndarray, corners: np.ndarray):
    """Through one layer cell: (the face opposite the one entered, or -1, and for each corner of the face entered the corner
    one cell edge further in, or -1)."""
    from meshpipeline.engines.layer_census import WALK_BLOCK, _opposite
    owner, _neigh, geo, _bnd, cstart, cf_face, _nI = mesh
    far, up = np.full(len(cells), -1, np.int64), np.full(corners.shape, -1, np.int64)
    for i in range(0, len(cells), WALK_BLOCK):
        c, e, v = cells[i:i + WALK_BLOCK], entered[i:i + WALK_BLOCK], corners[i:i + WALK_BLOCK]
        count = cstart[c + 1] - cstart[c]
        most = int(count.max())
        valid = np.arange(most) < count[:, None]
        faces = cf_face[np.minimum(cstart[c][:, None] + np.arange(most), len(cf_face) - 1)].astype(np.int64)
        each, at = np.unique(faces, return_inverse=True)
        outward = np.where(owner[faces] == c[:, None], 1.0, -1.0)[:, :, None]
        j, column = _opposite(geo, faces, valid, e, geo.of(each)[1][at.reshape(faces.shape)] * outward)
        good = np.flatnonzero(column)
        if not len(good):
            continue
        e, v, faces, valid, j = e[good], v[good], faces[good], valid[good], j[good]
        top = faces[np.arange(len(good)), j]
        g = _corners(geo, top)
        side = valid & (faces != e[:, None]) & (faces != top[:, None])
        wide = int((geo.offs[faces[side] + 1] - geo.offs[faces[side]]).max())      # (a side cut by its neighbour has more corners)
        f = np.where(side[:, :, None], _corners(geo, faces.ravel(), wide).reshape(*faces.shape, wide), -1)
        size = (f >= 0).sum(2)
        on = np.arange(wide) + 1
        nxt = np.take_along_axis(f, np.where(on < size[:, :, None], on, 0), 2)
        a, b = f.reshape(len(good), -1), np.where(f >= 0, nxt, -1).reshape(len(good), -1)
        a_top, b_top = (a[:, :, None] == g[:, None, :]).any(2) & (a >= 0), (b[:, :, None] == g[:, None, :]).any(2) & (b >= 0)
        found = np.full(v.shape, -1, np.int64)
        for k in range(v.shape[1]):
            w = v[:, k][:, None]
            hit = np.where((a == w) & b_top, b, np.where((b == w) & a_top, a, -1)).max(1)
            found[:, k] = np.where(v[:, k] >= 0, hit, -1)
        far[i + good], up[i + good] = top, found
    return far, up


def _across(mesh, faces: np.ndarray, cells: np.ndarray) -> np.ndarray:
    """The cell on the other side of each face, -1 at the fluid's boundary."""
    owner, neigh, _geo, _bnd, _cs, _cf, nI = mesh
    inner = (faces >= 0) & (faces < nI)
    f = np.where(inner, faces, 0)
    other = np.where(owner[f] == cells, neigh[f] if nI else -1, owner[f])
    return np.where(inner, other, -1).astype(np.int64)


def stacks(mesh, wall: np.ndarray, want: dict[str, float]) -> dict[str, np.ndarray] | None:
    """Every stack edge standing on the wall faces `wall`, once: "v" (stacks, n + 1) the points from the wall up (-1 past the
    built layers), "n" the layers built there, "normal" the mean of the normals of the
    wall faces that meet there, into the fluid (a length along it is the mean height over those faces)."""
    owner, _neigh, geo, *_ = mesh
    size = geo.offs[wall + 1] - geo.offs[wall]
    wall = wall[size <= 4]
    if not len(wall):
        return None
    n = int(want["n"])
    corner = _corners(geo, wall)
    levels = [corner]
    cell, face = owner[wall].astype(np.int64), wall.astype(np.int64)
    for _ in range(n):
        live = np.flatnonzero(cell >= 0)
        up, far = np.full(corner.shape, -1, np.int64), np.full(len(wall), -1, np.int64)
        if len(live):
            far[live], up[live] = _step(mesh, cell[live], face[live], levels[-1][live])
        levels.append(up)
        cell, face = np.where(far >= 0, _across(mesh, far, np.maximum(cell, 0)), -1), far
    v = np.stack(levels, axis=2).reshape(-1, n + 1)
    _c, area = geo.of(wall)
    into = -np.repeat(area / np.maximum(np.linalg.norm(area, axis=1), 1e-300)[:, None], 4, axis=0)
    keep = (v[:, 0] >= 0) & (v[:, 1] >= 0)
    v, into = v[keep], into[keep]
    if not len(v):
        return None
    # (one stack edge is shared by the wall faces round it)
    key = v[:, 0] * (int(v.max()) + 1) + v[:, 1]
    _k, at, back = np.unique(key, return_index=True, return_inverse=True)
    normal = np.stack([np.bincount(back.ravel(), into[:, k], len(at)) for k in range(3)], axis=1) / np.bincount(back.ravel())[:, None]
    v = v[at]
    v[np.cumsum(v < 0, axis=1) > 0] = -1
    built = _built(geo.P, v, want)
    v[np.arange(n + 1) > built[:, None]] = -1
    return {"v": v, "n": built, "normal": normal}


def _built(P: np.ndarray, v: np.ndarray, want: dict[str, float]) -> np.ndarray:
    """How many layers cfMesh made at each stack edge. It splits its one cell of height S into m layers whose first is
    S (g - 1) / (g^m - 1), or the limit it was given where that is thinner: the most layers, up to those asked, whose first
    layer is that."""
    n, g, limit = v.shape[1] - 1, float(want["growth"]), float(want["first"])
    there = (v >= 0).sum(1) - 1
    X = P[np.maximum(v, 0)]
    first = np.linalg.norm(X[:, 1] - X[:, 0], axis=1)
    out = np.zeros(len(v), np.int64)
    for m in range(n, 1, -1):
        tall = np.linalg.norm(X[:, m] - X[:, 0], axis=1)
        natural = tall / heights(1.0, g, m)[0, -1]
        fits = (there >= m) & (np.abs(first - np.minimum(natural, limit)) <= 0.25 * first)
        out = np.where((out == 0) & fits, m, out)
    # none fits: one layer where the next cell is far taller, else all that were walked (smoothed since)
    second = np.where(there >= 2, np.linalg.norm(X[:, min(2, n)] - X[:, 1], axis=1), np.inf)
    lone = (there < 2) | (second > 2.0 * max(g, 1.0) * first)
    return np.where(out > 0, out, np.where(lone, np.minimum(there, 1), there))


# #
# the points round the stacks
# #

def _edges(m: dict, on: np.ndarray, faces: np.ndarray | None = None) -> np.ndarray:
    """The mesh edges (each once, both ends) of the faces that touch the points `on`."""
    start, size = m["start"].astype(np.int64), m["size"].astype(np.int64)
    hit = np.logical_or.reduceat(on[m["verts"]], start)
    if faces is not None:
        hit &= faces
    f = np.flatnonzero(hit)
    if not len(f):
        return np.zeros((0, 2), np.int64)
    s, at = size[f], np.repeat(start[f], size[f])
    loc = np.arange(int(s.sum())) - np.repeat(np.cumsum(s) - s, s)
    a = m["verts"][at + loc].astype(np.int64)
    b = m["verts"][at + np.where(loc + 1 < np.repeat(s, s), loc + 1, 0)].astype(np.int64)
    k = np.unique(np.minimum(a, b) * len(m["points"]) + np.maximum(a, b))
    return np.stack([k // len(m["points"]), k % len(m["points"])], axis=1)


def _held(m: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(which points are on the fluid's boundary, those of them that may move, how: a 3 x 3 projection for each of these)."""
    P = m["points"]
    ni, start, size = len(m["neighbour"]), m["start"].astype(np.int64), m["size"].astype(np.int64)
    from meshpipeline.engines import cfd_cell_measures as CM
    _ctr, area, _pts, fid = CM._face_block(P, m["verts"], m["start"], m["size"], ni, len(size))
    unit = area / np.maximum(np.linalg.norm(area, axis=1), 1e-300)[:, None]
    v = m["verts"][start[ni]:].astype(np.int64)
    ids, back = np.unique(v, return_inverse=True)
    M = np.stack([np.bincount(back, unit[fid, a] * unit[fid, b], len(ids)) for a in range(3) for b in range(3)], axis=1)
    M = M.reshape(-1, 3, 3) / np.bincount(back)[:, None, None]
    w, V = np.linalg.eigh(M)
    free = w < FLAT ** 2
    proj = np.einsum("nik,nk,njk->nij", V, free.astype(float), V)
    on = np.zeros(len(P), bool)
    on[ids] = True
    move = free.any(axis=1)
    return on, ids[move], proj[move]


def _over(m: dict, tip: np.ndarray, way: np.ndarray, boundary: np.ndarray, own: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For the top point of each stack edge: the point over it (along the mesh edge that goes on most nearly the way the stack
    goes - along the boundary for a stack edge lying in it), and the length of that edge. (-1, 0) where none goes on."""
    P, N = m["points"], len(m["points"])
    on = np.zeros(N, bool)
    on[tip] = True
    ni = len(m["neighbour"])
    outer = np.arange(len(m["size"])) >= ni
    over, tall = np.full(len(tip), -1, np.int64), np.zeros(len(tip))
    for flat in (False, True):
        rows = np.flatnonzero(boundary[tip] == flat)
        if not len(rows):
            continue
        mark = np.zeros(N, bool)
        mark[tip[rows]] = True
        e = _edges(m, mark, outer if flat else None)
        e = np.concatenate([e, e[:, ::-1]])
        e = e[mark[e[:, 0]]]
        # (several stack edges may end in one point: each looks along its own way)
        order = np.argsort(e[:, 0], kind="stable")
        e = e[order]
        lo, hi = np.searchsorted(e[:, 0], tip[rows]), np.searchsorted(e[:, 0], tip[rows], side="right")
        cnt = hi - lo
        r = np.repeat(np.arange(len(rows)), cnt)
        at = np.repeat(lo, cnt) + np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        u = e[at, 1]
        d = P[u] - P[tip[rows][r]]
        size = np.linalg.norm(d, axis=1)
        cos = np.einsum("ij,ij->i", d, way[rows][r]) / np.maximum(size, 1e-300)
        cos[own[rows][r] == u] = -1.0
        best = np.lexsort((cos, r))
        last = np.flatnonzero(np.r_[r[best][1:] != r[best][:-1], True]) if len(best) else best
        pick = best[last]
        good = cos[pick] > 0.5
        over[rows[r[pick[good]]]] = u[pick[good]]
        tall[rows[r[pick[good]]]] = size[pick[good]] * cos[pick[good]]
    return over, tall


def _room(m: dict, tip: np.ndarray, way: np.ndarray, boundary: np.ndarray, own: np.ndarray, tops: np.ndarray,
          need: np.ndarray, pair: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """(the point over each stack's top, how much longer each stack may become, the rings of points that takes): from the top on
    through the cells over it, one after another, until half of what was passed is what it `need`s, the far wall's own layers
    are met (which take their share), or the fluid ends. Where the cells change size a line of cell edges can stop in the
    middle of a cell: that stack has the room of the stacks beside it (`pair`s)."""
    over, tall = _over(m, tip, way, boundary, own)
    last, at, length, shared, rings = tip.copy(), over.copy(), tall.copy(), np.zeros(len(tip), bool), 1
    flat, lost = boundary[tip], np.zeros(len(tip), bool)
    while True:
        there = at >= 0
        shared |= there & tops[np.maximum(at, 0)]
        go = np.flatnonzero(there & ~shared & (boundary[np.maximum(at, 0)] == flat) & (ROOM * length < need))
        if not len(go) or rings >= RINGS_MOST:
            break
        nxt, more = _over(m, at[go], way[go], boundary, last[go])
        lost[go] = (nxt < 0) & (boundary[at[go]] == flat[go]) & ~flat[go]
        last[go], at[go] = at[go], nxt
        length[go] += more
        rings += 1
    room = np.where(shared, ROOM_SHARED, ROOM) * length
    for _ in range(rings if lost.any() else 0):
        best = np.where(lost, room, 0.0)
        a, b = np.concatenate([pair, pair[:, ::-1]]).T
        use = lost[a] & ~lost[b]
        if not use.any():
            break
        got = np.zeros(len(tip), bool)
        np.maximum.at(best, a[use], room[b[use]])
        got[a[use]] = True
        room, lost = np.where(got, best, room), lost & ~got
    return over, room, rings


def _follow(m: dict, moved: np.ndarray, D: np.ndarray, still: np.ndarray, held: tuple, rings: int) -> np.ndarray:
    """The points round the `moved` ones follow the moves `D`, each less the further it is: the cells between are pressed
    evenly, and nothing past `rings` moves. (Linear in D: a change of the moves is followed by itself.)"""
    N, P = len(m["points"]), m["points"]
    _on, ids, proj = held
    ring = moved & (np.abs(D).max(1) > 0)
    for _ in range(rings):
        hit = np.logical_or.reduceat(ring[m["verts"]], m["start"].astype(np.int64))
        ring[m["verts"][np.repeat(hit, m["size"])]] = True
    free = ring & ~moved & ~still
    some = np.flatnonzero(free)
    if not len(some):
        return D
    e = _edges(m, free)
    at = np.full(N, -1, np.int64)
    at[some] = np.arange(len(some))
    w = 1.0 / np.maximum(np.linalg.norm(P[e[:, 0]] - P[e[:, 1]], axis=1), 1e-300)
    a, b, w = np.concatenate([e[:, 0], e[:, 1]]), np.concatenate([e[:, 1], e[:, 0]]), np.concatenate([w, w])
    keep = free[a]
    a, b, w = at[a[keep]], b[keep], w[keep]
    whole = np.bincount(a, w, len(some))[:, None]
    near = free[b]
    from scipy.sparse import csr_matrix
    link = csr_matrix((w[near], (a[near], at[b[near]])), shape=(len(some), len(some)))
    pull = np.stack([np.bincount(a[~near], w[~near] * D[b[~near], k], len(some)) for k in range(3)], axis=1)
    slide = free[ids]
    ids, proj = at[ids[slide]], proj[slide]

    def flat(x: np.ndarray) -> np.ndarray:
        if len(ids):
            x[ids] = np.einsum("nij,nj->ni", proj, x[ids])
        return x
    # (conjugate gradients on "every point at the weighted mean of its neighbours", in the faces and edges it may slide in)
    x = np.zeros_like(pull)
    res = flat(pull.copy())
    size = float((res * res / whole).sum())
    z = res / whole
    p, rz = z.copy(), size
    for _ in range(8 * rings):
        if rz <= 1e-8 * size or rz <= 0:
            break
        q = flat(whole * p - link @ p)
        step = rz / float((p * q).sum())
        x += step * p
        res -= step * q
        z = res / whole
        rz, was = float((res * z).sum()), rz
        p = z + (rz / was) * p
    out = D.copy()
    out[some] = x
    return out


# #
# the move
# #

def fit(mesh, walls: dict[str, np.ndarray], want: dict[str, dict[str, float]]) -> tuple[np.ndarray, dict[str, Any]] | None:
    """(the points with every stack at the height asked, what stands) of a mesh as layer_census reads it, or None when no
    stack stands on these walls. `walls`: {name: its face ids}."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import band_mend as BM
    owner, neigh, geo, _bnd, _cs, _cf, _nI = mesh
    P = geo.P
    m = {"points": P, "verts": geo.dat, "start": geo.offs[:-1], "size": np.diff(geo.offs), "owner": owner, "neighbour": neigh,
         "n_cells": int(max(owner.max(), neigh.max() if len(neigh) else 0)) + 1}
    rows: list[dict[str, Any]] = []
    for name, faces in walls.items():
        got = stacks(mesh, faces, want[name])
        if got is None:
            continue
        k = got["v"].shape[1]
        rows.append({**got, "wall": np.full(len(got["v"]), len(rows)), "pad": k, "name": name})
    if not rows:
        return None
    deep = max(r["pad"] for r in rows)
    v = np.concatenate([np.pad(r["v"], ((0, 0), (0, deep - r["pad"])), constant_values=-1) for r in rows])
    n = np.concatenate([r["n"] for r in rows])
    normal = np.concatenate([r["normal"] for r in rows])
    which = np.concatenate([r["wall"] for r in rows])
    first = np.array([want[r["name"]]["first"] for r in rows])[which]
    growth = np.array([want[r["name"]]["growth"] for r in rows])[which]
    ids = np.arange(len(v))
    base, tip = v[:, 0], v[ids, n]
    way = P[tip] - P[base]
    long = np.linalg.norm(way, axis=1)
    way /= np.maximum(long, 1e-300)[:, None]
    # (heights are over the wall: a stack edge that leans - in a corner - is longer than its layers are high)
    tall = np.einsum("ij,ij->i", P[tip] - P[base], normal)
    lean = tall / np.maximum(long, 1e-300)
    lies = lean < LEAN
    lean = np.maximum(lean, LEAN)
    aim = np.zeros(len(v))
    for k in np.unique(n):
        r = n == k
        aim[r] = heights(first[r], growth[r], int(k))[:, -1]

    boundary, slide, proj = _held(m)
    tops = np.zeros(len(P), bool)
    tops[tip] = True
    # neighbours: stack edges whose tops one mesh edge joins
    e = _edges(m, tops)
    e = e[tops[e[:, 0]] & tops[e[:, 1]]]
    order = np.argsort(tip, kind="stable")
    at = np.full(len(P), -1, np.int64)
    at[tip[order[::-1]]] = order[::-1]
    pair = at[e]
    far = np.linalg.norm(P[e[:, 0]] - P[e[:, 1]], axis=1)
    over, room, rings = _room(m, tip, way, boundary, v[ids, np.maximum(n - 1, 0)], tops, np.where(lies, 0.0, (aim - tall) / lean), pair)
    rings = max(rings, RINGS)
    top = np.minimum(aim, tall + room * lean)

    def eased(value: np.ndarray, rise: np.ndarray, *, full: np.ndarray) -> np.ndarray:
        out = value.copy()
        for _ in range(60):
            new = out.copy()
            np.minimum.at(new, pair[:, 0], out[pair[:, 1]] + rise)
            np.minimum.at(new, pair[:, 1], out[pair[:, 0]] + rise)
            new = np.minimum(new, full)
            if np.array_equal(new, out):
                break
            out = new
        return out
    lower = (top < aim * (1 - NEAR)) & ~lies
    if lower.any():
        short = eased(np.where(lower, top / aim, 1.0), SLOPE * far / np.minimum(aim[pair[:, 0]], aim[pair[:, 1]]), full=np.ones(len(aim)))
        top = np.minimum(top, short * aim)

    # where each layer's top goes: the point of its stack at that height, or past the stack's top on to the point over it
    # (in the boundary) or straight on
    goal = np.zeros((*v.shape, 3))
    on_way = np.where((boundary[tip] & (over >= 0))[:, None], P[np.maximum(over, 0)] - P[tip], way)
    on_way /= np.maximum(np.linalg.norm(on_way, axis=1), 1e-300)[:, None]
    rise = np.maximum(np.einsum("ij,ij->i", on_way, normal), LEAN)
    for k in np.unique(n):
        r = np.flatnonzero(n == k)
        k = int(k)
        if k == 0:
            continue
        f, g, t = first[r], growth[r], top[r]
        tight = t < aim[r] * (1 - 1e-9)
        if tight.any():
            f = np.where(tight, np.minimum(f, t / k), f)
            g = np.where(tight, growth_for(f, t, k, float(growth.max())), g)
        h = heights(f, g, k)
        X = P[v[r, :k + 1]]
        s = np.maximum.accumulate(np.einsum("ijk,ik->ij", X - X[:, :1], normal[r]), axis=1)
        for j in range(1, k + 1):
            d = h[:, j - 1]
            seg = np.clip((s[:, 1:] < d[:, None]).sum(1), 0, k - 1)
            q = np.arange(len(r))
            part = np.clip((d - s[q, seg]) / np.maximum(s[q, seg + 1] - s[q, seg], 1e-300), 0.0, 1.0)
            inside = X[q, seg] + part[:, None] * (X[q, seg + 1] - X[q, seg])
            goal[r, j] = inside + (np.maximum(d - s[:, -1], 0.0) / rise[r])[:, None] * on_way[r]
    goal[lies] = P[np.maximum(v[lies], 0)]
    lv = np.arange(v.shape[1]) >= 1
    use = lv[None, :] & (np.arange(v.shape[1]) <= n[:, None])
    r_of, l_of = np.nonzero(use)
    pts = v[r_of, l_of]
    step = goal[r_of, l_of] - P[pts]
    moved = np.zeros(len(P), bool)
    moved[pts] = True
    still = np.zeros(len(P), bool)
    still[base] = True
    pinned = np.ones(len(P), bool)
    pinned[slide] = False
    still |= boundary & pinned
    from scipy.spatial import cKDTree
    trees = cKDTree(P[tip])
    keep, D, bad = np.zeros(len(v)), np.zeros_like(P), np.zeros(m["n_cells"], bool)
    before, known = {k: np.zeros(m["n_cells"]) for k in ("orthogonal_quality", "non_orthogonality", "skewness")}, np.zeros(m["n_cells"], bool)

    def figures(X: np.ndarray, c: np.ndarray) -> dict:
        """The figures of the cells `c` with the points at `X` (a face's angle needs the whole cell on its other side too)."""
        faces = BM._faces_of_cells_global(m, c)
        both = np.unique(np.concatenate([owner[faces], neigh[faces[faces < len(neigh)]]]))
        return CM._measure({**BM.sub_mesh(m, BM._faces_of_cells_global(m, both)), "points": X})

    def held(was: np.ndarray, c: np.ndarray, bar: float, more: float) -> np.ndarray:
        """What a cell may come to: the bar, or where cfMesh left it past the bar a little `more`, never past the mesh's own worst."""
        return np.maximum(bar, np.minimum(was[c] + more, was.max() * (1 + 1e-4)))

    def move(now: np.ndarray) -> None:
        """Every stack at the share `now` of its whole move; `bad`: the cells that harms."""
        nonlocal keep, D
        d = np.stack([np.bincount(pts, step[:, k] * (now - keep)[r_of], len(P)) for k in range(3)], axis=1)
        d = _follow(m, moved, d, still & ~moved, (boundary, slide, proj), rings)
        keep, D = now, D + d
        # (only the cells this moved are gone through)
        c = BM._cells_touching(m, np.flatnonzero(np.abs(d).max(1) > 0))
        if not len(c):
            return
        if len(new := c[~known[c]]):
            was = figures(P, new)
            for k, x in before.items():
                x[new] = was[k][new]
            known[new] = True
        after = figures(P + D, c)
        bad[c] = ((after["min_volume"][c] <= 0) | (after["orthogonal_quality"][c] <= np.minimum(0.0, before["orthogonal_quality"][c]))
                  | (after["non_orthogonality"][c] > held(before["non_orthogonality"], c, NON_ORTHO, 1.0))
                  | (after["skewness"][c] > held(before["skewness"], c, SKEW, 0.1)))

    def near(attempt: int) -> np.ndarray:
        """The stacks of the cells a move harms, and those nearest to them where a cell stands over the layers: each try further out."""
        faces = BM._faces_of_cells_global(m, np.flatnonzero(bad))
        hurt = np.zeros(len(P), bool)
        hurt[BM._points_of_faces(m, faces)] = True
        spots = geo.of(faces)[0]
        dist, spot = cKDTree(spots).query(P[tip])
        return (hurt[np.maximum(v, 0)] & (v >= 0)).any(1) | (dist <= (1.2 + 0.4 * attempt) * trees.query(spots)[0][spot])

    gently = np.full(len(far), 0.25)
    whole = np.ones(len(v))
    move(whole)
    for attempt in range(TRIES):
        if not bad.any():
            break
        move(eased(np.where(near(attempt), 0.0 if attempt >= HALVED else 0.5 * keep, keep), gently, full=whole))
    if bad.any():
        return P.copy(), {"first_asked_m": sorted({float(f) for f in np.unique(first)}), "undone": int(bad.sum())}
    for _ in range(RAISED):
        if np.mean(keep < 1 - NEAR) < ENOUGH:
            break
        was, D_was = keep, D
        move((keep + 1) / 2)
        for attempt in range(HALVED):
            if not bad.any():
                break
            move(eased(np.where(near(attempt), was, keep), gently, full=whole))
        if bad.any():
            keep, D = was, D_was
            bad[:] = False
            break
    X = P + D
    return X, _stands(P, X, v, n, first, normal, aim, base)


def _stands(P, X, v, n, first, normal, aim, base) -> dict[str, Any]:
    """What was asked and what stands, before and after, by stack edge (metres), and where a first layer is not the one asked."""
    ids = np.arange(len(v))

    def high(Q, k):
        return np.einsum("ij,ij->i", Q[np.maximum(v[ids, k], 0)] - Q[base], normal)
    one = np.minimum(n, 1)
    was, now = high(P, one), high(X, one)
    ok = n > 0
    off = ok & (np.abs(now - first) > 2 * NEAR * first)
    out = {"first_asked_m": sorted({float(f) for f in np.unique(first)}), "stacks": int(ok.sum()),
           "first_was_m": float(np.median(was[ok])), "first_m": float(np.median(now[ok])),
           "stack_asked_m": float(np.median(aim[ok])), "stack_was_m": float(np.median(high(P, n)[ok])),
           "stack_m": float(np.median(high(X, n)[ok])), "first_as_asked_pct": round(100.0 * float((~off)[ok].mean()), 2)}
    if off.any():
        worst = int(np.argmax(np.where(off, np.abs(now - first) / first, -1)))
        out["off"] = {"stacks": int(off.sum()), "first_m": [float(x) for x in np.quantile(now[off], (0.05, 0.95))],
                      "at_m": [float(x) for x in P[base[worst]]]}
    return out


def hold(ws: Path) -> dict[str, Any] | None:
    """cartesianMesh's layers in `ws` at the heights its meshDict names, written back; what stands, or None when no height is
    named, no layer stands or the mesh cannot be read. The mesh as cfMesh made it stays whenever a move cannot be made whole."""
    try:
        return _hold(Path(ws))
    except Exception:  # noqa: BLE001 - the layers as cfMesh made them stand
        logger.warning("cfMesh layer heights: the mesh stays as cfMesh made it", exc_info=True)
        return None


def _hold(ws: Path) -> dict[str, Any] | None:
    from meshpipeline.engines.foam_write import write_points
    from meshpipeline.engines.layer_census import _read_mesh
    t = time.monotonic()
    (ws / RECORD).unlink(missing_ok=True)
    try:
        want = asked((ws / "system" / "meshDict").read_text())
    except OSError:
        return None
    if not want:
        return None
    pm = ws / "constant" / "polyMesh"
    mesh, why = _read_mesh(pm)
    if mesh is None:
        logger.warning("cfMesh layer heights: %s", why)
        return None
    bnd = mesh[3]
    walls = {w: np.arange(bnd[w][0], sum(bnd[w])) for w in want if w in bnd and bnd[w][1]}
    got = fit(mesh, walls, want) if walls else None
    if got is None:
        return None
    X, stands = got
    if "undone" not in stands:
        write_points(pm, X)
    stands["seconds"] = round(time.monotonic() - t, 1)
    (ws / RECORD).write_text(json.dumps(stands))
    logger.info("cfMesh layer heights: %s", stands)
    return stands


def told(ws: Path) -> str:
    """Where the first layer is not the one asked, for the user; "" where all of it is."""
    try:
        got = json.loads((Path(ws) / RECORD).read_text())
    except (OSError, ValueError):
        return ""
    from meshpipeline.engines.cfd_requirements import _mm
    want = " and ".join(_mm(f) for f in got["first_asked_m"])
    if "undone" in got:
        return f"The wall layers have the heights cfMesh gave them, not a first layer of {want}: moving them harmed cells wherever it was tried."
    off = got.get("off")
    if not off or got["first_as_asked_pct"] >= 99.0:
        return ""
    low, high = (_mm(max(x, 0.0)) for x in off["first_m"])
    where = ", ".join(f"{1e3 * x:.4g}" for x in off["at_m"])
    return (f"The first wall layer is {want} high as asked on {got['first_as_asked_pct']:.3g}% of the wall. On the rest it is "
            f"{low if low == high else f'mostly {low} to {high}'} high, because the cells there do not allow more or less, the furthest off near ({where}) mm.")


__all__ = ["RECORD", "asked", "fit", "growth_for", "heights", "hold", "stacks", "told"]
