# Responsibility: The workspace's per-face measures beside the heatmap's shape measures (spec F5, contract workspace-v1
#   8.6): each drawn face's size, its distance to the CAD, and on a flow mesh's walls the first cell's height, the
#   y+ estimate from the flow speed and the layers counted there; the `family` of every metric; the build's summary
#   figures (sizes, first layer, y+ estimate, layer cover, CAD distance, cells across); the payload's regions.
# Owns: those arrays (packed like quality_fields.patches[p][metric + "_b64"], one float32 per drawn face), their
#   metadata and `quality_fields.summary`.
# Boundaries: measurement and packing only. It judges nothing and adds only new keys - today's arrays and metric
#   fields stay byte for byte. A measure it cannot take is left out (never 0, never a guess), and nothing that goes
#   wrong here may cost the user the mesh or the heatmap: every failure is logged and the payload ships without it.
# Collaborates with: render/face_quality (a flow mesh's attach), engines/fea_view_quality (an FEA mesh's attach),
#   engines/layer_census (the wall walk and the layer census), engines/place_index_cfd (the run's layers asked and
#   viscous length), engines/cad_fidelity (the CAD surface the mesh is held to), api/v1/workspace/surface.py (serves
#   it), engineer/ws_tools/checks_compare.py (turns the summary into build facts).
"""THE WORKSPACE'S SIZE-TYPE MEASURES, ONE VALUE PER DRAWN FACE.

* `size`: each drawn face's mean edge length (an FEA solid: the element behind it, its mean corner edge - the array
  the FEA heatmap already ships). In the mesh's own length unit, as today's FEA array is; `metrics.size.unit` says
  which. Every other new measure is in millimetres by its name.
* `cad_gap_mm` (every drawn face of a solid or of a flow mesh's walls; an internal flow's openings too): the largest
  distance to the CAD surface over the face's corners, edge middles and centre (a flat face over a curve sags most at an
  edge's middle; by centres alone it reads about a third too small). The CAD is the staged B-rep drawn finely
  when there is one - its chords within GAP_SHARE of the mesh's own typical gap, so the drawing's error stays under 2 %
  of what is measured (`metrics.cad_gap_mm.resolution_mm` says the drawing's tolerance) - else the surface the CAD check
  holds the mesh to (engines/cad_fidelity.cad_reference). The summary's largest gap is the one Opus was given for this
  mesh (engineer/cad_gap, kept in the mesh's quality file) when there is one: one mesh, one figure, wherever it is read.
* `first_layer_mm` (a flow mesh's walls): the height of the wall's first cell above each wall face, layer or not - the
  layer census's own first step (engines/layer_census._far_face).
* `y_plus_est` (a flow mesh's walls, only where the run holds a viscous length): `y_plus_height` inverted at the wall
  (y_plus_of_height). Called "y+ estimate" wherever a user reads it: it comes from the run's viscous length, not a solve.
* `layers` (a flow mesh's walls): the layers the census found on each wall face (uncapped).

Every new metric's metadata says `family: "size"` and carries no `limit` (the page sets one when the user or Opus
does). On the worker it is kept apart, in `quality_fields.workspace_metrics`, so today's `metrics` - which the viewer,
the chat's place index and the result screen read as checks with limits - stay exactly as they were. The workspace's
routes serve the contract's shape (for_workspace): the new metrics merged into `metrics`, and every existing metric
with `family: "shape"`.
"""
from __future__ import annotations

import base64
import json
import logging
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.render import plot_spreads as PS

logger = logging.getLogger(__name__)

#: the new per-face metrics (contract workspace-v1, 8.6), each packed as "<key>_b64" per patch
NEW_FACE_METRICS = ("first_layer_mm", "y_plus_est", "layers", "cad_gap_mm", "size")
#: their metadata labels (the page writes its own words; these are the payload's plain names)
LABELS = {"size": "cell size", "first_layer_mm": "first layer", "y_plus_est": "y+ estimate", "layers": "layers",
          "cad_gap_mm": "distance to CAD"}
#: the summary keys (build facts) this module can measure - each absent when not measured
SUMMARY_KEYS = ("size_min_mm", "size_median_mm", "size_max_mm", "first_layer_mm", "y_plus_est_max",
                "layer_cover_pct", "cad_gap_max_mm", "cells_across_min")

#: `quality_fields`' record of the measures that should be there and are not: {measure: one line, in words}
NOT_MEASURED = "not_measured"

#: millimetres per one of each length unit a payload may be in
MM_PER = {"m": 1000.0, "cm": 10.0, "mm": 1.0, "um": 1.0e-3, "in": 25.4, "ft": 304.8}

#: the CAD is drawn so its chords lie within this share of the mesh's own typical (90th percentile) gap: a drawing
#: error past 2 % of the gap measured would be the drawing's, not the mesh's
GAP_SHARE = 0.02
#: ...and never finer than this share of the part's diagonal (a mesh lying on the CAD to the last digit has no gap to
#: share: its gaps read 0 to the drawing's tolerance)
GAP_FLOOR_OF_DIAG = 1.0e-7
#: the finest chord drawn (metres): OpenCASCADE refuses a deflection at or under its own confusion (1e-7 m); twice that
#: keeps a 0.02 mm gap within 1 %
GAP_FLOOR_M = 2.0e-7
#: the first drawing's chord tolerance, as a share of the mesh's median boundary face (cad_fidelity's own)
GAP_FIRST_OF_CELL = 0.005
#: the drawing is made coarser where it would have more triangles than this (cad_fidelity.drawn_within)
GAP_MAX_TRIANGLES = 3_000_000
#: past this many places the distance is taken at the face centres only, and past this many faces not at all (VTK's
#: implicit distance is ~20 us a point: a minute)
GAP_MAX_FACES = 3_000_000


# ------------------------------------------------------------------------------------------------ small helpers ----

def b64f32(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype="<f4").tobytes()).decode("ascii")


def unb64f32(s: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(s), dtype="<f4")


def mm_per(unit: str | None) -> float:
    """Millimetres per one of the payload's length unit (metres when it does not say)."""
    return MM_PER.get(str(unit or "m").strip().lower(), 1000.0)


def _finite(a: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=np.float64)
    return a[np.isfinite(a)]


def _r(v: float, nd: int = 4) -> float:
    """A figure kept to `nd` significant digits (a fact is a measured number, not a float's tail)."""
    v = float(v)
    if v == 0.0 or not math.isfinite(v):
        return v
    return float(f"{v:.{nd}g}")


#: where the worker keeps the new metrics' metadata (beside today's `metrics`, never in it)
WS_METRICS = "workspace_metrics"


def tag_families(fields: dict) -> None:
    """Every metric says which ramp it reads: the new size-type ones "size", everything else (today's shape
    measures) "shape". Only adds the key; never changes one that is there."""
    for key, md in (fields.get("metrics") or {}).items():
        if isinstance(md, dict) and "family" not in md:
            md["family"] = "size" if key in NEW_FACE_METRICS else "shape"


def for_workspace(surface: Mapping) -> dict:
    """The stored payload in the workspace contract's shape (8.6): the new metrics merged into `metrics`, every metric
    with its `family`. A copy - the stored payload is never changed."""
    out = dict(surface or {})
    qf = out.get("quality_fields")
    if not isinstance(qf, Mapping):
        return out
    qf = dict(qf)
    # the further measures (render/quality_metrics.MORE) are served one at a time, never in the payload loaded whole
    from meshpipeline.render.quality_metrics import MORE
    qf.pop(MORE, None)
    metrics = {k: dict(v) if isinstance(v, Mapping) else v for k, v in (qf.get("metrics") or {}).items()}
    for k, v in (qf.pop(WS_METRICS, None) or {}).items():
        if isinstance(v, Mapping):
            metrics[k] = dict(v)
    qf["metrics"] = metrics
    tag_families(qf)
    out["quality_fields"] = qf
    return out


def _meta(key: str, values: np.ndarray, unit: str, **extra) -> dict | None:
    v = _finite(values)
    if not len(v):
        return None
    return {"label": LABELS[key], "unit": unit, "family": "size", "min": float(v.min()), "max": float(v.max()),
            "n_faces": int(len(v)), **extra}


def _put(fields: dict, key: str, per_patch: Mapping[str, np.ndarray], unit: str, **extra) -> bool:
    """Pack `per_patch` arrays (one value per drawn face, NaN where not measured) as `<key>_b64` and add the
    metric's metadata. Only patches whose array length is the heatmap's own count are packed (a misaligned array
    would colour every face with its neighbour's number). False when nothing was packed."""
    patches = fields.get("patches") or {}
    packed = {}
    for name, arr in per_patch.items():
        row = patches.get(name)
        if not isinstance(row, dict) or row.get("count") != len(arr) or not np.isfinite(arr).any():
            continue
        packed[name] = arr
    if not packed:
        return False
    md = _meta(key, np.concatenate(list(packed.values())), unit, **extra)
    if md is None:
        return False
    for name, arr in packed.items():
        patches[name][f"{key}_b64"] = b64f32(arr)
    fields.setdefault(WS_METRICS, {})[key] = md
    return True


def _summary(fields: dict) -> dict:
    return fields.setdefault("summary", {})


def size_summary(fields: dict, sizes_mm: np.ndarray, amount: np.ndarray | None = None) -> None:
    """size_min_mm / size_median_mm / size_max_mm over every cell or element (mm), the middle by how much of the mesh each
    is (`amount`: their volumes)."""
    from meshpipeline.engines.cell_size import middle
    v = np.asarray(sizes_mm, dtype=np.float64).ravel()
    w = np.ones(len(v)) if amount is None else np.abs(np.asarray(amount, dtype=np.float64)).ravel()
    ok = np.isfinite(v) & (v > 0)
    v, w = v[ok], w[ok]
    if not len(v):
        return
    _summary(fields).update(size_min_mm=_r(v.min()), size_median_mm=_r(middle(v, w)), size_max_mm=_r(v.max()))


def area_of(P: np.ndarray, polys: Sequence[Sequence[int]] | np.ndarray) -> np.ndarray:
    """Each polygon's area."""
    out = np.zeros(len(polys))
    for i, p in enumerate(polys):
        q = P[np.asarray(p, dtype=np.int64)]
        out[i] = 0.5 * float(np.linalg.norm(np.cross(q - q[0], np.roll(q, -1, axis=0) - q[0]).sum(axis=0)))
    return out


def mean_edge(points: np.ndarray, polys: Sequence[Sequence[int]] | np.ndarray) -> np.ndarray:
    """Each polygon's mean edge length (the page's own "size" figure), in the points' unit."""
    P = np.asarray(points, dtype=np.float64)
    try:
        arr = np.asarray(polys)
    except ValueError:                       # polygons of mixed sizes
        arr = None
    if arr is not None and arr.dtype != object and arr.ndim == 2 and len(arr):
        T = arr.astype(np.int64)
        s = sum(np.linalg.norm(P[T[:, j]] - P[T[:, (j + 1) % T.shape[1]]], axis=1) for j in range(T.shape[1]))
        return s / T.shape[1]
    out = np.empty(len(polys))
    for i, p in enumerate(polys):
        q = P[np.asarray(p, dtype=np.int64)]
        out[i] = float(np.linalg.norm(q - np.roll(q, -1, axis=0), axis=1).mean()) if len(q) else np.nan
    return out


def _flat_mean_edge(points: np.ndarray, face_flat: np.ndarray, face_off: np.ndarray, ids: np.ndarray) -> np.ndarray:
    """mean_edge for faces of a flat polyMesh face list (vertex ids concatenated, offsets), vectorised by size."""
    ids = np.asarray(ids, dtype=np.int64)
    sizes = face_off[ids + 1] - face_off[ids]
    out = np.full(len(ids), np.nan)
    for s in np.unique(sizes):
        if s < 3:
            continue
        rows = np.flatnonzero(sizes == s)
        T = face_flat[face_off[ids[rows]][:, None] + np.arange(s)[None, :]]
        out[rows] = sum(np.linalg.norm(points[T[:, j]] - points[T[:, (j + 1) % s]], axis=1) for j in range(s)) / s
    return out


# ------------------------------------------------------------------------------------------------------ y+ ----

def y_plus_of_height(h_m: np.ndarray | float, visc_m: float) -> np.ndarray:
    """The y+ estimate of a first cell `h_m` high, at a wall whose viscous length is `visc_m` (nu / u_tau):
    engines/cfd_requirements.y_plus_height inverted. That rule sizes a y+ of 5 or more at the cell's CENTRE
    (h = 2 y+ visc) and a smaller one by the cell's full height (h = y+ visc), so its inverse is h / (2 visc) from
    h = 10 visc up, h / visc under 5 visc, and 5 between (no y+ maps there; 5 keeps it continuous and never
    under-reads). NaN where h is not a positive number."""
    h = np.asarray(h_m, dtype=np.float64)
    v = float(visc_m)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = h / v
        out = np.where(r >= 10.0, 0.5 * r, np.where(r < 5.0, r, 5.0))
    return np.where(np.isfinite(h) & (h > 0), out, np.nan)


# ------------------------------------------------------------------------------------------------ the CAD gap ----

def face_gaps_mm(centres_m: np.ndarray, reference) -> np.ndarray:
    """|distance| (mm) from each point (metres) to the reference surface (cad_fidelity.Surface, metres)."""
    from meshpipeline.engines.cad_fidelity import _distance
    c = np.asarray(centres_m, dtype=np.float64).reshape(-1, 3)
    if not len(c) or reference is None or not reference.n:
        return np.full(len(c), np.nan)
    return 1000.0 * _distance(c, reference)


def _drawn_solid(path: Path, deflection: float, *, size_m: float, room_bytes: float | None = None):
    """The staged CAD solid (about `size_m` across) drawn with chords within `deflection` (metres), coarser where that
    would take too much (cad_fidelity.drawn_within): (Surface in metres, deflection used). None when it cannot be drawn."""
    from meshpipeline.engines import cad_fidelity as CF
    try:
        shape = CF._read_shape(path)
        unit = CF.unit_m(path.parent, shape)
        s, chord = CF.drawn_within(shape, deflection / unit, size=size_m / unit, most=GAP_MAX_TRIANGLES,
                                   room_bytes=room_bytes)
        if not s.n:
            return None
        s.points = s.points * unit
        return s, chord * unit
    except Exception:  # noqa: BLE001 - the next reading's turn
        logger.warning("cad gap: the CAD solid could not be drawn", exc_info=True)
        return None


def face_places(points: np.ndarray, flat: np.ndarray, off: np.ndarray, ids: np.ndarray,
                centres: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where a mesh's faces are held to the CAD: every corner, edge middle and centre once - (places (k, 3), and the pairs
    (face, place) that say which are whose)."""
    ids = np.asarray(ids, dtype=np.int64)
    size = off[ids + 1] - off[ids]
    face = np.repeat(np.arange(len(ids)), size)
    first = np.repeat(np.cumsum(size) - size, size)
    k = np.arange(len(face)) - first
    start = np.repeat(off[ids], size)
    a, b = flat[start + k], flat[start + (k + 1) % np.maximum(size[face], 1)]
    corner, ic = np.unique(a, return_inverse=True)
    n = len(points)
    edge, ie = np.unique(np.minimum(a, b).astype(np.int64) * n + np.maximum(a, b), return_inverse=True)
    X = np.concatenate([points[corner], 0.5 * (points[edge // n] + points[edge % n]), np.asarray(centres, float).reshape(-1, 3)])
    return X, np.concatenate([face, face, np.arange(len(ids))]), np.concatenate(
        [ic.reshape(-1), len(corner) + ie.reshape(-1), len(corner) + len(edge) + np.arange(len(ids))])


def gaps_of_faces(points_m: np.ndarray, flat: np.ndarray, off: np.ndarray, ids: np.ndarray, centres_m: np.ndarray,
                  workspace, *, flow: str = "", cell_m: float = 0.0) -> tuple[np.ndarray, dict]:
    """(each face's largest gap to the CAD in mm, metadata), over its corners, edge middles and centre (cad_gaps, in a
    process of its own: render/cad_distance). A mesh with too many of them is measured at its face centres, and the metadata
    says so."""
    from meshpipeline.render.cad_distance import measured
    X, face, place = face_places(points_m, flat, off, ids, centres_m)
    if len(X) > GAP_MAX_FACES:
        gaps, info = measured(centres_m, workspace, flow=flow, cell_m=cell_m)
        return gaps, {**info, "measured_at": "the face centres"} if info else info
    got, info = measured(X, workspace, flow=flow, cell_m=cell_m)
    out = np.full(len(ids), np.nan)
    np.fmax.at(out, face, got[place])
    return out, info


def _gap_given(ws: Path) -> float | None:
    """The largest gap to the CAD Opus was given for this mesh (engineer/cad_gap), from the mesh's quality file (a flow
    mesh's mesh_quality.json, an FEA mesh's quality.json)."""
    for name in ("mesh_quality.json", "quality.json"):
        try:
            q = json.loads((Path(ws) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        gap = q.get("gap_to_cad") if isinstance(q, dict) else None
        if isinstance(gap, Mapping) and _num(gap.get("max_mm")) is not None:
            return float(gap["max_mm"])
    return None


def _not_measured(fields: dict, info: dict) -> None:
    """A distance that did not come, told: one line for the plots and the mesh report (NOT_MEASURED)."""
    why = info.pop("not_measured", None)
    if why:
        fields.setdefault(NOT_MEASURED, {})["cad_gap_mm"] = str(why)


def cad_gaps(centres_m: np.ndarray, workspace, *, flow: str = "", cell_m: float = 0.0,
             room_bytes: float | None = None) -> tuple[np.ndarray, dict]:
    """(gap per point in mm, metadata) - the distance from each point (metres) to the CAD. A B-rep on disk is drawn finely,
    then again finer when its first drawing's tolerance is more than GAP_SHARE of the mesh's own 90th percentile gap (of
    the gaps larger than that tolerance: most of a part is often flat); an internal flow is held to its fluid boundary
    (lids included), as the CAD check holds it. (all-NaN, {}) when no CAD is on disk. `room_bytes`: the
    memory the drawing may take (cad_fidelity.drawn_within)."""
    from meshpipeline.engines import cad_fidelity as CF
    c = np.asarray(centres_m, dtype=np.float64).reshape(-1, 3)
    none = np.full(len(c), np.nan)
    if not len(c):
        return none, {}
    if len(c) > GAP_MAX_FACES:
        logger.info("cad gap not measured: %d faces past the %d cap", len(c), GAP_MAX_FACES)
        return none, {}
    ws = Path(workspace)
    diag = float(np.linalg.norm(np.ptp(c, axis=0))) or 1.0
    solid = CF.staged_solid(ws) if flow != "internal" else None
    if solid is not None:
        first = max(float(cell_m) * GAP_FIRST_OF_CELL if cell_m > 0 else diag * 1e-4, diag * GAP_FLOOR_OF_DIAG,
                    GAP_FLOOR_M)
        got = _drawn_solid(solid, first, size_m=diag, room_bytes=room_bytes)
        if got is not None:
            ref, tol = got
            gaps = face_gaps_mm(c, ref)
            live = _finite(gaps)
            seen = live[live > 1000.0 * tol] if (live > 1000.0 * tol).any() else live
            p90_m = float(np.percentile(seen, 90)) / 1000.0 if len(seen) else 0.0
            # (a finer drawing has at most as many more triangles as its chords are closer: never past the most drawn)
            want = max(GAP_SHARE * p90_m, tol * ref.n / GAP_MAX_TRIANGLES, diag * GAP_FLOOR_OF_DIAG, GAP_FLOOR_M)
            if p90_m > 0 and tol > want * 1.0001 and tol <= first * 1.0001:     # (coarser than asked: as fine as it may be)
                again = _drawn_solid(solid, want, size_m=diag, room_bytes=room_bytes)
                if again is not None and again[1] < tol:
                    ref, tol = again
                    gaps = face_gaps_mm(c, ref)
            return gaps, {"against": "the CAD solid", "resolution_mm": _r(tol * 1000.0, 3)}
    try:
        ref, source, _fluid = CF.cad_reference(ws, flow or "", None, float(cell_m))
    except Exception:  # noqa: BLE001 - no CAD, no gap
        logger.warning("cad gap: no CAD surface could be read", exc_info=True)
        return none, {}
    if not ref.n:
        return none, {}
    return face_gaps_mm(c, ref), {"against": source}


# ------------------------------------------------------------------------------------------------ a flow mesh ----

def _manifest(ws: Path) -> dict:
    try:
        m = json.loads((ws / "mesh_manifest.json").read_text())
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _is_domain(name: str, kind: str = "", own: Sequence[str] = ()) -> bool:
    """A side of the flow domain, not of the part: by its role, by its name, or named so by the run itself."""
    n, k = str(name).strip().lower(), str(kind or "").strip().lower()
    return k in _DOMAIN or n in _DOMAIN or n in {str(o).strip().lower() for o in own if o}


is_domain_side = _is_domain


def _domain_names(ws: Path) -> list[str]:
    """The domain's sides the run named itself (the hex core's ground and far field, engines/bodyfit's spec)."""
    try:
        spec = json.loads((ws / "bodyfit_spec.json").read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(spec, dict):
        return []
    ground = spec.get("ground") if isinstance(spec.get("ground"), Mapping) else {}
    return [str(x) for x in (spec.get("far_name"), ground.get("name")) if x]


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def cells_across_min(quality: Mapping | None) -> float | None:
    """The fewest cells across the narrowest passage, as the run recorded it (passage_cells_across_local.min)."""
    local = (quality or {}).get("passage_cells_across_local") if isinstance(quality, Mapping) else None
    return _num(local.get("min")) if isinstance(local, Mapping) else None


def first_cells(mesh, wall_ids: np.ndarray) -> np.ndarray:
    """The height of the first cell above each wall face (the mesh's unit): the layer census's own first step out
    (engines/layer_census._far_face, the cell's face farthest in from the wall, or its opposite face), on a mesh
    already read (render/face_quality._Mesh). Negative or missing heights read NaN."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines import layer_census as LC
    geo = LC._Geometry(mesh.points, mesh.face_off, mesh.face_flat)
    at, faces = CM.cell_faces(mesh.read or {"owner": mesh.owner, "neighbour": mesh.neighbour, "n_cells": mesh.n_cells})
    wall = np.asarray(wall_ids, dtype=np.int64)
    wc, wa = geo.of(wall)
    A = np.linalg.norm(wa, axis=1)
    n0 = wa / np.maximum(A, 1e-300)[:, None]
    _f, h, _par, _c = LC._far_face(mesh.owner, at, faces, geo, mesh.owner[wall], wc, n0, wall)
    h = np.asarray(h, dtype=np.float64)
    return np.where(np.isfinite(h) & (h > 0), h, np.nan)


def cfd(resp: dict, polymesh_dir, extras: dict) -> None:
    """Add the size-type measures to a polyMesh viewer response's quality_fields. `extras` is what face_quality kept
    from its own pass (the mesh read, face centres, cell volumes) - so the polyMesh is read once more only for the
    layer census. Never raises; emptied when done (the mesh is let go before the census reads its own copy)."""
    try:
        fields = resp.get("quality_fields")
        if not isinstance(fields, dict):
            return
        mesh = extras.get("mesh")
        if mesh is None:
            return
        from meshpipeline.render.face_quality import _patch_faces
        unit = str(resp.get("mesh_units") or "m")
        k_mm = mm_per(unit)
        pm = Path(polymesh_dir)
        ws = pm.parent.parent
        manifest = _manifest(ws)
        q = manifest.get("quality") if isinstance(manifest.get("quality"), Mapping) else {}
        roles = {str(p.get("name")): str(p.get("type") or "") for p in resp.get("patches") or ()
                 if isinstance(p, Mapping) and p.get("name")}
        enclosing = {str(p.get("name")) for p in resp.get("patches") or ()
                     if isinstance(p, Mapping) and p.get("encloses_domain")}
        drawn = {name: _patch_faces(mesh, p) for p in mesh.patches
                 if (name := p.name) in (fields.get("patches") or {})}
        # SIZE: every drawn face's mean edge (the mesh's unit, as the page measures it) - and the cells' for the summary
        # (engines/cell_size, by volume, mm)
        _put(fields, "size", {n: _flat_mean_edge(mesh.points, mesh.face_flat, mesh.face_off, ids)
                              for n, (ids, _own) in drawn.items()}, unit)
        if extras.get("cell_sizes") is not None:
            size_summary(fields, np.asarray(extras["cell_sizes"], dtype=np.float64) * k_mm, extras.get("cell_volumes"))
        flow = str(manifest.get("flow_topology") or "")
        # the part's walls: wall-typed, not the box around the domain and not one of its sides (a ground plane is a
        # wall in the solver's words, but no part of the CAD: no distance to it, no y+ of the part)
        own = _domain_names(ws)
        walls = [n for n in drawn if roles.get(n, "").lower() == "wall" and n not in enclosing
                 and not _is_domain(n, "", own)]
        # THE CAD GAP: on the walls (a body's), and on an internal flow's openings too (its fluid boundary has them)
        fc = extras.get("face_centres")
        gap_on = [n for n in drawn if n in walls or (flow == "internal" and n not in enclosing
                                                         and not _is_domain(n, roles.get(n, ""), own))]
        if fc is not None and gap_on:
            ids_all = np.concatenate([drawn[n][0] for n in gap_on])
            cell_m = float(np.median(_flat_mean_edge(mesh.points, mesh.face_flat, mesh.face_off, ids_all))) * k_mm * 1e-3
            gaps, info = gaps_of_faces(mesh.points * k_mm * 1e-3, mesh.face_flat, mesh.face_off, ids_all,
                                       np.asarray(fc)[ids_all] * k_mm * 1e-3, ws, flow=flow, cell_m=cell_m)
            _not_measured(fields, info)
            if np.isfinite(gaps).any():
                at, per = 0, {}
                for n in gap_on:
                    m = len(drawn[n][0])
                    per[n] = gaps[at:at + m]
                    at += m
                if _put(fields, "cad_gap_mm", per, "mm", **info):
                    _summary(fields)["cad_gap_max_mm"] = _r(_gap_given(ws) or np.nanmax(gaps))
        # THE WALL: the first cell, its y+ estimate, the layers on it
        from meshpipeline.engines import layer_census as LC
        from meshpipeline.engines import place_index_cfd as PIC
        n_asked, visc = PIC.layers_asked((manifest or {}).get("quality"), ws), LC.wall_visc_of(ws)
        wall_ids = {n: drawn[n][0] for n in walls}
        heights: dict[str, np.ndarray] = {}
        if wall_ids and (why := LC.too_big_to_walk(mesh.n_cells)):
            logger.info("wall measures not taken for the view: %s", why)
            wall_ids = {}
        if wall_ids:
            allw = np.concatenate(list(wall_ids.values()))
            h = first_cells(mesh, allw)
            at = 0
            for n, ids in wall_ids.items():
                heights[n] = h[at:at + len(ids)]
                at += len(ids)
            _put(fields, "first_layer_mm", {n: v * k_mm for n, v in heights.items()}, "mm")
            PS.add(fields, "first_layer_mm", h, scale=k_mm, noun="wall face", where="wall")
            if visc and visc > 0:
                yp = {n: y_plus_of_height(v * k_mm * 1e-3, visc) for n, v in heights.items()}
                PS.add(fields, "y_plus_est", np.concatenate(list(yp.values())), noun="wall face", where="wall")
                if _put(fields, "y_plus_est", yp, "", from_speed=True):
                    _summary(fields)["y_plus_est_max"] = _r(np.nanmax(np.concatenate(list(yp.values()))), 3)
        ca = cells_across_min(q)
        if ca is not None:
            _summary(fields)["cells_across_min"] = ca
        # (the mesh is let go before the census reads its own copy: two copies of a big mesh are not held at once)
        drawn_counts = {n: len(ids) for n, ids in wall_ids.items()}
        extras.clear()
        del mesh, fc
        if wall_ids:
            _layers(fields, pm, wall_ids, drawn_counts, n_asked, q, k_mm)
    except Exception:  # noqa: BLE001 - the workspace's measures are never worth the heatmap
        logger.warning("workspace measures not added to the flow mesh's view", exc_info=True)
    finally:
        extras.clear()


def _layers(fields: dict, pm: Path, wall_ids: Mapping[str, np.ndarray], counts: Mapping[str, int],
            n_asked: int, quality: Mapping, k_mm: float = 1000.0) -> None:
    """`layers` per wall face (the census's own count, uncapped), the first layer as built (the census's whole-wall
    median) and the layer cover (the run's own figure when it recorded one, else the wall's area share with every
    layer asked)."""
    from meshpipeline.engines import layer_census as LC
    pf: dict = {}
    per, why = LC.census(pm, max(int(n_asked or 0), 1), dict(wall_ids), per_face=pf)
    if not per:
        logger.info("layers not counted for the view: %s", why)
        return
    got: dict[str, np.ndarray] = {}
    for n, ids in wall_ids.items():
        rec = pf.get(n)
        if not rec:
            continue
        arr = np.full(counts[n], np.nan)
        rid, rc = np.asarray(rec["ids"], dtype=np.int64), np.asarray(rec["count"], dtype=np.float64)
        if len(rid) == len(ids) and np.array_equal(rid, ids):
            arr[:] = rc                                   # the census walks the faces in the order given
        else:
            order = np.argsort(ids)
            at = np.minimum(np.searchsorted(ids[order], rid), len(ids) - 1)
            ok = ids[order][at] == rid
            arr[order[at[ok]]] = rc[ok]
        got[n] = arr
    _put(fields, "layers", got, "", asked=int(n_asked or 0))
    wall = {"noun": "wall face", "where": "wall"}
    if got:
        PS.add(fields, "layers", np.concatenate(list(got.values())), **wall)
    recs = [pf[n] for n in wall_ids if pf.get(n)]
    if recs:
        PS.add(fields, "layer_stack_mm", np.concatenate([r["stack"] for r in recs]), scale=k_mm, **wall)
        PS.add(fields, "layer_step", np.concatenate([r["growth"] for r in recs]), **wall)
    s = _summary(fields)
    wl = LC.first_layer_quality(per)
    if _num(wl.get("layer_first_layer_m")) is not None and n_asked:
        s["first_layer_mm"] = _r(float(wl["layer_first_layer_m"]) * 1000.0)
    cov = _num((quality or {}).get("layer_coverage_pct"))
    if cov is None and n_asked:
        from meshpipeline.engines.ground_plane import is_ground
        from meshpipeline.engines.layer_walls import shares
        cov = shares({n: v for n, v in per.items() if not is_ground(n, "wall")}, int(n_asked)).get("layer_coverage_pct")
    if cov is not None and n_asked:
        s["layer_cover_pct"] = _r(cov, 4)


# ------------------------------------------------------------------------------------------------ an FEA mesh ----

def _middles(P: np.ndarray, polys) -> np.ndarray:
    """Every polygon's middle: the mean of its corners, the polygons of one size together."""
    out = np.zeros((len(polys), 3))
    sides = np.fromiter((len(p) for p in polys), dtype=np.int64, count=len(polys))
    for k in np.unique(sides[sides > 0]):
        rows = np.flatnonzero(sides == k)
        out[rows] = P[np.asarray([polys[i] for i in rows], dtype=np.int64)].mean(axis=1)
    return out


def fea(fields: dict, mesh: Mapping, workspace, *, shell: bool, unit: str = "m",
        element_sizes: np.ndarray | None = None, element_volumes: np.ndarray | None = None) -> None:
    """Add the size-type measures to an FEA view's quality_fields: the size metric (a solid's existing per-element
    array, or each shell element's mean edge), the summary sizes, and on a solid every drawn face's distance to the
    CAD. `mesh`: read_msh's by-face form (points in metres). Never raises."""
    try:
        patches = fields.get("patches") or {}
        P = np.asarray(mesh.get("points"), dtype=np.float64)
        drawn = [(str(n), polys) for n, polys in mesh.get("patches") or () if str(n) in patches]
        k_mm = mm_per(unit)
        if any("size_b64" in (patches.get(n) or {}) for n, _p in drawn):
            # the element sizes already ship (fea_view_quality.solid_fields): only their metadata is new, the array
            # stays byte for byte
            vals = [unb64f32(patches[n]["size_b64"]) for n, _p in drawn if "size_b64" in patches[n]]
            md = _meta("size", np.concatenate(vals) if vals else np.zeros(0), unit)
            if md is not None:
                fields.setdefault(WS_METRICS, {})["size"] = md
        else:
            _put(fields, "size", {n: mean_edge(P, polys) for n, polys in drawn}, unit)
        if element_sizes is not None:
            size_summary(fields, np.asarray(element_sizes, dtype=np.float64) * k_mm, element_volumes)
        else:
            vals = [(unb64f32(patches[n]["size_b64"]), area_of(P, p)) for n, p in drawn if "size_b64" in (patches.get(n) or {})]
            if vals:
                size_summary(fields, np.concatenate([v for v, _a in vals]).astype(np.float64) * k_mm, np.concatenate([a for _v, a in vals]))
        if shell or not drawn:
            return      # a shell lies on the mid-surface: half a wall off the solid's skin by construction
        at, spans, every = 0, {}, []
        middles = mesh.get("middles") or {}      # (a curved element's own middle, not its corners': read_msh)
        for n, polys in drawn:
            spans[n] = (at, at + len(polys))
            at += len(polys)
            every += [np.asarray(p, dtype=np.int64) for p in polys]
        off = np.concatenate([[0], np.cumsum([len(p) for p in every])]).astype(np.int64)
        flat = np.concatenate(every) if every else np.zeros(0, np.int64)
        C = np.concatenate([middles[n] if len(polys) and len(middles.get(n, ())) == len(polys) else _middles(P, polys) for n, polys in drawn])
        cell_m = float(np.median(np.concatenate([mean_edge(P, polys) for _n, polys in drawn]))) * (k_mm / 1000.0)
        gaps, info = gaps_of_faces(P * (k_mm / 1000.0), flat, off, np.arange(len(every)), C * (k_mm / 1000.0), workspace,
                                   cell_m=cell_m)
        _not_measured(fields, info)
        if np.isfinite(gaps).any() and _put(fields, "cad_gap_mm", {n: gaps[a:b] for n, (a, b) in spans.items()}, "mm",
                                            **info):
            _summary(fields)["cad_gap_max_mm"] = _r(_gap_given(workspace) or np.nanmax(gaps))
    except Exception:  # noqa: BLE001 - the workspace's measures are never worth the heatmap
        logger.warning("workspace measures not added to the FEA view", exc_info=True)


# ------------------------------------------------------------------------------------------- reading a payload ----

def summary_facts(surface: Mapping | None) -> dict:
    """The build facts a stored viewer payload's measures give (SUMMARY_KEYS): only what was measured."""
    s = (((surface or {}).get("quality_fields") or {}).get("summary")) or {}
    return {k: s[k] for k in SUMMARY_KEYS if _num(s.get(k)) is not None}


#: patch roles that are openings (the flow's ends), by the payload's patch `type`
_OPENINGS = ("inlet", "outlet", "opening", "inflow", "outflow", "pressure_outlet", "velocity_inlet")
_DOMAIN = ("farfield", "far_field", "symmetry", "symmetryplane", "ground", "slip", "freestream")


def regions_of(surface: Mapping | None) -> list[dict]:
    """The payload's groups (contract 8.6 `regions`): every opening its own ("opening"), every wall patch a part
    ("part"), a multi-region mesh's named regions ("zone"), an FEA plan's named face groups ("named_faces"). Only
    patches the payload draws; the domain's own sides are no group. [] when there is nothing to group."""
    surf = surface or {}
    drawn = [p for p in surf.get("patches") or () if isinstance(p, Mapping) and p.get("name")]
    names = {str(p["name"]) for p in drawn}
    out: list[dict] = []
    untyped: list[str] = []
    for p in drawn:
        name, kind = str(p["name"]), str(p.get("type") or "").strip().lower()
        if p.get("encloses_domain") or _is_domain(name, kind):
            continue
        if kind in _OPENINGS or "inlet" in kind or "outlet" in kind:
            out.append({"name": name, "kind": "opening", "patches": [name]})
        elif kind == "wall":
            out.append({"name": name, "kind": "part", "patches": [name]})
        elif not kind:
            untyped.append(name)
    if untyped and not any(r["kind"] == "part" for r in out):
        # an FEA solid's faces carry no flow role: they are one part, every CAD face in it
        out.insert(0, {"name": "part", "kind": "part", "patches": untyped})
    for part in surf.get("parts") or ():
        if not isinstance(part, Mapping):
            continue
        meta = part.get("metadata") if isinstance(part.get("metadata"), Mapping) else {}
        kind = str(part.get("kind") or "")
        pats = [str(x) for x in (meta.get("patches") or part.get("patches") or []) if str(x) in names]
        name = str(part.get("label") or part.get("name") or meta.get("name") or "").strip()
        if not name or not pats:
            continue
        if kind == "region":
            out.append({"name": name, "kind": "zone", "patches": pats})
        elif kind in ("named_faces", "group"):
            out.append({"name": name, "kind": "named_faces", "patches": pats})
    seen, uniq = set(), []
    for r in out:
        key = (r["name"], r["kind"])
        if key not in seen:
            seen.add(key)
            uniq.append(r)
    return uniq


def with_regions(surface: Mapping) -> dict:
    """The payload as the workspace serves it: the contract's metrics (for_workspace) and `regions` (computed from its
    own patches and parts when the worker did not add them)."""
    surface = for_workspace(surface)
    if "regions" not in surface:
        surface["regions"] = regions_of(surface)
    return surface


__all__ = ["LABELS", "NEW_FACE_METRICS", "SUMMARY_KEYS", "WS_METRICS", "cad_gaps", "cells_across_min", "cfd",
           "face_gaps_mm", "face_places", "fea", "first_cells", "for_workspace", "gaps_of_faces", "mean_edge", "mm_per", "regions_of", "size_summary",
           "summary_facts", "tag_families", "with_regions", "y_plus_of_height"]
