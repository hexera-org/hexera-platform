"""NOTE-17: THE FACE MAP - every face of an upload as labelled triangles, named the way the engines name them
(a CAD file: Face_k, or Part_k_Face_j for several solids - cad/fea_measure, cad/fea_assembly; a triangle file:
Region_k, its smooth regions), with what each face is (its kind, radius, area, centre, normal and size), so a
click on the model can say which face it hit, in plain words, and a run can check the face is still there.

Pure: numpy only (OpenCASCADE inside from_cad). Stored and served by application/face_pick."""
from __future__ import annotations

import io
import math
from dataclasses import dataclass

import numpy as np

VERSION = 1
#: A face map larger than this is not made (a scanned body of millions of triangles): no face pick on it.
MAX_TRIANGLES = 2_000_000
#: A face still exists at run time when its area and centre agree within these shares.
SAME_AREA_SHARE = 0.02
SAME_CENTRE_SHARE = 0.01
#: A triangle-file region is flat when its triangles' normals stay within this angle of their mean.
FLAT_DEG = 2.0


@dataclass
class FaceMap:
    xyz: np.ndarray          # (n, 3) float32, metres in the unit `scale_to_m` (the skin's unit when it was made)
    tris: np.ndarray         # (m, 3) int32
    label: np.ndarray        # (m,) int32, index into names
    names: list[str]
    kind: list[str]          # plane / cylinder / cone / sphere / torus / bspline ... ; "" on a triangle file
    radius_mm: np.ndarray    # (f,) nan when the face does not bend
    area_m2: np.ndarray      # (f,)
    centroid_m: np.ndarray   # (f, 3)
    normal: np.ndarray       # (f, 3) unit, area weighted ([0,0,0] for a closed face)
    extent_mm: np.ndarray    # (f, 2) the face's two largest sizes along its own axes
    flat: np.ndarray         # (f,) bool
    scale_to_m: float
    basis: str               # "cad" | "triangles"

    @property
    def diag_m(self) -> float:
        if not len(self.xyz):
            return 0.0
        return float(np.linalg.norm(self.xyz.max(axis=0) - self.xyz.min(axis=0)))


from meshpipeline.cad.face_hits import (  # noqa: E402, F401 - (split out, text unchanged; kept at these names)
    _PLAIN_KIND,
    MAX_LABEL,
    PICK_TOL_SHARE,
    _closest_on_triangles,
    _n,
    face_at,
    highlight,
    label,
    plain_label,
    signature,
)


def from_surface(surface, *, kinds: list[str] | None = None, radii_mm: list[float | None] | None = None,
                 scale_to_m: float, basis: str = "cad") -> FaceMap:
    """The face map of a labelled surface in millimetres (cad/fea_features.Surface: xyz, tris, label, names)."""
    xyz = np.asarray(surface.xyz, dtype=float).reshape(-1, 3) / 1000.0
    tris = np.asarray(surface.tris, dtype=np.int64).reshape(-1, 3)
    label = np.asarray(surface.label, dtype=np.int64).reshape(-1)  # noqa: F811 - (the module's own label is face_hits')
    names = [str(n) for n in surface.names]
    if len(tris) > MAX_TRIANGLES:
        raise ValueError(f"too many triangles for a face map ({len(tris)})")
    nf = len(names)
    a, b, c = (xyz[tris[:, k]] for k in range(3))
    cross = np.cross(b - a, c - a)
    area = 0.5 * np.linalg.norm(cross, axis=1)
    cen = (a + b + c) / 3.0
    face_area = np.bincount(label, weights=area, minlength=nf)
    centroid = np.stack([np.bincount(label, weights=area * cen[:, k], minlength=nf) for k in range(3)], axis=1)
    centroid = centroid / np.maximum(face_area, 1e-300)[:, None]
    nsum = np.stack([np.bincount(label, weights=0.5 * cross[:, k], minlength=nf) for k in range(3)], axis=1)
    nlen = np.linalg.norm(nsum, axis=1)
    normal = np.where(nlen[:, None] > 1e-12 * np.maximum(face_area, 1e-300)[:, None], nsum / np.maximum(nlen, 1e-300)[:, None], 0.0)
    unit = np.where(area[:, None] > 0, cross / np.maximum(2 * area, 1e-300)[:, None], 0.0)
    extent = np.zeros((nf, 2))
    flat = np.zeros(nf, dtype=bool)
    order = np.argsort(label, kind="stable")
    bounds = np.searchsorted(label[order], np.arange(nf + 1))
    cos_flat = math.cos(math.radians(FLAT_DEG))
    for k in range(nf):
        sel = order[bounds[k]:bounds[k + 1]]
        if not len(sel):
            continue
        pts = xyz[np.unique(tris[sel])]
        if len(pts) >= 3:
            centred = pts - pts.mean(axis=0)
            _u, _s, vt = np.linalg.svd(centred, full_matrices=False)
            proj = centred @ vt[:2].T
            extent[k] = (proj.max(axis=0) - proj.min(axis=0)) * 1000.0
        if nlen[k] > 0:
            flat[k] = bool(np.all(unit[sel] @ normal[k] >= cos_flat))
    kind = [str(x) for x in (kinds or [""] * nf)]
    if kinds is not None:
        flat = np.array([kd == "plane" for kd in kind], dtype=bool)
    radius = np.array([float(r) if r else np.nan for r in (radii_mm or [None] * nf)], dtype=float)
    return FaceMap(xyz=xyz.astype(np.float32), tris=tris.astype(np.int32), label=label.astype(np.int32), names=names,
                   kind=kind, radius_mm=radius, area_m2=face_area, centroid_m=centroid, normal=normal,
                   extent_mm=extent, flat=flat, scale_to_m=float(scale_to_m), basis=basis)


def from_cad(shape, *, mm_per_unit: float, scale_to_m: float) -> FaceMap:
    """A CAD shape's face map: its faces as cad/fea_measure tessellates them, Part_k_Face_j when it has several
    solids (cad/fea_assembly), each bent face's radius (cad/fea_measure.face_radius)."""
    from meshpipeline.cad.fea_assembly import global_face_names, solids
    from meshpipeline.cad.fea_measure import _brep_surface

    surface, faces, kinds = _brep_surface(shape, mm_per_unit)
    if len(solids(shape)) > 1:
        names = global_face_names(shape)
        if len(names) == len(surface.names):
            surface.names = list(names)
    radii = [_radius(f, kd, mm_per_unit) for f, kd in zip(faces, kinds, strict=True)]
    return from_surface(surface, kinds=list(kinds), radii_mm=radii, scale_to_m=scale_to_m, basis="cad")


def _radius(face, kind: str, mm: float) -> float | None:
    """A round face's own radius in mm, read off its surface (a cylinder, a sphere; a torus's tube), else None - the
    label then says the face's size. Read exactly and cheaply: no curvature sampling."""
    if kind not in ("cylinder", "sphere", "torus"):
        return None
    try:
        from OCP.BRepAdaptor import BRepAdaptor_Surface

        a = BRepAdaptor_Surface(face, True)
        if kind == "cylinder":
            return float(a.Cylinder().Radius()) * mm
        if kind == "sphere":
            return float(a.Sphere().Radius()) * mm
        return float(a.Torus().MinorRadius()) * mm
    except Exception:  # noqa: BLE001 - no radius: the label says the size
        return None


def from_triangles(tris_mm, *, scale_to_m: float) -> FaceMap:
    """A triangle file's face map: its smooth regions, Region_k (cad/fea_measure.triangle_regions)."""
    from meshpipeline.cad.fea_measure import triangle_regions

    tris = np.asarray(tris_mm, dtype=float).reshape(-1, 3, 3)
    if len(tris) > MAX_TRIANGLES:
        raise ValueError(f"too many triangles for a face map ({len(tris)})")
    surface, _pairs, _vol, _depth = triangle_regions(tris)
    return from_surface(surface, scale_to_m=scale_to_m, basis="triangles")


# ------------------------------------------------------------------------------------- storage ----
def to_bytes(fm: FaceMap) -> bytes:
    buf = io.BytesIO()
    np.savez_compressed(buf, version=np.int32(VERSION), xyz=fm.xyz, tris=fm.tris, label=fm.label,
                        names=np.array(fm.names, dtype=str), kind=np.array(fm.kind, dtype=str),
                        radius_mm=fm.radius_mm, area_m2=fm.area_m2, centroid_m=fm.centroid_m, normal=fm.normal,
                        extent_mm=fm.extent_mm, flat=fm.flat, scale_to_m=np.float64(fm.scale_to_m),
                        basis=np.array(fm.basis))
    return buf.getvalue()


def from_bytes(data: bytes) -> FaceMap:
    with np.load(io.BytesIO(data), allow_pickle=False) as z:
        return FaceMap(xyz=z["xyz"], tris=z["tris"], label=z["label"], names=[str(n) for n in z["names"]],
                       kind=[str(k) for k in z["kind"]], radius_mm=z["radius_mm"], area_m2=z["area_m2"],
                       centroid_m=z["centroid_m"], normal=z["normal"], extent_mm=z["extent_mm"], flat=z["flat"],
                       scale_to_m=float(z["scale_to_m"]), basis=str(z["basis"]))


def same_face(fm: FaceMap, name: str, sig: dict, *, scale: float = 1.0) -> bool:
    """True when face `name` exists in this map with the area and centre `sig` recorded (NOTE-17: a picked face
    that changed is told, never guessed)."""
    try:
        k = fm.names.index(str(name))
        area = float(sig["area_m2"])
        cen = np.asarray(sig["centroid_m"], dtype=float).reshape(3)
    except (ValueError, KeyError, TypeError):
        return False
    mine = signature(fm, k, scale=scale)
    if abs(mine["area_m2"] - area) > SAME_AREA_SHARE * max(area, 1e-300):
        return False
    return float(np.linalg.norm(np.asarray(mine["centroid_m"]) - cen)) <= SAME_CENTRE_SHARE * fm.diag_m * scale
