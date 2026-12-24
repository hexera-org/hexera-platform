# Responsibility: HOW MANY ELEMENTS A SHELL'S SIZES LAY, measured on the part: the open areas at their own size, and the finer elements round every hole and arc, which grow from the arc's size to the face's over ground measured on the CAD.
# Boundaries: numbers in, a number out, and the one measure of a face it needs. The sizes themselves are the plan's (engines/shell_plan, engines/shell_requirements); nothing here meshes.
# Collaborates with: engines/gmsh/shell_adapter.py (plan_inputs measures, _plan_sizes counts, size_for_count turns the user's count into a size), engines/count_aim.py (the solver).
"""A plate with 36 bolt holes was planned as 292 elements and built as 2,688: only its area had been counted. Asked for
4,000 it was sized on that, built 9,589 and lost every ring (22 Dec). With the ground round its holes measured it plans
2,540, and its count sets one size, as if the user had typed that size."""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence

import numpy as np

#: how finely the ground round an arc is looked at: points a full turn, the first step out from the arc as a share of its
#: radius, and each later step over the one before. They set how exactly the ground is measured, not what is laid on it
PER_TURN = 12
FIRST_STEP = 0.125
STEP_GROWTH = 1.25
#: at most this many arcs of one radius on one face are looked at, evenly spread, and stand for the rest
ARCS_LOOKED_AT = 48


def ground(face, mm: float) -> list[list]:
    """The ground round the arcs of a flat face: [[radius mm, [[distance from the arc mm, area mm2], ...]], ...]. Each piece of
    the face belongs to its nearest arc, so holes side by side share the ground between them. [] for a face that is not
    flat (its curve sizes it all over) or has no arc."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Plane
    from OCP.gp import gp_Pnt2d
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_IN
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from scipy.spatial import cKDTree

    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Plane:
        return []
    frame = surface.Plane().Position()

    def flat(p) -> tuple[float, float]:
        o, x, y = frame.Location(), frame.XDirection(), frame.YDirection()
        d = (p.X() - o.X(), p.Y() - o.Y(), p.Z() - o.Z())
        return (d[0] * x.X() + d[1] * x.Y() + d[2] * x.Z(), d[0] * y.X() + d[1] * y.Y() + d[2] * y.Z())

    arcs: list[tuple[float, np.ndarray, np.ndarray, float]] = []       # (radius, points on it, centre, angle a point)
    walk = TopExp_Explorer(face, TopAbs_EDGE)
    while walk.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(walk.Current()))
        if curve.GetType() == GeomAbs_Circle:
            circle, t0, t1 = curve.Circle(), curve.FirstParameter(), curve.LastParameter()
            n = max(2, math.ceil(PER_TURN * abs(t1 - t0) / (2.0 * math.pi)))
            at = t0 + (np.arange(n) + 0.5) * (t1 - t0) / n
            arcs.append((float(circle.Radius()), np.array([flat(curve.Value(float(t))) for t in at]),
                         np.array(flat(circle.Location())), abs(t1 - t0) / n))
        walk.Next()
    if not arcs:
        return []
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    reach = math.sqrt(max(float(props.Mass()), 0.0))
    near = cKDTree(np.vstack([a[1] for a in arcs]))
    owner = np.repeat(np.arange(len(arcs)), [len(a[1]) for a in arcs])
    inside = BRepTopAdaptor_FClass2d(face, 1e-7)
    alike: dict[float, list[int]] = {}
    for i, a in enumerate(arcs):
        alike.setdefault(float(f"{a[0]:.6g}"), []).append(i)
    out: list[list] = []
    for radius, members in sorted(alike.items()):
        looked = members[::math.ceil(len(members) / ARCS_LOOKED_AT)]
        stands_for = len(members) / len(looked)
        bands: dict[float, float] = {}
        for i in looked:
            r, on, centre, angle = arcs[i]
            away = (on - centre) / max(r, 1e-300)
            low, step = 0.0, FIRST_STEP * r
            while low < reach:
                mid, got = low + 0.5 * step, 0.0
                for side in (1.0, -1.0):
                    ring = r + side * mid
                    if ring <= 0:
                        continue
                    at = centre + away * ring
                    mine = owner[near.query(at)[1]] == i
                    here = sum(1 for (u, v), m in zip(at, mine, strict=True)
                               if m and inside.Perform(gp_Pnt2d(float(u), float(v))) == TopAbs_IN)
                    got += here * ring * angle * step
                if got:
                    key = float(f"{mid * mm:.6g}")
                    bands[key] = bands.get(key, 0.0) + got * mm * mm * stands_for
                elif low > 0:
                    break                       # (past the face's edge, or nearer to other arcs from here on)
                low, step = low + step, step * STEP_GROWTH
        if bands:
            out.append([radius * mm, [[d, float(f"{a:.6g}")] for d, a in sorted(bands.items())]])
    return out


def laid(areas_mm2: Sequence[float], faces: Sequence[Mapping], rows: Sequence[Mapping],
         arc_size: Callable[[float, Mapping], float], growth: float) -> float:
    """The elements the plan's sizes lay. Per face (`faces`: its "width", "box_width" and "ground"; `rows`: its size_mm): the
    ground round each arc at the arc's own size (`arc_size(radius, row)`), growing by `growth` an element till it is the
    face's; the rest at the face's size; a face narrower than its size still takes one element across."""
    total = 0.0
    for area, face, row in zip(areas_mm2, faces, rows, strict=True):
        size, fine, used = float(row["size_mm"]), 0.0, 0.0
        for radius, bands in face.get("ground") or ():
            first = arc_size(float(radius), row)
            if first >= size:
                continue
            for away, ground_ in bands:
                here = first + (growth - 1.0) * float(away)
                if here < size:
                    fine += float(ground_) / here ** 2
                    used += float(ground_)
        if used > area > 0:                      # (the ground is looked at in steps: never more of it than the face has)
            fine, used = fine * area / used, area
        width = min(float(face["width"]), float(face["box_width"])) if face["box_width"] > 0 else float(face["width"])
        across = size / width if 0 < width < size else 1.0
        total += fine + (area - used) / size ** 2 * across
    return total


__all__ = ["ground", "laid"]
