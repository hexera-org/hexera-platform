# Responsibility: The hex core's cubes made here, in this process: the plan's box cut into cubes that halve toward the wall (the sizes hexcore.plan_core gives by distance, the wake box and the engineer's regions), as one mesh in memory; the kept cubes carved out of it; and the band of tetrahedra sewn to them.
# Owns: the octree (grow, Cubes), its mesh with the hanging points of smaller neighbours (mesh_of), which cubes the fluid holds (fluid_side), the carved core and its file (carve, save, load), the sewn mesh (sew).
# Boundaries: no size of its own (hexcore.py plans them, hexcore_block.py reads them for this wall) and no decision on what is cut (hexcore_block.cut_core); whole numbers on the finest grid until the points are written, so every shared corner is one point.
# Collaborates with: engines/bodyfit/hexcore_block.py (build_core and join_core run it), engines/foam_write.py (the case's files), engines/in_order.py (the cores).
"""The cubes were castellated by blockMesh and snappyHexMesh until 22 Dec: 324 thousand cubes round a wing took 32 s at
best, on any number of ranks (the ranks shared the cubes out again after every halving), then five tools wrote, joined,
cut and read them as text. The sizes are a plain rule of the distance from the wall, so the cubes are counted out here."""
from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CORE_NPZ = "cubes.npz"
#: rows of faces worked on at once
FACE_ROWS = 400_000


# ----------------------------------------------------------------------------------------------- whole-number places
def _strides(n: np.ndarray) -> np.ndarray:
    return np.array([1, n[0], n[0] * n[1]], dtype=np.int64)


def _keys(ijk: np.ndarray, n: np.ndarray) -> np.ndarray:
    return ijk @ _strides(n)


def _places(keys: np.ndarray, n: np.ndarray) -> np.ndarray:
    return np.stack([keys % n[0], keys // n[0] % n[1], keys // (n[0] * n[1])], axis=1)


def _at(keys: np.ndarray, asked: np.ndarray) -> np.ndarray:
    """Where each asked key stands in the sorted `keys`, -1 where it is not among them."""
    if not len(keys):
        return np.full(len(asked), -1, np.int64)
    i = np.searchsorted(keys, asked)
    i[i == len(keys)] = 0
    return np.where(keys[i] == asked, i, -1)


def _along_a_curve(p: np.ndarray) -> np.ndarray:
    """A number per place (whole coordinates) that keeps neighbours in space near each other in the count (Morton)."""
    out = np.zeros(len(p), np.uint64)
    for d in range(3):
        v = p[:, d].astype(np.uint64) & np.uint64(0x1FFFFF)
        for shift, mask in ((32, 0x1F00000000FFFF), (16, 0x1F0000FF0000FF), (8, 0x100F00F00F00F00F),
                            (4, 0x10C30C30C30C30C3), (2, 0x1249249249249249)):
            v = (v | (v << np.uint64(shift))) & np.uint64(mask)
        out |= v << np.uint64(d)
    return out


# ----------------------------------------------------------------------------------------------- the octree
@dataclass
class Cubes:
    """The cubes: per level the sorted keys of the ones not halved, each one's place, and its distance from the wall."""
    lo: np.ndarray
    size: np.ndarray            # a level-0 cube's edges (x, y, z)
    counts: np.ndarray          # level-0 cubes along x, y, z
    keys: list[np.ndarray]
    dist: list[np.ndarray]

    @property
    def top(self) -> int:
        return len(self.keys) - 1

    def middle(self, level: int, keys: np.ndarray) -> np.ndarray:
        return self.lo + (_places(keys, self.counts << level) + 0.5) * (self.size / 2 ** level)


def _spread(keys: np.ndarray, n: np.ndarray, steps: int) -> np.ndarray:
    """`keys` and every cube within `steps` faces of one."""
    seen = front = keys
    stride = _strides(n)
    for _ in range(int(steps)):
        p = _places(front, n)
        out = [front[(p[:, d] + s >= 0) & (p[:, d] + s < n[d])] + s * stride[d] for d in range(3) for s in (-1, 1)]
        near = np.unique(np.concatenate(out))
        front = near[_at(seen, near) < 0]
        if not len(front):
            break
        seen = np.union1d(seen, front)
    return seen


def _halved(keys: np.ndarray, n: np.ndarray) -> np.ndarray:
    """The eight cubes each becomes, sorted."""
    p = 2 * _places(keys, n)
    eight = np.array([(x, y, z) for z in (0, 1) for y in (0, 1) for x in (0, 1)], np.int64)
    return np.sort(_keys((p[:, None] + eight[None]).reshape(-1, 3), 2 * n))


def grow(lo: Sequence[float] | np.ndarray, hi: Sequence[float] | np.ndarray, counts: Sequence[int], top: int,
         smaller: Callable[[int, np.ndarray, np.ndarray], np.ndarray], distance: Callable[[np.ndarray], np.ndarray],
         between: int) -> Cubes:
    """The box in `counts` cubes, each halved while `smaller(level, middles, distances)` asks it and as often as keeps
    `between` cubes of a size before the next (so no cube meets one of a quarter of its size), up to `top` times. Each
    cube's distance from the wall is measured once."""
    n0 = np.asarray(counts, np.int64)
    low = np.asarray(lo, float)
    tree = Cubes(low, (np.asarray(hi, float) - low) / n0, n0, [], [])
    none = np.zeros(0, np.int64)
    split = [none] * top
    seen: list[list[tuple[np.ndarray, np.ndarray]]] = [[] for _ in range(top + 1)]
    fresh = [np.arange(int(n0.prod()), dtype=np.int64)] + [none] * top
    while any(len(f) for f in fresh):
        new = [none] * top
        for lv in range(top + 1):
            q = fresh[lv]
            if not len(q):
                continue
            mid = tree.middle(lv, q)
            d = distance(mid)
            seen[lv].append((q, d))
            if lv < top:
                ask = q[smaller(lv, mid, d)]
                new[lv] = ask[_at(split[lv], ask) < 0]
                fresh[lv + 1] = np.union1d(fresh[lv + 1], _halved(new[lv], n0 << lv))
        fresh = [none] * (top + 1)
        split = [np.union1d(a, b) for a, b in zip(split, new, strict=True)]
        for lv in range(top - 1, 0, -1):
            if len(new[lv]):
                need = np.unique(_keys(_places(_spread(new[lv], n0 << lv, between), n0 << lv) >> 1, n0 << (lv - 1)))
                need = need[_at(split[lv - 1], need) < 0]
                split[lv - 1], new[lv - 1] = np.union1d(split[lv - 1], need), np.union1d(new[lv - 1], need)
                fresh[lv] = _halved(need, n0 << (lv - 1))
    for lv in range(top + 1):
        k = np.concatenate([a for a, _d in seen[lv]] or [none])
        d = np.concatenate([b for _a, b in seen[lv]] or [np.zeros(0)])
        if lv < top:
            leaf = _at(split[lv], k) < 0
            k, d = k[leaf], d[leaf]
        order = np.argsort(k, kind="stable")
        tree.keys.append(k[order])
        tree.dist.append(d[order])
    return tree


# ----------------------------------------------------------------------------------------------- the cubes as a mesh
#: a face's corners (0 or 1 of the cube's edge) along the two axes after the one it faces, turned to look out of the cube
_ROUND = {1: ((0, 0), (1, 0), (1, 1), (0, 1)), 0: ((0, 0), (0, 1), (1, 1), (1, 0))}


def mesh_of(tree: Cubes) -> tuple[dict, list[dict], np.ndarray, np.ndarray, np.ndarray]:
    """(the cubes as a mesh in cfd_cell_measures.read's form, the box's six faces as patches {box: (axis, 0 low | 1
    high), startFace, nFaces}, every cube's middle, longest edge and distance from the wall). A face or an edge next to
    smaller cubes carries their corner in its middle, as OpenFOAM asks."""
    top, n0 = tree.top, tree.counts
    fine = n0 << top
    grid = fine + 1
    place = [_places(k, n0 << lv) for lv, k in enumerate(tree.keys)]
    corner = np.concatenate([p << (top - lv) for lv, p in enumerate(place)])
    level = np.repeat(np.arange(top + 1), [len(k) for k in tree.keys])
    order = np.argsort(_along_a_curve(corner), kind="stable")
    number = np.empty(len(order), np.int64)
    number[order] = np.arange(len(order))
    first = np.concatenate([[0], np.cumsum([len(k) for k in tree.keys])])
    ids = [number[first[lv]:first[lv + 1]] for lv in range(top + 1)]
    eight = np.array([(x, y, z) for z in (0, 1) for y in (0, 1) for x in (0, 1)], np.int64)
    points = np.unique(np.concatenate([np.unique(_keys((p[:, None] + eight[None]).reshape(-1, 3) << (top - lv), grid))
                                       for lv, p in enumerate(place) if len(p)]))
    faces: list[np.ndarray] = []
    cells: list[np.ndarray] = []
    others: list[np.ndarray] = []

    def add(lv: int, d: int, side: int, rows: np.ndarray, other: np.ndarray) -> None:
        edge = 1 << (top - lv)
        u, v = (d + 1) % 3, (d + 2) % 3
        for s in range(0, len(rows), FACE_ROWS):
            r = rows[s:s + FACE_ROWS]
            base = place[lv][r] << (top - lv)
            base[:, d] += side * edge
            c = np.repeat(base[:, None], 8, axis=1)
            for i, (a, b) in enumerate(_ROUND[side]):
                a2, b2 = _ROUND[side][(i + 1) % 4]
                c[:, 2 * i, u] += a * edge
                c[:, 2 * i, v] += b * edge
                c[:, 2 * i + 1, u] += (a + a2) * edge // 2
                c[:, 2 * i + 1, v] += (b + b2) * edge // 2
            at = np.full((len(r), 8), -1, np.int64)
            take = slice(None) if edge > 1 else slice(0, 8, 2)      # (the smallest cubes have no middles)
            at[:, take] = _at(points, _keys(c[:, take].reshape(-1, 3), grid)).reshape(len(r), -1)
            faces.append(at.astype(np.int32))
            cells.append(ids[lv][r])
            others.append(other[s:s + FACE_ROWS])
    for lv in range(top + 1):
        k, p, n = tree.keys[lv], place[lv], n0 << lv
        if not len(k):
            continue
        stride = _strides(n)
        for d in range(3):
            for side in (0, 1):
                step = 2 * side - 1
                in_box = (p[:, d] + step >= 0) & (p[:, d] + step < n[d])
                wall = np.flatnonzero(~in_box)
                add(lv, d, side, wall, np.full(len(wall), -1 - (2 * d + side)))
                q = np.flatnonzero(in_box)
                same = _at(k, k[q] + step * stride[d])
                if side:
                    add(lv, d, side, q[same >= 0], ids[lv][same[same >= 0]])
                q = q[same < 0]
                if lv and len(q):
                    beside = p[q].copy()
                    beside[:, d] += step
                    big = _at(tree.keys[lv - 1], _keys(beside >> 1, n0 << (lv - 1)))
                    add(lv, d, side, q[big >= 0], ids[lv - 1][big[big >= 0]])
                    # (the rest meet a halved cube, whose own cubes make the faces)
    V, a, b = np.concatenate(faces), np.concatenate(cells), np.concatenate(others)
    turn = (b >= 0) & (b < a)
    V[turn] = V[turn][:, ::-1]
    a[turn], b[turn] = b[turn], a[turn]
    inner = np.flatnonzero(b >= 0)
    inner = inner[np.argsort(a[inner] * len(order) + b[inner], kind="stable")]
    rows, patches, at_face = [inner], [], len(inner)
    for d in range(3):
        for side in (0, 1):
            f = np.flatnonzero(b == -1 - (2 * d + side))
            f = f[np.argsort(a[f], kind="stable")]
            rows.append(f)
            patches.append({"box": (d, side), "startFace": at_face, "nFaces": len(f)})
            at_face += len(f)
    row = np.concatenate(rows)
    V, a, b = V[row], a[row], b[row]
    size = (V >= 0).sum(axis=1)
    mesh = {"points": tree.lo + _places(points, grid) * (tree.size / 2 ** top), "verts": V[V >= 0].astype(np.int64),
            "start": np.cumsum(size) - size, "size": size, "owner": a, "neighbour": b[:len(inner)], "n_cells": len(order)}
    edge = tree.size.max() / 2.0 ** level
    mid = tree.lo + (corner + 0.5 * (1 << (top - level))[:, None]) * (tree.size / 2 ** top)
    return mesh, patches, mid[order], edge[order], np.concatenate(tree.dist)[order]


# ----------------------------------------------------------------------------------------------- the fluid's cubes
#: three ways to look from a point, along no axis and in no common plane: a surface is crossed cleanly by at least two
_LOOKS = np.array([[0.5377, 0.6143, 0.5775], [-0.7071, 0.3517, 0.6135], [0.2113, -0.8321, 0.5127]])


def inside(points: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Which points a closed surface holds (its triangles facing any way): a look from the point crosses it an odd
    number of times, two looks of three agreeing."""
    a = tris[:, 0]
    e1, e2 = tris[:, 1] - a, tris[:, 2] - a
    votes = np.zeros(len(points), int)
    for look in _LOOKS:
        h = np.cross(look, e2)
        det = np.einsum("ij,ij->i", e1, h)
        ok = np.abs(det) > 1e-300
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        for i, p in enumerate(points):
            s = p - a
            u = np.einsum("ij,ij->i", s, h) * inv
            q = np.cross(s, e1)
            v = q @ look * inv
            t = np.einsum("ij,ij->i", e2, q) * inv
            votes[i] += int((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)).sum()) % 2
    return votes >= 2


def fluid_side(mesh: dict, patches: list[dict], mid: np.ndarray, dist: np.ndarray, crossed: np.ndarray,
               tris: np.ndarray, *, internal: bool, floor: tuple[int, int] | None, least: int) -> np.ndarray:
    """The cubes standing in the fluid, clear of the wall (`crossed`: the wall may pass through them). Cubes that share a
    face and are not crossed are on one side of the wall: round a body the groups that reach the box (its floor under
    the body aside) are the air; inside a part the groups of `least` cubes or more that its closed wall holds."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = int(mesh["n_cells"])
    a, b = mesh["owner"][:len(mesh["neighbour"])], mesh["neighbour"]
    free = ~crossed[a] & ~crossed[b]
    _k, group = connected_components(coo_matrix((np.ones(int(free.sum()), np.int8), (a[free], b[free])), shape=(n, n)),
                                     directed=False)
    if internal:
        clear = np.flatnonzero(~crossed)
        many = np.bincount(group[clear], minlength=int(group.max()) + 1 if n else 0)
        deepest = clear[np.lexsort((-dist[clear], group[clear]))]
        deepest = deepest[np.unique(group[deepest], return_index=True)[1]]
        deepest = deepest[many[group[deepest]] >= least]
        air = group[deepest[inside(mid[deepest], tris)]]
    else:
        on_box = np.concatenate([mesh["owner"][p["startFace"]:p["startFace"] + p["nFaces"]] for p in patches
                                 if p["box"] != floor])
        air = np.unique(group[on_box[~crossed[on_box]]])
    return ~crossed & np.isin(group, air)


# ----------------------------------------------------------------------------------------------- the carved core
def _of_faces(m: dict, faces: np.ndarray, turn: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(the points of `faces` end to end, each face's count); `turn`: those read the other way round."""
    size = m["size"][faces]
    first = np.cumsum(size) - size
    k = np.arange(int(size.sum())) - np.repeat(first, size)
    if turn is not None:
        k = np.where(np.repeat(turn, size), np.repeat(size, size) - 1 - k, k)
    return m["verts"][np.repeat(m["start"][faces], size) + k], size


def carve(m: dict, keep: np.ndarray, patches: list[dict], join: str,
          split_face: Callable[[np.ndarray, np.ndarray], list[np.ndarray]]) -> dict:
    """The cubes where `keep` holds as a mesh of their own: `patches` ({name, type, startFace, nFaces}; those of one name
    made one) as they are, and every face between a kept cube and one cut away on the patch `join`, in triangles facing out of the cube. Returns
    {points, verts, size, owner, neighbour, n_cells, patches, join_faces, join_cubes}."""
    own, nei = m["owner"], m["neighbour"]
    ko, kn = keep[own[:len(nei)]], keep[nei]
    new_cell = np.cumsum(keep) - 1
    inner = np.flatnonzero(ko & kn)
    verts, sizes = _of_faces(m, inner)
    flat, size, owner = [verts], [sizes], [new_cell[own[inner]]]
    out_patches, at = [], len(inner)
    for name in dict.fromkeys(p["name"] for p in patches):
        of_name = [p for p in patches if p["name"] == name]
        f = np.concatenate([np.arange(p["startFace"], p["startFace"] + p["nFaces"]) for p in of_name])
        f = f[keep[own[f]]]
        v, s = _of_faces(m, f)
        flat.append(v)
        size.append(s)
        owner.append(new_cell[own[f]])
        out_patches.append({"name": name, "type": of_name[0]["type"], "startFace": at, "nFaces": len(f)})
        at += len(f)
    cut = np.flatnonzero(ko != kn)
    turn = ~ko[cut]
    cube = np.where(turn, nei[cut], own[cut])
    order = np.argsort(cube, kind="stable")
    cut, turn, cube = cut[order], turn[order], cube[order]
    v, s = _of_faces(m, cut, turn)
    first = np.cumsum(s) - s
    q = s == 4
    c = v[first[q][:, None] + np.arange(4)[None]] if q.any() else np.zeros((0, 4), np.int64)
    tri = [c[:, [0, 1, 2]], c[:, [0, 2, 3]]]
    of = [np.flatnonzero(q), np.flatnonzero(q)]
    for i in np.flatnonzero(~q):            # (a face with a smaller cube's corner on it)
        t = np.stack(split_face(v[first[i]:first[i] + s[i]], m["points"]))
        tri.append(t)
        of.append(np.full(len(t), i))
    tris, of_cut = np.concatenate(tri), np.concatenate(of)
    order = np.argsort(of_cut, kind="stable")
    tris, of_cut = tris[order], of_cut[order]
    flat.append(tris.ravel())
    size.append(np.full(len(tris), 3))
    owner.append(new_cell[cube[of_cut]])
    out_patches.append({"name": join, "type": "patch", "startFace": at, "nFaces": len(tris)})
    verts = np.concatenate(flat)
    used = np.zeros(len(m["points"]), bool)
    used[verts] = True
    return {"points": m["points"][used], "verts": (np.cumsum(used) - 1)[verts], "size": np.concatenate(size),
            "owner": np.concatenate(owner), "neighbour": new_cell[nei[inner]], "n_cells": int(keep.sum()),
            "patches": out_patches, "join_faces": len(cut), "join_cubes": len(np.unique(cube))}


def surface_of(mesh: dict, patch: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(the points of a patch made of triangles, the triangles over them, those points' numbers in the mesh)."""
    p = next(p for p in mesh["patches"] if p["name"] == patch)
    at = int(mesh["size"][:p["startFace"]].sum())
    tri = mesh["verts"][at:at + 3 * p["nFaces"]].reshape(-1, 3)
    used, inv = np.unique(tri.ravel(), return_inverse=True)
    return mesh["points"][used], inv.reshape(-1, 3), used


def save(folder: Path, mesh: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    np.savez(folder / CORE_NPZ, **{k: mesh[k] for k in ("points", "verts", "size", "owner", "neighbour")},
             n_cells=mesh["n_cells"], patches=json.dumps(mesh["patches"]))


def load(folder: Path) -> dict:
    with np.load(folder / CORE_NPZ) as z:
        return {**{k: z[k] for k in ("points", "verts", "size", "owner", "neighbour")}, "n_cells": int(z["n_cells"]),
                "patches": json.loads(str(z["patches"]))}


# ----------------------------------------------------------------------------------------------- the two meshes as one
#: two points of the join this close (a share of the smallest join edge) are one point
SAME_POINT = 1e-3


def sew(band: dict, core: dict, band_join: str, core_join: str) -> tuple[dict, int, int]:
    """The band (its cells first, numbered as they were) and the cubes as one mesh, the faces of `band_join` and
    `core_join` that are the same triangle made one inner face. Returns (the mesh, the band's faces and the cubes' left
    without a partner: those stay on their patches). Both are {points, verts, size, owner, neighbour, n_cells, patches}."""
    from scipy.spatial import cKDTree
    Pb, tb, nb = surface_of(band, band_join)
    Pc, tc, nc = surface_of(core, core_join)
    short = min((np.linalg.norm(P[t] - P[np.roll(t, 1, axis=1)], axis=2).min() for P, t in ((Pb, tb), (Pc, tc))
                 if len(t)), default=0.0)
    d, at = cKDTree(Pc).query(Pb, k=1) if len(Pb) and len(Pc) else (np.zeros(0), np.zeros(0, np.int64))
    hit = d <= SAME_POINT * short
    alone = np.bincount(at[hit], minlength=len(Pc)) == 1        # (two points on one: neither is it)
    hit &= alone[at] if len(at) else hit
    partner = np.full(len(Pb), -1, np.int64)
    partner[hit] = at[hit]
    # the triangles, by their three points' numbers on the cubes' side
    big = len(Pc) + 1
    code = np.array([1, big, big * big], np.int64)
    kc = np.sort(tc, axis=1) @ code
    kb = np.where((partner[tb] >= 0).all(axis=1), np.sort(partner[tb], axis=1) @ code, -1)
    order = np.argsort(kc)
    pair = _at(kc[order], kb)
    joined = pair >= 0
    mate = order[pair[joined]] if len(order) else np.zeros(0, np.int64)
    n_band, n_pts = band["n_cells"], len(band["points"])
    # the cubes' points: the joined ones are the band's, moved onto the cubes' own places
    number = np.full(len(core["points"]), -1, np.int64)
    number[nc[partner[hit]]] = nb[hit]
    rest = np.flatnonzero(number < 0)
    number[rest] = n_pts + np.arange(len(rest))
    points = np.concatenate([band["points"], core["points"][rest]])
    points[nb[hit]] = Pc[partner[hit]]

    def rows(m: dict, faces: np.ndarray, to: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
        v, s = _of_faces({**m, "start": np.cumsum(m["size"]) - m["size"]}, faces)
        return (v if to is None else to[v]), s
    fb0 = next(p for p in band["patches"] if p["name"] == band_join)["startFace"]
    fc0 = next(p for p in core["patches"] if p["name"] == core_join)["startFace"]
    ib, ic = len(band["neighbour"]), len(core["neighbour"])
    seam = fb0 + np.flatnonzero(joined)
    own = np.concatenate([band["owner"][:ib], band["owner"][seam], core["owner"][:ic] + n_band])
    nei = np.concatenate([band["neighbour"], core["owner"][fc0 + mate] + n_band, core["neighbour"] + n_band])
    v1, s1 = rows(band, np.concatenate([np.arange(ib), seam]), None)
    v2, s2 = rows(core, np.arange(ic), number)
    n_all = n_band + core["n_cells"]
    order = np.argsort(own.astype(np.int64) * n_all + nei, kind="stable")
    size = np.concatenate([s1, s2])
    v, s = _of_faces({"verts": np.concatenate([v1, v2]), "size": size, "start": np.cumsum(size) - size}, order)
    flat, sizes, owner = [v], [s], [own[order]]
    left_b, left_c = np.flatnonzero(~joined), np.setdiff1d(np.arange(len(tc)), mate)
    names = list(dict.fromkeys([p["name"] for p in band["patches"]] + [p["name"] for p in core["patches"]]))
    patches, start = [], len(order)
    for name in names:
        kind, count = "patch", 0
        for m, to, add, join, left in ((band, None, 0, band_join, left_b), (core, number, n_band, core_join, left_c)):
            p = next((p for p in m["patches"] if p["name"] == name), None)
            if p is None:
                continue
            f = p["startFace"] + (left if name == join else np.arange(p["nFaces"]))
            v, s = rows(m, f, to)
            flat.append(v)
            sizes.append(s)
            owner.append(m["owner"][f] + add)
            count += len(f)
            kind = p["type"] if kind == "patch" else kind
        if count:
            patches.append({"name": name, "type": kind, "startFace": start, "nFaces": count})
        start += count
    return ({"points": points, "verts": np.concatenate(flat), "size": np.concatenate(sizes),
             "owner": np.concatenate(owner), "neighbour": nei[order], "n_cells": n_all, "patches": patches},
            len(left_b), len(left_c))


__all__ = ["CORE_NPZ", "Cubes", "carve", "fluid_side", "grow", "inside", "load", "mesh_of", "save", "sew", "surface_of"]
