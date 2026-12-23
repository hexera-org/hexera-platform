# Responsibility: Mend a flat tetrahedron of a gmsh volume where it is (LAD-cfd-tmp29): gmsh's optimisers on the tetrahedra round it alone.
# Owns: the patch round the flat cells, the model of its own it is worked on in, and putting the result back.
# Boundaries: runs inside a stage process with gmsh started and the volume filled; nothing outside the patch moves; what counts as flat is the caller's.
# Collaborates with: engines/bodyfit/hexcore_band.py (the band round the cubes).
from __future__ import annotations

from collections.abc import Callable

import numpy as np

from meshpipeline.engines.bodyfit.heard import heard
from meshpipeline.engines.in_order import row_order

TET, TRI = 4, 2

#: gmsh's own local optimisers, each after the one before it left a flat cell: points moved, then cells swapped. Not
#: Netgen's: it lays its cells over the old ones in a patch, left cells over one another in a volume with a flat cell
#: (1.7 parts in a thousand of a unit block), and can end the whole process
METHODS = ("Relocate3D", "")
#: ...and the cells after it fill the space they filled before, to this share of it (rounding)
SAME_SPACE = 1e-9


def skin(T: np.ndarray) -> np.ndarray:
    """The faces of the tetrahedra T that are on no other of them, each row sorted, the rows in order."""
    T = np.asarray(T, np.int64).reshape(-1, 4)
    f = np.sort(np.concatenate([T[:, [1, 2, 3]], T[:, [0, 2, 3]], T[:, [0, 1, 3]], T[:, [0, 1, 2]]]), axis=1)
    f = f[row_order(f)]
    same = np.concatenate([[False], (f[1:] == f[:-1]).all(axis=1), [False]])
    return f[~same[1:] & ~same[:-1]]


def space(X: np.ndarray, T: np.ndarray) -> float:
    """The volume the cells T enclose; one turned inside out counts against it."""
    a, b, c, d = (np.asarray(X, float)[np.asarray(T, np.int64).reshape(-1, 4)[:, k]] for k in range(4))
    return float(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a).sum() / 6.0)


def stretched(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """The aspect ratio of each tetrahedron as checkMesh reads it: the most over the least its faces show along the axes,
    or the area they have against the volume in them, whichever is worse."""
    a, b, c, d = (np.asarray(X, float)[np.asarray(T, np.int64).reshape(-1, 4)[:, k]] for k in range(4))
    seen = sum(np.abs(np.cross(q - p, r - p)) for p, q, r in ((a, b, c), (a, b, d), (a, c, d), (b, c, d))) / 2.0
    vol = np.maximum(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a) / 6.0, 1e-300)
    return np.maximum(seen.max(axis=1) / np.maximum(seen.min(axis=1), 1e-300), seen.sum(axis=1) / 6.0 / np.cbrt(vol) ** 2)


def around(T: np.ndarray, seed: np.ndarray, rings: int) -> np.ndarray:
    """Which of T are within `rings` rows of the cells `seed` (a row: the cells that share a corner with the last)."""
    near = np.asarray(seed, bool).copy()
    for _ in range(rings):
        at = np.zeros(int(T.max()) + 1, bool)
        at[T[near]] = True
        near = at[T].any(axis=1)
    return near


def optimised(gmsh, X: np.ndarray, T: np.ndarray, method: str) -> tuple[np.ndarray, np.ndarray]:
    """(points, tetrahedra) after gmsh's optimiser `method` on T alone, in a model of its own: its outer faces are held,
    the points on them keep their rows, and a point past len(X) is new. In a model of its own because gmsh works on a
    whole model whatever volumes it is given ("not interfaced yet", it says): asked for the band alone it moved the
    layers' nodes as well, and 1,963 cells of a propeller's layers were turned inside out for 2 flat cells (22 Dec)."""
    outer = skin(T)
    held = np.unique(outer)
    free = np.setdiff1d(np.unique(T), held)
    here, renumber = gmsh.model.getCurrent(), gmsh.option.getNumber("Mesh.Renumber")
    gmsh.model.add("round the flat cells")
    try:
        gmsh.option.setNumber("Mesh.Renumber", 0)
        s = gmsh.model.addDiscreteEntity(2)
        v = gmsh.model.addDiscreteEntity(3, -1, [s])
        for dim, tag, at in ((2, s, held), (3, v, free)):
            if len(at):
                gmsh.model.mesh.addNodes(dim, tag, (at + 1).tolist(), X[at].ravel().tolist())
        gmsh.model.mesh.addElementsByType(s, TRI, [], (outer + 1).ravel().tolist())
        gmsh.model.mesh.addElementsByType(v, TET, [], (T + 1).ravel().tolist())
        with heard(gmsh):
            gmsh.model.mesh.optimize(method, force=True)
        tags, xyz, _p = gmsh.model.mesh.getNodes()
        new = gmsh.model.mesh.getElementsByType(TET, v)[1].astype(np.int64).reshape(-1, 4) - 1
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(here)
        gmsh.option.setNumber("Mesh.Renumber", renumber)
    tags = tags.astype(np.int64) - 1
    P = np.zeros((max(int(tags.max()) + 1, len(X)), 3))
    P[: len(X)] = X
    P[tags] = xyz.reshape(-1, 3)
    if not (np.array_equal(P[held], X[held]) and np.array_equal(skin(new), outer)):
        raise RuntimeError("it moved the faces round the patch")
    if abs(space(P, new) - space(X, T)) > SAME_SPACE * abs(space(X, T)):
        raise RuntimeError("it left cells over one another")
    return P, new


def _put_back(gmsh, volume: int, conn: np.ndarray, patch: np.ndarray, tag_of: np.ndarray, before: tuple, after: tuple) -> None:
    """The patch's cells in the volume: its points moved where the cells are the same ones, else the volume's cells written
    again with the patch's new ones (gmsh has no way to take single points away)."""
    X, T = before
    P, new = after
    if np.array_equal(new, T):
        for k in np.flatnonzero((P[: len(X)] != X).any(axis=1)).tolist():
            gmsh.model.mesh.setNode(int(tag_of[k]), P[k].tolist(), [])
        return
    own, xyz, _p = gmsh.model.mesh.getNodes(3, volume, includeBoundary=False)
    own = own.astype(np.int64)
    held = np.zeros(len(P), bool)
    held[np.unique(skin(T))] = True
    used = np.zeros(len(P), bool)
    used[new] = True
    fresh = np.flatnonzero(used & ~held)                         # (its inner points are written new, whatever became of them)
    to = np.concatenate([tag_of, np.zeros(len(P) - len(tag_of), np.int64)])
    to[fresh] = int(gmsh.model.mesh.getMaxNodeTag()) + 1 + np.arange(len(fresh))
    keep = ~np.isin(own, tag_of[~held[: len(X)]])
    try:
        _write(gmsh, volume, np.concatenate([own[keep], to[fresh]]), np.concatenate([xyz.reshape(-1, 3)[keep], P[fresh]]),
               np.concatenate([conn[~patch], to[new]]))
    except Exception:
        _write(gmsh, volume, own, xyz, conn)                     # (the volume as it was before the mend)
        raise


def _write(gmsh, volume: int, tags: np.ndarray, xyz: np.ndarray, cells: np.ndarray) -> None:
    gmsh.model.mesh.clear([(3, volume)])
    gmsh.model.mesh.addNodes(3, volume, tags.tolist(), xyz.ravel().tolist())
    gmsh.model.mesh.addElementsByType(volume, TET, [], cells.ravel().tolist())


def _once(gmsh, volume: int, flat: Callable[[np.ndarray, np.ndarray], np.ndarray], rings: int, seen: list) -> tuple[int, int]:
    """(flat cells before, after) one pass over the patch `rings` rows wide round the volume's flat cells."""
    conn = gmsh.model.mesh.getElementsByType(TET, volume)[1].astype(np.int64).reshape(-1, 4)
    if not len(conn):
        return 0, 0
    tags, xyz, _p = gmsh.model.mesh.getNodes(3, volume, includeBoundary=True)
    at = np.zeros((int(tags.max()) + 1, 3))
    at[tags.astype(np.int64)] = xyz.reshape(-1, 3)
    bad = flat(at, conn)
    first = left = int(bad.sum())
    if not left:
        return 0, 0
    patch = around(conn, bad, rings)
    tag_of, T = np.unique(conn[patch], return_inverse=True)
    T = T.reshape(-1, 4)
    X = at[tag_of]
    best = (X, T)
    for m in METHODS:
        try:
            got = optimised(gmsh, *best, m)
        except Exception as exc:  # noqa: BLE001 - an optimiser that stops leaves the cells as they were
            seen.append({"method": m or "gmsh", "cells": int(len(T)), "stopped": str(exc)[:120]})
            continue
        n = int(flat(*got).sum())
        seen.append({"method": m or "gmsh", "cells": int(len(T)), "flat_left": n})
        if n < left:
            best, left = got, n
        if not left:
            break
    if left < first:
        try:
            _put_back(gmsh, volume, conn, patch, tag_of, (X, T), best)
        except Exception as exc:  # noqa: BLE001 - the cells are as they were, and the flat ones are still there
            seen.append({"method": "written back", "cells": int(len(T)), "put_back": str(exc)[:200]})
            return first, first
    return first, left


def mend(gmsh, volumes: list[int], flat: Callable[[np.ndarray, np.ndarray], np.ndarray]) -> tuple[int, int, list]:
    """The flat tetrahedra of `volumes` (`flat(points, cells)` says which) mended where they are: (how many there were,
    how many are left, what was done). The patch round them is widened as long as a wider one leaves fewer."""
    seen: list = []
    found = total = 0
    for v in volumes:
        rings, was = 2, None
        while True:
            first, left = _once(gmsh, v, flat, rings, seen)
            found += first if was is None else 0
            if not left or (was is not None and left >= was):
                break
            rings, was = 2 * rings, left
        total += left
    return found, total, seen


__all__ = ["METHODS", "around", "mend", "optimised", "skin", "space", "stretched"]
