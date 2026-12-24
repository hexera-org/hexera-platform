# Responsibility: A SIZE ON SOME FACES, ON SOME EDGES OR IN A REGION, as snappyHexMesh takes it: each place's faces and edges written as a surface to refine round, the level whose cells are the size asked there, and what those cells come to.
# Owns: the places' surfaces in constant/triSurface/refine (SURFACE_PREFIX), the strategy key they travel under (KEY), the levels and the price.
# Boundaries: a refinement, never a patch and never a line to snap to: the wall and its own sharp edges stay what they were. It reads no command (engineer/routes/foam_cfd turns those into places) and measures no built mesh (engineer/asked_places does).
# Collaborates with: engines/snappy/snappy_runner (writes the entries into the case, round a body and through a part), engines/thin_body (the band round a refined face and what its cells cost, measured there).
"""A place is {"id": the command it is from, "size_m", and "faces" / "edges" (the part's, by name) or "region" (metres:
{"box": [x1 y1 z1 x2 y2 z2]}, {"sphere": [x y z r]}, {"cylinder": [p1 p2 r]}, {"cone": [p1 p2 r1 r2]})}.

snappyHexMesh refines round any surface it is given, by distance. A face is its own triangles; an edge is a strip along
it far narrower than its cells. So one device sizes both, and nothing is snapped to twice.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines import thin_body as TB

#: the strategy's places
KEY = "places"
SURFACE_PREFIX = "sized_"
FOLDER = "refine"
#: the width of the strip along an edge, of the size asked there
STRIP = 0.05
#: a step this little over the size asked is the size asked: the background's cells are cut to a whole number along the box,
#: which moves every step by a few per cent (the bar a built size has landed by: engineer/size_rows)
ROUNDING = math.log2(1.05)
#: snappyHexMesh halves as often as it is told; what the cells come to is priced before the build, not held here
FINEST_LEVEL = 24


def _strip(line: np.ndarray, width: float) -> np.ndarray:
    """The pieces of a line (n, 2, 3) as a strip of triangles beside it."""
    a, b = line[:, 0], line[:, 1]
    along = b - a
    off = np.cross(along, np.eye(3)[np.argmin(np.abs(along), axis=1)])
    off *= width / np.maximum(np.linalg.norm(off, axis=1), 1e-300)[:, None]
    return np.concatenate([np.stack([a, b, b + off], 1), np.stack([a, b + off, a + off], 1)])


def _tags(names: Any) -> list[int]:
    return [int(str(n)[1:]) for n in names or []]


def write(case: str | Path, scene_npz: str | Path, places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The places with their surfaces written into the case, each with its `file`, `area_m2` and `length_m`; one the part
    has nothing of is left out."""
    from meshpipeline.cad.stl_io import write_stl_binary
    folder = Path(case) / "constant" / "triSurface" / FOLDER
    if folder.is_dir():
        for old in folder.glob(f"{SURFACE_PREFIX}*.stl"):
            old.unlink()                      # a place an earlier plan of this case had
    got: list[dict[str, Any]] = []
    a: Any = None
    for p in places:
        if p.get("region"):
            got.append(p)
            continue
        if a is None:
            with np.load(scene_npz) as z:
                a = {k: z[k] for k in ("X", "T", "F", "L", "Lc") if k in z.files}
        tris = a["X"][a["T"][np.isin(a["F"], _tags(p.get("faces")))]] * 1e-3
        area = float(np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1).sum()) / 2.0
        length = 0.0
        if p.get("edges") and len(a.get("L", ())) > 1:
            on = np.flatnonzero((a["Lc"][1:] == a["Lc"][:-1]) & np.isin(a["Lc"][1:], _tags(p["edges"])))
            line = np.stack([a["L"][on], a["L"][on + 1]], 1) * 1e-3
            line = line[np.linalg.norm(line[:, 1] - line[:, 0], axis=1) > 0]
            length = float(np.linalg.norm(line[:, 1] - line[:, 0], axis=1).sum())
            tris = np.concatenate([tris, _strip(line, STRIP * float(p["size_m"]))])
        if not len(tris):
            continue
        name = f"{SURFACE_PREFIX}{len(got)}"
        folder.mkdir(parents=True, exist_ok=True)
        write_stl_binary(folder / f"{name}.stl", tris)
        got.append({**p, "file": name, "area_m2": area, "length_m": length})
    return got


def faces_sized(case: str | Path, places: list[dict[str, Any]]) -> tuple[Path, ...]:
    """The surfaces (write) of the places that are faces: nothing but the size asked there sets their cells."""
    folder = Path(case) / "constant" / "triSurface" / FOLDER
    return tuple(folder / f"{p['file']}.stl" for p in places if p.get("faces") and p.get("file"))


def on_a_step(own_m: float, places: list[dict[str, Any]]) -> float:
    """Our own wall cell, moved to the nearest size the finest size asked at a place is a halving of. A place on the wall
    never makes the wall's own cells finer than it; a region may be coarser than the wall."""
    walls = [float(p["size_m"]) for p in places if not p.get("region")]
    size = min(walls or [float(p["size_m"]) for p in places], default=0.0)
    if not size or (walls and size >= own_m):
        return own_m
    return size * 2.0 ** round(math.log2(own_m / size))


def _shape(region: dict[str, Any], name: str, box: tuple[Any, Any]) -> tuple[str, float]:
    """(snappyHexMesh's own shape for a region, the volume of it inside the box the mesh fills)."""
    kind, v = next(iter(region.items()))
    v = [float(x) for x in v]
    at: Callable[[list[float]], str] = lambda p: "(" + " ".join(f"{x:.9g}" for x in p) + ")"  # noqa: E731
    if kind == "box":
        lo, hi = [min(v[i], v[i + 3]) for i in range(3)], [max(v[i], v[i + 3]) for i in range(3)]
        text, volume = f"type searchableBox; min {at(lo)}; max {at(hi)};", math.prod(h - x for x, h in zip(lo, hi, strict=True))
    elif kind == "sphere":
        lo, hi = [x - v[3] for x in v[:3]], [x + v[3] for x in v[:3]]
        text, volume = f"type searchableSphere; centre {at(v[:3])}; radius {v[3]:.9g};", 4.0 / 3.0 * math.pi * v[3] ** 3
    else:
        r1, r2 = v[6], v[7] if len(v) > 7 else v[6]
        lo, hi = ([f(v[i], v[i + 3]) + s * max(r1, r2) for i in range(3)] for f, s in ((min, -1), (max, 1)))
        volume = math.pi * math.dist(v[:3], v[3:6]) * (r1 * r1 + r1 * r2 + r2 * r2) / 3.0
        text = (f"type searchableCylinder; point1 {at(v[:3])}; point2 {at(v[3:6])}; radius {r1:.9g};" if r1 == r2 else
                f"type searchableCone; point1 {at(v[:3])}; radius1 {r1:.9g}; innerRadius1 0; point2 {at(v[3:6])}; "
                f"radius2 {r2:.9g}; innerRadius2 0;")
    whole = math.prod(max(h - x, 1e-30) for x, h in zip(lo, hi, strict=True))
    inside = math.prod(max(min(h, float(b)) - max(x, float(a)), 0.0) for x, h, a, b in zip(lo, hi, *box, strict=True))
    return f" {name} {{ {text} }}", volume * inside / whole


@dataclass
class Placed:
    geometry: str = ""
    refinement: str = ""
    #: each place's {id, size_m, cell_m, level}; `wall_finer`: the wall's own cells are finer than that already
    rows: list[dict[str, Any]] = field(default_factory=list)
    cells: float = 0.0
    top_level: int = 0


def snappy(places: list[dict[str, Any]], *, base_cell: float, wall_level: int, n_layers: int, box: tuple[Any, Any]) -> Placed:
    """snappyHexMesh's geometry and refinementRegions entries for the places on a background of `base_cell`: each at the
    level whose cells are the size asked, or the first under it. `box`: the corners of the background."""
    out = Placed(top_level=wall_level)
    wall = base_cell / 2.0 ** wall_level
    for k, p in enumerate(places):
        size, region = float(p["size_m"]), p.get("region")
        level = min(FINEST_LEVEL, max(0, math.ceil(math.log2(base_cell / size) - ROUNDING)))
        h = base_cell / 2.0 ** level
        row: dict[str, Any] = {"id": p.get("id"), "size_m": size, "cell_m": h, "level": level}
        out.rows.append(row)
        if region:
            shape, volume = _shape(region, f"region_{k}", box)
            out.geometry += shape
            out.refinement += f" region_{k} {{ mode inside; levels ((1e15 {level})); }}"
            out.cells += volume * max(1.0 / h ** 3 - 1.0 / base_cell ** 3, 0.0)
        elif level <= wall_level:
            row.update(cell_m=wall, level=wall_level, **({"wall_finer": True} if level < wall_level else {}))
            continue
        else:
            band = TB.BAND_CELLS * h
            out.geometry += f' {p["file"]} {{ type triSurfaceMesh; file "{FOLDER}/{p["file"]}.stl"; name {p["file"]}; }}'
            out.refinement += f" {p['file']} {{ mode distance; levels (({band:.6g} {level})); }}"
            out.cells += TB.SNAPPY_BAND_SCALE * (TB.CELLS_PER_FACE + n_layers) * (
                float(p["area_m2"]) + 2.0 * band * float(p["length_m"])) * (1.0 / h ** 2 - 1.0 / wall ** 2)
        out.top_level = max(out.top_level, level)
    return out


__all__ = ["FOLDER", "KEY", "Placed", "SURFACE_PREFIX", "faces_sized", "on_a_step", "snappy", "write"]
