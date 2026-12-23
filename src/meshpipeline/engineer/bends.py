# Responsibility: What a round face asks of the element size: its bend read over the whole face, the places on it that bend tighter than the rest, and the size below which its shape would fall flat.
# Boundaries: gmsh handed in with its CAD in the model; it reads curvature and lays the points of a size field, and leaves the model as it was. Which size wins is the sizer's.
# Collaborates with: engineer/gmsh_sizes.py (automatic refinement), engines/bodyfit/bend_sizing.py (the same reading, for a flow mesh's wall), engines/gmsh/circle_minimum.py (the points gmsh puts round a circle).
"""THE BEND IS READ OVER THE FACE, NOT AT ITS MIDDLE (22 Dec). Automatic refinement sized a curved face by its radius at the
middle of its parameters: a face flat there and tight at one end was meshed flat, and one tight there was meshed fine from
end to end. And its least size, a tenth of the part's, put 8 mm elements on the wall of a 3.2 mm hole whose rims gmsh gives
7 points: between them the wall fell flat, two thirds of it gone."""
from __future__ import annotations

import logging
import math
from typing import Any, NamedTuple

import numpy as np

from meshpipeline.engines.bodyfit import bend_sizing as READ
from meshpipeline.engines.gmsh import circle_minimum as RIMS
from meshpipeline.engines.gmsh.on_face import on_face

logger = logging.getLogger(__name__)

#: kinds with one tightest bend all over, which the face's own radius is
ONE_BEND = ("Plane", "Cylinder", "Sphere")
#: the sizes at a face's tight places are taken in this many steps to the octave, each step at its smallest: a fifth apart
STEPS = 4
#: the points of a place's size lie this share of it apart, so between two of them it has hardly grown
APART = 0.5
#: ...at most this many on one face; past it they lie farther apart
MOST_POINTS = 40_000
#: a chord as far off as this share of its element is a fault of shape (engineer/cad_gap.GAP_SHARE)
FLAT = 0.25


class Bend(NamedTuple):
    """The size over the whole face, and (size, points) of its places that bend tighter."""
    size: float
    places: list[tuple[float, np.ndarray]]

    @property
    def least(self) -> float:
        return min([self.size, *(h for h, _p in self.places)])


def read(gmsh, s: int, kind: str, radius: float | None, *, under: float, floor: float, turns: float) -> Bend | None:
    """What face `s` asks with `turns` elements round a full circle, no finer than `floor` unless its shape would be lost at
    that, and nothing where the `under` around it does. None: nothing."""
    if kind == "Plane" or kind.startswith("Discrete"):
        return None
    if kind in ONE_BEND:
        if not radius:
            return None
        return _told(Bend(max(2.0 * math.pi * radius / turns, keeps(gmsh, s, radius, floor)), []), under)
    lo, hi = gmsh.model.getParametrizationBounds(2, s)
    n = READ._counts(gmsh, s, lo, hi, under)
    uv, size = READ._cells(gmsh, s, lo, hi, n, under, 0.0, turns)
    while max(n) < READ.CLOSEST and size.min() < READ.EVEN * size.max():
        n, before = (min(READ.CLOSEST, 2 * n[0]), min(READ.CLOSEST, 2 * n[1])), size.min()
        uv, size = READ._cells(gmsh, s, lo, hi, n, under, 0.0, turns)
        if size.min() >= READ.SETTLED * before:
            break
    # the surface goes on past the face: only bends on the face itself ask
    on = on_face(gmsh, s, uv)
    if not on.any():
        return None
    wide = float(size[on].max())
    tight = np.flatnonzero(on & (size < wide * 2.0 ** (-1.0 / STEPS)))
    least = float(size[tight].min()) if len(tight) else wide
    floor = keeps(gmsh, s, least * turns / (2.0 * math.pi), floor)
    size, wide = np.maximum(size, floor), max(wide, floor)
    tight = tight[size[tight] < wide * 2.0 ** (-1.0 / STEPS)]
    if not len(tight):
        return _told(Bend(wide, []), under)
    step = np.floor(STEPS * np.log2(size[tight]))
    cell = [(hi[i] - lo[i]) / n[i] for i in (0, 1)]
    apart = _apart(gmsh, s, uv[tight], cell, size[tight])
    places = []
    for k in np.unique(step):
        of = step == k
        places.append((float(size[tight][of].min()), _spread(gmsh, s, uv[tight][of], cell, apart[of])))
    return _told(Bend(wide, places), under)


def _told(bend: Bend, under: float) -> Bend | None:
    return bend if bend.least < under else None


def keeps(gmsh, s: int, radius: float, floor: float) -> float:
    """`floor`, or the finer size a face of this radius needs to stay round. A HOLE'S WALL IS NO COARSER THAN ITS OWN RIMS:
    gmsh puts its least points round every circle whatever size is asked, and a wall coarser than them falls flat between
    them. A face with no such rim that still turns back on itself needs as many where a flat one would be a fault."""
    size = 2.0 * math.pi * radius / max(float(gmsh.option.getNumber(RIMS.OPTION)), 1.0)
    if size >= floor:
        return floor
    turns = RIMS._turns(gmsh, [abs(int(c)) for _d, c in gmsh.model.getBoundary([(2, s)], combined=False, oriented=False)])
    if any(turn > 0.49 and 0.5 * radius < length / turn / (2.0 * math.pi) < 2.0 * radius for turn, length in turns.values()):
        return size
    # (a chord h over a radius r is h^2 / 8r off it, past h / 4 once h > 2r; across a bend smaller still, only its r)
    return size if 2.0 * radius < floor < radius / FLAT and _turns_back(gmsh, s) else floor


def _turns_back(gmsh, s: int) -> bool:
    """Whether the face looks both ways: two of its places face nearly against each other."""
    lo, hi = gmsh.model.getParametrizationBounds(2, s)
    uv = np.stack(np.meshgrid(*(np.linspace(lo[i], hi[i], 9) for i in (0, 1))), axis=-1).reshape(-1, 2)
    uv = uv[on_face(gmsh, s, uv)]
    if not len(uv):
        return False
    n = np.nan_to_num(np.asarray(gmsh.model.getNormal(s, uv.ravel().tolist()), float).reshape(-1, 3))
    return bool((n @ n.T).min() < -0.9)


def _apart(gmsh, s: int, uv: np.ndarray, cell: list[float], size: np.ndarray) -> np.ndarray:
    """How many points each way of its square a place needs, to lie APART of its size from one another (n, 2)."""
    d = np.asarray(gmsh.model.getDerivative(2, s, uv.ravel().tolist()), float).reshape(-1, 2, 3)
    wide = np.linalg.norm(np.nan_to_num(d), axis=2) * np.asarray(cell)
    share = APART
    while True:
        many = np.maximum(np.ceil(wide / (share * size)[:, None]), 1.0).astype(np.int64)
        if many.prod(axis=1).sum() <= MOST_POINTS:
            return many
        share *= 1.5


def _spread(gmsh, s: int, uv: np.ndarray, cell: list[float], many: np.ndarray) -> np.ndarray:
    out = []
    for m in np.unique(many, axis=0):
        a, b = (((np.arange(k) + 0.5) / k - 0.5) * c for k, c in zip(m, cell, strict=True))
        off = np.stack(np.meshgrid(a, b, indexing="ij"), axis=-1).reshape(1, -1, 2)
        out.append((uv[(many == m).all(axis=1)][:, None] + off).reshape(-1, 2))
    at = np.vstack(out)
    return np.asarray(gmsh.model.getValue(2, s, at.ravel().tolist()), float).reshape(-1, 3)


def distance(gmsh, points: np.ndarray) -> int:
    """A field of the distance from `points`. gmsh measures it from points of the model, and takes them once, when the field
    is first read: they are put on it, the field is read, and they go, so that none is meshed. (From gmsh's own geometry too:
    a point placed by hand is kept there, and it would come back with the next thing drawn in it.)"""
    from meshpipeline.engineer.gmsh_sizes import field_at
    first = max((t for _d, t in gmsh.model.getEntities(0)), default=0) + 1
    tags = range(first, first + len(points))
    try:
        for t, p in zip(tags, points, strict=True):
            gmsh.model.addDiscreteEntity(0, t)
            gmsh.model.setCoordinates(t, *map(float, p))
        d = gmsh.model.mesh.field.add("Distance")
        gmsh.model.mesh.field.setNumbers(d, "PointsList", list(tags))
        field_at(gmsh, d, points[:1])
    finally:
        gmsh.model.removeEntities([(0, t) for t in tags])
        gmsh.model.geo.remove([(0, t) for t in tags])
    return int(d)


def boxes(points: np.ndarray, size: float, most: int = 8) -> list[dict[str, Any]]:
    """The places as a few boxes in a row along them, for what a build's facts keep of its finer places."""
    along = points[:, np.ptp(points, axis=0).argmax()]
    parts = np.array_split(points[np.argsort(along, kind="stable")], min(most, len(points)))
    return [{"box": [round(float(v), 6) for v in (*(p.min(axis=0) - size / 2), *(p.max(axis=0) + size / 2))]} for p in parts]


__all__ = ["Bend", "boxes", "distance", "keeps", "read"]
