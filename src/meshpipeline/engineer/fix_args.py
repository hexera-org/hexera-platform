# Responsibility: EVERY ARGUMENT OPUS GIVES A FIX IS CARRIED OUT AS GIVEN OR REFUSED AT ONCE WITH THE REASON (Areen, 22 Dec,
#   the live fan: a box and a radius were dropped without a word and the mesher got one point). One reading of the area a
#   fix is for, and one check that it is on the part, for every way of every mesher (what a way does not use: contracts/fix_spot).
# Owns: the area (Area, area) and its words, whether an argument was given, a number read as one.
# Boundaries: pure; it knows no mesher. Each step says what its ways take (contracts/fix_spot.Way) and carries it out.
# Collaborates with: engineer/session.py (fix_spot, fix_wall), engineer/spot.py, foam_spot.py, cfd_wall.py,
#   routes/hexcore_spot.py, fix_measured.py (what was really done).
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.contracts.fix_spot import TOLD

#: the ways to say where: places with how far round each, a box or a point with its own radius, the part's faces
PLACE = ("at_mm", "reach_mm", "where")
ROUND, AREA = ("at_mm", "reach_mm", "radius_mm"), ("at_mm", "reach_mm", "radius_mm", "where", "faces")


def given(v: Any) -> bool:
    """Whether an argument was given: an empty one says nothing, a 0 does."""
    return v is not None and not (isinstance(v, str | list | tuple | dict) and not len(v))


def number(v: Any) -> float | None:
    ok = isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
    return float(v) if ok else None


def _short(v: Any) -> str:
    said = str(v)
    return said if len(said) <= 80 else said[:77] + "..."


@dataclass
class Area:
    """Where a fix is made, in mm: balls [x, y, z, radius], boxes [x0, y0, z0, x1, y1, z1] and CAD faces; `at` are places
    given with no radius (the step's own reach holds)."""
    balls: list[list[float]] = field(default_factory=list)
    boxes: list[list[float]] = field(default_factory=list)
    faces: list[str] = field(default_factory=list)
    at: list[list[float]] = field(default_factory=list)
    #: a radius given with no place: round each place the build stopped at
    radius: float | None = None

    def named(self) -> bool:
        return bool(self.balls or self.boxes or self.faces or self.at)


def _row(v: Any, n: int) -> list[float] | None:
    got = [number(x) for x in v] if isinstance(v, list | tuple) and len(v) == n else [None]
    return got if all(x is not None for x in got) else None  # type: ignore[return-value]


def area(c: Mapping[str, Any]) -> Area:
    """The area of a fix. Raises ValueError, in words for Opus, for one that cannot be read as given."""
    out = Area()
    rounds = {k: number(c[k]) for k in ("reach_mm", "radius_mm") if given(c.get(k))}
    for k, v in rounds.items():
        if v is None or v <= 0:
            raise ValueError(f"{k}: a length above 0 mm")
    if len(set(rounds.values())) > 1:
        raise ValueError("reach_mm and radius_mm are the same thing, how far round each place: give one of them")
    r = next(iter(rounds.values()), None)
    for p in c.get("at_mm") or []:
        row = _row(p, 3)
        if row is None:
            raise ValueError("at_mm: places as [x, y, z] in mm")
        if r is None:
            out.at.append(row)
        else:
            out.balls.append([*row, r])
    for w in c.get("where") or []:
        if isinstance(w, str):
            out.faces.append(w)
            continue
        if not isinstance(w, Mapping):
            raise ValueError("where: a box, or a point with a radius_mm")
        keys = {k for k, v in w.items() if given(v)}
        box, ball = _row(w.get("box"), 6), _row(w.get("sphere"), 4)
        point, rad = _row(w.get("point"), 3), number(w.get("radius_mm"))
        if keys == {"box"} and box:
            lo, hi = [min(box[i], box[i + 3]) for i in range(3)], [max(box[i], box[i + 3]) for i in range(3)]
            if any(b <= a for a, b in zip(lo, hi, strict=True)):
                raise ValueError(f"where: the box {_short(w['box'])} has no volume: [x0, y0, z0, x1, y1, z1] in mm")
            out.boxes.append([*lo, *hi])
        elif keys == {"sphere"} and ball and ball[3] > 0:
            out.balls.append(ball)
        elif keys == {"point", "radius_mm"} and point and rad and rad > 0:
            out.balls.append([*point, rad])
        elif keys == {"point"} and point and r is not None:
            out.balls.append([*point, r])
        else:
            raise ValueError(f"where: {_short(dict(w))} cannot be read as given: a box [x0, y0, z0, x1, y1, z1], or a point "
                             "[x, y, z] with a radius_mm (mm)")
    out.faces += [str(f) for f in c.get("faces") or []]
    if bad := [f for f in out.faces if not (f[:1] == "F" and f[1:].isdigit())]:
        raise ValueError(f"faces: {', '.join(map(_short, bad))} is not a face of the part (F12...)")
    if r is not None and not out.balls:
        if out.named():
            raise ValueError(f"{next(iter(rounds))} is how far round a place, and a box or a face has its own extent: leave it "
                             "out, or give the places (at_mm) it goes round")
        out.radius = r
    return out


def off_the_wall(a: Area, scene_npz: Path) -> str:
    """Why a place given for something on the wall reaches none of it, "" when every one does."""
    import numpy as np

    from meshpipeline.cad.nearest_triangle import into, nearest
    if not a.balls and not a.boxes:
        return ""
    with np.load(scene_npz) as z:
        X, T = np.asarray(z["X"], float), z["T"]
    if a.balls:
        B = np.asarray(a.balls, float)
        off, tri = nearest(B[:, :3], X[T])
        for b, d, k in zip(B, off, tri, strict=True):
            if d > b[3]:
                return (f"there is no wall within {b[3]:g} mm of ({b[0]:g}, {b[1]:g}, {b[2]:g}): the nearest is {d:.4g} mm away, "
                        f"near ({', '.join(f'{v:.4g}' for v in X[T[k]].mean(axis=0))})")
    for b in a.boxes:
        if not into(X[T], boxes=[b]).any():
            return f"there is no wall in the box {_short(b)}: the part is from ({', '.join(f'{v:.4g}' for v in X.min(axis=0))}) " \
                   f"to ({', '.join(f'{v:.4g}' for v in X.max(axis=0))}) mm"
    return ""


def regions(points_mm: Any, reach_mm: float) -> tuple[Any, Any, int]:
    """(the places as rows, the region each is in, how many): places within reach of each other, one to the next."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    P = np.asarray(points_mm, dtype=float).reshape(-1, 3)
    if not len(P):
        return P, np.zeros(0, dtype=int), 0
    near = cKDTree(P).query_pairs(reach_mm, output_type="ndarray")
    k, of_ = connected_components(coo_matrix((np.ones(len(near)), (near[:, 0], near[:, 1])), shape=(len(P), len(P))),
                                  directed=False)
    return P, of_, int(k)


def left(points_mm: Any, reached: Any, reach_mm: float, scene_npz: Path) -> dict[str, Any]:
    """The stop's places a fix does not reach, by region, each written as `where` takes it, so that the next answer can take
    them in: most places first. {} when it reaches them all."""
    import numpy as np

    from meshpipeline.cad.nearest_triangle import nearest
    P, hit = np.asarray(points_mm, dtype=float).reshape(-1, 3), np.asarray(reached, dtype=bool)
    if not len(P):
        return {}
    said: dict[str, Any] = {"places_of_the_stop_reached": f"{int(hit.sum())} of {len(P)}"}
    if hit.all():
        return said
    P, of_, k = regions(P[~hit], reach_mm)
    with np.load(scene_npz) as z:
        X, T, F = np.asarray(z["X"], float), z["T"], z["F"]
    own = F[nearest(P, X[T])[1]]
    rows = []
    for g in np.argsort(-np.bincount(of_, minlength=k), kind="stable"):
        on = of_ == g
        lo, hi = P[on].min(axis=0) - reach_mm, P[on].max(axis=0) + reach_mm
        rows.append({"box": [float(f"{v:.5g}") for v in (*lo, *hi)], "places": int(on.sum()),
                     "faces": [f"F{f}" for f in np.unique(own[on])]})
    said["places_left"] = {"what": "where the build stopped and this fix does not reach, as `where` takes them: it may stop there again",
                           "regions": rows[:TOLD], **({"more_regions": len(rows) - TOLD} if len(rows) > TOLD else {})}
    return said


def words(a: Area) -> str:
    """The area as it was read, in words."""
    said = []
    if a.at or a.balls:
        rs = sorted({b[3] for b in a.balls})
        said.append(f"round {len(a.at) + len(a.balls)} place(s)" + (f", {rs[0]:g} mm" if len(rs) == 1 else
                                                                  f", {rs[0]:g} to {rs[-1]:g} mm" if rs else ""))
    said += ["in the box " + ", ".join(f"{v:g}" for v in b) for b in a.boxes]
    if a.faces:
        said.append("on " + ", ".join(a.faces))
    return " and ".join(said)


__all__ = ["Area", "area", "given", "left", "number", "off_the_wall", "regions", "words"]
