# Responsibility: two cells made one where the face between them stands too steep on the line through their centres.
# Owns: which pairs may be joined, the joined mesh (the face taken out, cells and points renumbered, the faces two cells
# now share more than once made one), the guards every join passes, and the layer cells' own record after it.
# Boundaries: works on a polyMesh in memory (engines/cfd_cell_measures.read); writes only through write(), which the caller
# backs up first. No point moves. Pure numpy: the same mesh in gives the same mesh out.
# Collaborates with: engines/bodyfit/band_mend.py (the caller: joins, then moves points, then joins what is left),
# engines/bodyfit/skew_mend.py (Patch: checkMesh's local measures), engines/bodyfit/prism_layers.py (merge_shared_faces),
# engines/bodyfit/local_rework.py (the mesh writer).
"""A STEEP FACE TAKEN OUT BY JOINING ITS TWO CELLS.

Where fewer layers stand beside more, the layers end one at a time, and each ends in a step cell: a tetrahedron or a pyramid one
layer high and one wall cell wide, lying on the last whole prism. Low on the wall a layer is a fiftieth of the wall cell's
width, so the line through the two centres runs nearly along the face between them. A few layers in a box beside
many: every face past 70 degrees lay between a step cell and the prism under it, on the columns between
the two. No point there can move: the step cell IS that flat. Joined, the pair is one cell with a sloped top, which is what the
end of a layer looks like, and none is left past 70.

* a whole layer is never taken away: two whole prisms are not joined, and at the wall only a step cell joins the first layer;
* a hexahedron of the core is never joined;
* a join stands only when every face of the joined cell is under the limit or no steeper than it was, no more skewed than
  max(it was, checkMesh's 4), seen from the right side by both centres, and shared with a neighbour once. One face past the
  limit may take the place of the one taken out when it is less steep (thinner layers, growth 1.2 on the fan: 187 of 3,252 ends
  gave 77 to 78 degrees for the 87 they had, which moving points then works on);
* joins are tried all together and those behind a face that breaks a guard are taken back, until none does.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import numpy as np

from meshpipeline.contracts.quality_limits import SKEWNESS_LIMIT

HEX, PRISM = 0, 1
#: what names cells by number and is not renumbered here: with one of these the mesh is left as it is
ZONES = ("cellZones", "faceZones")


def layer_range(pm: Path, n_cells: int) -> tuple[int, int] | None:
    """(first, end) of the layer cells by the extrusion's own record beside the mesh, None with none."""
    from meshpipeline.engines.layer_census import LAYER_CELLS_FILE
    try:
        r = json.loads((Path(pm) / LAYER_CELLS_FILE).read_text())
        first, count = int(r["first"]), int(r["count"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (first, first + count) if count > 0 and first >= 0 and first + count <= n_cells else None


def record_side_by_side(pm: Path, parts: list[tuple[Path, int]]) -> None:
    """THE LAYER CELLS' RECORD OF A MESH THAT IS SEVERAL PUT SIDE BY SIDE (the separate spaces of a part: mergeMeshes puts each
    one's cells after those before it): one block for each of `parts` (its polyMesh, its number of cells), by the new numbers.
    Where one has no record there is none at all, and the count goes by how the cells are connected: with the first space's
    record alone the layers of the others read as none (22 Dec, a block with two bores: half its wall bare, with all five on it)."""
    from meshpipeline.engines.layer_census import LAYER_CELLS_FILE
    blocks, before = [], 0
    for part, n_cells in parts:
        try:
            r = json.loads((Path(part) / LAYER_CELLS_FILE).read_text())
            blocks.append({"first": int(r["first"]) + before, "count": int(r["count"]),
                           "samples": {str(int(k) + before): v for k, v in r["samples"].items()}})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            (Path(pm) / LAYER_CELLS_FILE).unlink(missing_ok=True)
            return
        before += int(n_cells)
    (Path(pm) / LAYER_CELLS_FILE).write_text(json.dumps({"rule": "LAD-cfd-tmp38", "blocks": blocks}))


def _take(m: dict, faces: np.ndarray, flip: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(corners end to end, sizes) of these faces, wound the other way where `flip`."""
    size = m["size"][faces].astype(np.int64)
    start = m["start"][faces].astype(np.int64)
    loc = np.arange(int(size.sum())) - np.repeat(np.cumsum(size) - size, size)
    back = np.repeat(flip, size)
    return m["verts"][np.repeat(start, size) + np.where(back, np.repeat(size, size) - 1 - loc, loc)].astype(np.int64), size


def joined(m: dict, patches: list[dict], pairs: np.ndarray, carry: dict[str, np.ndarray] | None = None) -> tuple[dict, dict]:
    """The mesh with each pair (kept, gone) of cells as one, and {"cell": each old cell's new number, "merged": the new faces
    made of several, "twice": (k, 2) the new cells that still share more than one face, "carry": each array of `carry`, one
    value an old internal face, by the new ones (the largest of a merged face's)}. Each cell in one pair at most."""
    from meshpipeline.engines.bodyfit.prism_layers import merge_shared_faces
    n, ni = int(m["n_cells"]), len(m["neighbour"])
    pairs = np.asarray(pairs, np.int64).reshape(-1, 2)
    to, alive = np.arange(n), np.ones(n, bool)
    to[pairs[:, 1]] = pairs[:, 0]
    alive[pairs[:, 1]] = False
    new = (np.cumsum(alive) - 1)[to]
    a, b = new[m["owner"][:ni]], new[m["neighbour"]]
    keep = np.flatnonzero(a != b)
    a, b = a[keep], b[keep]
    flip = a > b
    a, b = np.where(flip, b, a), np.where(flip, a, b)
    was = {k: np.asarray(v)[keep].astype(float) for k, v in (carry or {}).items()}
    verts, size = _take(m, keep, flip)
    # the faces two cells share more than once, at the joined cells only: one face where they lie in one plane
    ours = np.zeros(int(alive.sum()), bool)
    ours[new[pairs[:, 0]]] = True
    at = np.flatnonzero(ours[a] | ours[b])
    key = a[at] * int(alive.sum()) + b[at]
    order = np.argsort(key, kind="stable")
    same = np.flatnonzero(np.diff(key[order]) == 0)
    many = np.unique(order[np.concatenate([same, same + 1])]) if len(same) else np.zeros(0, np.int64)
    merged, twice, live = np.zeros(len(a), bool), np.zeros((0, 2), np.int64), np.ones(len(a), bool)
    if len(many):
        rows = at[many]
        first = np.cumsum(size) - size
        F = np.full((len(rows), int(size[rows].max())), -1, np.int64)
        for i, f in enumerate(rows.tolist()):
            F[i, :size[f]] = verts[first[f]:first[f] + size[f]]
        G = merge_shared_faces(m["points"], F.copy(), a[rows], b[rows], 0)
        left = G[:, 0] >= 0
        wide = (G >= 0).sum(1)
        changed = left & (wide != size[rows]) | left & np.any(G[:, :F.shape[1]] != F, axis=1)
        k = a[rows] * int(alive.sum()) + b[rows]
        uk, inv, cnt = np.unique(k[left], return_inverse=True, return_counts=True)
        twice = np.column_stack([a[rows][left], b[rows][left]])[cnt[inv.reshape(-1)] > 1]
        for v in was.values():
            top = np.full(len(uk), -np.inf)
            np.maximum.at(top, np.searchsorted(uk, k), v[rows])
            v[rows] = top[np.searchsorted(uk, k)]
        live[rows[~left]] = False
        merged[rows[changed]] = True
        parts = np.split(verts, np.cumsum(size)[:-1])
        for i in np.flatnonzero(changed).tolist():
            parts[rows[i]] = G[i, :wide[i]]
            size[rows[i]] = wide[i]
        verts = np.concatenate([p for p, on in zip(parts, live.tolist(), strict=True) if on])
        a, b, size, merged = a[live], b[live], size[live], merged[live]
        was = {name: v[live] for name, v in was.items()}
    order = np.lexsort((b, a))
    inner = {"verts": verts, "start": np.cumsum(size) - size, "size": size}
    v_in, s_in = _take(inner, order, np.zeros(len(order), bool))
    outer = np.arange(ni, len(m["owner"]))
    v_out, s_out = _take(m, outer, np.zeros(len(outer), bool))
    verts, size = np.concatenate([v_in, v_out]), np.concatenate([s_in, s_out])
    used = np.zeros(len(m["points"]), bool)
    used[verts] = True
    shift = ni - len(order)
    M = {"points": m["points"][used], "verts": (np.cumsum(used) - 1)[verts], "start": np.cumsum(size) - size, "size": size,
         "owner": np.concatenate([a[order], new[m["owner"][outer]]]), "neighbour": b[order], "n_cells": int(alive.sum()),
         "n_internal": len(order), "patches": [{**p, "startFace": int(p["startFace"]) - shift} for p in patches]}
    return M, {"cell": new, "merged": np.flatnonzero(merged[order]), "twice": twice,
               "carry": {name: v[order] for name, v in was.items()}}


def _candidates(m: dict, no: np.ndarray, limit: float, may: np.ndarray) -> np.ndarray:
    """(k, 3) kept cell, gone cell, face: the steepest first, each cell once."""
    bad = np.flatnonzero((no > limit) & may)
    out: list[tuple[int, int, int]] = []
    taken: set[int] = set()
    for f in bad[np.argsort(-no[bad], kind="stable")].tolist():
        a, b = int(m["owner"][f]), int(m["neighbour"][f])
        if a in taken or b in taken:
            continue
        taken.update((a, b))
        out.append((a, b, f))
    return np.asarray(out, np.int64).reshape(-1, 3)


def _one_for_one(M: dict, faces: np.ndarray, inner: np.ndarray, now: np.ndarray, cap: np.ndarray, cells: np.ndarray,
                 less_than: np.ndarray) -> None:
    """The cap raised, in place, at the one face past it of a joined cell: to under what the face taken out had."""
    past = np.flatnonzero(inner & (now > cap + 1e-6))
    sides = np.concatenate([M["owner"][faces[past]], M["neighbour"][faces[past]]])
    count, may = np.bincount(sides, minlength=M["n_cells"]), np.full(M["n_cells"], -np.inf)
    may[cells] = less_than
    ours = np.isfinite(may)
    for f in past.tolist():
        at = [int(c) for c in (M["owner"][faces[f]], M["neighbour"][faces[f]]) if ours[c]]
        if at and all(count[c] == 1 for c in at):
            cap[f] = max(cap[f], min(may[c] for c in at))


def join_steep(m: dict, patches: list[dict], limit: float, may: Callable[[dict, np.ndarray, np.ndarray], np.ndarray],
               kind: np.ndarray, layer: np.ndarray) -> tuple[dict, dict]:
    """The mesh with the steep faces `may` allows taken out by joining their cells, and the record {"joined", "tried",
    "rounds", "cell": each old cell's new number, "kind", "layer": the new cells'}. `may(m, kind, layer)`: which internal
    faces' cells may be joined. The mesh itself (the same object) when none is."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.bodyfit import band_mend as BM
    from meshpipeline.engines.bodyfit.skew_mend import Patch
    rec: dict = {"joined": 0, "tried": 0, "rounds": 0, "cell": np.arange(int(m["n_cells"])), "kind": kind, "layer": layer}
    while True:
        vol, cc = CM.volumes_and_centres(m)
        no = BM.face_non_ortho(m, m["points"], cc)
        C = _candidates(m, no, limit, may(m, kind, layer))
        rec["tried"] += len(C)
        M = info = None
        while len(C):
            near = np.unique(C[:, :2])
            f_near = BM._faces_of_cells_global(m, near)
            sk = np.zeros(len(no))
            now = Patch(m, near, f_near, cc).measure(m["points"][Patch(m, near, f_near, cc).points])
            sk[f_near[f_near < len(no)]] = now["skew"][f_near < len(no)]
            M, info = joined(m, patches, C[:, :2], {"no": no, "sk": sk})
            new = info["cell"]
            w = np.bincount(new, vol, M["n_cells"])
            cc1 = np.column_stack([np.bincount(new, vol * cc[:, k], M["n_cells"]) for k in range(3)]) / w[:, None]
            at = info["merged"]
            cells = np.unique(np.concatenate([new[C[:, 0]], M["owner"][at], M["neighbour"][at]]))
            faces = BM._faces_of_cells_global(M, cells)
            patch = Patch(M, cells, faces, cc1)
            got = patch.measure(M["points"][patch.points])
            inner = faces < M["n_internal"]
            cap_no, cap_sk = np.full(len(faces), limit), np.full(len(faces), SKEWNESS_LIMIT)
            cap_no[inner] = np.maximum(limit, info["carry"]["no"][faces[inner]])
            cap_sk[inner] = np.maximum(SKEWNESS_LIMIT, info["carry"]["sk"][faces[inner]])
            _one_for_one(M, faces, inner, got["non_ortho"], cap_no, new[C[:, 0]], no[C[:, 2]] - BM.AIM_MARGIN)
            bad = (got["non_ortho"] > cap_no + 1e-6) | (inner & (got["skew"] > cap_sk + 1e-6)) | (got["orth"] <= 0)
            rows = np.full(M["n_cells"], -1)
            rows[new[C[:, 0]]] = np.arange(len(C))
            bf = faces[bad]
            two = np.column_stack([M["owner"][bf], np.where(bf < M["n_internal"], M["neighbour"][np.minimum(bf, M["n_internal"] - 1)],
                                                            M["owner"][bf])])
            two = rows[np.vstack([two, info["twice"], np.repeat(cells[got["vol"] <= 0], 2).reshape(-1, 2)]).astype(np.int64)]
            # of two joined cells at one such face the one with the less steep face is taken back (the later row), else the one
            back = np.unique(two.max(axis=1))
            back = back[back >= 0]
            if not len(back):
                break
            C = np.delete(C, back, axis=0)
            M = info = None
        if M is None or info is None:
            return m, rec
        new = info["cell"]
        k1, l1 = np.zeros(M["n_cells"], np.int64), np.zeros(M["n_cells"], bool)
        k1[new], l1[new] = kind, layer
        k1[new[C[:, 0]]] = len(BM.KIND_NAMES) - 1
        l1[new[C[:, 0]]] = layer[C[:, 0]] | layer[C[:, 1]]
        m, patches, kind, layer = M, M["patches"], k1, l1
        rec.update(joined=rec["joined"] + len(C), rounds=rec["rounds"] + 1, cell=new[rec["cell"]], kind=kind, layer=layer)


def step_cells(m: dict, kind: np.ndarray, layer: np.ndarray) -> np.ndarray:
    """Each internal face: between two layer cells of which one is the end of a layer (no whole prism, not joined yet)."""
    from meshpipeline.engines.bodyfit.band_mend import KIND_NAMES
    a, b = m["owner"][:len(m["neighbour"])], m["neighbour"]
    ends = layer & ~np.isin(kind, (HEX, PRISM, len(KIND_NAMES) - 1))
    return layer[a] & layer[b] & (ends[a] | ends[b])


def filler_cells(m: dict, kind: np.ndarray, layer: np.ndarray) -> np.ndarray:
    """Each internal face: between two cells of the fill, neither a layer cell nor a hexahedron of the core."""
    a, b = m["owner"][:len(m["neighbour"])], m["neighbour"]
    free = ~layer & (kind != HEX) & (kind != PRISM)
    return free[a] & free[b]


def write(pm: Path, M: dict, cell: np.ndarray, layer: tuple[int, int] | None) -> None:
    """The joined mesh into `pm`, and the layer cells' record beside it by the new numbers."""
    from meshpipeline.engines.bodyfit import local_rework as LR
    from meshpipeline.engines.layer_census import LAYER_CELLS_FILE
    pm = Path(pm)
    LR.write(pm, M)
    p = pm / LAYER_CELLS_FILE
    if layer is None or not p.exists():
        return
    r = json.loads(p.read_text())
    ours = np.unique(cell[layer[0]:layer[1]])
    single = np.bincount(cell, minlength=M["n_cells"]) == 1
    keep = {str(int(cell[int(k)])): v for k, v in (r.get("samples") or {}).items() if single[cell[int(k)]]}
    if not keep or len(ours) != ours[-1] - ours[0] + 1:
        p.unlink()          # (the census then goes by the cells' shapes, as on any mesh without the record)
        return
    p.write_text(json.dumps({**r, "first": int(ours[0]), "count": int(len(ours)), "samples": keep}))


__all__ = ["ZONES", "filler_cells", "join_steep", "joined", "layer_range", "record_side_by_side", "step_cells", "write"]
