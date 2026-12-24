# Responsibility: Drive a snappyHexMesh run end to end: background mesh, feature extraction, snap, layers, finalize.
# Owns: the stage sequence and the runtime surface other layers reach through this module.
# Boundaries: stage order is load-bearing - layers are meaningless before a successful snap.
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import asdict
from pathlib import Path

import numpy as np

from meshpipeline.cad.cad_tessellate import tessellate_to_stl  # noqa: F401

# a run's part is its CAD, beside the case; the surface it snaps to is drawn from it (cad/staged_surface)
from meshpipeline.cad.flow_cad import stage_part  # noqa: F401
from meshpipeline.cad.stl_io import (  # noqa: F401
    _write_solid,
    drop_degenerate,
    inspect_stl,
    mirror_y,
    read_stl_solids,
    read_stl_triangles,
)

# Shared, engine-agnostic helpers imported from their canonical homes (not from
# cfmesh_runner - these were never cfMesh-specific). Re-exported (F401) so the
# snappy engine adapter in engines.runtime can getattr them off this module.
from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT as _NON_ORTHO_BAR
from meshpipeline.engines.ground_contact import GroundContact, measure_contact
from meshpipeline.engines.ground_plane import (
    UpNotSet,
    floor_of,
    from_up_frame,
    ground_patch_name,
    is_ground,
    to_up_frame,
)
from meshpipeline.engines.manifest import write_manifest  # noqa: F401
from meshpipeline.engines.mesh_requirements import COUNT_BAND
from meshpipeline.engines.snappy import sized_places as SP
from meshpipeline.engines.snappy.finalize import finalize  # noqa: F401  (engine-adapter seam)
from meshpipeline.engines.snappy.foam_exec import (  # noqa: F401
    _DEFAULT_BASHRC,
    check_mesh,
    scan_case_dicts,
)

# The native phase. Authoring decides what to mesh; `native` runs the mesher and reports
# facts. Re-exported names below are the engine's runtime surface, resolved through the
# bundle adapter.
from meshpipeline.engines.snappy.native import (  # noqa: F401
    _run_snappy_local,
    run_snappy,
)
from meshpipeline.engines.snappy.solvability import check_solvability  # noqa: F401  (engine-adapter seam)

# The snappyHexMesh mechanics this engine shares with snappy_multiregion. Both are CALLED
# here, by the case renderers.
from meshpipeline.engines.snappy_hexmesh import (  # noqa: F401
    _write_case_skeleton,
    off_grid_point,
)
from meshpipeline.engines.wake_region import WakeRequest, plan_wake, wake_of
from meshpipeline.render.review_artifacts import (  # noqa: F401
    build_review_msh,
)

logger = logging.getLogger(__name__)


def _finite_number(v: object) -> float | None:
    """A finite float from a number or a clean numeric string, else None. A bool is not one."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        try:
            f = float(v.strip())
        except ValueError:
            return None
    else:
        return None
    return f if math.isfinite(f) else None


def plan_int(strategy: object, key: str, default: int) -> int:
    """`strategy[key]` as a whole number, or `default` when it is missing or not a usable number.
    A list (a [min, max] level pair) reads its last entry. Never raises."""
    v = strategy.get(key) if isinstance(strategy, dict) else None
    if isinstance(v, (list, tuple)):
        v = v[-1] if v else None
    f = _finite_number(v)
    return int(round(f)) if f is not None else int(default)


def plan_float(strategy: object, key: str, default: float) -> float:
    """`strategy[key]` as a finite float, or `default`. Never raises."""
    v = strategy.get(key) if isinstance(strategy, dict) else None
    f = _finite_number(v)
    return f if f is not None else float(default)


#: THE INTERNAL CASE'S OWN SIZES when nothing is set (PLAN-cfd-new1, the snappy internal route since 2026-10): the
#: wall cell is the inlet bore's hydraulic diameter over 24, written as surface level 2 on a background cell four wall
#: cells wide; 3 layers, the last 0.3 of the wall cell (relative sizes), growing 1.2
INTERNAL_CELLS_ACROSS, INTERNAL_SURFACE_LEVEL, INTERNAL_LAYERS, INTERNAL_LAST_LAYER_REL = 24, 2, 3, 0.3
INTERNAL_EXPANSION = 1.2

#: The wake's refinement boxes are named <_WAKE_BOX><tier> in the dictionary's geometry.
_WAKE_BOX = "wakeTier"
#: PLAN-cfd-7: the refinement box round the body (engines/wake_region.plan_near_body)
_NEAR_BOX = "nearBody"
#: The workspace record of the wake a pass authored (read into the manifest by finalize).
WAKE_FACT = "wake_refinement.json"

_HDR = ("FoamFile{{ version 2.0; format ascii; class {cls}; object {obj}; }}\n")


# #
# case skeleton  (boilerplate snappy needs; the AI never authors these)
# #
#: two faces of the part whose directions differ by more than this meet in a sharp edge: the snapping follows it, and
#: the wall is cut across it where it is not told of it
SHARP_EDGE_DEG = 30.0


def _feature_extract_dict(surf_files: list[str]) -> str:
    """The edges each surface gives the snapping. OpenFOAM's includedAngle is the angle BETWEEN two faces, so a flat wall
    is 180 and a square corner 90: written as the angle the faces turn by (30), it marked no corner of any part."""
    return _HDR.format(cls="dictionary", obj="surfaceFeatureExtractDict") + "".join(
        f"{f}\n{{ extractionMethod extractFromSurface;\n"
        f"  extractFromSurfaceCoeffs {{ includedAngle {180.0 - SHARP_EDGE_DEG:g}; }}\n"
        "  writeObj yes; }\n" for f in surf_files)


#: meshQualityControls minVol as OpenFOAM's tutorials set it - an ABSOLUTE volume, m^3.
MIN_VOL_HISTORICAL = 1e-13
#: How far under the thinnest legitimate layer cell's face pyramid minVol sits: far enough that no
#: real cell trips it, while an inverted (negative) or collapsed one still does.
MIN_VOL_MARGIN = 1e-3


#: addLayersControls layerTerminationAngle: -180 asks snappyHexMesh to TRY every point and let its
#: own mesh-quality checks decide. Left unset it defaults to half the featureAngle (65 degrees
#: here), and before the first layer iteration snappy then stops extrusion at every point where a
#: partly extruded face meets its neighbour at under 65 degrees - 27 170 points on a Camaro, 27 258
#: on the Supra, 10 240 on an F1 front wing. Those points never reach a quality check, so their
#: layers are lost whether or not the cells would have been good. Measured on the jobs' own snapped
#: meshes (production image): Camaro 2.32 -> 2.44 mean layers of 3, F1 wing 2.36 -> 2.53, Supra
#: 1.83 -> 1.91, with the same maximum non-orthogonality and skewness.
LAYER_TERMINATION_ANGLE = -180
#: the internal-skewness bar of every snappyHexMeshDict this runner writes (meshQualityControls and its relaxed set);
#: engineer/routes/foam_cfd tells Opus a skewness ask at or over it is held by these controls
MAX_INTERNAL_SKEWNESS = 4


def balanced_quality() -> tuple[str, int, int, float, str]:
    """The "balanced" quality bars, split by STAGE: (minTetQuality, relaxed maxNonOrtho,
    nRelaxedIter, maxThicknessToMedialRatio, the extra relaxed entry).

    snappyHexMesh reads one meshQualityControls for castellation, snap and layers, and a
    `relaxed` sub-set the layer stage switches to after nRelaxedIter iterations - the snap never
    uses it. "balanced" used to switch the tet check off everywhere (minTetQuality -1e30) to keep
    layers. That also let the SNAP leave a cell or two turned inside out on a full-size car: the
    Camaro (job 406c002b, and every replay of it in the lab on the production image) came out of
    each pass with 1-2 wrongly oriented wall faces, checkMesh called the mesh invalid, and three
    rounds of cutting layers - whole thin-feature classes, then the spots themselves - never
    removed them, because no layer made them. A pass with the tet check on throughout was valid,
    but its layers fell to 1.92 of 3.

    So the bars are split: the snap keeps the tet check (1e-13, the "strict" value), and the layer
    stage uses the relaxed set from its first iteration (nRelaxedIter 0) with the tet check off
    there only. Measured (production image, product path): Camaro valid on the first pass, 2.39 of
    3 layers (was invalid three times); F1 wing 2.53 (2.52 with the old bars), skewed faces 34 -> 27.

    THE LAYER STAGE'S NON-ORTHOGONALITY IS THE LIMIT THE MESH IS HELD TO (LAYER_MAX_NON_ORTHO). The
    snap keeps 65; the layer stage used 65 too, stricter than the 70 the verdict holds a snappy mesh
    to (engines/verdict_limits, VER-2). The Camaro on shared dev (2 Nov): 88% of its layer cells were
    in place after the first layer iteration, and the 65 bar took back 4,726 faces' worth at the
    car's concave corners - wheel rims, the grille - ending at 79.7% coverage, under the 80% limit,
    on a mesh whose cells passed every other limit. The layer bar is checked on the layer cells as
    they are added, and the finished mesh reads a little past it (65 delivered 66.35 on the product
    path; 70 delivered 70.11, past the limit) - so the bar sits LAYER_NON_ORTHO_MARGIN under the
    limit. Layer-only replays on the job's snapped mesh: 65 -> 79.72%, 67 -> 80.96%, 68 -> 81.48%,
    70 -> 82.29% of the layer cells."""
    return "1e-13", LAYER_MAX_NON_ORTHO, 0, 0.5, " minTetQuality -1e30;"


#: The "balanced" layer stage's maxNonOrtho: the production limit the verdict holds a snappy mesh to
#: (engines/verdict_limits PRODUCTION_LIMITS, max_non_ortho <= 70) less LAYER_NON_ORTHO_MARGIN - not
#: the snap's stricter 65, which only throws away layers the delivery would have kept, and not the
#: limit itself, which the finished mesh reads just past.
LAYER_NON_ORTHO_MARGIN = 2
LAYER_MAX_NON_ORTHO = int(_NON_ORTHO_BAR) - LAYER_NON_ORTHO_MARGIN     # VER-2's one bar (contracts/quality_limits)


def layer_min_vol(finest_cell_m: float, *, n_layers: int, min_thickness_rel: float) -> float:
    """meshQualityControls minVol for a mesh whose finest wall cell is finest_cell_m.

    minVol is the one quality bar snappyHexMesh reads in absolute units: a face whose pyramid to
    a cell centre holds less than minVol cubic metres is "illegal" and its prism layers are
    taken back. The tutorials' 1e-13 suits metre-scale cells. A wall cell of 0.2 mm with five
    layers has layer cells of a few 1e-13 m^3 - every one of them illegal: the SAE notchback lost
    182 357 faces' worth of layers in the first check (52 % coverage on a smooth car body), the
    128 mm Supra 2.2 million (15 %), with no other bar breached. So the bar is set from the mesh's
    own scale: MIN_VOL_MARGIN of the face pyramid of the thinnest layer cell snappy may keep (the
    stack thinned to minThickness, split across the layers, on the finest cell), never above the
    historical 1e-13 - a body whose cells are big enough for it keeps exactly that."""
    h = float(finest_cell_m)
    if not (math.isfinite(h) and h > 0.0):
        return MIN_VOL_HISTORICAL
    if int(n_layers) <= 0:
        # no layers: the thinnest legitimate cell is the finest wall cell itself, so the bar sits
        # under that and no lower - castellation and snapping keep their full positive-volume check
        thinnest = 0.5 * h
    else:
        thinnest = max(float(min_thickness_rel), 1e-3) * h / int(n_layers) * 0.5
    pyramid = h * h * thinnest / 6.0
    return max(1e-30, min(MIN_VOL_HISTORICAL, MIN_VOL_MARGIN * pyramid))


def set_layer_heights(text: str, *, n_layers: int, growth: float, wall_cell_m: float, first_m: float | None = None,
                      stack_m: float | None = None) -> str:
    """The case's layers at a height asked in metres, the same on every wall cell: the whole stack (`stack_m`), else the
    first layer (`first_m`), growing by `growth` (addLayersControls relativeSizes false). With neither, the text as it
    is: our own stack, a share of each cell. The bars written in absolute terms go under the thinnest layer this makes
    (engines/cfd_requirements CFDREQ-9 has the measurements), or snappyHexMesh takes thin layers back as bad cells."""
    n, g = int(n_layers), max(float(growth), 1.0)
    if n <= 0 or not (first_m or stack_m):
        return text
    from meshpipeline.engines.cfd_requirements import FLAT_CELL_DETERMINANT, LAYER_DETERMINANT_FLOOR
    first = float(stack_m) / sum(g ** k for k in range(n)) if stack_m else float(first_m or 0.0)
    height = f"thickness {float(stack_m):.6g};" if stack_m else f"firstLayerThickness {first:.6g};"
    head, mark, rest = text.partition("addLayersControls")
    rest = rest.replace("relativeSizes true;", "relativeSizes false;", 1)
    rest = re.sub(r"\bfinalLayerThickness\s+[-+0-9.eE]+\s*;", height, rest, count=1)
    rest = re.sub(r"\bminThickness\s+[-+0-9.eE]+\s*;", f"minThickness {0.1 * first:.6g};", rest, count=1)
    pyramid = float(wall_cell_m) ** 2 * 0.5 * 0.1 * first / 6.0
    rest = re.sub(r"\bminVol\s+([-+0-9.eE]+)\s*;",
                  lambda m: f"minVol {max(1e-30, min(float(m[1]), MIN_VOL_MARGIN * pyramid)):.3g};", rest, count=1)
    flat = FLAT_CELL_DETERMINANT * (first / (2.0 * float(wall_cell_m))) ** 2       # what the flattest layer cell reads
    ours = re.search(r"\bminDeterminant\s+([-+0-9.eE]+)\s*;", rest)
    if ours and flat < 2.0 * float(ours[1]):
        want = max(LAYER_DETERMINANT_FLOOR, min(float(ours[1]), 0.5 * flat))
        rest = re.sub(r"\brelaxed\s*\{", f"relaxed {{ minDeterminant {want:.3g};", rest, count=1)
    return head + mark + rest


# #
# surface prep  (snappy variant - triSurface + skeleton; AI writes the dicts)
# #
def prepare_surface(workspace, *, geometry_file: str,
                    domain_min=None, domain_max=None, wall_patch: str = "body",
                    farfield_patch: str = "farfield",
                    mirror_y_half: bool = False, reference_length_m: float | None = None,
                    region_labeler=None, body_walls: list | None = None,
                    symmetry_faces: list | None = None,
                    bashrc: str = _DEFAULT_BASHRC) -> dict:
    ws = Path(workspace)
    body_stl = ws / geometry_file
    if body_stl.suffix.lower() != ".stl":
        raise ValueError(f"input must be a surface STL, got '{body_stl.suffix}' "
                         f"(export STL from CAD upstream - OpenFOAM has no CAD import)")
    # REGIONS the input already distinguishes. read_stl_triangles returns every triangle with the
    # solid boundaries dissolved, which is the right read for a body meshed as one wall and the
    # wrong one for a surface whose parts are named: the names are gone before snappyHexMesh, which
    # can carry them, is ever asked. Read solids first; the DECLARATION decides what they become
    # (declared_boundary.stage_regions): one declared body wall makes them one wall under its
    # name, several keep each part under the declared wall it matches. Writing the file's own
    # spellings instead produced patches no approved name matched, and a full run that ended on
    # "zero faces".
    from meshpipeline.engines.declared_boundary import stage_regions
    solids = {n: drop_degenerate(v) for n, v in read_stl_solids(body_stl).items()}
    regions = {n: v for n, v in solids.items() if v} if len(solids) > 1 else {}
    regions = stage_regions(regions, list(body_walls) if body_walls else [wall_patch])
    body = drop_degenerate(read_stl_triangles(body_stl))
    if mirror_y_half:
        body = body + mirror_y(body)
        regions = {n: v + mirror_y(v) for n, v in regions.items()}
    # SYNTHETIC CLASS REGIONS (thin-feature layer policy). Only a MONOLITHIC wall may be split:
    # named CAD solids are the user's own patches and keep their names untouched. The labeller
    # returns one region name per triangle; the class that keeps the declared wall name is what
    # keeps the patch contract satisfied. A labeller that yields a single group changes nothing.
    if region_labeler is not None and not regions:
        _labels = region_labeler(body)
        _groups: dict[str, list] = {}
        for _lab, _tri in zip(_labels, body):
            _groups.setdefault(str(_lab), []).append(_tri)
        if len(_groups) > 1:
            _wall_key = re.sub(r"[^A-Za-z0-9_]", "_", wall_patch) or "body"
            _order = ([_wall_key] if _wall_key in _groups else []) \
                + sorted(k for k in _groups if k != _wall_key)
            regions = {k: _groups[k] for k in _order}
    bb_min = [min(v[i] for t in body for v in t) for i in range(3)]
    bb_max = [max(v[i] for t in body for v in t) for i in range(3)]

    surf_name = re.sub(r"[^A-Za-z0-9_]", "_", wall_patch) or "body"
    surf_file = f"{surf_name}.stl"
    tri = ws / "constant" / "triSurface"
    tri.mkdir(parents=True, exist_ok=True)
    with (tri / surf_file).open("w") as fh:
        if regions:
            # ONE file, several named solids: the form snappyHexMesh reads region-wise. Written in
            # the source's own order so the patches come back in the order the CAD declared them,
            # each under the name stage_regions settled (already mesh-safe).
            for name, tris in regions.items():
                _write_solid(fh, name, tris)
        else:
            _write_solid(fh, surf_name, body)

    _write_case_skeleton(ws)
    (ws / "system" / "surfaceFeatureExtractDict").write_text(
        _feature_extract_dict([surf_file]))

    if domain_min is not None and domain_max is not None:
        # Parity with cfMesh's geom_box.json so the A1 domain-extent gate measures the
        # box the Builder REQUESTED, not snappy's refined mesh bounds.
        # The ruler travels WITH the box it sized. The margins are in body-lengths, but the
        # user's request is in THEIR unit (a chord, a MAC); judging the one with the other
        # rejected a correct CRM domain twice - "requested 20c, mesh has 3.2c" where 3.2
        # body-lengths WAS 20 MAC. Null means the user quoted no reference, and the gate falls
        # back to the body length - the old behaviour exactly.
        # The symmetry planes travel with the box too (symmetry_box_faces): the extent gate reads
        # them to know which faces lie on the body by design and owe no margin.
        (ws / "geom_box.json").write_text(json.dumps({
            "domain_min": [float(v) for v in domain_min],
            "domain_max": [float(v) for v in domain_max],
            "reference_length_m": (float(reference_length_m)
                                   if reference_length_m else None),
            "symmetry_faces": list(symmetry_faces or []),
        }))

    return {"surface_file": f"constant/triSurface/{surf_file}",
            "surface_name": surf_name, "feature_file": f"{surf_name}.eMesh",
            "surface_regions": list(regions),
            "body_bbox": [bb_min, bb_max]}


# #
def surface_capture_reference(workspace, patch_types: dict | None = None):
    ws = Path(workspace)
    # the BODY's wall: the ground plane is a flat box face, and measuring it against the CAD
    # would report the floor's distance from the car as the car's surface error
    wall = next((n for n, t in (patch_types or {}).items()
                 if t == "wall" and not is_ground(n, t)), None)
    if not wall:
        return None
    from meshpipeline.engines.surface_deliverable import _patch_files
    made = next((f for f in _patch_files(ws) if f.stem == wall), None)
    from meshpipeline.cad.staged_surface import drawn
    return (made, ref) if made and (ref := drawn(ws)).exists() else None


# DECLARED reviewer-surface hooks (consumed by the shared finalize instead of engine-name
# branches): snappy stages the BODY as a named triSurface (constant/triSurface/<wall>.stl) -
# internal flow has several (wall/inlet/outlet), external one - while the far-field / symmetry
# patches live only in the blockMesh boundary, not the triSurface.
review_surface_is_body_only = True   # → finalize also declares the mesh's blockMesh patches


def review_geometry_stls(workspace, internal_flow: bool = False) -> list:
    ws = Path(workspace)
    from meshpipeline.engines.case_contract import patch_surface_files
    named = patch_surface_files(ws)
    tri = [f for f in sorted((ws / "constant" / "triSurface").glob("*.stl")) if not named or f.name in named]
    if internal_flow:
        return tri
    return [tri[0]] if tri else [ws / "geom.stl"]


# #
# run the snappy sequence  (dispatched to Cloud Run - no local fallback)
# #


# #
# deterministic dict RENDERER
# #
# The builder picks STRATEGY (domain size, layer count, optional level tweaks); this writes
# VALID, budget-clamped, leak-resistant blockMeshDict + snappyHexMeshDict. The model never
# hand-writes snappy syntax - which was the failure mode (broken braces, level-11 explosions,
# locationInMesh inside the body). It therefore CANNOT emit a malformed dict, exceed the cell
# budget, or mis-place the carve point. All sizing derives from the measured geometry, so this
# generalises across parts with no per-geometry constants.
# The six hex faces of the blockMesh box, keyed by (axis, side) - the vertex ordering matches
# the V[] list built in render_snappy_case. One of these becomes the symmetryPlane for a
# half-model, and the z-min one the ground wall under a body on the ground; the rest stay
# farfield.
_BOX_FACES: dict[tuple[int, str], str] = {
    (0, "min"): "(0 4 7 3)", (0, "max"): "(1 2 6 5)",   # x-min / x-max
    (1, "min"): "(0 1 5 4)", (1, "max"): "(2 3 7 6)",   # y-min / y-max
    (2, "min"): "(0 3 2 1)", (2, "max"): "(4 5 6 7)",   # z-min / z-max
}
_ALL_BOX_FACES = ["(0 3 2 1)", "(4 5 6 7)", "(0 1 5 4)", "(2 3 7 6)", "(1 2 6 5)", "(0 4 7 3)"]


def detect_symmetry_plane(analysis: dict, sym_name: str, *, tol_frac: float = 0.005,
                          min_cap_frac: float = 0.005,
                          flow_axis: str | None = None) -> dict | None:
    if not sym_name:
        return None
    bmin, bmax = analysis["bbox_min"], analysis["bbox_max"]
    tol = tol_frac * (float(analysis["L"]) or 1.0)
    caps = analysis.get("axis_caps")
    # A bounding box that merely TOUCHES zero is not a cut plane. A NACA 0012 sitting at
    # x = 0.0011 with L = 2 passes abs(lo) < tol on the X axis and was declared a half-model cut
    # on its own leading edge - which clamped the domain to x >= 0 and left the case with no
    # upstream far field at all. The mesh came out geometrically clean and aerodynamically
    # useless. A real cut face is FLAT and carries area, so require the end cap to exist.
    def _has_cap(ax: int, side: str) -> bool:
        if not caps:
            return True                    # no measurement available - preserve prior behaviour
        return float(caps[ax].get(side, 0.0)) >= min_cap_frac

    # A half model is cut ALONG the flow, never across it: the declared flow axis is not a
    # candidate. A car whose flat rear base sits on x = 0 would otherwise be "cut" on its own
    # base - found first, because x is tried first - and meshed with no wake.
    _fa = str(flow_axis or "").strip().lower()[-1:]
    skip = {"x": 0, "y": 1, "z": 2}.get(_fa)
    for ax in range(3):
        if ax == skip:
            continue
        lo, hi = float(bmin[ax]), float(bmax[ax])
        # The plane is laid ON the cut face - the flat cap at the bounding-box plane - not at an
        # idealised 0: a cut a hair off zero (tessellation, a CAD export) is then neither clipped
        # by the box nor separated from its plane by a sliver of fluid.
        if abs(lo) < tol < hi and _has_cap(ax, "min"):    # sits on the plane at 0, extends positive
            return {"axis": ax, "pos": lo, "side": "min", "name": sym_name}
        if abs(hi) < tol and lo < -tol and _has_cap(ax, "max"):  # on the plane at 0, extends negative
            return {"axis": ax, "pos": hi, "side": "max", "name": sym_name}
    return None                            # straddles the centreline - no half-model plane


def detect_slab_symmetry(analysis: dict, lo_name: str, hi_name: str, *,
                         min_cap_frac: float = 0.002) -> dict | None:
    """The 2.5D case: an extruded section with a symmetry patch on EACH spanwise end.

    detect_symmetry_plane above answers a different question - "is this half a body, cut on a
    plane?" - and can only ever name ONE face. A wing section swept along its span is not a half
    model: it is a whole body whose two end caps are both symmetry boundaries. Asking for that
    used to silently produce a mesh with the second patch empty, which the manifest contract
    then rejected after the mesh had already been paid for.

    The signal is the flat end caps measured in analysis["axis_caps"]: an extrusion has real
    surface area lying ON both bbox planes of its sweep axis, normals along that axis. A curved
    closed body has neither cap, and a half-model has exactly one - so requiring BOTH separates
    this case from the one above without guessing from the bounding box.
    """
    caps = analysis.get("axis_caps")
    if not caps or not lo_name or not hi_name:
        return None
    best, best_score = None, 0.0
    for ax in range(3):
        lo_f, hi_f = float(caps[ax].get("min", 0.0)), float(caps[ax].get("max", 0.0))
        # Weight by how EQUAL the two caps are. A swept section ends in two identical faces;
        # anything else that happens to present flat area at both bbox planes does not, so this
        # separates the real sweep axis from a coincidence without needing a second measurement.
        balance = 1.0 - abs(lo_f - hi_f) / max(lo_f, hi_f, 1e-30)
        score = min(lo_f, hi_f) * balance
        if lo_f >= min_cap_frac and hi_f >= min_cap_frac and score > best_score:
            best, best_score = ax, score
    if best is None:
        return None
    return {"slab": True, "axis": best,
            "pos_lo": float(analysis["bbox_min"][best]),
            "pos_hi": float(analysis["bbox_max"][best]),
            "lo_name": lo_name, "hi_name": hi_name,
            "cap_frac": best_score}


def symmetry_box_faces(symmetry: dict | None) -> list[dict]:
    """The box faces a detected symmetry claims, as [{patch, axis, side}] - the engine-neutral
    record the extent gate reads (before meshing) and the manifest carries (after): ONE face for
    a half model, the cut; BOTH ends of the sweep axis for a slab. These faces lie on the body by
    design, so no far-field margin is owed on them."""
    if not symmetry:
        return []
    ax = "xyz"[int(symmetry["axis"])]
    if symmetry.get("slab"):
        return [{"patch": str(symmetry["lo_name"]), "axis": ax, "side": "min"},
                {"patch": str(symmetry["hi_name"]), "axis": ax, "side": "max"}]
    return [{"patch": str(symmetry["name"]), "axis": ax, "side": str(symmetry["side"])}]


def _lay_floor(dmin: list, bmin, contact: GroundContact | None = None, *,
               dmax: list | None = None, bmax=None, floor: tuple[int, str]) -> None:
    """A body ON THE GROUND stands on the box's floor: the z-min face moves up to the body's
    lowest point, with no gap under it. A clearance would leave a sliver of fluid under the body
    that no mesher resolves; the other margins are untouched.

    Where the floor sits is the contact's call (engines/ground_contact.py). A body resting on a
    flat face keeps the floor at its lowest point, the way the OpenFOAM windAroundBuildings case
    stands its buildings on the ground. A body that meets the floor at points or along lines -
    wheels, a rounded nose - has the floor raised a measured few millimetres into it, so the
    contact is a small flat patch instead of a wedge of fluid that closes to nothing. Without a
    measured contact the floor goes at the lowest point, as it always has.

    The floor is the box face under the body for the up axis the user confirmed (INS-9,
    ground_plane.floor_of): z-min on a +z-up file, y-min on +y up, y-max on -y up. The contact
    is measured in that up frame, so its heights read along the up axis."""
    ax, side = int(floor[0]), floor[1]
    if side == "min":
        dmin[ax] = float(contact.floor_z) if contact is not None else float(bmin[ax])
    else:
        if dmax is None or bmax is None:
            raise ValueError("a floor on the max side of the box needs the box's max")
        dmax[ax] = -float(contact.floor_z) if contact is not None else float(bmax[ax])


def fit_box(dmin: list, dmax: list, bbox_min, *, ground: bool, contact: GroundContact | None = None,
            symmetry: dict | None = None, bbox_max=None, floor: tuple[int, str] | None = None) -> None:
    """The far-field box given to configure_mesh, fitted to the body in place: a grounded body stands on its floor
    (_lay_floor), a symmetry plane is the face on the cut, and a slab's two planes are its two end caps."""
    if ground:
        if floor is None:
            raise UpNotSet("the body stands on the ground, but which way is up is not set")
        _lay_floor(dmin, bbox_min, contact, dmax=dmax, bmax=bbox_max, floor=floor)
    if symmetry and symmetry.get("slab"):
        ax = int(symmetry["axis"])
        dmin[ax], dmax[ax] = symmetry["pos_lo"], symmetry["pos_hi"]
    elif symmetry:
        ax = int(symmetry["axis"])
        if symmetry["side"] == "min":
            dmin[ax] = symmetry["pos"]
        else:
            dmax[ax] = symmetry["pos"]


#: The feature-edge file the renderer writes for the line where a raised floor cuts the body.
#: The hyphen keeps it apart from every surfaceFeatureExtract output, whose names are the wall
#: patch's, which never carry one.
CONTACT_LINE_FILE = "ground-contact.eMesh"


def _contact_line_emesh(contact: GroundContact, floor: tuple[int, str]) -> str:
    """The contact line as an OpenFOAM featureEdgeMesh: the points (measured in the up frame, written in the file's own),
    then the edges joining them - the same form surfaceFeatureExtract writes, so snappyHexMesh reads it as a feature file."""
    pts = "".join(f"({x:.9g} {y:.9g} {z:.9g})\n" for x, y, z in from_up_frame(contact.line_points, floor))
    edges = "".join(f"({a} {b})\n" for a, b in contact.line_edges)
    return (_HDR.format(cls="featureEdgeMesh", obj=CONTACT_LINE_FILE)
            + f"{len(contact.line_points)}\n(\n{pts})\n{len(contact.line_edges)}\n(\n{edges})\n")


#: The background box's budget: total cells before refinement, and a per-axis sanity bound.
BG_CELL_BUDGET = 600_000
BG_MAX_DIV = 256
#: blockMesh sanity minimum per axis. A thin slab's span axis sits on it, finer than the rest.
BG_MIN_DIV = 12


def background_grid(ext, base: float, *, budget: int = BG_CELL_BUDGET,
                    max_div: int = BG_MAX_DIV, min_div: int = BG_MIN_DIV) -> tuple[list[int], int]:
    """Divisions of the background box, with CUBIC cells, and how many doublings that took.

    The cell starts at the recommender's base cell and doubles until the whole box fits the
    budget; every axis gets the same cell. Returns (divisions, k): the cell is base * 2**k on
    every axis (to the rounding of a whole number of cells, or finer on an axis held at
    min_div), and k is the number of levels the surface must be bumped by to keep the wall cell
    the recommender intended.

    Cubic matters for the wall. The old fit trimmed the LONGEST axis until the box fitted, which
    walks every far-field box towards the same count on each axis: a 2 x 5 x 1.5 m car box came
    out 82 x 82 x 82, cells 3.3 times longer along the flow than up, every refinement level
    copying that shape down to the body (job 9548829e). snappyHexMesh sizes a cell, a layer and
    its warped-face test from ONE edge length per level - the shortest - so on such cells the
    relative layer stack is sized for the short edge, the long faces read as warped and lose their
    layers, and snapped cells cut across their long edge come out highly non-orthogonal."""
    base = float(base)
    if not (math.isfinite(base) and base > 0.0):
        raise ValueError(f"background_grid needs a positive base cell, got {base!r}")
    e = [max(float(v), 0.0) for v in ext]
    div = [min_div] * 3
    for k in range(64):
        h = base * (2.0 ** k)
        div = [max(int(min_div), int(round(v / h))) for v in e]
        if (max(div) <= max_div and div[0] * div[1] * div[2] <= budget) or \
                all(d <= min_div for d in div):
            return div, k
    return div, 63


#: The castellated mesh of an external body, per unit of what drives it, fitted on eight finished
#: lab runs on main (castellated cells built / estimated, millions: SAE notchback 1.19 / 1.34,
#: Windsor 1.12 / 1.42, Ahmed 1.01 / 1.45, ONERA M6 0.89 / 1.14, bluff cylinder 0.77 / 1.04,
#: Toyota Supra 2.43 / 2.30, F1 front wing 1.12 / 0.70, CRM high-lift 0.93 / 0.65 - within about
#: 45 %, high on smooth bulky bodies and low on many-element ones): the surface and feature
#: refinement leave about this many surface-level cells per surface-level cell of wall area ...
CAST_SURFACE_CELLS = 5.5
#: ... and the two distance bands come out about this many times the cells of their own volume
#: on one side of the wall.
CAST_BAND_GRADING = 2.0


def castellated_estimate(*, area: float | None, divisions, base_cell: float, surface_level: int,
                         near: tuple[float, int], far: tuple[float, int], face_factor: float = 1.0) -> float | None:
    """The cells snappyHexMesh's castellation reaches for an external body before any extra
    region (the count maxGlobalCells is checked against): the background, the wall's surface
    refinement and its two distance bands. None when the wall area is unknown.
    CFDREQ-51: `face_factor` - how many times area / wall cell^2 the wall's faces come to (the feature band's price,
    RUN-12, or a stopped pass's measure, RUN-8) - scales the surface refinement too: the lab's no-band snappy meshes
    built 1.0-2.1 times the priced faces and 0.6-1.5 times the castellated cells estimated without it."""
    try:
        a = float(area)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(a) and a > 0.0 and base_cell > 0.0):
        return None
    (d0, l0), (d1, l1) = near, far
    h_s = base_cell / 2.0 ** int(surface_level)
    h_0 = base_cell / 2.0 ** int(l0)
    h_1 = base_cell / 2.0 ** int(l1)
    background = float(math.prod(int(v) for v in divisions))
    surface = CAST_SURFACE_CELLS * max(1.0, float(face_factor or 1.0)) * a / h_s ** 2
    bands = a * (float(d0) / h_0 ** 3 + max(0.0, float(d1) - float(d0)) / h_1 ** 3)
    return background + surface + CAST_BAND_GRADING * bands


#: THE LAYER CELLS a budget must leave room for. maxGlobalCells bounds the CASTELLATED mesh only;
#: the layer stage then adds about one cell per wall face per layer. On a bulky body that is a third
#: on top (final/castellated 1.32 at the median of 70 lab runs); on a large thin plate, whose
#: castellated mesh is mostly wall cells, it is many times over (propeller rig A2: 2.0M castellated,
#: 2.2M wall faces, 5 layers -> 13.0M). So the final count is estimated as the castellated count
#: times (1 + layers x the share of it that touches the wall), the share read from the plan's own
#: numbers: wall faces about area / wall cell^2, against castellated_estimate.
def final_estimate(*, castellated: float | None, budget: int, area: float | None, wall_cell: float,
                   n_layers: int, face_factor: float = 1.0) -> float | None:
    """The cells the finished mesh comes to: the castellated mesh (castellated_estimate, held to
    the budget snappyHexMesh stops refining at) and its layers. None when it cannot be estimated.
    `face_factor`: how many times area / wall cell^2 the wall's faces really are (the feature band's
    price, engines/snappy/wall_price); 1 when the plan prices the wall at area / wall cell^2 alone."""
    try:
        a = float(area)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if castellated is None or castellated <= 0 or not (a > 0.0) or wall_cell <= 0.0:
        return None
    built = min(float(castellated), float(budget))
    wall_share = min(1.0, max(1.0, float(face_factor or 1.0)) * (a / wall_cell ** 2) / float(castellated))
    return built * (1.0 + max(0, int(n_layers)) * wall_share)


#: snappyHexMesh's buffer of cells of each level between two levels (the dicts' nCellsBetweenLevels): the width
#: of the feature band the wall's faces are priced with (engines/snappy/wall_price, RUN-12).
NCELLS_BETWEEN_LEVELS = 3


#: The castellation budget is never cut under this share of the plan's: snappyHexMesh stops refining
#: at maxGlobalCells, and a budget cut far enough stops it before the surface reaches the level that
#: seals the body (lab, 25 Oct: A1/A2 cut to ~0.1M castellated cells came back with no body faces).
CASTELLATION_FLOOR_SHARE = 0.25


def castellation_budget(budget: int, final: float | None, *, margin: float,
                        floor: int = 200_000) -> int:
    """maxGlobalCells for a plan whose finished mesh is estimated at `final`: the plan's budget, or
    - when the estimate passes `margin` times it - the budget cut so the castellated mesh AND its
    layers land inside it, never under CASTELLATION_FLOOR_SHARE of the plan (nor `floor`)."""
    if final is None or final <= margin * float(budget):
        return int(budget)
    least = max(int(floor), int(CASTELLATION_FLOOR_SHARE * float(budget)))
    return max(least, int(float(budget) * float(budget) / float(final)))


def planned_cells_on_record(workspace) -> int | None:
    """EngineSpec.planned_cells_on_record for snappyHexMesh: the cells the case written in
    `workspace` was planned at, from the record render_snappy_case wrote beside it
    (size_brake.PLAN_CELLS_FILE, `plan_cells` - the finished mesh's cells, layers and the gap
    boxes included). None when the case carries no record: nothing is estimated from the dicts."""
    from meshpipeline.engines.size_brake import PLAN_CELLS_FILE
    try:
        rec = json.loads((Path(workspace) / PLAN_CELLS_FILE).read_text())
    except (OSError, ValueError, TypeError):
        return None
    v = rec.get("plan_cells") if isinstance(rec, dict) else None
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


#: THE EXTERNAL CASE'S OWN NUMBERS when nothing is set (external_defaults tells them to the engineer before a build):
#: 3 layers, the last 0.35 of the wall cell (relative sizes), growing 1.2, no thinner than 0.05 of it, planned for
#: 8 M cells - the wake, the near-body box, the thin parts and a body at its sealing level may raise that, within
#: what one job builds without asking (cell_need.job_limit)
EXTERNAL_LAYERS, EXTERNAL_LAST_LAYER_REL, EXTERNAL_EXPANSION = 3, 0.35, 1.2
EXTERNAL_MIN_THICKNESS_REL = 0.05
EXTERNAL_MAX_CELLS = 8_000_000
#: the strategy key that says max_cells is a count asked: the wall cell is the one that count comes to
#: (engines/snappy/count_case), and nothing raises the plan past it
COUNT_SET = "count_set"
#: the strategy key of a wall size asked (metres): the wall, its edges and the band along it are that size, and only a
#: part of the body too thin for it goes finer
WALL_SET = "wall_cell_m"
#: ... and the cell far out, the background's, asked for
FAR_SET = "far_cell"


def external_defaults() -> dict:
    """What snappyHexMesh does round a body when the engineer sets nothing, and what it adds by itself - the numbers
    render_snappy_case uses, read from it (never copied into the route)."""
    from meshpipeline.engines.cell_need import build_without_asking
    return {"sizes": ("snappyHexMesh: hexahedra cut to the wall, polyhedra where cells are cut; the wall level from "
                      "the part's own size (never coarser than the level that seals the body), a background cell "
                      "halved per level"),
            "layers": {"count": EXTERNAL_LAYERS, "growth": EXTERNAL_EXPANSION,
                       "rule": f"{EXTERNAL_LAYERS} layers growing {EXTERNAL_EXPANSION:g}, the last "
                               f"{EXTERNAL_LAST_LAYER_REL:g} of the wall cell, on the whole wall"},
            "cells": {"planned": EXTERNAL_MAX_CELLS, "most_without_asking": int(build_without_asking()),
                      "rule": f"planned for {EXTERNAL_MAX_CELLS:,} cells (maxGlobalCells) unless a count is set"},
            "added_by_the_mesher": ("a graded wake behind the body and a box round it, bands round thin parts, the "
                                    "contact line of a body on a raised floor, and room for a body at its sealing "
                                    "level: each may raise the planned cells, within the most built without asking. A "
                                    "count set makes the wall cell the one that count comes to with all of these in it, "
                                    "corrected by a first coarse cut of the cells. Each is said in the build's notes")}


def render_snappy_case(workspace, *, surface_name: str, feature_file: str, analysis: dict,
                       recommendation: dict, domain_min, domain_max,
                       strategy: dict | None = None, dimensionality: str = "3D",
                       symmetry: dict | None = None,
                       surface_regions: list | None = None,
                       ground: str | None = None, ground_face: tuple[int, str] | None = None,
                       farfield: str = "farfield",
                       wake: WakeRequest | None = None,
                       contact: GroundContact | None = None) -> dict:
    ws = Path(workspace)
    strategy = strategy or {}
    rec = recommendation
    base = rec["base_cell"]
    if (dimensionality or "3D").upper() == "2D":
        # UPSTREAM TRUTH: snappyHexMesh is a 3D mesher. The former pseudo-2D workflow
        # (thin slab + extrudeMesh collapse) was removed - real 2D Cartesian meshing is
        # cfMesh cartesian2DMesh. Admission rejects snappy+2D; this guard is the backstop.
        raise ValueError("snappyHexMesh is a 3D engine in this system - 2D was removed; "
                         "use cfmesh (cartesian2DMesh) for 2D Cartesian meshes")

    if ground and ground_face is None:
        raise UpNotSet("the body stands on the ground, but which way is up is not set")
    domain_min, domain_max = list(domain_min), list(domain_max)
    ext = [float(domain_max[i] - domain_min[i]) for i in range(3)]
    #: what the mesher decided by itself on this case, said to the engineer with the build (never silent)
    told: list[str] = []

    # coarse background grid over the WHOLE domain (snappy refines down); clamp so a large
    # far-field box never explodes the background cell count.
    #
    # The clamp used to be a flat per-axis cap of 80, which spent the budget in the wrong
    # currency. Background cells grow LINEARLY with div; the `deficit` compensation below grows
    # the refinement level, and cells grow EXPONENTIALLY with level (8x per level in 3D). On a
    # 20-chord far field the flat cap forced base_actual = 1.025 m against an intended 0.0833 m -
    # 12x coarse - which bought a 37k-cell background and paid for it with FOUR extra refinement
    # levels. That is a ~4000x multiplier on the wall shell to save 500k background cells, and it
    # OOM-killed snappy at both 8 GiB and 16 GiB.
    #
    # So budget the background directly - with CUBIC cells (background_grid): the same cell on
    # every axis, coarsened in whole doublings until the box fits the budget.
    # A count asked gives the background the share of it that the standard plan's has.
    _bg = int(BG_CELL_BUDGET * float(strategy["max_cells"]) / EXTERNAL_MAX_CELLS) if strategy.get(COUNT_SET) else BG_CELL_BUDGET
    if strategy.get(FAR_SET):
        # (asked for: held to what a machine meshes, not to our own share of it nor to our own count along a side)
        from meshpipeline.contracts.mesh_machine import ceiling_cells
        div, deficit = background_grid(ext, base, budget=ceiling_cells(), max_div=ceiling_cells())
    else:
        div, deficit = background_grid(ext, base, budget=_bg)

    # DOMAIN-DECOUPLED RESOLUTION. A refinement LEVEL is relative to the background base cell,
    # but the budget (needed so a large far-field doesn't explode the background) makes the
    # ACTUAL base cell coarser than the recommender assumed. Uncompensated, a big domain
    # silently coarsens the wall until cells are larger than the feature (the aircraft failure:
    # 0.125 m cells on a 0.05 m wing). Every level is bumped by the DEFICIT - the number of
    # whole doublings background_grid took - so the ABSOLUTE wall cell the recommender intended
    # is held regardless of domain size, on every axis alike. deficit=0 when the budget doesn't
    # bite (small domains - e.g. an airfoil - are unchanged). snappy's maxGlobalCells is the hard
    # budget backstop and the distance bands are already in absolute units, so this cannot
    # explode the count - the fine cells stay a thin shell on the wall.
    base_actual = max(ext[i] / max(div[i], 1) for i in range(3))
    _HARD_MAX_LEVEL = 10

    # levels - the surface level is FLOORED at the body-sealing level the recommender computed
    # (going coarser leaks the carve → 0 wall faces) and CEILINGed at the budget-afford level
    # (going finer explodes the count). The strategy may move WITHIN [floor, afford], never below.
    # Each level is shifted up by `deficit` to undo the clamp's coarsening (see above).
    floor = min(_HARD_MAX_LEVEL, int(rec["surface_level"][0]) + deficit)
    ceil_ = min(_HARD_MAX_LEVEL, max(floor, int(rec.get("afford_level", floor)) + deficit))
    so = strategy.get("surface_level")
    lvl = floor if not so else max(floor, min(plan_int(strategy, "surface_level", floor - deficit)
                                              + deficit, ceil_))
    smin = smax = lvl
    flevel = plan_int(strategy, "feature_level", int(rec["feature_level"]))
    flevel = min(_HARD_MAX_LEVEL, max(smax, min(flevel, int(rec["feature_level"])) + deficit))
    if strategy.get(WALL_SET):
        flevel = smax                     # (the size asked is the edges' too, as on the hex core)
    # the faces, edges and regions with a size of their own: asked for, so priced beside the body and never held back
    placed = SP.snappy(strategy.get(SP.KEY) or [], base_cell=base_actual, wall_level=smax,
                       n_layers=max(0, plan_int(strategy, "n_layers", EXTERNAL_LAYERS)), box=(domain_min, domain_max))
    bands = rec["distance_bands"]
    _wake_level = smax
    if deficit:
        logger.info("render_snappy_case: clamp deficit=%d → levels bumped (base_assumed=%.4g "
                    "base_actual=%.4g surf=%d feat=%d) to hold absolute wall resolution",
                    deficit, base, base_actual, smax, flevel)
    ang = rec["resolve_feature_angle"]
    max_cells = int(strategy.get("max_cells", EXTERNAL_MAX_CELLS))
    # a count the engineer set (COUNT_SET, engineer/routes/foam_cfd) stands: nothing below raises the plan past it
    _their_count = bool(strategy.get(COUNT_SET))

    # THE CONTACT LINE of a body the raised floor cuts (engines/ground_contact.py). The cut only
    # helps if the mesh resolves it: on the Ahmed variant a floor raised 8 mm under 9 mm wall
    # cells left ground faces skewed to 8.5 along the cut nose, and the same floor with the cells
    # on the contact line refined to the depth of the cut meshed clean. So the line where body
    # and floor meet becomes a feature edge of its own - refined until its cells are no larger
    # than the cut is deep (never below the wall level, at most two levels above it), and
    # snapped to, so the patch's rim is crisp. A seated or free body writes none of it.
    _contact_feature = ""
    _contact_file = ws / "constant" / "triSurface" / CONTACT_LINE_FILE
    if ground and ground_face and contact is not None and contact.line_edges and contact.penetration_m > 0:
        clevel = int(math.ceil(math.log2(max(base_actual / contact.penetration_m, 1.0)) - 1e-9))
        clevel = min(_HARD_MAX_LEVEL, smax + 2, max(smax, clevel))
        _contact_file.parent.mkdir(parents=True, exist_ok=True)
        _contact_file.write_text(_contact_line_emesh(contact, ground_face))
        _contact_feature = f' {{ file "{CONTACT_LINE_FILE}"; level {clevel}; }}'
        told.append(f"the line where the body meets the raised floor ({contact.penetration_m * 1e3:.3g} mm into it) "
                    f"is refined to cells of about {base_actual / 2 ** clevel * 1e3:.3g} mm and snapped to")
    elif _contact_file.exists():
        _contact_file.unlink()              # a re-plan without a cut leaves no stale line behind

    def vf(p) -> str:
        return f"({p[0]:.6g} {p[1]:.6g} {p[2]:.6g})"

    # locationInMesh - a far-field corner, GUARANTEED in the fluid (body is centred with margin).
    loc = [domain_min[i] + 0.02 * ext[i] for i in range(3)]

    V = [(domain_min[0], domain_min[1], domain_min[2]), (domain_max[0], domain_min[1], domain_min[2]),
         (domain_max[0], domain_max[1], domain_min[2]), (domain_min[0], domain_max[1], domain_min[2]),
         (domain_min[0], domain_min[1], domain_max[2]), (domain_max[0], domain_min[1], domain_max[2]),
         (domain_max[0], domain_max[1], domain_max[2]), (domain_min[0], domain_max[1], domain_max[2])]
    # THE BOX'S FACES and the patch each becomes. Every face is far field until a declaration
    # claims it: a 2.5D slab's two sweep ends (both symmetryPlanes - emitting only one left the
    # second declared patch with zero faces), a half-model's cut (one symmetryPlane), and the floor
    # under a body on the ground (a wall, under the name the user declared). Unclaimed faces stay
    # one far-field patch, in the order the all-farfield box has always listed them, under the
    # name the user DECLARED for the far field - written as `farfield` whatever they called it, a
    # far field named "far_field" or "freestream" came back with zero faces after the whole run.
    _claims: list[tuple[str, str, str]] = []
    if symmetry and symmetry.get("slab"):
        _claims += [(symmetry["lo_name"], "symmetryPlane", _BOX_FACES[(symmetry["axis"], "min")]),
                    (symmetry["hi_name"], "symmetryPlane", _BOX_FACES[(symmetry["axis"], "max")])]
    elif symmetry:
        _claims.append((symmetry["name"], "symmetryPlane",
                        _BOX_FACES[(symmetry["axis"], symmetry["side"])]))
    if ground and ground_face:
        _floor = _BOX_FACES[(int(ground_face[0]), ground_face[1])]
        if any(face == _floor for _, _, face in _claims):
            raise ValueError(f"the ground plane '{ground}' and a symmetry plane both claim the "
                             f"box's {'xyz'[int(ground_face[0])]}-{ground_face[1]} face")
        _claims.append((ground, "wall", _floor))
    _ff = "".join(f for f in _ALL_BOX_FACES if f not in {face for _, _, face in _claims})
    _boundary = ("boundary (" + " ".join(
        [f"{farfield or 'farfield'} {{ type patch; faces ({_ff}); }}"]
        + [f"{name} {{ type {kind}; faces ({face}); }}" for name, kind, face in _claims]) + ");")
    (ws / "system" / "blockMeshDict").write_text(
        _HDR.format(cls="dictionary", obj="blockMeshDict")
        + "scale 1; vertices (" + "".join(vf(p) for p in V)
        + f");\nblocks (hex (0 1 2 3 4 5 6 7) ({div[0]} {div[1]} {div[2]}) simpleGrading (1 1 1)); edges ();\n"
        + _boundary + "\nmergePatchPairs ();\n")


    # layers - survival settings baked in (nRelaxedIter + relaxed quality + tet veto off), so
    # layers don't roll back to 0% on sharp edges. The caller chooses the count, the last
    # layer's share of the wall cell and the growth (`expansion_ratio`: the engineer's growth).
    n_layers = max(0, plan_int(strategy, "n_layers", EXTERNAL_LAYERS))
    last_rel = plan_float(strategy, "last_layer_rel", EXTERNAL_LAST_LAYER_REL)
    if last_rel <= 0.0:
        last_rel = EXTERNAL_LAST_LAYER_REL
    expansion = max(1.0, plan_float(strategy, "expansion_ratio", EXTERNAL_EXPANSION))
    _min_thick = EXTERNAL_MIN_THICKNESS_REL
    (b0d, b0l), (b1d, b1l) = bands
    near_band_level = min(int(b0l) + deficit, smax + 2)   # bumped with the surface (see deficit above)
    # (snappyHexMesh takes no band finer than the one inside it, and stops before a cell is made)
    far_band_level = min(max(1, smin - 1), near_band_level)

    # quality vs coverage: "balanced" buys layer coverage with relaxed cell quality (some
    # high-skew cells); "strict" enforces a real tet quality + tighter relaxed bounds so
    # checkMesh passes (skew < MAX_INTERNAL_SKEWNESS), trading a few % coverage. Opus's quality_limits pick it
    # (engineer/routes/foam_cfd: a max_skewness at or under that bar).
    # "balanced" splits the bars by STAGE (balanced_quality): the snap keeps the tet check, the
    # layers alone get it relaxed.
    if strategy.get("quality") == "strict":
        min_tet, relaxed_no, n_relaxed, medial = "1e-13", 65, 6, 0.3
        relaxed_tet = ""
    else:
        min_tet, relaxed_no, n_relaxed, medial, relaxed_tet = balanced_quality()
    # REGION-WISE DECLARATION. Named solids in the surface become named patches: snappyHexMesh
    # emits <surface>_<region> for each, so the layer entry becomes a pattern covering them all.
    # With no regions every fragment is empty and the dict is exactly what it has always been.
    _names = [str(r) for r in (surface_regions or []) if str(r).strip()]
    _geo_regions = (" regions { " + " ".join(f"{r} {{ name {r}; }}" for r in _names) + " }"
                    if _names else "")
    _ref_regions = (" regions { "
                    + " ".join(f"{r} {{ level ({smin} {smax}); patchInfo {{ type wall; }} }}" for r in _names) + " }"
                    if _names else "")
    # ONE ENTRY PER REGION, by the patch's real name. snappyHexMesh names a region patch after the
    # region itself, not <surface>_<region>: a pattern built on the surface name matches nothing,
    # and OpenFOAM says so in the log and then adds no layers at all - a wall-resolved case would
    # come back silently without its boundary layer.
    _layers = (" ".join(f"{r} {{ nSurfaceLayers {n_layers}; }}" for r in _names)
               if _names else f"{surface_name} {{ nSurfaceLayers {n_layers}; }}")
    # addLayers reflects what is actually REQUESTED: a count of 0 must not leave the layer stage
    # running against an all-zero table.
    _any_layers = n_layers > 0
    # minVol from the mesh's own finest wall cell (layer_min_vol): the feature/near-band level
    _finest = (min(ext[i] / max(div[i], 1) for i in range(3))
               / (2 ** max(smax, flevel, near_band_level, placed.top_level)))
    _min_vol = layer_min_vol(_finest, n_layers=n_layers, min_thickness_rel=_min_thick)
    # CFDREQ-51: THE WALL'S FACES AS THE CASE WILL REFINE THEM, PRICED BEFORE ANY PLAN USES THEM - the face factor
    # (the feature band's price, RUN-12) on the castellated wall cells and the layers alike, for every estimate
    # below (the wake's, the thin parts' base, the need)
    from meshpipeline.engines.snappy import wall_price as _wp
    _face_k, _feat_len = _wp.priced_face_factor(
        ws / "constant" / "triSurface" / f"{surface_name}.stl", area=analysis.get("surface_area"),
        wall_cell=base_actual / (2 ** smax), surface_level=smax, feature_level=flevel,
        included_angle=_wp.included_angle_of(ws), n_between=NCELLS_BETWEEN_LEVELS)

    def _body_cast() -> float | None:
        return castellated_estimate(area=analysis.get("surface_area"), divisions=div, base_cell=base_actual,
                                    surface_level=smax, near=(b0d, near_band_level), far=(b1d, far_band_level),
                                    face_factor=_face_k)
    # THE WAKE (engines/wake_region.py). Graded boxes behind the body, along the flow, each one
    # level coarser and longer than the one inside it, sized on the background cell the mesher
    # really uses and held to a share of this run's cell budget. Without them the cells behind
    # the body coarsened straight back to the background a few wall cells downstream, and a
    # review that asked for a resolved wake could never be answered by a rebuild (job 679ae2a9).
    # No request (an internal case, a caller that owns no flow) authors the historical dict.
    _wake = None
    _air_cells = 0.0                     # what the wake's boxes and the one round the body hold
    _wake_raise = 0.0                    # RUN-18: the cells the near wake and the near-body box raised the budget by
    from meshpipeline.engines import cell_need as _CN
    if wake is not None:
        _wake = plan_wake(body_min=analysis["bbox_min"], body_max=analysis["bbox_max"],
                          domain_min=domain_min, domain_max=domain_max,
                          flow_axis=wake.flow_axis, base_cell=base_actual, surface_level=_wake_level,
                          budget_cells=max_cells, knobs=wake.knobs, ruler_m=wake.ruler_m,
                          grounded=bool(ground), floor=ground_face,
                          # what the body itself costs, so the wake never starves the wall's
                          # refinement of the budget snappyHexMesh stops refining at
                          body_cells=_body_cast())
        logger.info("render_snappy_case: %s", _wake.summary())
    # PLAN-cfd-7: BESIDE THE BODY, a box at 50 cells per wake length; it and a protected near wake past the wake's
    # share are paid for - the budget raised by what they cost, within one job's limit
    _near = None
    _near_geom = _near_refine = ""
    if _wake is not None and _wake.scale_m > 0:
        from meshpipeline.engines.wake_region import plan_near_body
        _near = plan_near_body(body_min=analysis["bbox_min"], body_max=analysis["bbox_max"], domain_min=domain_min,
                               domain_max=domain_max, scale_m=_wake.scale_m, base_cell=base_actual,
                               surface_level=_wake_level)
        if _near is not None:
            _near_geom = f" {_NEAR_BOX} {{ type searchableBox; min {vf(_near.box_min)}; max {vf(_near.box_max)}; }}"
            _near_refine = f" {_NEAR_BOX} {{ mode inside; levels ((1e15 {_near.level})); }}"
            logger.info("render_snappy_case: near-body box at level %d (cells %.3g mm, about %.2g M)",
                        _near.level, _near.cell_m * 1e3, _near.cells / 1e6)
            told.append(f"a box round the body is refined to cells of about {_near.cell_m * 1e3:.3g} mm "
                        f"(about {_near.cells / 1e6:.2g} M cells)")
        _air_cells = float(_wake.cells) + (float(_near.cells) if _near is not None else 0.0)
        _extra = (_wake.raised if _wake.near else 0.0) + (_near.cells if _near is not None else 0.0)
        if _extra > 0 and not _their_count:
            # RUN-18: within the size built without asking
            _lim = int(_CN.job_limit())
            _was_cells = max_cells
            max_cells = int(min(float(_lim), float(max_cells) + _extra))
            _wake_raise = float(max_cells - _was_cells)
            if max_cells > _was_cells:
                logger.info("render_snappy_case: cell budget %d -> %d for the near wake and the near-body box",
                            _was_cells, max_cells)
                told.append(f"the cell budget was raised from {_was_cells:,} to {max_cells:,} to pay for the near "
                            "wake and the box round the body")
    _wake_tiers = list(_wake.tiers) if _wake is not None else []
    _wake_geom = "".join(
        f" {_WAKE_BOX}{k} {{ type searchableBox; min {vf(t.box_min)}; max {vf(t.box_max)}; }}"
        for k, t in enumerate(_wake_tiers))
    _wake_refine = "".join(f" {_WAKE_BOX}{k} {{ mode inside; levels ((1e15 {t.level})); }}"
                           for k, t in enumerate(_wake_tiers))
    _planned_cells = max_cells          # the plan's budget before the places and the thin parts price themselves in
    if placed.cells and not _their_count:
        from meshpipeline.contracts.mesh_machine import ceiling_cells
        max_cells = int(min(float(max(max_cells, ceiling_cells())), max_cells + placed.cells))

    # CFDREQ-43/44: THE BODY'S THIN PARTS (a wing, a fin, a trailing edge) get cells of their own size, in a band round
    # their own faces - about 4 across each region's own thickness, within what one job builds (engines/thin_body)
    _thin_geom = _thin_refine = _thin_note = ""
    _thin = None
    _t_lim = 0
    _thin_full = 0.0                     # the thin parts' cells at their full rule
    from meshpipeline.engines import thin_body as _TB
    from meshpipeline.engines.workspace_facts import read_flow_topology as _flow_of
    _wall_stl = ws / "constant" / "triSurface" / f"{surface_name}.stl"
    # RUN-19: a need record left by an earlier pass never speaks for this one
    (ws / _CN.FILE).unlink(missing_ok=True)
    if (_flow_of(ws) or "external") != "internal" and _wall_stl.exists():
        # RUN-18: the thin parts grow the plan up to the engineer's count, else the size built without asking
        # (a count asked: the wall cell is the one that pays for them too, so they have the count and its band)
        _t_lim = int(max_cells * (1.0 + COUNT_BAND)) if _their_count else int(_CN.job_limit())
        _t_lay = n_layers if _any_layers else 0
        # CFDREQ-51: the base as the case will build it - the wall's faces at their priced factor, castellated
        # and layered (the lab's 12 bodies: 0.63-1.15 of what they built, was 0.70-1.57; the aircraft of 30 Nov
        # planned 1.26 M and built about 3.3 M)
        _t_base = final_estimate(
            castellated=_body_cast(),
            budget=10 ** 12, area=analysis.get("surface_area"), wall_cell=base_actual / (2 ** smax),
            n_layers=_t_lay, face_factor=_face_k) or float(_planned_cells)
        _t_used = (float(_t_base) + _air_cells + placed.cells if _their_count else
                   float(_t_base) + _wake_raise + float(max(0, max_cells - _planned_cells)))
        # RUN-18: THE FULL RULE IN THE FIRST PLAN - the thin parts get all the room the limit leaves over the base,
        # so a part that needs its thin parts at the rule gets them on attempt 1
        _thin = _TB.for_stl(_wall_stl, wall_cell=base_actual / (2 ** smax),
                            budget_cells=_TB.full_budget(_t_used, float(_t_lim)),
                            n_layers=_t_lay,
                            cost_scale=_TB.SNAPPY_BAND_SCALE,   # CFDREQ-49: snappyHexMesh's bands, as measured
                            asked=bool(strategy.get(WALL_SET)), sized=SP.faces_sized(ws, strategy.get(SP.KEY) or []), said=told)
        if _thin is not None:
            _thin_geom, _thin_refine = _TB.snappy_regions(_thin, wall_level=smax, max_level=_HARD_MAX_LEVEL,
                                                          base_cell=base_actual,
                                                          tri_dir=ws / "constant" / "triSurface" / "refine")
            _thin_full = float(_thin.full_cells)
            if _thin.kept and not _their_count:
                max_cells = int(min(float(_t_lim), float(max_cells) + _thin.cells))
            _thin_note = _thin.note(base_cells=_t_used, limit=_t_lim)
            _thin.write(ws, engine="snappy", wall_level=smax, base_cells=int(_t_used), limit=int(_t_lim))
            # RUN-18: what this part needs, said plainly; held under it, the plan's note says what is short and what a full
            # run takes
            _thin_note = (_CN.write_need(ws, base_cells=_t_used, thin=_thin, limit=_t_lim, theirs=_their_count)
                          or _thin_note)
        else:
            # RUN-19: no thin parts - the plan's need is its base, carried to the delivered record all the same
            _CN.write_need(ws, base_cells=_t_used, thin=None, limit=_t_lim, theirs=_their_count)
    if not _thin_note:
        (ws / _TB.FILE).unlink(missing_ok=True)

    # THE LAYERS COUNT TOO (final_estimate): a plan whose finished mesh, layers and all, would pass
    # the size brake's margin gets a castellation budget that leaves room for them - decided here,
    # before the mesher runs, instead of stopped by the brake after hours of it
    from meshpipeline.engines.size_brake import SIZE_BRAKE_MARGIN
    # the wall's faces as the case will refine them (RUN-12): the area at the surface level plus the feature
    # edges' band at the feature level (engines/snappy/wall_price; priced above, _face_k, CFDREQ-51)
    _cast_est = _body_cast()
    _n_lay_est = n_layers if _any_layers else 0
    _final = final_estimate(
        castellated=_cast_est,
        budget=max_cells, area=analysis.get("surface_area"), wall_cell=base_actual / (2 ** smax),
        n_layers=_n_lay_est, face_factor=_face_k)
    # THE BODY'S OWN MESH, PRICED BEFORE IT RUNS (rulebook 75). The wall sits at the coarsest level
    # that seals the body (`floor`, above) unless the plan asked finer: no budget makes it coarser. A
    # budget under what that mesh comes to with its layers only cut snappy's refinement short of
    # sealing it, and the size brake then threw the pass away and re-planned a smaller budget that
    # could not change the body either: the RM5 surge flap (8.1 M cells with its layers at the floor
    # against a 4 M plan) ran four passes of 20-107 minutes to the 4-hour cap and delivered nothing
    # (the CFD board's failure hunt, 21 Nov). So a body at its floor is planned at what it needs -
    # within one job's limit, else at the limit with its castellation kept whole (a sound mesh over
    # it is delivered as it is, LAD-cfd-4) - and the brake measures the run against that need.
    _size_note = ""
    _need = final_estimate(castellated=_cast_est, budget=10 ** 12, area=analysis.get("surface_area"),
                           wall_cell=base_actual / (2 ** smax), n_layers=_n_lay_est, face_factor=_face_k)
    _at_floor = smax <= floor
    _sized = bool(strategy.get(WALL_SET))    # (a wall size asked is built at that size, whatever it comes to)
    if _need is not None and _at_floor and _need > (1.0 if _sized else SIZE_BRAKE_MARGIN) * max_cells and not _their_count:
        from meshpipeline.contracts.mesh_machine import ceiling_cells
        _hard = int(ceiling_cells() if _sized else _CN.job_limit())     # RUN-18
        _was = max_cells
        max_cells = int(min(max(float(max_cells), _need), float(_hard)))
        _final = final_estimate(castellated=_cast_est, budget=max_cells, area=analysis.get("surface_area"),
                                wall_cell=base_actual / (2 ** smax), n_layers=_n_lay_est, face_factor=_face_k)
        _size_note = (f"the body meshed at the {'wall cells asked' if _sized else 'coarsest wall cells that seal it'} "
                      f"({base_actual / 2 ** smax * 1e3:.3g} mm) "
                      f"comes to about {_need / 1e6:.3g} M cells with its layers, more than the {_was / 1e6:.3g} M "
                      f"planned: it is meshed at that"
                      + (f" (over the {_hard / 1e6:.3g} M one job builds: delivered as it is)" if _need > _hard else ""))
        logger.warning("render_snappy_case: %s", _size_note)
    # (a count asked is met by its sizes: castellation is only stopped where it runs away from them)
    cast_cells = (int(SIZE_BRAKE_MARGIN * max_cells) if _their_count or _sized else
                  castellation_budget(max_cells, _final, margin=SIZE_BRAKE_MARGIN))
    if _size_note and _cast_est:
        # never cut short of the body's own castellated mesh: a cut stopped short of sealing it leaves
        # the run no wall at all (RM5: 211,680 cells, no wall faces)
        cast_cells = max(cast_cells, int(min(float(_cast_est), float(max_cells))))
    # the PLAN's budget, beside the case: what the size brake measures the run against
    from meshpipeline.engines.size_brake import PLAN_CELLS_FILE
    (ws / PLAN_CELLS_FILE).parent.mkdir(parents=True, exist_ok=True)
    # the PLAN's own budget - the planner's: the brake measures the pass against what was asked for
    #
    # ... PLUS WHAT THE PLAN RAISED ITSELF BY ON PURPOSE (RUN-8): the near wake, the box round the body
    # and the thin parts raise snappy's own ceiling for cells the plan asks for. Measured against the
    # planner's budget alone, the brake read that paid-for mesh as a runaway. A plan nothing raised
    # keeps exactly its old record.
    _plan_rec: dict = {"plan_cells": int(_planned_cells)}
    if max_cells > _planned_cells and not _size_note:
        _gap_cells = int(max_cells - _planned_cells)
        _plan_rec = {"plan_cells": _plan_rec["plan_cells"] + _gap_cells,
                     "planned_cells": _plan_rec["plan_cells"], "gap_cells": _gap_cells}
    if _size_note and _need:
        # the brake measures the run against what the body at its floor needs: it stops a run that
        # runs away from its own plan, never one doing what the plan priced
        _plan_rec = {**_plan_rec, "plan_cells": max(int(_plan_rec["plan_cells"]), int(_need)),
                     "body_needs": int(_need)}
    # what the plan priced the wall's layers on, so a pass the brake stops can be read against it
    try:
        _wf = float(analysis.get("surface_area") or 0.0) / (base_actual / (2 ** smax)) ** 2
    except (TypeError, ValueError, ZeroDivisionError):
        _wf = 0.0
    if _wf > 0 and _n_lay_est > 0:
        _plan_rec = {**_plan_rec, "wall_faces_est": int(_wf), "layers_est": int(_n_lay_est),
                     **({"wall_face_factor": round(_face_k, 3), "wall_faces_priced": int(_wf * _face_k),
                         "feature_length_m": round(_feat_len, 3)} if _face_k > 1.0 else {})}
    if cast_cells < max_cells and _final:
        logger.info("render_snappy_case: the finished mesh is estimated at %.3g cells with its layers, "
                    "%.1f times the %d budget - castellation budget %d", _final, _final / max_cells,
                    max_cells, cast_cells)

    _shm = (
        _HDR.format(cls="dictionary", obj="snappyHexMeshDict") + f"""
castellatedMesh true; snap true; addLayers {'true' if _any_layers else 'false'};
geometry {{ {surface_name}.stl {{ type triSurfaceMesh; name {surface_name};{_geo_regions} }}{_wake_geom}{_near_geom}{_thin_geom}{placed.geometry} }}
castellatedMeshControls {{ maxLocalCells {cast_cells}; maxGlobalCells {cast_cells}; minRefinementCells 10;
  maxLoadUnbalance 0.10; nCellsBetweenLevels {NCELLS_BETWEEN_LEVELS}; features ( {{ file "{feature_file}"; level {flevel}; }}{_contact_feature} );
  refinementSurfaces {{ {surface_name} {{ level ({smin} {smax});{_ref_regions} }} }} resolveFeatureAngle {ang:.0f};
  refinementRegions {{ {surface_name} {{ mode distance; levels (({b0d:.6g} {near_band_level}) ({b1d:.6g} {far_band_level})); }}{_wake_refine}{_near_refine}{_thin_refine}{placed.refinement} }}
  locationInMesh {vf(loc)}; allowFreeStandingZoneFaces true; }}
snapControls {{ nSmoothPatch 3; tolerance 2.0; nSolveIter 50; nRelaxIter 8; nFeatureSnapIter 15;
  implicitFeatureSnap false; explicitFeatureSnap true; multiRegionFeatureSnap false; }}
addLayersControls {{ relativeSizes true; layers {{ {_layers} }}
  expansionRatio {expansion:g}; finalLayerThickness {last_rel:g}; minThickness {_min_thick:g}; nGrow 0; featureAngle 130;
  slipFeatureAngle 30; nRelaxIter 8; nSmoothSurfaceNormals 2; nSmoothNormals 3; nSmoothThickness 10;
  maxFaceThicknessRatio 0.5; maxThicknessToMedialRatio {medial}; minMedialAxisAngle 90;
  layerTerminationAngle {LAYER_TERMINATION_ANGLE};
  nBufferCellsNoExtrude 0; nLayerIter 50; nRelaxedIter {n_relaxed}; }}
meshQualityControls {{ maxNonOrtho 65; maxBoundarySkewness 20; maxInternalSkewness {MAX_INTERNAL_SKEWNESS:g}; maxConcave 80;
  minVol {_min_vol:.3g}; minTetQuality {min_tet}; minArea -1; minTwist 0.02; minDeterminant 0.001;
  minFaceWeight 0.02; minVolRatio 0.01; minTriangleTwist -1; nSmoothScale 4; errorReduction 0.75;
  relaxed {{ maxNonOrtho {relaxed_no}; maxInternalSkewness {MAX_INTERNAL_SKEWNESS:g};{relaxed_tet} }} }}
mergeTolerance 1e-6; debug 0;
""")
    _shm = set_layer_heights(_shm, n_layers=n_layers, growth=expansion, wall_cell_m=base_actual / (2 ** smax),
                             first_m=strategy.get("first_layer_m"), stack_m=strategy.get("stack_m"))
    (ws / PLAN_CELLS_FILE).write_text(json.dumps(_plan_rec))
    (ws / "system" / "snappyHexMeshDict").write_text(_shm)
    _cp = ws / "system" / "createPatchDict"
    if _cp.exists():
        _cp.unlink()                      # this case merges no patches: no stale merge left behind
    out = {"divisions": div, "surface_level": [smin, smax], "feature_level": flevel,
           "location_in_mesh": [round(x, 4) for x in loc], "max_cells": max_cells,
           "n_layers": n_layers, "expansion_ratio": expansion, "domain_min": [round(x, 3) for x in domain_min],
           "domain_max": [round(x, 3) for x in domain_max], **({SP.KEY: placed.rows} if placed.rows else {})}
    if _need:
        # what the whole case comes to, for a count that sets the sizes (engines/snappy/count_case)
        out["wall_cell_m"], out["far_cell_m"] = base_actual / 2 ** smax, base_actual
        out["estimated_cells"] = int(_need + _air_cells + _thin_full + placed.cells)
        out["estimated_parts"] = {"in the air round it": int(math.prod(div)), "in the wake and the box round the body": int(_air_cells),
                                  "at its thin parts": int(_thin_full), "at the places with a size of their own": int(placed.cells),
                                  "on the rest of its wall": int(max(0.0, _need - math.prod(div)))}
    if cast_cells < max_cells:
        # recorded only when the layers changed the castellation budget: a plan within its budget
        # keeps exactly the summary it always had
        out["estimated_final_cells"] = int(_final) if _final else None
        out["castellation_budget"] = cast_cells
        told.append(f"the finished mesh is estimated at about {int(_final or 0):,} cells with its layers, so "
                    f"castellation stops at {cast_cells:,} to leave room for them")
    if ground and ground_face:
        _fax, _fside = int(ground_face[0]), ground_face[1]
        _at = round(float((domain_min if _fside == "min" else domain_max)[_fax]), 6)
        _floor_rec: dict = {"patch": ground, "floor_z": _at}
        out["ground_floor"] = {"axis": _fax, "side": _fside, "at": _at}
        if contact is not None:
            _floor_rec.update({"contact": contact.kind,
                               "penetration_m": round(float(contact.penetration_m), 6),
                               "contact_angle_deg": float(contact.contact_angle_deg)})
        if _contact_feature:
            _floor_rec["contact_line_level"] = clevel
        out["ground"] = _floor_rec
    # the honest record of the wake this pass authored, beside the case (finalize puts it in the
    # manifest); a pass without one leaves no stale record behind
    _wr = ws / WAKE_FACT
    if _wake is not None:
        _wrec = _wake.record()
        if _near is not None:
            _wrec["near_body"] = _near.record()
        out["wake"] = _wrec
        out["wake_note"] = _wake.summary()
        told.insert(0, _wake.summary())
        _wr.write_text(json.dumps(out["wake"]))
    elif _wr.exists():
        _wr.unlink()
    if _size_note:
        out["size_note"] = _size_note[0].upper() + _size_note[1:]
        told.append(_size_note)
    if _thin_note and _thin is not None and _thin.asked:
        out["finer_than_asked"] = _thin.finer(limit=_t_lim)
    if _thin_note:
        out["thin_note"] = _thin_note
        told.append(_thin_note)
    out["told"] = [t[0].upper() + t[1:] for t in told if t]
    return out


def configure_mesh(workspace, *, geometry_file: str, strategy: dict, wall_patch: str,
                   contract_patches: list, args: dict, cell_budget: int,
                   surface=None) -> dict:
    from meshpipeline.cad.analysis import analyze_surface
    from meshpipeline.cad.prepared_surface import require_metre_surface
    from meshpipeline.engines.declared_boundary import body_walls, farfield_name
    measured = require_metre_surface(surface, workspace, geometry_file)
    analysis = analyze_surface(measured)
    # a declared ground plane is the box's floor, laid by the domain whichever path authors it - on the side under the
    # body for the way that is up in the file (INS-9), and where it sits is the body's contact's call, measured in that frame
    ground = ground_patch_name(contract_patches)
    floor = floor_of(args.get("up_axis")) if ground else None
    contact = measure_contact(to_up_frame(read_stl_triangles(Path(measured.path)), floor)) if floor else None
    # the far field and the body walls under the names the user approved - never the model's args
    farfield = farfield_name(contract_patches)
    # THE DECLARED SYMMETRY: one patch is a half-model cut on a plane, two the end caps of a swept slab - placed on the
    # body's own cut faces, or the case is refused here in plain words (never a case the patch contract stops later)
    syms = [str(p.get("name")) for p in contract_patches or []
            if isinstance(p, dict) and str(p.get("type") or "").strip() == "symmetry" and p.get("name")]
    symmetry = None
    if syms:
        symmetry = (detect_slab_symmetry(analysis, syms[0], syms[1]) if len(syms) >= 2
                    else detect_symmetry_plane(analysis, syms[0]))
        if symmetry is None:
            return {"success": False, "error": (
                f"the symmetry boundaries {', '.join(repr(n) for n in syms)} were declared, but this body has no "
                "coplanar cut face" + ("s at both ends" if len(syms) >= 2 else "") + " to lay them on - mesh the "
                "whole body without symmetry, or upload the half-model")}
    if args.get("domain_min") and args.get("domain_max"):
        dmin, dmax = list(args["domain_min"]), list(args["domain_max"])
        fit_box(dmin, dmax, analysis["bbox_min"], ground=bool(ground), contact=contact, symmetry=symmetry,
                bbox_max=analysis["bbox_max"], floor=floor)
    else:
        # the far-field box is laid by the engineer's route (engineer/routes/foam_cfd.far_box, the platform's one
        # far-field rule); no builder loop sizes one here any more
        return {"success": False, "error": "no far-field box was given: the engineer's snappyHexMesh route lays it "
                                           "(engineer/routes/foam_cfd.far_box) before this call."}
    prep = prepare_surface(
        workspace, geometry_file=geometry_file, domain_min=dmin, domain_max=dmax,
        wall_patch=wall_patch, farfield_patch=farfield,
        body_walls=body_walls(contract_patches) or None, symmetry_faces=symmetry_box_faces(symmetry))
    strategy = dict(strategy)
    known = strategy.pop("count_known", None)
    case = {"analysis": analysis, "wake": asdict(wake_of(workspace, strategy)),
            "contact": contact,
            "render": {"surface_name": prep["surface_name"], "feature_file": prep["feature_file"], "domain_min": dmin,
                       "domain_max": dmax, "strategy": strategy, "dimensionality": args.get("dimensionality", "3D"),
                       "ground": ground, "symmetry": symmetry, "surface_regions": prep.get("surface_regions") or None,
                       "farfield": farfield, "ground_face": floor}}
    if strategy.get(COUNT_SET):
        from meshpipeline.engines.snappy import count_case
        own = _external_sizes(case)
        summary = count_case.plan(workspace, flow="external", case=case, asked=int(strategy["max_cells"]), known=known,
                                  quote=str(strategy.pop("count_quote", "") or ""), coarsest_m=own["base_cell"] / 2,
                                  start_m=own["base_cell"] / 2 ** own["surface_level"][0])
        if not summary.get("success", True):
            return summary
    else:
        summary = external_at(workspace, case, strategy.get(WALL_SET))
        from meshpipeline.contracts.mesh_machine import ceiling_cells
        if (strategy.get(WALL_SET) or strategy.get(FAR_SET) or strategy.get(SP.KEY)) and summary.get("estimated_cells", 0) > ceiling_cells():
            from meshpipeline.engines.count_aim import CLASH
            at = int(summary["estimated_parts"]["at the places with a size of their own"])
            return {"success": False, "error": (
                f"{CLASH}wall cells of {float(summary['wall_cell_m']) * 1e3:.3g} mm growing to "
                f"{float(summary['far_cell_m']) * 1e3:.3g} mm far out come to about {summary['estimated_cells']:,} "
                f"cells here{f', about {at:,} of them at the places with a size of their own' if at else ''}, and the largest "
                f"machine meshes {ceiling_cells():,}")}
    return {"success": True, "wrote": ["system/blockMeshDict", "system/snappyHexMeshDict"], **summary}


def _external_sizes(case: dict, wall_m: float | None = None) -> dict:
    import meshpipeline.settings.policy as polcfg
    from meshpipeline.cad.analysis import recommend_refinement
    strategy = case["render"]["strategy"]

    def sizes(wall: float | None) -> dict:
        return recommend_refinement(case["analysis"], max_cells=int(strategy.get("max_cells", polcfg.CELL_HARD_LIMIT)),
                                    wall_cell=wall, far_cell=strategy.get(FAR_SET))
    got = sizes(wall_m or None)
    if not wall_m and strategy.get(SP.KEY):       # (the wall's size is ours to set: a place's is then one of its halvings)
        # (from the size the body asks for: `own` is that, halved down to a level)
        own = got["base_cell"] / 2 ** got["surface_level"][0]
        step = SP.on_a_step(max(own, got["body_cell"]), strategy[SP.KEY])
        got = got if step == own else sizes(step)
    return got


def external_at(workspace, case: dict, wall_m: float | None = None) -> dict:
    """The case round a body written with wall cells of `wall_m` metres (None: the part's own): render_snappy_case on
    what configure_mesh worked out once - or on its record, written again on the mesh machine (count_case)."""
    contact = case.get("contact")
    if isinstance(contact, dict):
        contact = GroundContact(**contact)
    return render_snappy_case(workspace, analysis=case["analysis"], recommendation=_external_sizes(case, wall_m),
                              wake=WakeRequest(**case["wake"]), contact=contact, **case["render"])


# #
# INTERNAL-FLOW surface prep + renderer  (inverted topology: mesh the CAVITY)
# #
def prepare_surface_internal(workspace, *, surfaces_src: dict,
                             bashrc: str = _DEFAULT_BASHRC) -> dict:
    ws = Path(workspace)
    tri = ws / "constant" / "triSurface"
    tri.mkdir(parents=True, exist_ok=True)
    names, feats = {}, {}
    for patch, src in surfaces_src.items():
        paths = list(src) if isinstance(src, (list, tuple)) else [src]
        tris = []
        for one in paths:
            tris.extend(drop_degenerate(read_stl_triangles(Path(one))))
        if not tris:
            raise ValueError(f"internal surface '{patch}' tessellated to zero triangles")
        name = re.sub(r"[^A-Za-z0-9_]", "_", patch) or patch
        with (tri / f"{name}.stl").open("w") as fh:
            _write_solid(fh, name, tris)
        names[patch] = name
        feats[patch] = f"{name}.eMesh"
    _write_case_skeleton(ws)
    (ws / "system" / "surfaceFeatureExtractDict").write_text(
        _feature_extract_dict([f"{n}.stl" for n in names.values()]))
    return {"names": names, "features": feats}


# #
# THE NEAR-WALL BAND of an internal case: every cell within its depth of the wall is refined one
# level past the wall's surface level, so the wall's own cells are HALF the planned wall cell.
# #

#: the fewest background cells along any side of the box round the fluid
INTERNAL_MIN_DIV = 8
#: The band's depth by default: eight wall cells, or 2% of the part's longest side if deeper.
NEAR_BAND_WALL_CELLS = 8.0
NEAR_BAND_EXTENT_FRACTION = 0.02


def default_near_band_depth(wall_cell: float, bbox_min, bbox_max) -> float:
    """The near-wall band depth render_internal_case uses (metres)."""
    maxext = max(float(bbox_max[i]) - float(bbox_min[i]) for i in range(3))
    return max(NEAR_BAND_WALL_CELLS * float(wall_cell), NEAR_BAND_EXTENT_FRACTION * maxext)


#: Minimum castellation cells across a port opening (PLAN-cfd-2, engines/resolution_policy).
#: Below ~4 the octree can seal the opening entirely (the corpus's biggest failure cluster - 21
#: episodes died at the manifest gate with a zero-face port); 6 left margin for snapping to eat
#: one each side, and still lost vessel outlets of 4 of a branching model's 9 (census bucket 1b,
#: 2026-10-23). 8 carries a velocity profile through the opening.
from meshpipeline.engines.resolution_policy import PORT_CELLS_ACROSS as PORT_MIN_CELLS_ACROSS  # noqa: E402


def _port_levels(*, base_cell: float, default_level: int, smin: int,
                 port_sizes: dict[str, float] | None,
                 hard_max: int = 10, names: dict[str, str] | None = None, told: list[str] | None = None) -> dict[str, int]:
    """Per-port refinement levels sized from EACH port's own opening diameter.

    The base cell is sized from the inlet bore, so a part whose other ports are much
    smaller gets port cells bigger than those openings - castellation then seals them.
    Each port's level is raised until its local cell (base_cell / 2^level) puts at least
    PORT_MIN_CELLS_ACROSS cells across ITS diameter. Clamped to smin+4 so a
    pinhole cannot detonate the cell budget - the clamp is `told` as unmet need, by the opening's name.
    """
    ceiling = min(hard_max, smin + 4)
    out: dict[str, int] = {}
    for key, dia in (port_sizes or {}).items():
        lvl = default_level
        if dia and dia > 0:
            needed = math.ceil(math.log2(max(base_cell * PORT_MIN_CELLS_ACROSS / dia, 1.0)))
            lvl = max(default_level, needed)
        clamped = max(min(1, default_level), min(ceiling, lvl))
        if clamped < lvl:
            logger.warning("_port_levels: port '%s' (Ø%.2g m) needs level %d but is clamped "
                           "to %d - the opening may still be under-resolved", key, dia, lvl, clamped)
            if told is not None:
                cell = base_cell / 2 ** clamped
                told.append(f"The opening {(names or {}).get(key, key)} is {dia * 1e3:.3g} mm wide and has cells of {cell * 1e3:.3g} mm, about "
                            f"{dia / cell:.2g} across it, not the {PORT_MIN_CELLS_ACROSS} an opening is given: its cells are at most "
                            f"{ceiling - smin} halvings finer than the wall's.")
        out[key] = clamped
    return out


#: snappyHexMesh's own words when it stops cutting cells at the case's limit (meshRefinement/refineCandidates)
_AT_LIMIT = re.compile(r"since reached limit\s+(\d+)|Reached refinement limit")


def cut_short(workspace) -> str:
    """That snappyHexMesh stopped cutting cells at its limit, for the build's notes; "" when it did not."""
    log = Path(workspace) / "snappyHexMesh.log"
    found = list(_AT_LIMIT.finditer(log.read_text(errors="replace"))) if log.exists() else []
    if not found:
        return ""
    limit = next((int(m.group(1)) for m in found if m.group(1)), None)
    return (f"snappyHexMesh stopped cutting cells at the limit of its case{f', {limit:,} cells' if limit else ''}: some places are "
            "coarser than planned")


# the seed is placed off the background grid by the rule both snappy engines share
_off_grid = off_grid_point


def internal_at(workspace, case: dict, wall_m: float, *, even: bool = False) -> dict:
    """The case through a part written with cells of `wall_m` metres on the wall (render_internal_case): the wall's own
    level is twice that, the band along it one level finer. `even`: that size through the whole part, the middle too."""
    if even:
        return render_internal_case(workspace, base_cell=float(wall_m), surface_level=0, feature_level=0, even=True, **case)
    level, longest = INTERNAL_SURFACE_LEVEL, max(float(b) - float(a) for a, b in zip(case["bbox_min"], case["bbox_max"], strict=True))
    while level > 1 and 2.0 * float(wall_m) * 2 ** level * INTERNAL_MIN_DIV > longest:
        level -= 1                       # (a background cell the box cannot hold would be cut to its own size, not this)
    return render_internal_case(workspace, base_cell=2.0 * float(wall_m) * 2 ** level, surface_level=level,
                                feature_level=level + 1, **case)


def configure_internal(workspace, strategy: dict, case: dict) -> dict:
    """The case through a part from its strategy: at the wall cell a count comes to (count_case), else at the one given."""
    from meshpipeline.engines.size_brake import SIZE_BRAKE_MARGIN
    if strategy.get(COUNT_SET):
        from meshpipeline.engines.snappy import count_case
        case = {**case, "max_cells": int(SIZE_BRAKE_MARGIN * case["max_cells"])}
        got = count_case.plan(workspace, flow="internal", case=case, asked=int(strategy["max_cells"]),
                              known=strategy.get("count_known"), quote=str(strategy.get("count_quote") or ""),
                              start_m=float(strategy["wall_m"]),
                              # (a cell for each side of the narrowest opening, at the least)
                              coarsest_m=min((float(v) for v in (case["port_sizes"] or {}).values() if v), default=math.inf) / 2.0)
        return {"success": True, **got}
    even = bool(strategy.get(WALL_SET))      # (the size asked is the size of the cells in the part, not only on its wall)
    got = internal_at(workspace, case, strategy["wall_m"], even=even)
    from meshpipeline.contracts.mesh_machine import ceiling_cells
    from meshpipeline.engines.cell_need import job_limit
    room = min(int(SIZE_BRAKE_MARGIN * got["estimated_cells"]), int(ceiling_cells() if strategy.get(WALL_SET) or case.get(SP.KEY) else job_limit()))
    if room > case["max_cells"]:          # (never stopped refining short of the size it is to have)
        got = internal_at(workspace, {**case, "max_cells": room}, strategy["wall_m"], even=even)
    if got["estimated_cells"] > ceiling_cells():
        from meshpipeline.engines.count_aim import CLASH
        return {"success": False, "error": (
            f"{CLASH}{'' if even else 'wall '}cells of {float(strategy['wall_m']) * 1e3:.3g} mm come to about {got['estimated_cells']:,} cells "
            f"here{f', about {at:,} of them at the places with a size of their own' if (at := got['cells_at_places']) else ''}, and "
            f"the largest machine meshes {ceiling_cells():,}")}
    return {"success": True, **got}


def fluid_size(workspace, names: dict, wall_key: str) -> tuple[float, float]:
    """(the fluid's volume, its wall's area) in metres, off the case's own closed surfaces."""
    from meshpipeline.engines.snappy.wall_price import _triangles
    tri, volume, area = Path(workspace) / "constant" / "triSurface", 0.0, 0.0
    for key, name in names.items():
        t = _triangles(tri / f"{name}.stl")
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        volume += float(np.einsum("ij,ij->i", t[:, 0], n).sum()) / 6.0
        if key == wall_key:
            area = float(np.linalg.norm(n, axis=1).sum()) / 2.0
    return abs(volume), area


def internal_estimate(*, volume: float, wall_area: float, band_m: float, band_cell: float, base_cell: float,
                      n_layers: int) -> float:
    """The cells of a case through a part: the band along the wall at its cell, the cells snappyHexMesh keeps between two
    levels at each level up to the background's, the background in what is left, and the layers. Each depth counts
    against the volume there is."""
    left, cells, depth, h = float(volume), 0.0, float(band_m), float(band_cell)
    while left > 0.0:
        here = left if h >= base_cell * (1.0 - 1e-6) else min(left, wall_area * depth)
        cells, left, h = cells + here / h ** 3, left - here, 2.0 * h
        depth = NCELLS_BETWEEN_LEVELS * h
    return cells + max(0, int(n_layers)) * wall_area / float(band_cell) ** 2


def render_internal_case(workspace, *, names: dict, features: dict, interior_point,
                         bbox_min, bbox_max, base_cell: float, surface_level: int,
                         feature_level: int, n_layers: int, last_layer_rel: float = 0.3,
                         max_cells: int = 8_000_000, quality: str = "balanced",
                         wall_key: str = "wall", port_sizes: dict[str, float] | None = None,
                         places: list | None = None,
                         expansion_ratio: float = 1.2, first_layer_m: float | None = None,
                         stack_m: float | None = None, fluid: tuple[float, float] | None = None,
                         even: bool = False) -> dict:
    """`fluid`: (volume, wall area) in metres (fluid_size), for the estimate of the cells this comes to. `even`: the
    cells of the surface level through the whole fluid, no finer band along the wall and nothing coarser in the middle."""
    ws = Path(workspace)
    ext = [float(bbox_max[i] - bbox_min[i]) for i in range(3)]
    maxext = max(ext)
    pad = max(2.0 * base_cell, 0.03 * maxext)
    dmin = [bbox_min[i] - pad for i in range(3)]
    dmax = [bbox_max[i] + pad for i in range(3)]
    dext = [dmax[i] - dmin[i] for i in range(3)]

    # CUBIC background cells, at most 120 a side (background_grid): a pipe ten bores long used to
    # be clamped on its axis alone - cells twice as long as they were wide, all the way down to
    # the wall. Domain-decoupled resolution: every doubling the clamp takes is one level the wall
    # gets back, so the ABSOLUTE wall cell size is held (same rationale as render_snappy_case).
    div, deficit = background_grid(dext, base_cell, budget=120 ** 3, max_div=120, min_div=INTERNAL_MIN_DIV)
    # WHOLE CUBES OF THE SIZE ASKED FOR: the box is opened to a whole number of them each way (what is outside the fluid
    # is thrown away). Cut to the box instead, eight at least a side, the cells were finer than planned and longer than
    # wide: 2.71 mm set on a wall was written 1.98 by 2.76 mm (lab, 22 Dec), and a background cell far larger than the
    # part (a high planned level) once burned the whole budget at level 8 before the fluid was covered.
    base_actual = float(base_cell) * 2.0 ** deficit
    div = [max(INTERNAL_MIN_DIV, math.ceil(d / base_actual - 1e-6)) for d in dext]
    for i in range(3):
        grown = div[i] * base_actual - dext[i]
        dmin[i], dmax[i] = dmin[i] - 0.5 * grown, dmax[i] + 0.5 * grown
    _HARD_MAX_LEVEL = 10

    smin = smax = max(0 if even else 1, min(_HARD_MAX_LEVEL, int(surface_level) + deficit))
    flevel = min(_HARD_MAX_LEVEL, max(smax, int(feature_level) + deficit))
    port_level = smin if even else max(1, smin - 1)                 # ports resolved, one below the wall
    # ... except where a port's OWN opening is too small for that: each port's level is
    # sized from its own diameter so castellation cannot seal it. Sized against the
    # background cell the mesher will ACTUALLY use, not the pre-clamp intent.
    told: list[str] = []
    port_lvls = _port_levels(base_cell=base_actual, default_level=port_level, smin=smin,
                             port_sizes=port_sizes,
                             hard_max=_HARD_MAX_LEVEL, names=names, told=told)
    # The near-wall band exists to give the wall a few FINE cells of depth. Scaling it by
    # base_cell made it 3 base cells deep - with an inflated base_cell that was most of
    # the domain at max level (the same detonation). Scale by the actual WALL cell.
    wall_cell_actual = base_actual / (2 ** smin)
    near_dist = default_near_band_depth(wall_cell_actual, bbox_min, bbox_max)
    near_level = min(_HARD_MAX_LEVEL, smax + 1) if near_dist > 0.0 else smax
    if even:
        # (the whole fluid is within the box's diagonal of its wall; no refining where the background is that size)
        near_dist, near_level = (math.dist(dmin, dmax) if smin > 0 else 0.0), smin
    near_region = (f"{names[wall_key]} {{ mode distance; levels (({near_dist:.6g} {near_level})); }} "
                   if near_dist > 0.0 else "")
    max_cells = int(max_cells)
    n_layers = max(0, int(n_layers))
    last_rel = float(last_layer_rel)
    if deficit:
        logger.info("render_internal_case: the background cell %d doubling(s) coarser than %.4g m, the levels as many higher "
                    "(surface %d, edges %d, wall cell %.4g m)", deficit, base_cell, smax, flevel, wall_cell_actual)

    def vf(p) -> str:
        return f"({p[0]:.6g} {p[1]:.6g} {p[2]:.6g})"

    V = [(dmin[0], dmin[1], dmin[2]), (dmax[0], dmin[1], dmin[2]),
         (dmax[0], dmax[1], dmin[2]), (dmin[0], dmax[1], dmin[2]),
         (dmin[0], dmin[1], dmax[2]), (dmax[0], dmin[1], dmax[2]),
         (dmax[0], dmax[1], dmax[2]), (dmin[0], dmax[1], dmax[2])]
    (ws / "system" / "blockMeshDict").write_text(
        _HDR.format(cls="dictionary", obj="blockMeshDict")
        + "scale 1; vertices (" + "".join(vf(p) for p in V)
        + f");\nblocks (hex (0 1 2 3 4 5 6 7) ({div[0]} {div[1]} {div[2]}) simpleGrading (1 1 1)); edges ();\n"
        "boundary (outer { type patch; faces "
        "((0 3 2 1)(4 5 6 7)(0 1 5 4)(2 3 7 6)(1 2 6 5)(0 4 7 3)); });\nmergePatchPairs ();\n")

    # the faces, edges and regions with a size of their own
    placed = SP.snappy(list(places or []), base_cell=base_actual, wall_level=near_level, n_layers=n_layers,
                       box=(dmin, dmax))

    # THE SEED OFF THE GRID. A part symmetric about a plane has its seed on that plane, and the
    # background box, built round the part, is symmetric about it too: the plane is a cell face
    # whenever the cell count across it is even, and a face of every refined cell whenever it
    # is odd. snappyHexMesh cannot then say which cell holds locationInMesh ("is not inside the
    # mesh or on a face or edge") and stops before it carves - every attempt on the centred
    # tee_wye_018_fluid did, and the untouched background box read back as an exterior leak.
    # The point the mesher gets is the centre of the finest cell this case may have holding the
    # seed, on the box as written: strictly inside one cell at every level, and never more
    # than half a finest cell from the seed.
    location = _off_grid(interior_point, [float(f"{v:.6g}") for v in dmin],
                         [float(f"{v:.6g}") for v in dmax], div, max(_HARD_MAX_LEVEL, placed.top_level))

    # THE SEED BUBBLE. locationInMesh decides which region survives; interior cells far
    # from any surface stay at the BACKGROUND size, and a background cell containing the
    # seed can physically straddle a nearby port disc or wall (the autopsied leak: seed
    # 15 mm from an outlet disc, interior cells ~170 mm - the kept region flooded out
    # around the disc, the `outer` box patch survived into the final mesh, and every
    # submerged port ended with zero faces). A small refinement sphere around the seed
    # guarantees its cell is wall-cell-sized and unambiguously inside.
    seed_r = 16.0 * wall_cell_actual
    geom = ("".join(f"{names[p]}.stl {{ type triSurfaceMesh; name {names[p]}; }} "
                    for p in names)
            + f"seedZone {{ type searchableSphere; centre ({' '.join(f'{v:.6g}' for v in interior_point)}); "
              f"radius {seed_r:.6g}; }} ")
    # a small port's rim must be feature-snapped at least as finely as its surface is
    # refined, or snapping re-opens the very cells the refinement just won
    feat_entries = "".join(
        f'{{ file "{features[p]}"; level {max(flevel, port_lvls.get(p, 0))}; }} '
        for p in names)
    wall = names[wall_key]
    refine_surfs = (f"{wall} {{ level ({smin} {smax}); patchInfo {{ type wall; }} }} "
                    + "".join(f"{names[p]} {{ level ({port_lvls.get(p, port_level)} "
                              f"{port_lvls.get(p, port_level)}); "
                              f"patchInfo {{ type patch; }} }} "
                              for p in names if p != wall_key))
    _wall_layers = f"{wall} {{ nSurfaceLayers {n_layers}; }}"
    _any_lay = n_layers > 0
    # volume refinement near each SMALL port: surface levels alone act at the surface, but
    # the cells that decide whether the opening survives castellation live in a band around
    # it - refine within a few port-cells of any port raised above the default level
    port_regions = ""
    for p in names:
        if p == wall_key:
            continue
        lvl = port_lvls.get(p, port_level)
        if lvl > port_level:
            band = max(4.0 * base_actual / (2 ** lvl), 0.5 * float((port_sizes or {}).get(p) or 0))
            port_regions += (f"{names[p]} {{ mode distance; "
                             f"levels (({band:.6g} {lvl})); }} ")

    if quality == "strict":
        min_tet, relaxed_no, n_relaxed, medial = "1e-13", 65, 6, 0.3
        relaxed_tet = ""
    else:
        min_tet, relaxed_no, n_relaxed, medial, relaxed_tet = balanced_quality()
    # minVol from the finest wall cell this case refines to (layer_min_vol): a passage a few
    # millimetres across has layer cells far below the tutorials' absolute 1e-13 m^3
    _top = max([smax, flevel, near_level, placed.top_level, *port_lvls.values()])
    _min_vol = layer_min_vol(min(dext[i] / max(div[i], 1) for i in range(3)) / (2 ** _top),
                             n_layers=n_layers, min_thickness_rel=0.05)
    _shm = (
        _HDR.format(cls="dictionary", obj="snappyHexMeshDict") + f"""
castellatedMesh true; snap true; addLayers {'true' if _any_lay else 'false'};
geometry {{ {geom}{placed.geometry} }}
castellatedMeshControls {{ maxLocalCells {max_cells}; maxGlobalCells {max_cells}; minRefinementCells 10;
  maxLoadUnbalance 0.10; nCellsBetweenLevels 3; features ( {feat_entries} );
  refinementSurfaces {{ {refine_surfs} }} resolveFeatureAngle 30;
  refinementRegions {{ {near_region}{port_regions}{placed.refinement} seedZone {{ mode inside; levels ((1e15 {smin})); }} }}
  locationInMesh ({location[0]:.12g} {location[1]:.12g} {location[2]:.12g}); allowFreeStandingZoneFaces true; }}
snapControls {{ nSmoothPatch 3; tolerance 2.0; nSolveIter 50; nRelaxIter 8; nFeatureSnapIter 15;
  implicitFeatureSnap false; explicitFeatureSnap true; multiRegionFeatureSnap false; }}
addLayersControls {{ relativeSizes true; layers {{ {_wall_layers} }}
  expansionRatio {float(expansion_ratio):g}; finalLayerThickness {last_rel:g}; minThickness 0.05; nGrow 0; featureAngle 130;
  slipFeatureAngle 30; nRelaxIter 8; nSmoothSurfaceNormals 2; nSmoothNormals 3; nSmoothThickness 10;
  maxFaceThicknessRatio 0.5; maxThicknessToMedialRatio {medial}; minMedialAxisAngle 90;
  layerTerminationAngle {LAYER_TERMINATION_ANGLE};
  nBufferCellsNoExtrude 0; nLayerIter 50; nRelaxedIter {n_relaxed}; }}
meshQualityControls {{ maxNonOrtho 65; maxBoundarySkewness 20; maxInternalSkewness {MAX_INTERNAL_SKEWNESS:g}; maxConcave 80;
  minVol {_min_vol:.3g}; minTetQuality {min_tet}; minArea -1; minTwist 0.02; minDeterminant 0.001;
  minFaceWeight 0.02; minVolRatio 0.01; minTriangleTwist -1; nSmoothScale 4; errorReduction 0.75;
  relaxed {{ maxNonOrtho {relaxed_no}; maxInternalSkewness {MAX_INTERNAL_SKEWNESS:g};{relaxed_tet} }} }}
mergeTolerance 1e-6; debug 0;
""")
    _shm = set_layer_heights(_shm, n_layers=n_layers, growth=float(expansion_ratio),
                             wall_cell_m=base_actual / (2 ** near_level), first_m=first_layer_m, stack_m=stack_m)
    (ws / "system" / "snappyHexMeshDict").write_text(_shm)
    # WHERE THE CELLS WILL GO (engines/snappy/cell_record, rulebook 75): every refinement this dict
    # asks for, with its level and the rule behind it; the mesher's log says what each level cost
    from meshpipeline.engines.snappy import cell_record as CRec

    def _cell(lv: int) -> float:
        return base_actual / (2 ** lv)
    _plan = [CRec.entry("wall", smin, "cells across the bore (the plan's cells_across_diameter)",
                        cell_m=_cell(smin)),
             CRec.entry("seed bubble", smin, "INS-4", cell_m=_cell(smin)),
             CRec.entry("feature edges", flevel, f"the edges where the wall turns by more than {SHARP_EDGE_DEG:g} degrees", cell_m=_cell(flevel))]
    if near_dist > 0.0:
        _plan.append(CRec.entry("the fluid" if even else "near-wall band", near_level,
                                "the size asked, through the part" if even else "near-wall band (8 wall cells deep)",
                                cell_m=_cell(near_level)))
    for p in names:
        if p != wall_key:
            _lv = port_lvls.get(p, port_level)
            _plan.append(CRec.entry(f"opening {names[p]}", _lv, "PLAN-cfd-2", cell_m=_cell(_lv)))
    for _r in placed.rows:
        _plan.append(CRec.entry(f"the place {_r['id']} names", _r["level"], "the size asked there", cell_m=_r["cell_m"]))
    CRec.write_plan(ws, _plan, base_cell_m=base_actual, n_layers=n_layers, max_cells=max_cells)
    return {"divisions": div, "surface_level": [smin, smax], "feature_level": flevel,
            "near_band_m": round(near_dist, 6), "near_band_level": near_level,
            "location_in_mesh": [round(x, 9) for x in location], "max_cells": max_cells,
            "n_layers": n_layers, "domain_min": [round(x, 4) for x in dmin], "wall_cell_m": base_actual / 2 ** near_level,
            "middle_cell_m": base_actual / 2 ** (smin if even else 0),
            **({"estimated_cells": int(internal_estimate(
                volume=fluid[0], wall_area=fluid[1], band_m=near_dist, band_cell=base_actual / 2 ** near_level,
                base_cell=base_actual / (2 ** smin if even else 1), n_layers=n_layers) + placed.cells),
                "cells_at_places": int(placed.cells)} if fluid else {}),
            "domain_max": [round(x, 4) for x in dmax], "patches": list(names.values()),
            "port_levels": {names[p]: port_lvls[p] for p in port_lvls if p in names},
            **({"told": told} if told else {}),
            **({SP.KEY: placed.rows} if placed.rows else {})}
