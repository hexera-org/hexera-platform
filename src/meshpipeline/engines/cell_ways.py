# Responsibility: The size of a place of quadrangles in their two directions (the two pairs of opposite sides), by area; round a curved place or along an edge which of the two is which, read from how the built elements turn; and how many rows of them stand round it, counted on the mesh.
# Boundaries: numpy on corner coordinates; it reads no file, knows no kind of face by name, meshes nothing and judges nothing.
# Collaborates with: engines/cell_size.py (the one size of an element and of a place), engineer/mesh_facts.py and engineer/asked_places.py (the size where it was asked), engines/shell_places.py (a place's row on a shell), engineer/routes/sheet_fea.py (the faces and edges a sheet only ends on).
"""A QUADRANGLE HAS TWO SIZES. One number, the mean of its sides, is true of it while the two are alike. Round a bend they often are
not: 1.31 mm round it and 2.86 mm along it were told as "2.08 mm", from which the user was told "about 4 rows" where 6 stand (22 Dec)."""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from meshpipeline.engines.cell_size import middle, plane_area
from meshpipeline.engines.mesh_requirements import GLOBAL_MET_BAND

#: a direction is the one the place turns in when it is nearer to it than to the diagonal between the two: the turn met along a
#: direction goes with the square of its cosine
_NEARER = math.tan(math.pi / 8.0) ** 2
#: two neighbours that lean less than this from each other (radians) are in one plane
_FLAT = 1e-4


def alike(a: float, b: float) -> bool:
    """Whether one number is true of both: each within the band a size is met in (mesh_requirements.global_met) of their mean."""
    return abs(a - b) <= GLOBAL_MET_BAND * (a + b) * (1 + 1e-9)


def sizes(X: np.ndarray, quads: np.ndarray) -> np.ndarray:
    """(quads, 2): each one's size in its two directions, the mean of two opposite sides."""
    p = X[quads]
    side = np.linalg.norm(np.roll(p, -1, axis=1) - p, axis=2)
    return np.stack([(side[:, 0] + side[:, 2]) / 2.0, (side[:, 1] + side[:, 3]) / 2.0], axis=1)


def _sides(quads: np.ndarray, trias: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(each quad's four sides as rows of the place's sides, how many of the place's elements each side is of)."""
    ends = [np.stack([c, np.roll(c, -1, axis=1)], axis=2).reshape(-1, 2) for c in (quads, trias) if len(c)]
    _u, row, count = np.unique(np.sort(np.concatenate(ends), axis=1), axis=0, return_inverse=True, return_counts=True)
    return row.reshape(-1)[:4 * len(quads)].reshape(-1, 4), count


def _met(side: np.ndarray, count: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Every two quads that share a side nothing else is on: (their places in `side`, flat), one row a side."""
    flat = side.ravel()
    order = np.argsort(flat, kind="stable")
    two = np.flatnonzero(flat[order][1:] == flat[order][:-1])
    a, b = order[two], order[two + 1]
    ok = count[flat[a]] == 2
    return a[ok], b[ok]


def _round(X: np.ndarray, quads: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(which direction of each quad the place turns in, whether the place itself says so there)."""
    p = X[quads]
    n = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)
    ea, eb, c = a // 4, b // 4, p.mean(axis=1)
    # (two neighbours are often of two faces whose sides are numbered the other way about: a lean, never a flip)
    lean = np.arctan2(np.linalg.norm(np.cross(n[ea], n[eb]), axis=1), np.abs(np.einsum("ij,ij->i", n[ea], n[eb])))
    bent = lean / np.maximum(np.linalg.norm(c[ea] - c[eb], axis=1), 1e-300)
    # stepping over a side goes the way of the other two sides
    at = np.concatenate([2 * ea + 1 - a % 2, 2 * eb + 1 - b % 2])
    many = np.bincount(at, minlength=2 * len(quads)).reshape(-1, 2)
    turn = np.bincount(at, np.tile(bent, 2), 2 * len(quads)).reshape(-1, 2) / np.maximum(many, 1)
    most = np.bincount(at, np.tile(lean, 2), 2 * len(quads)).reshape(-1, 2).max(axis=1)
    way = np.argmax(turn, axis=1)
    return way, (many > 0).all(axis=1) & (most > _FLAT) & (turn.min(axis=1) <= _NEARER * turn.max(axis=1))


def _rows(quads: np.ndarray, side: np.ndarray, count: np.ndarray, a: np.ndarray, b: np.ndarray, way: np.ndarray,
          area: np.ndarray) -> list[int] | None:
    """[fewest, most] elements met on the way round the place from one end of it to the other, or all the way round; None where
    a triangle, or a quad that lies otherwise, stands in the way of more than the rest can speak for."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    m = len(quads)
    over = np.arange(4)[None, :] % 2 == (1 - way)[:, None]          # the sides one steps over on the way round
    ok = over.ravel()[a] & over.ravel()[b]
    _k, chain = connected_components(coo_matrix((np.ones(int(ok.sum())), (a[ok] // 4, b[ok] // 4)), shape=(m, m)), directed=False)
    linked = np.zeros(4 * m, bool)
    linked[a[ok]] = linked[b[ok]] = True
    stuck = (over & ~linked.reshape(-1, 4) & (count[side] > 1)).any(axis=1)
    whole = np.bincount(chain, stuck) == 0
    if area[whole[chain]].sum() < (1.0 - GLOBAL_MET_BAND) * area.sum():
        return None
    long = np.bincount(chain)[whole]
    return [int(long.min()), int(long.max())]


def of(X: np.ndarray, quads: np.ndarray, trias: np.ndarray | None = None, *, edge: np.ndarray | None = None) -> dict[str, Any] | None:
    """A place's size in its quads' two directions when one number is not true of both, None when it is, or when triangles are
    most of it: {round, along, rows} on a place that turns one way (rows: [fewest, most] counted round it), {along, away, sides} at
    an edge (`edge`: which nodes lie on it; sides: how many stand on it), else {one, other} (each quad's shorter and longer direction)."""
    quads = np.asarray(quads, np.int64).reshape(-1, 4)
    trias = np.zeros((0, 3), np.int64) if trias is None else np.asarray(trias, np.int64).reshape(-1, 3)
    if not len(quads):
        return None
    area = plane_area(X, quads)
    if not area.sum() > (plane_area(X, trias).sum() if len(trias) else 0.0):
        return None
    two = sizes(X, quads)
    if edge is not None:
        on = edge[quads] & edge[np.roll(quads, -1, axis=1)]
        way = np.argmax(on[:, :2] | on[:, 2:], axis=1)
        its = on.any(axis=1)
        if not its.any():
            return None
        k = np.flatnonzero(its)
        got = {"along": middle(two[k, way[k]], area[k]), "away": middle(two[k, 1 - way[k]], area[k])}
        return None if alike(*got.values()) else {**got, "sides": len(k)}
    side, count = _sides(quads, trias)
    a, b = _met(side, count)
    way, sure = _round(X, quads, a, b)
    if area[sure].sum() >= (1.0 - GLOBAL_MET_BAND) * area.sum():
        k = np.flatnonzero(sure)
        got = {"round": middle(two[k, way[k]], area[k]), "along": middle(two[k, 1 - way[k]], area[k])}
        if alike(*got.values()):
            return None
        rows = _rows(quads, side, count, a, b, way, area)
        return {**got, **({"rows": rows} if rows else {})}
    got = {"one": middle(two.min(axis=1), area), "other": middle(two.max(axis=1), area)}
    return None if alike(*got.values()) else got


def held(got: dict[str, Any]) -> list[float]:
    """The numbers a size asked at the place is held to: the one round it where it turns one way, the one along it at an edge (what
    lies the other way is told beside, and is the growth's), and both where neither is the place's own."""
    return next(([float(got[k])] for k in ("round", "along") if k in got and "one" not in got), [float(v) for v in numbers(got).values()])


def fits(got: dict[str, Any], asked: float) -> bool:
    """Whether the rows round the place, or the sides on its edge, are the asked size's: a length holds a whole number of them, so
    1.5 mm on 7.85 mm is 5 or 6 (1.57 or 1.31 mm), and no mesh has it nearer."""
    many = got.get("rows") or [got.get("sides") or 0]
    if not min(many) or not asked > 0:
        return False
    return all(math.floor(w) <= n <= math.ceil(w) for n in many for w in [n * held(got)[0] / asked])


def met(got: dict[str, Any], asked: float, is_met) -> bool:
    """Whether a place with two sizes has the size asked (`is_met`: whether one number meets it)."""
    return all(is_met(v) for v in held(got)) or fits(got, asked)


#: how each direction is said
SAID = {"round": "round it", "along": "along it", "away": "away from it", "one": "one way", "other": "the other"}


def numbers(got: dict[str, Any]) -> dict[str, float]:
    return {k: float(got[k]) for k in SAID if k in got}


def words(got: dict[str, Any]) -> str:
    """"1.31 mm round it, 2.86 mm along it"."""
    return ", ".join(f"{v:.3g} mm {SAID[k]}" for k, v in numbers(got).items())


def rows_said(got: dict[str, Any]) -> str:
    """"6 rows stand round it, counted on the mesh"; "" where none were counted."""
    lo, hi = got.get("rows") or (0, 0)
    if not hi:
        return ""
    return f"{lo if lo == hi else f'{lo} to {hi}'} row{'' if hi == 1 else 's'} stand{'s' if hi == 1 else ''} round it, counted on the mesh"


__all__ = ["SAID", "alike", "fits", "held", "met", "numbers", "of", "rows_said", "sizes", "words"]
