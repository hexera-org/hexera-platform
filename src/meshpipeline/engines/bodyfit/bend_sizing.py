# Responsibility: the wall cells a curved face asks for between its edges: a face bent most in its middle (the rounded rim of a thin plate) is meshed as finely as its bend asks, its edges and the faces beside it growing back from there.
# Boundaries: gmsh handed in by the wall stage with its CAD in the model; it reads the faces' own curvature and makes one size field, meshes nothing and writes no file.
# Collaborates with: edge_sizing.py (the band's growth, and the field that carries a face's edge cells into its neighbours), bodyfit_mesh.py and internal_mesh.py (the wall stages), size_rules.py (which rule set a place's cells).
"""PLAN-cfd-tmp1: THE BEND INSIDE A FACE IS READ.

gmsh sizes a curved face by its curvature at the points it places, and it fills a face from its edges inwards. A face no
more than about two edge cells wide gets no point inside, and a wider one can be stepped over: a bend between two flat
edges is then never read. The rounded rim of a thin plate came out as one row of the wall's own cells, 0.24 mm off a
3.2 mm radius. Here every face whose bend varies is read over its own grid; each place takes its bend's own cell or the
nearest tighter bend's grown by the distance at the band's rate, whichever is smaller; and those sizes stand on the face
and its edges as one field beside gmsh's own. Nothing gets coarser by it.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Iterable

import numpy as np

logger = logging.getLogger(__name__)

#: a face is read at every half wall cell each way, within these counts; and again twice as closely, up to CLOSEST, while
#: that finds a bend tighter by more than SETTLED (a tight bend between two places of the first reading)
LEAST_EACH_WAY, MOST_EACH_WAY, CLOSEST, SETTLED = 12, 48, 96, 0.95
#: the sizes that spread are taken in steps of this many to the octave, each step at its smallest
STEPS = 8
#: a face whose sizes are this near one another is a round one: gmsh reads its one bend anywhere on it
EVEN = 0.98
#: the sizes of the wall now in the model, for the record of which rule set a place's cells: (places, sizes, the wall cell, the
#: face each place is on)
HELD: list = []


def _counts(gmsh, s: int, lo, hi, h: float) -> tuple[int, int]:
    """How many places each way of the face's own parameters: its middle lines' lengths over half a wall cell."""
    out = []
    for i in (0, 1):
        line = np.tile([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2], (9, 1))
        line[:, i] = np.linspace(lo[i], hi[i], 9)
        p = np.asarray(gmsh.model.getValue(2, s, line.ravel().tolist()), float).reshape(-1, 3)
        length = float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum())
        out.append(int(min(MOST_EACH_WAY, max(LEAST_EACH_WAY, math.ceil(2.0 * length / h)))))
    return out[0], out[1]


def _cells(gmsh, s: int, lo, hi, n: tuple[int, int], h: float, floor: float, points: float) -> tuple[np.ndarray, np.ndarray]:
    """(parameters, the bend's own cell there) at the middles of an n-by-n grid's squares (along the face's edges gmsh
    reads the bend itself)."""
    u, v = (lo[i] + (np.arange(n[i]) + 0.5) / n[i] * (hi[i] - lo[i]) for i in (0, 1))
    uv = np.stack(np.meshgrid(u, v, indexing="ij"), axis=-1).reshape(-1, 2)
    k = np.abs(np.nan_to_num(np.asarray(gmsh.model.getCurvature(2, s, uv.ravel().tolist()), float)))
    return uv, np.clip(2.0 * math.pi / np.maximum(k, 1e-12) / points, floor, h)


def _face(gmsh, s: int, h: float, floor: float, points: int, rate: float) -> tuple[np.ndarray, np.ndarray] | None:
    """(places over the face, the size at each), None for a face with one bend or none."""
    lo, hi = gmsh.model.getParametrizationBounds(2, s)
    n = _counts(gmsh, s, lo, hi, h)
    uv, size = _cells(gmsh, s, lo, hi, n, h, floor, points)
    if size.min() >= EVEN * size.max():
        return None
    while max(n) < CLOSEST:
        n = (min(CLOSEST, 2 * n[0]), min(CLOSEST, 2 * n[1]))
        before = size.min()
        uv, size = _cells(gmsh, s, lo, hi, n, h, floor, points)
        if size.min() >= SETTLED * before:
            break
    # the surface goes on past the face: only bends on the face itself ask
    bent = np.flatnonzero(size < 0.999 * h)
    bent = bent[[gmsh.model.isInside(2, s, [float(a), float(b)], True) > 0 for a, b in uv[bent]]]
    if not len(bent):
        return None
    from scipy.spatial import cKDTree
    at = np.asarray(gmsh.model.getValue(2, s, uv.ravel().tolist()), float).reshape(-1, 3)
    out = np.full(len(at), float(h))
    step = np.floor(STEPS * np.log2(size[bent]))
    for k in np.unique(step):
        of = bent[step == k]
        out = np.minimum(out, size[of].min() + rate * cKDTree(at[of]).query(at)[0])
    return at, out


def read(gmsh, *, h: float, floor: float, points: int, rate: float, wall: set[int] | None = None) -> dict | None:
    """The sizes the bends inside the faces ask, as a view gmsh can read: {view, faces, least}, None when no face asks.
    `wall`: these faces only (every face when None)."""
    HELD.clear()
    faces, at, size = [], [], []
    for _d, s in gmsh.model.getEntities(2) if points > 0 else []:
        if (wall is not None and s not in wall) or gmsh.model.getType(2, s) == "Plane":
            continue
        try:
            got = _face(gmsh, s, h, floor, points, rate)
        except Exception:  # noqa: BLE001 - a face the kernel cannot read keeps gmsh's own sizes
            logger.debug("face %s: its bend was not read", s, exc_info=True)
            continue
        if got is not None:
            faces.append(int(s))
            at.append(got[0])
            size.append(got[1])
    if not faces:
        return None
    P, S = np.vstack(at), np.concatenate(size)
    HELD[:] = [P, S, h, np.repeat(faces, [len(x) for x in size])]
    view = gmsh.view.add("the bends inside the faces")
    gmsh.view.addListData(view, "SP", len(S), np.column_stack([P, S]).ravel().tolist())
    return {"view": int(view), "faces": faces, "least": float(S.min())}


def field(gmsh, bends: dict | None) -> list[int]:
    """The field that holds those sizes on their faces and the edges around them ([] when there are none)."""
    if not bends:
        return []
    f = gmsh.model.mesh.field
    seen = f.add("PostView")
    f.setNumber(seen, "ViewTag", bends["view"])
    on = f.add("Restrict")
    f.setNumber(on, "InField", seen)
    f.setNumbers(on, "SurfacesList", bends["faces"])
    return [on]


def told(bends: dict | None) -> dict | None:
    """The record: how many faces were read as bent between their edges, and the finest cell that asks."""
    return {"faces": len(bends["faces"]), "least_mm": round(bends["least"], 6)} if bends else None


def held(but: Iterable[int] = ()) -> tuple[np.ndarray, np.ndarray]:
    """(sizes, places) finer than the wall cell on the wall in the model, but on these faces (sized by name)."""
    if not HELD:
        return np.zeros(0), np.zeros((0, 3))
    P, S, h, of = HELD
    on = (S < 0.999 * h) & ~np.isin(of, list(but))
    return S[on], P[on]


__all__ = ["field", "held", "read", "told"]
