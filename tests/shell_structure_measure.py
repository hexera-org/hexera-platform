"""SHMESH-44's regularity read-out for the shell tests: interior nodes with four quads round them, quads near
rectangular, element edges along the nearest boundary, a ring of quads round each hole. No run reads it (the
shell route writes only engines/shell_structure.holes into the record), so it lives with the tests that judge a
mesher change by these numbers."""
from __future__ import annotations

import math

import numpy as np

from meshpipeline.engines import shell_structure as SS
from meshpipeline.engines.shell_mesh import ShellMesh

#: a quad is "rectangular" when every corner is within RECT_DEG of 90 degrees; an element edge is "aligned" when it
#: runs within ALIGN_DEG of the nearest boundary edge or square to it
RECT_DEG = 10.0
ALIGN_DEG = 10.0
#: a sharp edge between two elements (a fold of the sheet) counts as a boundary the mesh should run along
FOLD_DEG = 30.0


def _corner_angles(xyz: np.ndarray, quads: np.ndarray) -> np.ndarray:
    """(q, 4) corner angles of each quad, degrees."""
    p = xyz[quads]
    a = np.roll(p, 1, axis=1) - p
    b = np.roll(p, -1, axis=1) - p
    cos = np.einsum("qki,qki->qk", a, b) / np.maximum(np.linalg.norm(a, axis=2) * np.linalg.norm(b, axis=2), 1e-300)
    return np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))


def measure(mesh: ShellMesh) -> dict:
    """SHMESH-44: the regularity of a shell mesh.
    - valence4: the share of interior nodes (every edge round them shared by exactly two elements, every element round
      them a quad) with exactly four quads round them - 1.0 is a perfect grid;
    - rect: the share of quads with every corner within RECT_DEG of 90 degrees;
    - aligned: the share of element edges running within ALIGN_DEG of the nearest boundary edge (a free edge, a
      junction, a fold of the sheet past FOLD_DEG) or square to it;
    - holes: per hole (a free-edge circle) whether it has a ring of quads, and how many elements round it."""
    pairs, counts, inv = SS._edges(mesh)
    xyz = mesh.xyz
    out: dict = {"nodes": int(len(xyz)), "quads": int(len(mesh.quads)), "trias": int(len(mesh.trias))}
    if not len(pairs):
        return out
    # boundary edges: free, junction (3+), and folds (two elements meeting at a sharp angle)
    sizes = [4] * len(mesh.quads) + [3] * len(mesh.trias)
    el_of_corner = np.repeat(np.arange(mesh.n_elements), sizes)
    two = np.flatnonzero(counts == 2)
    order = np.argsort(inv, kind="stable")
    starts = np.searchsorted(inv[order], np.arange(len(pairs) + 1))
    normals = np.zeros((mesh.n_elements, 3))
    for k, conn in enumerate((mesh.quads, mesh.trias)):
        if not len(conn):
            continue
        p = xyz[conn]
        nv = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]) if conn.shape[1] == 4 else np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        nv /= np.maximum(np.linalg.norm(nv, axis=1), 1e-300)[:, None]
        if k == 0:
            normals[: len(conn)] = nv
        else:
            normals[len(mesh.quads):] = nv
    fold = np.zeros(len(pairs), dtype=bool)
    cos_fold = math.cos(math.radians(FOLD_DEG))
    for i in two.tolist():
        e1, e2 = el_of_corner[order[starts[i]:starts[i + 1]]]
        fold[i] = abs(float(np.dot(normals[e1], normals[e2]))) < cos_fold
    bound = (counts != 2) | fold
    # interior nodes: on no boundary edge, every element round them a quad
    on_bound = np.zeros(len(xyz), dtype=bool)
    on_bound[pairs[bound].ravel()] = True
    in_tria = np.zeros(len(xyz), dtype=bool)
    if len(mesh.trias):
        in_tria[mesh.trias.ravel()] = True
    used = np.zeros(len(xyz), dtype=bool)
    used[pairs.ravel()] = True
    interior = used & ~on_bound & ~in_tria
    valence = np.bincount(mesh.quads.ravel(), minlength=len(xyz)) if len(mesh.quads) else np.zeros(len(xyz), dtype=int)
    n_int = int(interior.sum())
    out["interior_nodes"] = n_int
    out["valence4"] = float(f"{(valence[interior] == 4).sum() / n_int:.4f}") if n_int else None
    hist = np.bincount(valence[interior], minlength=7)[:7] if n_int else np.zeros(7, dtype=int)
    out["valence_hist"] = {str(k): int(hist[k]) for k in range(3, 7) if hist[k]}
    if len(mesh.quads):
        ang = _corner_angles(xyz, mesh.quads)
        out["rect"] = float(f"{(np.abs(ang - 90.0) <= RECT_DEG).all(axis=1).mean():.4f}")
    # alignment: each element edge against the nearest boundary edge (by midpoint)
    bpairs = pairs[bound]
    if len(bpairs):
        from scipy.spatial import cKDTree

        bmid = 0.5 * (xyz[bpairs[:, 0]] + xyz[bpairs[:, 1]])
        bdir = xyz[bpairs[:, 1]] - xyz[bpairs[:, 0]]
        bdir /= np.maximum(np.linalg.norm(bdir, axis=1), 1e-300)[:, None]
        inner = pairs[~bound]
        if len(inner):
            mid = 0.5 * (xyz[inner[:, 0]] + xyz[inner[:, 1]])
            d = xyz[inner[:, 1]] - xyz[inner[:, 0]]
            d /= np.maximum(np.linalg.norm(d, axis=1), 1e-300)[:, None]
            _dist, near = cKDTree(bmid).query(mid)
            c = np.abs(np.einsum("mi,mi->m", d, bdir[near]))
            a = np.degrees(np.arccos(np.clip(c, 0.0, 1.0)))          # 0..90
            folded = np.minimum(a, 90.0 - a)
            out["aligned"] = float(f"{(folded <= ALIGN_DEG).mean():.4f}")
    hs = SS.holes(mesh, pairs, counts)
    out["holes"] = len(hs)
    out["holes_ringed"] = sum(1 for h in hs if h["ring"])
    out["hole_list"] = hs
    return out
