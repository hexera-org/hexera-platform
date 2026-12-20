# Responsibility: Iso-parametric face splitting helpers used by CRS split ops.
# Owns: `split_plan`, `_vertex_parameters`, `iso_edges`, `_mesh_size`, `VERTEX_CLEARANCE`.
from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)

SAG_SHARE = 0.25
SAG_LADDER: tuple[float, ...] = (SAG_SHARE, 0.125, 0.06)
SMALL_MARGIN = 2.0
MAX_SEGMENTS = 64
MAX_ISO_EDGES = 1200
MAX_PARTNERS = 3
PARTNER_GAP_FACTOR = 1.5
VERTEX_CLEARANCE = 0.25
MAX_CANDIDATES = 48
MAX_VOLUME_NOISE_RATIO = 1e-3
MAX_AREA_NOISE_RATIO = 1e-4

NAME = "resolve_sub_mesh_gap"


def _mesh_size(diagonal_mm: float) -> float:
    from meshpipeline.cad.repair import mesh_probe

    return float(diagonal_mm) / float(mesh_probe._SIZE_DIVISOR)


def _rounded_up(value: float, places: int = 6) -> float:
    if not math.isfinite(value):
        return value
    scaled = value * 10 ** places
    return math.ceil(scaled) / (10 ** places) if value >= 0 else math.floor(scaled) / (10 ** places)


def _bbox(shape):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    return box


def _distance(a, b) -> float | None:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    try:
        dist = BRepExtrema_DistShapeShape(a, b)
        return float(dist.Value()) if dist.IsDone() else None
    except Exception:  # noqa: BLE001
        return None


def _touch_mm(mesh_size: float) -> float:
    from meshpipeline.cad.repair import mesh_probe
    from meshpipeline.cad.repair.mesh_clash import touching_margin_mm

    return touching_margin_mm(float(mesh_size) * float(mesh_probe._SIZE_DIVISOR))


def _directional_curvature(props, which: str) -> tuple[float, float]:
    d = props.D1U() if which == "u" else props.D1V()
    d2 = props.D2U() if which == "u" else props.D2V()
    speed = float(d.Magnitude())
    if speed <= 1e-12:
        return 0.0, 0.0
    cross = d.Crossed(d2).Magnitude()
    return speed, float(cross) / (speed ** 3)


def split_plan(face, *, gap_mm: float, mesh_size: float, part_area_mm2: float = 0.0,
               diagonal_mm: float = 0.0, sag_share: float = SAG_SHARE) -> dict[str, list[float]]:
    """Iso-parameter cut values `{"u": [...], "v": [...]}` on `face` so each patch's chord sag is
    under `sag_share * gap_mm`."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.GeomLProp import GeomLProp_SLProps
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad.repair.localize import (
        SMALL_EDGE_LENGTH_FRACTION,
        SMALL_FACE_AREA_FRACTION,
    )

    face = TopoDS.Face_s(face)
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    if umax <= umin or vmax <= vmin:
        return {"u": [], "v": []}
    surface = BRep_Tool.Surface_s(face)
    props = GeomLProp_SLProps(surface, 2, 1e-9)

    def sample(which: str) -> tuple[float, float]:
        du, dv = umax - umin, vmax - vmin
        speeds: list[float] = []
        kappas: list[float] = []
        for i in range(1, 6):
            for j in range(1, 6):
                u = umin + du * i / 6.0
                v = vmin + dv * j / 6.0
                props.SetParameters(u, v)
                if not props.IsCurvatureDefined():
                    continue
                s, k = _directional_curvature(props, which)
                if s > 0:
                    speeds.append(s)
                    kappas.append(k)
        if not speeds:
            return 0.0, 0.0
        span = (du if which == "u" else dv) * (sum(speeds) / len(speeds))
        return span, max(kappas)

    target_sag = max(float(sag_share) * float(gap_mm), 1e-9)
    diagonal = float(mesh_size) * 40.0
    min_edge = SMALL_MARGIN * SMALL_EDGE_LENGTH_FRACTION * diagonal
    min_area = SMALL_MARGIN * SMALL_FACE_AREA_FRACTION * float(part_area_mm2 or 0.0)

    spans: dict[str, float] = {}
    counts: dict[str, int] = {}
    for which in ("u", "v"):
        span, kappa = sample(which)
        spans[which] = span
        if kappa <= 1e-9 or span <= 0.0:
            counts[which] = 1
            continue
        max_chord = math.sqrt(8.0 * target_sag / kappa)
        if min(span, float(mesh_size)) <= max_chord:
            counts[which] = 1
            continue
        need = max(2, math.ceil(span / max_chord))
        if min_edge > 0:
            need = min(need, max(1, int(span / min_edge)))
        counts[which] = min(MAX_SEGMENTS, need)

    if min_area > 0 and spans["u"] > 0 and spans["v"] > 0:
        while counts["u"] * counts["v"] > 1:
            if (spans["u"] / counts["u"]) * (spans["v"] / counts["v"]) >= min_area:
                break
            if counts["u"] >= counts["v"] and counts["u"] > 1:
                counts["u"] -= 1
            elif counts["v"] > 1:
                counts["v"] -= 1
            else:
                break

    out: dict[str, list[float]] = {"u": [], "v": []}
    for which, lo, hi in (("u", umin, umax), ("v", vmin, vmax)):
        n = counts[which]
        if n <= 1:
            continue
        step = (hi - lo) / n
        verts = _vertex_parameters(face, which)
        clearance = VERTEX_CLEARANCE * step
        cuts = [lo + step * k for k in range(1, n)]
        out[which] = [c for c in cuts if all(abs(c - vp) >= clearance for vp in verts)]
    return out


def _vertex_parameters(face, which: str) -> list[float]:
    """The u (or v) parameter of every vertex of `face`, on the face."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out: list[float] = []
    explorer = TopExp_Explorer(face, TopAbs_VERTEX)
    while explorer.More():
        try:
            uv = BRep_Tool.Parameters_s(TopoDS.Vertex_s(explorer.Current()), face)
            out.append(float(uv.X() if which == "u" else uv.Y()))
        except Exception:  # noqa: BLE001
            pass
        explorer.Next()
    return out


def iso_edges(face, plan: dict[str, list[float]]) -> list:
    """The plan's iso-curves, each trimmed to `face` (`BRepAlgoAPI_Common`)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    face = TopoDS.Face_s(face)
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)
    surface = BRep_Tool.Surface_s(face)
    edges: list = []
    for which, values in (("u", plan.get("u") or ()), ("v", plan.get("v") or ())):
        for val in values:
            curve = surface.UIso(val) if which == "u" else surface.VIso(val)
            lo, hi = (vmin, vmax) if which == "u" else (umin, umax)
            maker = BRepBuilderAPI_MakeEdge(curve, lo, hi)
            if not maker.IsDone():
                continue
            common = BRepAlgoAPI_Common(maker.Edge(), face)
            if not common.IsDone():
                continue
            explorer = TopExp_Explorer(common.Shape(), TopAbs_EDGE)
            while explorer.More():
                edges.append(TopoDS.Edge_s(explorer.Current()))
                explorer.Next()
    return edges
