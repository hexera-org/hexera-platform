# Responsibility: The finished mesh inside a part against the fluid the staging found there: how much each holds, and how far
#   the mesh reaches past the fluid, or falls short of it, on each of its six sides, with the place.
# Owns: facts["volume"] and facts["fluid_box"] of a mesh inside a part, and what of them is off (misses).
# Boundaries: it reads the mesh's own boundary and the staging's record and surface; facts only, it stops and changes nothing.
#   What counts as off comes from the mesh's own wall cells (cad_gap.GAP_SHARE of a cell), never from a number of its own.
# Collaborates with: engineer/routes/hexcore_internal.py and foam_cfd.py (their measuring step), engineer/session.py (the look,
#   and step 8's comparison), pipeline/true_size_gate.py (the fluid's box beside the part's).
from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer.cad_gap import GAP_SHARE

logger = logging.getLogger(__name__)
MM = 1e3
SIDES = ("-x", "-y", "-z", "+x", "+y", "+z")


def fluid_box_mm(case: Path) -> list[list[float]] | None:
    """The box of the fluid the staging found, mm: of its solid, else of its closed triangles; None where there is neither.
    (The staged surface is the part's whole skin, its outside too, where the CAD's wall was not the fluid's alone.)"""
    from meshpipeline.engines.bodyfit.fluid_solid import BREP_FILE
    from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY, read_staged
    case = Path(case)
    if (case / BREP_FILE).is_file():
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.TopoDS import TopoDS_Shape

        from meshpipeline.cad import occ_box
        shape = TopoDS_Shape()
        if BRepTools.Read_s(shape, str(case / BREP_FILE), BRep_Builder()) and occ_box.face_count(shape):
            v = [x * MM for x in occ_box.mesh_for_model(shape, occ_box.DEFAULT_DEFLECTION_FRACTION, occ_box.DEFAULT_ANGULAR_DEFLECTION)[0]]
            return [v[:3], v[3:]]
    staged = read_staged(case) or {}
    if not ((staged.get("rec") or {}).get("wall_bounds_fluid") or (staged.get("fluid") or {}).get("triangle_wall")):
        return None
    from meshpipeline.cad.stl_io import read_stl_corners
    try:
        P = np.asarray(read_stl_corners(case / FLUID_BOUNDARY), dtype=float).reshape(-1, 3) * MM
    except (OSError, ValueError):
        return None
    return [P.min(axis=0).tolist(), P.max(axis=0).tolist()] if len(P) else None


def _boundary(case: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(points in mm, each boundary face's area vector, its first corner, whether it lies on a wall) of a polyMesh."""
    from meshpipeline.engines.polymesh_surface import boundary_faces, read_boundary_patches, read_points
    pm = Path(case) / "constant" / "polyMesh"
    X = np.asarray(read_points(pm), dtype=float) * MM
    S, A, W, used = [], [], [], []
    for p in read_boundary_patches(pm):
        n = int(p["n_faces"])
        if not n:
            continue
        size, ids = boundary_faces(pm, int(p["start_face"]), n)
        at = np.r_[0, np.cumsum(size)[:-1]]
        after = np.arange(len(ids)) + 1
        after[at + size - 1] = at                                     # (the last corner of a face is followed by its first)
        S.append(0.5 * np.add.reduceat(np.cross(X[ids], X[ids[after]]), at, axis=0))
        A.append(X[ids[at]])
        W.append(np.full(n, str(p.get("type")) == "wall"))
        used.append(ids)
    if not S:
        raise ValueError("the mesh has no boundary")
    return X[np.unique(np.concatenate(used))], np.concatenate(S), np.concatenate(A), np.concatenate(W)


def _volume(X: np.ndarray, S: np.ndarray, A: np.ndarray) -> float | None:
    """What the boundary closes in, mm3 (its faces point out of the fluid); None when it is not closed."""
    if np.linalg.norm(S.sum(axis=0)) > 1e-6 * np.linalg.norm(S, axis=1).sum():
        return None
    return abs(float(np.einsum("ij,ij->i", A - (X.min(axis=0) + X.max(axis=0)) / 2, S).sum()) / 3.0)


def measured(case: Path) -> dict[str, Any]:
    """{"volume", "fluid_box"} of the mesh in this case; what could not be measured says why."""
    from meshpipeline.engines.bodyfit.internal import read_staged
    fluid = dict((read_staged(Path(case)) or {}).get("fluid") or {})
    X, S, A, wall = _boundary(case)
    area = np.linalg.norm(S, axis=1)
    cell = np.sqrt(area)
    out: dict[str, Any] = {}
    # every space summed (INS-53): the fluid's own figure is of all of them where the CAD kernel made it, of the first where not
    held = MM ** 3 * (sum(float(s.get("volume_m3") or 0.0) for s in fluid.get("spaces") or []) or float(fluid.get("volume_m3") or 0.0))
    made = _volume(X, S, A)
    if made and held:
        out["volume"] = {
            "mesh_mm3": round(made, 4), "cad_mm3": round(held, 4), "off_pct": round(100.0 * (made - held) / held, 2),
            "bar_pct": round(100.0 * GAP_SHARE * float((area * cell)[wall].sum()) / held, 2),
            "against": "the fluid found inside the part, before it was meshed",
            "meaning": "what the mesh holds against what that fluid holds (+ more, - less); bar_pct: what a wall "
                       f"{GAP_SHARE:g} of its own cells off everywhere comes to"}
    else:
        out["volume"] = {"unknown": "the mesh's boundary is not closed" if held else "the staging gave the fluid no volume"}
    if (box := fluid_box_mm(case)) is not None:
        lo, hi = np.asarray(box)
        mid = (A.min(axis=0) + A.max(axis=0)) / 2
        off = []
        for k, side in enumerate(SIDES):
            x, sign = k % 3, -1.0 if k < 3 else 1.0
            i = int((sign * X[:, x]).argmax())
            past = sign * (X[i, x] - (lo if k < 3 else hi)[x])
            near = int(np.linalg.norm(np.where(wall[:, None], A, mid + 1e9) - X[i], axis=1).argmin())
            if abs(past) > GAP_SHARE * cell[near]:
                off.append({"side": side, "mesh_past_fluid_mm": round(float(past), 4), "at_mm": [round(float(v), 3) for v in X[i]],
                            "wall_cell_there_mm": round(float(cell[near]), 4)})
        out["fluid_box"] = {"mesh_mm": [[round(float(v), 3) for v in f(axis=0)] for f in (X.min, X.max)],
                            "fluid_mm": [[round(float(v), 3) for v in p] for p in (lo, hi)], "sides_off": off,
                            "meaning": f"the mesh's box against the fluid's; a side is off by more than {GAP_SHARE:g} of the wall cell "
                                       "there (+ the mesh reaches past the fluid, - it falls short)"}
    return out


def onto(facts: dict[str, Any], case: Path) -> None:
    """measured() on a mesh's facts; a measuring that failed says so there, and the mesh stands without it."""
    try:
        facts.update(measured(case))
    except Exception as exc:  # noqa: BLE001 - said in the facts themselves
        logger.warning("the mesh inside was not measured against its fluid", exc_info=True)
        facts["volume"] = {"unknown": f"it could not be measured ({type(exc).__name__}: {exc})"[:300]}


def misses(facts: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What of it is off by more than the mesh's own wall cells account for, as step 8 lists a miss."""
    rows = []
    v = facts.get("volume") or {}
    if v.get("bar_pct") is not None and abs(v["off_pct"]) > v["bar_pct"]:
        rows.append({"what": f"the mesh holds {v['mesh_mm3'] / MM:.5g} cm3 and the fluid found inside the part {v['cad_mm3'] / MM:.5g} cm3: "
                             f"{abs(v['off_pct']):g}% {'more' if v['off_pct'] > 0 else 'less'}",
                     "measured": abs(v["off_pct"]), "floor": v["bar_pct"], "op": "<="})
    for s in (facts.get("fluid_box") or {}).get("sides_off") or []:
        past = s["mesh_past_fluid_mm"]
        rows.append({"what": f"on its {s['side']} side the mesh {'reaches' if past > 0 else 'falls'} {abs(past):.3g} mm "
                             f"{'past' if past > 0 else 'short of'} the fluid found inside the part",
                     "measured": abs(past), "floor": round(GAP_SHARE * s["wall_cell_there_mm"], 4), "op": "<=",
                     "where": {"at_mm": s["at_mm"]}})
    return rows


__all__ = ["fluid_box_mm", "measured", "misses", "onto"]
