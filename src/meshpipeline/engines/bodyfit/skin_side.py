# Responsibility: Keep gmsh's HXT filler from putting a point ON the skin it fills from: over the skin's exactly flat patches the fill's size field says "no point here", so no cell without height is made there and no point lands on the far side.
# Boundaries: it changes no size anywhere else and no triangle of the skin; a skin with no flat patch keeps the fill's own field. It starts no other filler and mends nothing after the fill.
# Collaborates with: engines/bodyfit/hexcore_band.py, engines/bodyfit/bodyfit_mesh.py (fill_sizes), engines/bodyfit/internal_mesh.py (_sized_by), which hand it their field before the fill.
"""WHY (gmsh 4.15.2, read in its source and reproduced). Four corners of the skin in one plane can become a tetrahedron with
no thickness that lies on the skin. HXT puts a new point in the middle of a tetrahedron the size field finds too large; the
middle of that one is on the skin, and rounding decides on which side. On the near side it leaves cells with no height. On the
far side it is a point in the body, a space HXT was not asked to fill: it stops on it with "Invalid volume tag 1 in mesh size
calculation", thrown inside a parallel loop, which ends the whole program (SIGABRT), or on a broken cavity (SIGSEGV). It needs
cells asked under about 0.3 of the skin's triangles there. HXT leaves out a point whose size is not above zero: that is the way
used here."""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

#: gmsh's number of the filler this is for (the Delaunay filler reads a size under zero as its smallest cell)
HXT = 10
#: corners in one plane to within this share of the largest coordinate: rounding, not shape (a double holds 1e-16 of it, a
#: wall read from an STL 6e-8, so a plane that is not along the axes is no flat patch there, and its middles are off it)
FLAT = 1e-9
#: how near the skin is "on it": this share of the triangle's mean edge, the height under which a cell of the fill has none
#: (hexcore.BAND_HEIGHT_FLOOR)
ON_IT = 1e-6
#: the size said there (HXT takes only sizes above zero), and the one said everywhere else (no limit)
NO_POINT, ANY_SIZE = -1.0, 1e22


def flat_patches(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """Which triangles share an edge with one in their own plane (to FLAT)."""
    T = np.asarray(T, np.int64).reshape(-1, 3)
    out = np.zeros(len(T), bool)
    if len(T) < 2:
        return out
    X = np.asarray(X, float)
    E = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    apex, who = np.concatenate([T[:, 2], T[:, 0], T[:, 1]]), np.tile(np.arange(len(T)), 3)
    key = E[:, 0] * (int(T.max()) + 1) + E[:, 1]
    o = np.argsort(key, kind="stable")
    k = np.flatnonzero(key[o][1:] == key[o][:-1])
    a, b = o[k], o[k + 1]
    n = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    tol = FLAT * float(np.abs(X[np.unique(T)]).max())
    off = np.maximum(np.abs(np.einsum("ij,ij->i", X[apex[b]] - X[E[a, 0]], n[who[a]])),
                     np.abs(np.einsum("ij,ij->i", X[apex[a]] - X[E[b, 0]], n[who[b]])))
    flat = off <= tol
    out[who[a][flat]] = out[who[b][flat]] = True
    return out


def _slabs(P: np.ndarray) -> np.ndarray:
    """One very flat tetrahedron for each triangle (k, 3, 3), as (k, 3 axes, 4 corners): cut by the triangle's plane it is the
    triangle itself, and it reaches ON_IT of its mean edge to either side."""
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
    up = (n * (ON_IT * np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2).mean(axis=1))[:, None])[:, None, :]
    c = P.mean(axis=1, keepdims=True)
    return np.moveaxis(np.concatenate([c + 2.0 * (P - c) - up, c + up], axis=1), 2, 1)


def keep_off(gmsh, field: int | None, X: np.ndarray, T: np.ndarray, rec: dict) -> int | None:
    """The fill's size field `field` (None: the sizes come from a callback, which must pass a size under zero on) with NO_POINT
    on the flat patches of the skin (points `X`, triangles `T`): the field to set as background. `field` itself where the skin
    has none."""
    t = time.monotonic()
    X, T = np.asarray(X, float), np.asarray(T, np.int64).reshape(-1, 3)
    on = T[flat_patches(X, T)]
    rec["fill_off_flat_skin"] = {"triangles": int(len(on)), "of": int(len(T))}
    if not len(on):
        return field
    tets = np.concatenate([_slabs(X[on]), np.full((len(on), 1, 4), NO_POINT)], axis=1)
    # EVERY PLACE OF THE MODEL IS IN THE VIEW: where it has nothing gmsh reads size 0, the smallest cell there is, and the far field round
    # a body is many bodies away from its skin (a plain block's air stood still at the second side of its box)
    box, P = np.asarray(gmsh.model.getBoundingBox(-1, -1), float).reshape(2, 3), X[np.unique(T)]
    lo, hi = np.minimum(box[0], P.min(axis=0)), np.maximum(box[1], P.max(axis=0))
    pad = float((hi - lo).max())
    lo, hi = lo - pad, hi + pad
    # (gmsh looks among a view's tetrahedra first and then among its hexahedra: one round everything answers for the rest)
    corner = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float)
    whole = np.concatenate([(lo + corner * (hi - lo)).T, np.full((1, 8), ANY_SIZE)], axis=0)
    view = gmsh.view.add("no point on the flat skin")
    gmsh.view.addListData(view, "SS", len(tets), tets.ravel())
    gmsh.view.addListData(view, "SH", 1, whole.ravel())
    gmsh.view.probe(view, *(0.5 * (lo + hi)).tolist())       # (its search tree made here, on one thread)
    skin = gmsh.model.mesh.field.add("PostView")
    gmsh.model.mesh.field.setNumber(skin, "ViewTag", view)
    gmsh.model.mesh.field.setNumber(skin, "CropNegativeValues", 0)
    gmsh.model.mesh.field.setNumber(skin, "UseClosest", 0)
    out = skin
    if field is not None:
        out = gmsh.model.mesh.field.add("Min")
        gmsh.model.mesh.field.setNumbers(out, "FieldsList", [field, skin])
    rec["fill_off_flat_skin"]["seconds"] = round(time.monotonic() - t, 2)
    return out


def passed_on(law: Callable[..., float]) -> Callable[..., float]:
    """The size callback `law`, with NO_POINT passed on where the field under it says so."""
    return lambda dim, tag, x, y, z, lc: lc if lc < 0 else law(dim, tag, x, y, z, lc)


__all__ = ["HXT", "NO_POINT", "flat_patches", "keep_off", "passed_on"]
