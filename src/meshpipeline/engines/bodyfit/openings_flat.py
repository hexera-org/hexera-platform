# Responsibility: Hold every opening of a finished inside mesh to the CAD's own: how far its points stand off it, where, and its area.
# Boundaries: reads constant/polyMesh and the staged openings (fluid_boundary.stl); moves nothing. What stops the build is spot_fill's.
# Collaborates with: engines/bodyfit/spot_fill.py (the stop), internal_mesh.put_back (which keeps the openings' points on them), polymesh_surface.
from __future__ import annotations

from pathlib import Path

import numpy as np

MM = 1000.0
#: a point is off its opening past this share of the cells' own size there: a flat opening is met exactly, a curved one
#: as closely as its cells can draw it
OFF_FLAT = 0.01
OFF_CURVED = 0.1


def _plane(P: np.ndarray, T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(a point of, the unit normal of) the plane of these triangles, by their area."""
    n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    a = np.linalg.norm(n, axis=1)
    big = n[int(np.argmax(a))]
    n = (n * np.where((n @ big) < 0, -1.0, 1.0)[:, None]).sum(axis=0)
    c = (P[T].mean(axis=1) * a[:, None]).sum(axis=0) / max(float(a.sum()), 1e-300)
    return c, n / max(float(np.linalg.norm(n)), 1e-300)


def one(cad: np.ndarray, P: np.ndarray, faces: list[list[int]]) -> dict:
    """One opening: `cad` its triangles in the CAD (mm), `P` the mesh's points (mm), `faces` its faces in the mesh."""
    from meshpipeline.cad.inside_space import _closest_on_triangles
    from meshpipeline.cad.surface_wrap import SurfaceDistance
    from meshpipeline.engines.polymesh_surface import _face_areas
    cad = np.asarray(cad, float).reshape(-1, 3, 3)
    rows = np.arange(3 * len(cad)).reshape(-1, 3)
    c, n = _plane(cad.reshape(-1, 3), rows)
    size = float(np.ptp(cad.reshape(-1, 3), axis=0).max())
    bent = float(np.abs((cad.reshape(-1, 3) - c) @ n).max())
    at = np.unique(np.concatenate([np.asarray(f, np.int64) for f in faces]))
    X = P[at]
    cell = np.full(len(P), 0.0)
    for f in faces:
        q = np.asarray(f, np.int64)
        cell[q] = np.maximum(cell[q], np.linalg.norm(P[q] - P[np.roll(q, 1)], axis=1).mean())
    flat = bent <= 1e-6 * size
    if flat:
        off = np.abs((X - c) @ n)
    else:
        d, j = SurfaceDistance(cad, size / 100.0).query(X)
        off = np.linalg.norm(_closest_on_triangles(X, cad[j]) - X, axis=1) if len(d) else d
    bad = np.flatnonzero(off > (OFF_FLAT if flat else OFF_CURVED) * cell[at])
    bad = bad[np.argsort(-off[bad], kind="stable")]
    area = float(_face_areas(P, np.array([len(f) for f in faces]), np.concatenate([np.asarray(f, np.int64) for f in faces])).sum())
    cad_area = 0.5 * float(np.linalg.norm(np.cross(cad[:, 1] - cad[:, 0], cad[:, 2] - cad[:, 0]), axis=1).sum())
    return {"flat_in_the_cad": flat, "points": int(len(at)), "furthest_off_mm": round(float(off.max()), 6),
            "points_off": int(len(bad)), "off_at_mm": X[bad].round(4).tolist(), "area_mm2": round(area, 4),
            "cad_area_mm2": round(cad_area, 4), "area_pct_of_cad": round(100.0 * area / max(cad_area, 1e-300), 3)}


def measure(ws: Path, spec: dict) -> dict[str, dict]:
    """{opening: `one`} for each of the plan's openings that is in the CAD's boundary and in the mesh; {} when either
    cannot be read."""
    from meshpipeline.cad.stl_io import read_stl_solids
    from meshpipeline.engines.bodyfit.polymesh_surface import (
        read_boundary_faces,
        read_boundary_patches,
        read_points,
    )
    pm = ws / "constant" / "polyMesh"
    try:
        cad = read_stl_solids(ws / "fluid_boundary.stl")
        patches = {p["name"]: p for p in read_boundary_patches(pm)}
        P = np.asarray(read_points(pm), float) * MM
    except (OSError, ValueError, KeyError):
        return {}
    out = {}
    for port in spec.get("ports") or []:
        name = str(port["name"])
        T, p = np.asarray(cad.get(name) if cad.get(name) is not None else [], float).reshape(-1, 3, 3) * MM, patches.get(name)
        if len(T) and p and p["n_faces"]:
            out[name] = one(T, P, read_boundary_faces(pm, p["start_face"], p["n_faces"]))
    return out


def off_words(got: dict[str, dict]) -> tuple[str, list[list[float]]]:
    """(the stop's words, every place) for openings with points off them; ("", []) when all are met."""
    bad = {k: v for k, v in got.items() if v["points_off"]}
    if not bad:
        return "", []
    bits = [f"{k} ({v['points_off']} of {v['points']} points, up to {v['furthest_off_mm']:.3g} mm)" for k, v in bad.items()]
    return ("the mesh stands off the CAD's own opening at " + ", ".join(bits),
            [p for v in bad.values() for p in v["off_at_mm"]])


__all__ = ["OFF_CURVED", "OFF_FLAT", "measure", "off_words", "one"]
