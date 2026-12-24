# Responsibility: Make every opening's rim an edge for Netgen by the normals written into the STL it reads - no point moves.
# Owns: finding rim edges the surface turns too little at, and the leaned normal of the lid triangle beside each.
# Boundaries: runs inside the netgen interpreter beside netgen_mesh.py - it imports only numpy, never meshpipeline. It knows nothing of Netgen's sizes, layers or volume mesh.
# Collaborates with: engines/netgen/netgen_mesh.py (writes these normals into the STL Netgen reads).
"""Netgen splits an STL into faces where neighbouring triangles turn by more than an angle, and it reads
that turn from the normals IN THE FILE, not from the points. A lid that meets the wall almost flat (a hole
through a pipe's side, a flared mouth, an opening in a wrapped skin) has no such edge, so it shares a face
with the wall and cannot be named. The file's normal of a lid triangle beside such a rim edge is therefore
leaned over, by the least that makes the turn there large enough; every other normal is the true one."""
from __future__ import annotations

import numpy as np

#: how far past Netgen's edge angle the turn at a rim is made (degrees)
MARGIN = 10.0
#: the leans tried (degrees), least first, each in this many directions round the true normal
LEANS, DIRECTIONS = (15.0, 30.0, 45.0, 60.0, 75.0), 12


def unit_normals(tris: np.ndarray) -> np.ndarray:
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)


def rim_pairs(tris: np.ndarray, is_lid: np.ndarray, labels: np.ndarray) -> np.ndarray:
    """(lid triangle, triangle across) of every edge two triangles of different patches share, a row for
    each side that is a lid."""
    _x, idx = np.unique(tris.reshape(-1, 3), axis=0, return_inverse=True)
    F = np.asarray(idx).reshape(-1, 3)
    e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    own = np.tile(np.arange(len(F)), 3)
    order = np.lexsort(e.T)
    e, own = e[order], own[order]
    same = (e[1:] == e[:-1]).all(axis=1)
    a, b = own[:-1][same], own[1:][same]
    rim = labels[a] != labels[b]
    pairs = np.concatenate([np.column_stack([a[rim], b[rim]]), np.column_stack([b[rim], a[rim]])])
    return pairs[is_lid[pairs[:, 0]]]


def leaned_normals(tris: np.ndarray, labels: np.ndarray, lids: list[int], edge_angle: float) -> tuple[np.ndarray, int]:
    """The normal to write for every triangle, and how many were leaned: a lid triangle whose rim edge
    turns by less than `edge_angle` + MARGIN gets the least lean that turns every rim edge of it that far
    (or, where none does, the one that comes nearest)."""
    N = unit_normals(tris)
    out = N.copy()
    pairs = rim_pairs(tris, np.isin(labels, lids), labels)
    need = np.cos(np.radians(edge_angle + MARGIN))
    flat = np.einsum("ij,ij->i", N[pairs[:, 0]], N[pairs[:, 1]]) > need
    turn = 2 * np.pi * np.arange(DIRECTIONS) / DIRECTIONS
    weak = np.unique(pairs[flat, 0])
    for t in weak:
        across = out[pairs[pairs[:, 0] == t, 1]]
        n = N[t]
        u = np.cross(n, np.eye(3)[int(np.argmin(np.abs(n)))])
        u /= np.linalg.norm(u)
        round_n = np.outer(np.cos(turn), u) + np.outer(np.sin(turn), np.cross(n, u))
        best, least = n, 2.0
        for lean in np.radians(LEANS):
            tried = np.cos(lean) * n + np.sin(lean) * round_n
            worst = (tried @ across.T).max(axis=1)
            k = int(np.argmin(worst))
            if worst[k] < least - 1e-9:
                best, least = tried[k], float(worst[k])
            if least <= need:
                break
        out[t] = best
    return out, len(weak)
