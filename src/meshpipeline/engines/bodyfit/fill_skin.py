# Responsibility: Measure the skin a filler is given (the layers' top, the cubes' side, an opening's face): its open edges, the edges more than two of its triangles share, the triangles that cross or lie on each other; every one with its place and what it lies on.
# Boundaries: reads the live gmsh model or arrays; it changes nothing and names no cure. A place nothing was measured at is never given here (spot_fill.tightest guesses, and says so).
# Collaborates with: engines/bodyfit/spot_fill.py (name_a_place), engines/bodyfit/bodyfit_mesh.py (volume, crossing_rows), engines/bodyfit/internal_mesh.py.
from __future__ import annotations

from pathlib import Path

import numpy as np

OPEN, MANY, CROSS = "edge with a triangle on one side only", "edge of more than two triangles", "triangle that crosses or lies on another"
WALL, CUBES, TOP = "the wall", "the cubes' side", "neither the wall nor the cubes: the layers' top, or an opening's or the floor's face"


def volumes(gmsh) -> list[int]:
    """The volumes the mesh is asked of: the named ones (the "fluid"), else all. A wall's own file can bring another along,
    which nothing is asked of (inside, 22 Dec: an empty one was told as a filler that had made nothing)."""
    named = {int(v) for d, g in gmsh.model.getPhysicalGroups(3) for v in gmsh.model.getEntitiesForPhysicalGroup(d, g)}
    return [int(v) for _d, v in gmsh.model.getEntities(3) if not named or int(v) in named]


def of(gmsh, layers=()) -> dict | None:
    """{"T": triangles, "Q": squares} (node tags) of the skin round every volume that is not one of the `layers` gmsh grows
    itself: what the filler has to fill. None where one of its surfaces has no mesh yet."""
    T, Q, had = [], [], set()
    leave = {int(v) for v in layers}
    for v in volumes(gmsh):
        if v in leave:
            continue
        for _e, s in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False):
            if s in had:
                continue
            had.add(s)
            t, q = (np.asarray(gmsh.model.mesh.getElementsByType(k, s)[1], np.int64).reshape(-1, m) for k, m in ((2, 3), (3, 4)))
            if not len(t) and not len(q):
                return None
            T.append(t)
            Q.append(q)
    return {"T": np.vstack(T), "Q": np.vstack(Q)} if T else None


def edges(T: np.ndarray, Q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The edges only one face has, and those more than two have (k x 2 node numbers each)."""
    E = np.sort(np.concatenate([F[:, [i, (i + 1) % F.shape[1]]] for F in (T, Q) for i in range(F.shape[1])]), axis=1)
    U, n = np.unique(E, axis=0, return_counts=True)
    return U[n == 1], U[n > 2]


def faults(X: np.ndarray, T: np.ndarray, skin: dict | None, rec: dict) -> tuple[np.ndarray, list[str], np.ndarray]:
    """(the place of each fault (k, 3), what each is, its corners (k, 3, 3)), mm: of the `skin`, or of the triangles `T`
    alone (their crossings only) where the skin is not known apart from the other surfaces."""
    from meshpipeline.engines.bodyfit.bodyfit_mesh import crossing_rows
    X, F = np.asarray(X, float), np.asarray(T, np.int64)
    at, corners, what = [np.zeros((0, 3))], [np.zeros((0, 3, 3))], []
    if skin is not None:
        t, q = np.asarray(skin["T"], np.int64), np.asarray(skin["Q"], np.int64)
        F = np.vstack([t, q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
        for E, name in zip(edges(t, q), (OPEN, MANY), strict=True):
            corners.append(X[E[:, [0, 1, 1]]])
            at.append(X[E].mean(axis=1))
            what += [name] * len(E)
    bad = X[F[crossing_rows(X, F, rec)]]
    corners.append(bad)
    at.append(bad.mean(axis=1))
    return np.concatenate(at), what + [CROSS] * len(bad), np.concatenate(corners)


def lies_on(ws: Path, corners: np.ndarray) -> list[str]:
    """What each fault lies on: the wall, the cubes' side, or neither of them. '' where the wall was not kept."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import hexcore_block as HB
    if not len(corners):
        return []
    P = corners.reshape(-1, 3)
    # (within a thousandth of its own size, and the single precision the wall is written in)
    near = np.repeat(np.linalg.norm(corners - np.roll(corners, 1, axis=1), axis=2).max(axis=1) * 1e-3, 3) + 1e-6 * np.abs(P).max(axis=1)
    try:
        on = (HB.WallDistance(HB.read_binary_stl(ws / "bodyfit_surface.stl"))(P) <= near).reshape(-1, 3).all(axis=1)
    except (OSError, ValueError):
        return [""] * len(corners)
    cubes = np.zeros(len(corners), bool)
    if (ws / HX.JOIN_FILE).is_file():
        with np.load(ws / HX.JOIN_FILE) as z:
            cubes = (cKDTree(np.asarray(z["points"], float)).query(P)[0] <= near).reshape(-1, 3).all(axis=1)
    return [WALL if a else CUBES if b else TOP for a, b in zip(on, cubes, strict=True)]
