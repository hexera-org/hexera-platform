# Responsibility: HOW THIN THE PART IS AND HOW CLOSE ITS WALLS STAND, PLACE BY PLACE, read with its faces and edges as the
#   file is opened: at points spread over every face, the solid under the point and the open space over it to the next wall.
# Boundaries: measures only: no limit, no judgement, no shape named. A point where nothing faces it has no number. Never
#   ends a reading: what cannot be measured is left out. Lengths are the caller's own (gmsh_facts: mm).
# Collaborates with: engineer/gmsh_facts.py (scene_facts calls it with the triangles it has drawn), engineer/plan_facts.py
#   (reads the points against the plan Opus is making).
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

from meshpipeline.cad.fork_map import shared

logger = logging.getLogger(__name__)

#: points spread over the whole part by area, and the least each face gets (a small face can be the thinnest place)
POINTS, LEAST_ON_A_FACE, MOST = 4000, 4, 16000
#: the lines one core follows at a time: some hundredths of a second
RAYS = 512
#: a wall is across from a point only when it faces back at it (the cosine cad/shape_traits reads its chords with): beside
#: a corner the ray meets the next face at a glance, and that length is no thickness
FACING = 0.5
#: the shortest lengths put on their real faces where that is slow (a free-form face: about 1 ms a point)
EXACT = 32
#: the arrays kept in scene.npz: the point, its face, the wall area it stands for, the solid under it, the open space
#: over it (inf: nothing there) and the face across that space
KEYS = ("near_at", "near_face", "near_area", "near_solid", "near_gap", "near_across")


def _picks(area: np.ndarray, face: np.ndarray, rng: Any) -> tuple[np.ndarray, np.ndarray]:
    """(the triangle of each point, the wall area it stands for): by area on each face, a few on the smallest."""
    order = np.argsort(face, kind="stable")
    order = order[area[order] > 0]
    if not len(order):
        return np.zeros(0, dtype=np.int64), np.zeros(0)
    _tags, start = np.unique(face[order], return_index=True)
    total, most = float(area[order].sum()), max(1, MOST // len(start))
    tri, stands = [], []
    for rows in np.split(order, start[1:]):
        a = area[rows]
        own = float(a.sum())
        n = min(max(LEAST_ON_A_FACE, round(POINTS * own / total)), max(most, round(POINTS * own / total)))
        tri.append(rows[rng.choice(len(rows), size=n, p=a / own)])
        stands.append(np.full(n, own / n))
    return np.concatenate(tri), np.concatenate(stands)


class Caster:
    """The triangles met between two places (three plain numbers each: arrays take vtk longer to read than the search does), by a
    search tree."""

    def __init__(self, X: np.ndarray, T: np.ndarray) -> None:
        from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
        from vtkmodules.vtkCommonCore import reference, vtkIdList, vtkPoints
        from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkStaticCellLocator
        points = vtkPoints()
        points.SetData(numpy_to_vtk(np.ascontiguousarray(X, dtype=float), deep=True))
        cells = vtkCellArray()
        cells.SetCells(len(T), numpy_to_vtkIdTypeArray(
            np.hstack([np.full((len(T), 1), 3, dtype=np.int64), T.astype(np.int64)]).ravel(), deep=True))
        surface = vtkPolyData()
        surface.SetPoints(points)
        surface.SetPolys(cells)
        self._tree: Any = vtkStaticCellLocator()
        self._tree.SetDataSet(surface)
        self._tree.BuildLocator()
        self._along, self._sub, self._cell = reference(0.0), reference(0), reference(0)
        self._hit, self._where = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
        self._places, self._cells = vtkPoints(), vtkIdList()

    def first(self, a: list[float], b: list[float]) -> tuple[int, np.ndarray] | None:
        """The first triangle on the way from `a` to `b` and where it is met, None for none."""
        cell: Any = self._cell
        if not self._tree.IntersectWithLine(a, b, 1e-12, self._along, self._hit, self._where, self._sub, cell):
            return None
        return int(cell.get()), np.array(self._hit)

    def every(self, a: list[float], b: list[float]) -> list[int]:
        """Every triangle between two places."""
        self._cells.Reset()
        self._tree.IntersectWithLine(a, b, 1e-12, self._places, self._cells)
        return [self._cells.GetId(i) for i in range(self._cells.GetNumberOfIds())]


def measure(X: np.ndarray, T: np.ndarray, F: np.ndarray, sides: dict[int, tuple[float, int]],
            closest: Callable[[int, np.ndarray], np.ndarray] | None = None, slow: Any = (), seed: int = 7
            ) -> dict[str, np.ndarray]:
    """The points and what is under and over each (KEYS), {} when nothing could be measured. `sides`: for each face of a
    solid, (+1 when its triangles are drawn facing out of the solid, else -1; how many solids it belongs to). `closest`:
    the exact place on a face nearest each point given - a round wall is drawn as flats, so both ends of a length are
    put on the real faces first; on the faces in `slow` only for the EXACT shortest lengths."""
    try:
        return _measure(np.asarray(X, float), np.asarray(T), np.asarray(F), sides, closest, frozenset(int(s) for s in slow), seed)
    except Exception:  # noqa: BLE001 - a fact not measured is a fact not said: the part's reading goes on
        logger.warning("narrow places: not measured", exc_info=True)
        return {}


def _measure(X: np.ndarray, T: np.ndarray, F: np.ndarray, sides: dict[int, tuple[float, int]],
             closest: Callable[[int, np.ndarray], np.ndarray] | None, slow: frozenset[int], seed: int) -> dict[str, np.ndarray]:
    known = np.isin(F, [s for s, (sign, _n) in sides.items() if sign])
    if not known.any():
        return {}
    T, F = T[known], F[known]
    normal = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
    twice = np.linalg.norm(normal, axis=1)
    sign = np.array([sides[int(s)][0] for s in F], dtype=float)
    out = normal / np.where(twice > 0, twice, 1.0)[:, None] * np.sign(sign)[:, None]
    rng = np.random.default_rng(seed)
    tri, stands = _picks(0.5 * twice, F, rng)
    if not len(tri):
        return {}
    u, v = rng.random(len(tri)), rng.random(len(tri))
    flip = u + v > 1.0
    u[flip], v[flip] = 1.0 - u[flip], 1.0 - v[flip]
    a, b, c = (X[T[tri, i]] for i in range(3))
    at = a + u[:, None] * (b - a) + v[:, None] * (c - a)
    reach = float(np.linalg.norm(X.max(axis=0) - X.min(axis=0))) or 1.0
    eps = 1e-7 * reach
    cast = Caster(X, T)
    common = np.array([sides[int(s)][1] > 1 for s in F[tri]])

    def across_from(way: int, first: int) -> list[tuple[int, int, np.ndarray]]:
        rows = np.arange(first, min(first + RAYS, len(tri)))
        rows = rows[~common[rows]] if way > 0 else rows        # (a face two solids share has solid on both sides)
        along = way * out[tri[rows]]
        start = at[rows] + eps * along
        found = []
        for i, d, a, b in zip(rows.tolist(), along, start.tolist(), (start + reach * along).tolist(), strict=True):
            got = cast.first(a, b)
            # the wall across faces back: into the solid the ray leaves it there, over open space it meets it there
            if got is not None and -way * float(out[got[0]] @ d) >= FACING:
                found.append((i, *got))
        return found
    ends = {way: (np.full(len(tri), -1, dtype=np.int64), np.zeros((len(tri), 3))) for way in (-1, 1)}
    pieces = [(way, first) for way in ends for first in range(0, len(tri), RAYS)]
    for (way, _first), found in zip(pieces, shared(lambda p: across_from(*p), pieces, "narrow places"), strict=True):
        for i, hit, where in found:
            ends[way][0][i], ends[way][1][i] = hit, where
    face = F[tri].astype(np.int64)

    def lengths(way: int) -> np.ndarray:
        cell, end = ends[way]
        rows = np.nonzero(cell >= 0)[0]
        a, b, across = at[rows], end[rows], F[cell[rows]]
        if closest is not None:
            a, b = _on_the_faces(a, face[rows], closest, slow), _on_the_faces(b, across, closest, slow)
        d = np.linalg.norm(b - a, axis=1)
        if closest is not None and slow:
            low = np.argsort(d, kind="stable")[:EXACT]
            a[low], b[low] = _on_the_faces(a[low], face[rows][low], closest), _on_the_faces(b[low], across[low], closest)
            d[low] = np.linalg.norm(b[low] - a[low], axis=1)
        length = np.full(len(tri), np.inf)
        length[rows] = np.where(d > 10 * eps, d, np.inf)       # (walls that touch leave no space between them)
        return length
    solid, gap = lengths(-1), lengths(1)
    across = np.where(np.isfinite(gap), F[np.maximum(ends[1][0], 0)], 0).astype(np.int64)
    return dict(zip(KEYS, (at, face, stands, solid, gap, across), strict=True))


def nearest_across(near: dict[str, np.ndarray], parts_of: Mapping[str, list[str]]) -> dict[str, dict[str, Any]]:
    """Per face the narrowest open space measured over it and the face across; per part the same to ANOTHER part, from whichever
    side it was measured. `parts_of`: the parts each face belongs to. Nothing for one that no wall faces at any point."""
    found: dict[str, dict[str, Any]] = {}
    if not near:
        return found
    gap = near["near_gap"]
    for i in np.argsort(gap, kind="stable")[:int(np.isfinite(gap).sum())].tolist():
        a, b, wide = f"F{int(near['near_face'][i])}", f"F{int(near['near_across'][i])}", float(f"{gap[i]:.4g}")
        found.setdefault(a, {"gap_mm": wide, "gap_to": b})
        at = [float(f"{v:.4g}") for v in near["near_at"][i]]
        for one, other, faces in ((a, b, [a, b]), (b, a, [b, a])):
            for p in parts_of.get(one, []):
                if p not in found and (q := next((q for q in parts_of.get(other, []) if q not in parts_of[one]), None)):
                    found[p] = {"part": q, "gap_mm": wide, "faces": faces, "at_mm": at}
    return found


def width(near: dict[str, np.ndarray], share: float = 0.05) -> float | None:
    """The part's narrow width as one length: this share, by area, of the wall that has another wall under or over it is
    this narrow or narrower (bodyfit/staging.narrowest_width's own rule). None when nothing was measured."""
    if not near:
        return None
    v = np.minimum(near["near_solid"], near["near_gap"])
    rows = np.nonzero(np.isfinite(v))[0]
    if not len(rows):
        return None
    rows = rows[np.argsort(v[rows], kind="stable")]
    upto = np.cumsum(near["near_area"][rows])
    return float(v[rows][int(np.searchsorted(upto, share * upto[-1]))])


def _on_the_faces(p: np.ndarray, face: np.ndarray, closest: Callable[[int, np.ndarray], np.ndarray],
                  leave: frozenset[int] = frozenset()) -> np.ndarray:
    q = p.copy()
    for s in np.unique(face):
        if int(s) in leave:
            continue
        rows = np.nonzero(face == s)[0]
        try:
            q[rows] = closest(int(s), p[rows])
        except Exception:  # noqa: BLE001 - a face with no nearest point (a drawn one): the point as drawn
            logger.info("narrow places: face %s keeps its points as drawn", s)
    return q


__all__ = ["FACING", "KEYS", "Caster", "measure", "width"]
