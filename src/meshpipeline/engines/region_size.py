# Responsibility: A size asked at a place (a region in space, a face, an edge), read as the distance from that place: the size asked at it and inside it, growing back evenly with the distance from it, and gmsh's tetrahedra in a region filled at the size asked. One way for every mesher that takes such a size: gmsh's own fields, a size law asked point by point, and the shapes and steps of an octree.
# Boundaries: it chooses no size and no place (the engineer's commands do); lengths come in one unit and go out in the same.
# Collaborates with: engineer/gmsh_sizes.py (FEA's fields), engineer/asked_places.py (the same distance, to measure a size where it was asked), engines/bodyfit/bodyfit_mesh.py (the fields outside a body), engines/bodyfit/internal_plan.py (the size law inside a part), engineer/routes/foam_cfd.py (cfMesh's octree).
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

#: the kinds of region and how many of each one's numbers are its corners or ends (the rest are radii)
KINDS = {"box": 6, "sphere": 3, "cylinder": 6, "cone": 6}
#: a size at faces and edges is measured from points on them this share of the size apart (or of the finest spacing
#: MOST_POINTS allows), so that the way from one of them to the next never shows in the cells
APART = 0.5
MOST_POINTS = 20_000
#: the points of the faces and edges sizes were asked at, beside the case
FILE = "bodyfit_size_places.npz"


def outside(ref: Mapping[str, Any], P: np.ndarray) -> np.ndarray:
    """How far each point is outside a region (a box, a sphere, a point with radius_mm, a cylinder or a cone), 0 inside it,
    in the region's own unit."""
    P = np.asarray(P, float).reshape(-1, 3)
    if "box" in ref:
        c = np.asarray(ref["box"], float)
        lo, hi = np.minimum(c[:3], c[3:6]), np.maximum(c[:3], c[3:6])
        return np.linalg.norm(np.maximum(np.maximum(lo - P, P - hi), 0.0), axis=1)
    if "cylinder" in ref or "cone" in ref:
        c = np.asarray(ref["cone"] if "cone" in ref else ref["cylinder"], float)
        a, along = c[:3], c[3:6] - c[:3]
        long = float(np.linalg.norm(along)) or 1e-9
        s = (P - a) @ (along / long)
        r = c[6] + ((c[7] if "cone" in ref else c[6]) - c[6]) * np.clip(s / long, 0.0, 1.0)
        side = np.linalg.norm(P - a - np.outer(s, along / long), axis=1) - r
        return np.maximum(np.maximum(side, np.maximum(-s, s - long)), 0.0)
    at, r = (ref["sphere"][:3], ref["sphere"][3]) if "sphere" in ref else (ref["point"], ref.get("radius_mm") or 0.0)
    return np.maximum(np.linalg.norm(P - np.asarray(at, float), axis=1) - float(r), 0.0)


# -------------------------------------------------------------------------------------------------- gmsh's own fields
def _f(v: float) -> str:
    """A number as gmsh's MathEval reads it: fixed point, never an exponent, in brackets (so x-(-50) never reads x--50)."""
    return f"({float(v):.6f})"


def axis_region_expr(ref: dict, inside: float, outside: float, thickness: float) -> str:
    """A cylinder [x1, y1, z1, x2, y2, z2, r] or a cone [x1, y1, z1, x2, y2, z2, r1, r2] (mm) as a gmsh MathEval:
    `inside` within it, going over to `outside` across `thickness` past its side or its ends (as Box and Ball do).
    gmsh's own Cylinder field has no ramp and its Frustum field sized nothing (18 Dec lab: a 200 mm box meshed to no
    tetrahedra); this one measured 5.1-5.5 mm edges inside a 4 mm cone and grew to the far size past it."""
    c = [float(v) for v in (ref["cone"] if "cone" in ref else ref["cylinder"])]
    a, b = c[:3], c[3:6]
    r1, r2 = (c[6], c[7]) if "cone" in ref else (c[6], c[6])
    L = math.dist(a, b) or 1e-9
    u = [(b[i] - a[i]) / L for i in range(3)]
    dx, dy, dz = (f"(x-{_f(a[0])})", f"(y-{_f(a[1])})", f"(z-{_f(a[2])})")
    s = f"({dx}*{_f(u[0])}+{dy}*{_f(u[1])}+{dz}*{_f(u[2])})"                 # along the axis from the first end
    radial = f"sqrt(max({dx}*{dx}+{dy}*{dy}+{dz}*{dz}-{s}*{s},0))"
    here = f"({_f(r1)}+{_f(r2 - r1)}*min(max({s}/{_f(L)},0),1))"           # the radius at this point's place
    out = f"max(max({radial}-{here},max(-{s},{s}-{_f(L)})),0)"               # how far outside (0 inside)
    return f"{_f(inside)}+{_f(outside - inside)}*min(1,{out}/{_f(max(thickness, 1e-3))})"


def region_field(f, ref: dict, inside: float, outside: float, thickness: float) -> int:
    """One region (mm) as a gmsh size field: a Box, a Ball (a sphere, or a point with radius_mm), or a MathEval for a
    cylinder or a cone - `inside` within it, `outside` past it, over `thickness`. `f` is gmsh.model.mesh.field."""
    if "box" in ref:
        x0, y0, z0, x1, y1, z1 = (float(v) for v in ref["box"])
        b = f.add("Box")
        for key, val in (("XMin", min(x0, x1)), ("XMax", max(x0, x1)), ("YMin", min(y0, y1)),
                         ("YMax", max(y0, y1)), ("ZMin", min(z0, z1)), ("ZMax", max(z0, z1)),
                         ("VIn", inside), ("VOut", outside), ("Thickness", thickness)):
            f.setNumber(b, key, float(val))
        return b
    if "cylinder" in ref or "cone" in ref:
        m = f.add("MathEval")
        f.setString(m, "F", axis_region_expr(ref, inside, outside, thickness))
        return m
    if "sphere" in ref:
        x, y, z, r = (float(v) for v in ref["sphere"])
    else:
        x, y, z = (float(v) for v in ref["point"])
        r = float(ref.get("radius_mm") or 0.0)
    b = f.add("Ball")
    for key, val in (("XCenter", x), ("YCenter", y), ("ZCenter", z), ("Radius", r), ("VIn", inside),
                     ("VOut", outside), ("Thickness", thickness)):
        f.setNumber(b, key, float(val))
    return b


def growing_field(f, ref: dict, size: float, far: float, rate: float) -> int:
    """region_field with `size` in the region, growing by `rate` a mm away from it until it is `far`."""
    return region_field(f, ref, size, far, max(far - size, 0.0) / max(float(rate), 1e-6))


# ------------------------------------------------------------------------------------------------ gmsh's tetrahedra
# THE SIZE ASKED IS THE SIZE BUILT, IN TETRAHEDRA TOO. gmsh's tetrahedra come out coarser than the size field they are filled by.
# A solid's are asked that much finer (engineer/routes/gmsh_fea); a region of a fluid was not: it was filled by tetrahedra
# about a third larger than asked, and the measure of the day, the cube of a cell's
# volume, hid it. Only what was asked is filled finer: where nobody set a size, the fluid grows from its wall as it did.

#: gmsh's tetrahedra come out coarser than its size field (a thick block's median element size - each element's mean
#: edge, the product's measure - was 1.31x the size asked with Delaunay, 1.26x frontal, 1.35x HXT). The faces land at
#: their sizes, so only the volume is meshed this much finer, by Mesh.Algorithm3D: with these a 100 x 40 x 40 mm block
#: and a holed 80 x 40 x 10 mm bracket at 2-4 mm measured 0.99-1.02x (Delaunay, orders 1 and 2) and 0.99-1.02x (HXT)
#: of the size asked (18-19 Dec lab, two rounds, the FEA route). Frontal does not settle: up to 1.33 the block stays
#: 1.09-1.15x, at 1.35 it jumps to 0.73x, so 1.33 is kept and its rows say the coarser size measured.
TET_EDGE_PER_FIELD = {1: 1.37, 4: 1.33, 10: 1.455}


def field_for(size: float, algorithm: int) -> float:
    """The size field gmsh's volume filler `algorithm` (Mesh.Algorithm3D) needs for tetrahedra of `size`."""
    return float(size) / TET_EDGE_PER_FIELD.get(int(algorithm), TET_EDGE_PER_FIELD[1])


def filled(base: Callable, asked: Sequence[Mapping[str, Any]], algorithm: int, scale: float) -> Callable:
    """The size law `base` of a volume fill (engines/bodyfit/size_field.Law, or gmsh's callback), finer in the regions
    someone sized (`asked`: [{box | sphere | cylinder | cone, m}], metres; `scale`: the law's unit in a metre) by what gmsh's
    filler needs to make its tetrahedra that size."""
    from meshpipeline.engines.bodyfit.size_field import Law
    rows = [({k: [float(v) * scale for v in r[k]] for k in KINDS if r.get(k)},
             field_for(float(r["m"]) * scale, algorithm)) for r in asked]
    rows = [(ref, h) for ref, h in rows if ref]
    if not rows:
        return base

    def one(dim, tag, x, y, z, lc):
        h = base(dim, tag, x, y, z, lc)
        for ref, want in rows:
            if want < h and outside(ref, np.array([[x, y, z]]))[0] <= 0.0:
                h = want
        return h

    def many(X, within=0.0):
        h = np.array(base.many(X, within), float)
        for ref, want in rows:
            on = np.flatnonzero(h > want)
            h[on[outside(ref, X[on]) <= within]] = want
        return h
    return Law(one, many if getattr(base, "many", None) else None)


# ------------------------------------------------------------------------------------------------ an octree's steps
def foam_shape(r: dict) -> str:
    """One refinement region as snappyHexMesh geometry (metres): a box, a sphere, a cylinder or a cone (OpenFOAM's
    searchableCone, solid: no inner radius); '' for anything else."""
    def v(xs) -> str:
        return "(" + " ".join(f"{float(x):.9g}" for x in xs) + ")"
    if r.get("box"):
        b = [float(x) for x in r["box"]]
        return (f"type searchableBox; min {v([min(b[0], b[3]), min(b[1], b[4]), min(b[2], b[5])])}; "
                f"max {v([max(b[0], b[3]), max(b[1], b[4]), max(b[2], b[5])])};")
    if r.get("sphere"):
        s = [float(x) for x in r["sphere"]]
        return f"type searchableSphere; centre {v(s[:3])}; radius {s[3]:.9g};"
    if r.get("cylinder"):
        c = [float(x) for x in r["cylinder"]]
        return f"type searchableCylinder; point1 {v(c[:3])}; point2 {v(c[3:6])}; radius {c[6]:.9g};"
    if r.get("cone"):
        c = [float(x) for x in r["cone"]]
        return (f"type searchableCone; point1 {v(c[:3])}; radius1 {c[6]:.9g}; innerRadius1 0; "
                f"point2 {v(c[3:6])}; radius2 {c[7]:.9g}; innerRadius2 0;")
    return ""


def grown(ref: dict[str, Any], by: float) -> dict[str, Any]:
    """The region with everything within `by` of it (a box, a cylinder and a cone keep their corners)."""
    (kind, v), = [(k, [float(x) for x in ref[k]]) for k in KINDS if ref.get(k)]
    if kind == "box":
        return {"box": [min(v[i], v[i + 3]) - by for i in range(3)] + [max(v[i], v[i + 3]) + by for i in range(3)]}
    if kind == "sphere":
        return {"sphere": [*v[:3], v[3] + by]}
    a, b = np.asarray(v[:3]), np.asarray(v[3:6])
    long = float(np.linalg.norm(b - a)) or 1e-30
    u = (b - a) / long
    return {kind: [*(a - by * u), *(b + by * u), *(r + by for r in v[6:])]}


def halvings(ref: dict[str, Any], size: float, far: float, *, cells: int) -> list[tuple[dict[str, Any], float]]:
    """A region of cells of `size` for a mesher that sizes in halvings, with the steps back to `far`: (the region, size),
    then the region grown by `cells` cells of each size twice the one before, so the cells never go from `size` to `far`
    in one step at its side."""
    out, by, step = [(ref, float(size))], 0.0, 2.0 * float(size)
    while step < float(far) * (1.0 - 1e-9):
        by += cells * step
        out.append((grown(ref, by), step))
        step *= 2.0
    return out


# -------------------------------------------------------------------------------------- a size law, point by point
def along(lines: np.ndarray, of: np.ndarray, size: float) -> tuple[np.ndarray, float]:
    """Points along polylines (their points in order, `of` the line each belongs to) APART of `size` from each other at
    most, or as near as MOST_POINTS of them come, with how far one point's own size holds: half the way to the next."""
    a, b = lines[:-1], lines[1:]
    on = np.asarray(of)[:-1] == np.asarray(of)[1:]
    a, b = a[on], b[on]
    if not len(a):
        return np.asarray(lines, float).reshape(-1, 3), 0.0
    d = np.linalg.norm(b - a, axis=1)
    step = max(APART * float(size), float(d.sum()) / MOST_POINTS)
    n = np.maximum(np.ceil(d / step * (1 - 1e-9)).astype(np.int64), 1)
    i = np.repeat(np.arange(len(a)), n)
    t = (np.arange(len(i)) - np.repeat(np.cumsum(n) - n, n)) / n[i]
    return np.vstack([a[i] + t[:, None] * (b - a)[i], lines]), 0.5 * step


def over(tris: np.ndarray, size: float) -> tuple[np.ndarray, float]:
    """Points over triangles (n, 3, 3) APART of `size` from each other at most, or as near as MOST_POINTS of them come, with
    how far one point's own size holds: half the way to the next."""
    T = np.asarray(tris, float).reshape(-1, 3, 3)
    area = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    step = max(APART * float(size), math.sqrt(2.0 * float(area.sum()) / MOST_POINTS))
    longest = np.linalg.norm(T - np.roll(T, 1, axis=1), axis=2).max(axis=1)
    k = np.maximum(np.ceil(longest / step * (1 - 1e-9)).astype(np.int64), 1)
    k = np.minimum(k, np.maximum(np.sqrt(2.0 * MOST_POINTS * area / max(float(area.sum()), 1e-300)), 1).astype(np.int64) + 1)
    out = []
    for n in np.unique(k):
        i, j = (g.ravel() for g in np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij"))
        w = np.stack([n - i - j, i, j], axis=1)[i + j <= n] / n
        out.append(np.einsum("wc,tcd->twd", w, T[k == n]).reshape(-1, 3))
    return np.unique(np.vstack(out), axis=0), 0.5 * step


def write(ws: Path, places: Sequence[dict[str, Any]]) -> None:
    """The places at faces and edges ({points, m, hold_m}) beside the case (no file for none)."""
    f = Path(ws) / FILE
    if not places:
        f.unlink(missing_ok=True)
        return
    P = [np.asarray(p["points"], float).reshape(-1, 3) for p in places]
    np.savez(f, points=np.vstack(P), of=np.repeat(np.arange(len(P)), [len(p) for p in P]),
             m=np.array([float(p["m"]) for p in places]), hold=np.array([float(p.get("hold_m") or 0.0) for p in places]))


#: a size asked at a place: (the size, how far each point is from the place)
Place = tuple[float, Callable[[np.ndarray], np.ndarray]]


def _past(tree: Any, hold: float, X: Any) -> np.ndarray:
    """How far each point is past `hold` from the nearest of the tree's points (0 within it)."""
    return np.maximum(tree.query(np.asarray(X, float).reshape(-1, 3), workers=-1 if len(X) > 1 else 1)[0] - hold, 0.0)


def places(ws: Path, spec: dict[str, Any], scale: float) -> list[Place]:
    """Every place this case sizes of its own - the plan's regions and the points `write` left - with its size and its
    distance, in metres times `scale`."""
    from scipy.spatial import cKDTree
    out: list[Place] = []
    for r in spec.get("regions") or []:
        kind = next((k for k in KINDS if r.get(k)), "")
        if kind and float(r.get("m") or 0.0) > 0.0:
            ref = {kind: [float(v) * scale for v in r[kind]]}
            out.append((float(r["m"]) * scale, partial(outside, ref)))
    f = Path(ws) / FILE
    if f.is_file():
        z = np.load(f)
        for i, (m, hold) in enumerate(zip(z["m"], z["hold"], strict=True)):
            tree = cKDTree(z["points"][z["of"] == i] * scale)
            out.append((float(m) * scale, partial(_past, tree, float(hold) * scale)))
    return out


def smallest(X: np.ndarray, at: Sequence[Place], rate: float, h: np.ndarray, within: float = 0.0) -> np.ndarray:
    """`h` held at each place to its size, growing by `rate` with the distance from it; the smallest within `within` of
    each point."""
    for size, far in at:
        h = np.minimum(h, size + rate * np.maximum(far(X) - within, 0.0))
    return h


__all__ = ["APART", "FILE", "KINDS", "MOST_POINTS", "TET_EDGE_PER_FIELD", "Place", "along", "axis_region_expr", "field_for", "filled",
           "foam_shape", "grown", "growing_field", "halvings", "outside", "over", "places", "region_field", "smallest", "write"]
