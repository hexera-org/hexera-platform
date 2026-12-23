# Responsibility: Turn a staged internal-flow boundary into Netgen's plan: the local cell size at every wall point, the prism-layer stack and the cell estimate: one plan, built once.
# Owns: the sizing rules (NG-1..NG-5 below), the size file and netgen_spec.json.
# Boundaries: worker-side and deterministic - measured from the staged surface (engines/passage.py's field, the same one the resolution gate reads), never from the part's name; it runs no mesher.
# Collaborates with: engines/netgen/staging.py (the staged record), engineer/routes/netgen_cfd.py (the engineer's commands as the plan's inputs, plan_staged), engines/netgen/netgen_mesh.py (reads the spec).
"""THE NETGEN PLAN, in rules:

NG-1  CELLS ACROSS THE LOCAL PASSAGE. At every wall point the cell size is 2 r / CELLS_ACROSS, r the
      local passage radius measured on the staged surface (engines/passage.staged_passage_field: half
      the inward chord to the opposite wall, held to each declared port's half-width near it). The
      resolution gate holds PASSAGE_FLOOR_CELLS (12) at the narrowest wall; the plan aims above it so
      a measured reading's noise never puts a planned mesh under the floor. A wide chamber gets
      large cells and a narrow branch small ones - the sizing VMTK is built round, for any shape.
NG-2  CEILING AND FLOOR. No cell is larger than the widest opening over CEILING_DIVISIONS (the
      far end of a plenum still resolves its inlet jet) and none is smaller than the narrowest size
      the field asks for; Netgen grades between them at GRADING.
NG-3  LAYERS. The layers the engineer commands (else DEFAULT_LAYERS), growing
      by GROWTH, the whole stack LAYER_STACK of the cell size at the narrowest wall (5th percentile
      by area): thick enough to carry the near-wall gradient, thin enough never to fill a narrow
      branch. One stack for the whole wall - Netgen grows one thickness - so it is sized where the
      passage is narrowest.
NG-4  THE BUDGET. The estimate (tetrahedra from the volume at the planned sizes, prisms from the wall
      faces times the layers) is held under SOFT_BUDGET by coarsening the cells-across target - never
      below the floor (CELLS_ACROSS_MIN) for it: the floor is the bar, the budget is not. Only past
      the cell limit is everything coarsened together, below the floor; the plan says what it gave
      up.
      A CLEARANCE IS NOT THE PASSAGE (engines/passage.clearance_split, the rule the gate reads by): places far
      narrower than the passage that hold next to none of the fluid - a slit between two faces, the tip of a wedge -
      never size the layers, and their own cells are as fine as the budget pays for, said, never finer.
NG-5  ONE PLAN, ONE RUN (Areen, 22 Dec). The native run builds this plan once. What stops it goes to Opus with the step,
      the places and Netgen's own words; thinner or fewer layers, another edge angle, a crevice shut or a size at a
      place are Opus's to choose (engineer/surface_fix), and come back here as the plan's inputs.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

import numpy as np

from meshpipeline.engines.passage import clearance_split

logger = logging.getLogger(__name__)

SPEC_FILE = "netgen_spec.json"
SIZE_FILE = "netgen_size.txt"
#: NG-1: the cells the plan puts across the local passage (the gate's floor is 12)
CELLS_ACROSS = 16.0
#: Netgen's surface edges come out this much longer than the size asked at a point where it grades from point to point
#: (measured on the delivered walls of the lab cases: the carotid's 0.187 mm asked read 0.245 mm, 1.31x), so the size
#: handed to Netgen is the planned edge over it. One size everywhere is Netgen's own ceiling, and its edges come out at it
#: (lab, 22 Dec: 2.29 mm asked was built 1.73 mm, 1.8 times the cells)
EDGE_PER_H = 1.35
#: Netgen's shortest edge (minedgelen): this share of the plan's smallest size (said in plan_words)
MIN_EDGE_SHARE = 0.05
#: NG-4: the plan never coarsens below the gate's floor plus this margin
CELLS_ACROSS_MIN = 12.5
#: NG-4: the size the plan aims under before it gives up cells across (never below the floor for
#: it): a tetrahedral fill's memory and single-thread time grow with its cells (an 8M-cell plan
#: ran a 20 GB lab slot out of memory), and the floor is the bar, not the budget
SOFT_BUDGET = 4_000_000
#: NG-2
CEILING_DIVISIONS = 8.0
GRADING = 0.3
#: Netgen cuts the surface into faces where two triangles meet sharper than this (degrees): its own default
EDGE_ANGLE = 30.0
#: NG-3
DEFAULT_LAYERS = 5
GROWTH = 1.2
LAYER_STACK = 0.6
#: a size file of at most this many wall points (Netgen reads it point by point)
SIZE_POINTS_MAX = 40_000
#: cells per unit volume of a Netgen fill at edge length h, measured on the lab cases: ~ c / h^3
TET_DENSITY = 7.5
#: wall triangles per unit area at edge length h: ~ c / h^2 (equilateral: 2.31)
TRI_DENSITY = 2.6
#: cells a fine place of the wall costs per unit area over h^2, beside its prisms: the tetrahedra between it and the wide
#: passage, whose size grows by GRADING away from it (TET_DENSITY / (2 GRADING))
GRADED_DENSITY = TET_DENSITY / (2.0 * GRADING)


def _area_percentile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    o = np.argsort(values)
    c = np.cumsum(weights[o])
    if not len(c) or c[-1] <= 0:
        return float(np.median(values)) if len(values) else 0.0
    return float(values[o][min(len(o) - 1, int(np.searchsorted(c, q / 100.0 * c[-1])))])


def _point_areas(pts: np.ndarray, faces: np.ndarray) -> np.ndarray:
    a = 0.5 * np.linalg.norm(np.cross(pts[faces[:, 1]] - pts[faces[:, 0]],
                                      pts[faces[:, 2]] - pts[faces[:, 0]]), axis=1)
    out = np.zeros(len(pts))
    for k in range(3):
        np.add.at(out, faces[:, k], a / 3.0)
    return out


def closed_volume(tris: np.ndarray) -> float:
    """The volume a closed triangle surface bounds (divergence theorem), its sign dropped."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    return float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0)


def estimate_cells(volume: float, wall_area: float, h_typ: float, layers: int) -> int:
    tets = TET_DENSITY * volume / max(h_typ, 1e-12) ** 3
    prisms = layers * TRI_DENSITY * wall_area / max(h_typ, 1e-12) ** 2
    return int(tets + prisms)


#: NG-4: the clearances' cells may be this share of the budget even when the passages take all of it
CLEARANCE_BUDGET = 0.1


def _clearances_within(h: np.ndarray, areas: np.ndarray, at: np.ndarray, most: float, layers: int, cells: float
                       ) -> tuple[np.ndarray, float]:
    """(the sizes with those at the clearances `at` no finer than `cells` cells pay for, the smallest size that left - 0.0
    when they stand as asked). A count goes with 1/h^2, so one slit of 0.001 mm asks for more than every passage together
    (a pneumatic shaper, 22 Dec: 1.7 billion triangles). Never made coarser than `most`, the narrowest passage's size."""
    per = layers * TRI_DENSITY + GRADED_DENSITY

    def count(low: float) -> float:
        return float((areas[at] / np.maximum(h[at], low) ** 2).sum() * per)
    least = float(np.min(h[at]))
    if least >= most or count(least) <= cells:
        return h, 0.0
    low = next((float(x) for x in np.geomspace(least, most, 40) if count(float(x)) <= cells), float(most))
    out = h.copy()
    out[at] = np.maximum(h[at], low)
    return out, low


def make_plan(*, wall_points: np.ndarray, wall_faces: np.ndarray, radius: np.ndarray,
              port_diameters: list[float], volume: float, wall_area: float, walls: list[str],
              layers: int, cell_limit: int, size: float | None = None, soft_budget: int | None = None, user_budget: bool = False, target_cells: int | None = None,
              first_layer: float | None = None, layer_stack: float | None = None,
              growth: float = GROWTH, stack_share: float = 1.0, limit_growth: bool = True,
              feature_angle: float | None = None, part_sheets: bool = False) -> dict:
    """The plan (NG-1..NG-5) from the measured field; pure, so tests pin every rule.

    The keywords after `cell_limit` carry the engineer's commands (engineer/routes/netgen_cfd); with none given the
    plan is exactly the rules' own:
    `size` is every edge's own (metres, as built), `soft_budget` replaces NG-4's
    budget (and with `user_budget` it is the user's count: it may coarsen below the floor, said),
    `target_cells` refines toward the user's count, `first_layer` / `layer_stack` / `growth` set the
    prism stack, `stack_share` builds it that much lower (0 to 1). `limit_growth` False lets a stack grow on where Netgen
    would stop it for running into another wall; `feature_angle` is the angle (degrees) past which two triangles meet at
    an edge of the surface (Netgen's own when None); `part_sheets` sets the wall's sheets a hair apart where they touch."""
    pts = np.asarray(wall_points, float)
    r = np.asarray(radius, float)
    areas = _point_areas(pts, np.asarray(wall_faces, np.int64))
    d_max = max(port_diameters) if port_diameters else 2.0 * float(np.max(r))
    ceiling = d_max / CEILING_DIVISIONS
    across = CELLS_ACROSS
    notes: list[str] = []

    def sizes(n_across: float, scale: float = 1.0) -> np.ndarray:
        if size is not None:
            return np.full(len(r), float(size))
        return np.minimum(2.0 * r / (n_across * EDGE_PER_H), ceiling) * scale

    h = sizes(across)
    h_typ = _area_percentile(h, areas, 50.0)
    est = estimate_cells(volume, wall_area, h_typ, layers)
    scale = 1.0
    soft = min(cell_limit, SOFT_BUDGET if soft_budget is None else int(soft_budget))
    # the count the plan may not pass: the cell limit, or the commanded one (it wins over the floor)
    limit = min(cell_limit, soft) if user_budget else cell_limit
    # the user's own size holds every cell where it is: then no budget moves them (said by the caller)
    clamped = size is not None
    held = False
    if est > soft:
        # NG-4: first toward the floor across the passage (to the soft budget), then - only past the
        # cell limit - everything together
        for _ in range(8):
            if est <= soft or across <= CELLS_ACROSS_MIN:
                break
            across = max(CELLS_ACROSS_MIN, across * (est / soft) ** (-1.0 / 3.0) / 1.01)
            h_was, h = h, sizes(across)
            if clamped and np.array_equal(h, h_was):
                held = True
                break
            h_typ = _area_percentile(h, areas, 50.0)
            est = estimate_cells(volume, wall_area, h_typ, layers)
        if est > limit:
            # the estimate is part volume (h^-3), part wall (h^-2): a few steps settle it
            for _ in range(8):
                if est <= limit:
                    break
                scale *= (est / limit) ** (1.0 / 3.0) * 1.01
                h_was, h = h, sizes(across, scale)
                if clamped and np.array_equal(h, h_was):
                    held = True
                    break
                h_typ = _area_percentile(h, areas, 50.0)
                est = estimate_cells(volume, wall_area, h_typ, layers)
        if held:
            pass
        elif est > limit or scale != 1.0:
            notes.append(f"{'your cell count' if limit < cell_limit else 'the cell limit'} ({limit:,}) "
                         f"coarsens the narrowest passages to about {across / scale:.1f} cells across, "
                         f"under the {CELLS_ACROSS_MIN:g} the plan aims for")
        else:
            notes.append(f"the plan's budget ({soft:,} cells) lowers it to {across:.1f} cells "
                         "across the local passage")
    if target_cells and est < 0.9 * float(target_cells):
        # the user's cell count above the plan's: finer across the passage until the estimate reaches it
        goal = min(float(target_cells), float(cell_limit))
        for _ in range(8):
            if est >= 0.9 * goal:
                break
            across *= (goal / max(est, 1)) ** (1.0 / 3.0) * 1.01
            h_was, h = h, sizes(across, scale)
            if clamped and np.array_equal(h, h_was):
                held = True
                break
            h_typ = _area_percentile(h, areas, 50.0)
            est = estimate_cells(volume, wall_area, h_typ, layers)
        if not held:
            notes.append(f"your cell count ({int(target_cells):,}) refines it to {across:.1f} cells across the "
                         "local passage")
    # NG-4: the clearances, apart from the passages they open into
    split = clearance_split(r, areas)
    main = ~split["mask"] if split is not None else np.ones(len(h), dtype=bool)
    h_narrow = _area_percentile(h[main], areas[main], 5.0)
    if split is not None and not held and size is None:
        h, said = _clearances_within(h, areas, ~main, h_narrow, layers, max(soft - est, CLEARANCE_BUDGET * soft))
        if said:
            notes.append(f"{100.0 * split['wall_share']:.2g}% of the wall stands in places down to "
                         f"{2e3 * split['narrowest']:.2g} mm wide, a twentieth of the passage or less: their cells are "
                         f"{said * EDGE_PER_H * 1e3:.2g} mm and up, fewer than {CELLS_ACROSS_MIN:g} across them")
    h_min = float(np.min(h))
    geo = sum(float(growth) ** k for k in range(max(layers, 1)))
    stack = LAYER_STACK * h_narrow if layer_stack is None else float(layer_stack)
    if first_layer is not None and layers > 0:
        first = float(first_layer)
        if layer_stack is None:
            stack = first * geo
    else:
        first = stack / geo if layers > 0 else 0.0
    first, stack = first * float(stack_share), stack * float(stack_share)
    maxh = float(size if size is not None else min(ceiling * scale, np.max(h)))
    return {
        "rule": "NG-1..NG-5", "cells_across": round(across, 2), "scale": round(scale, 4),
        "ceiling_m": ceiling, "h_typ_m": h_typ, "h_narrow_m": h_narrow, "h_min_m": h_min,
        "maxh_m": maxh, "min_edge": h_min * MIN_EDGE_SHARE, "grading": GRADING,
        "layers": layers, "first_layer_m": first, "growth": growth, "layer_stack_m": stack,
        "walls": walls, "estimated_cells": est, "cell_limit": cell_limit, "notes": notes,
        "volume_m3": volume, "wall_area_m2": wall_area, "limit_growth": bool(limit_growth),
        "feature_angle": EDGE_ANGLE if feature_angle is None else float(feature_angle), "part_sheets": bool(part_sheets),
        "sizes": h, "edge_per_h": 1.0 if clamped else EDGE_PER_H,
        # the user's size held every cell against a budget or a count (the caller says so)
        **({"sizes_held": held} if clamped else {}),
    }


def write_plan(ws: Path, plan: dict, wall_points: np.ndarray) -> dict:
    """netgen_spec.json (everything but the per-point sizes) and the size file (a bounded, evenly
    thinned sample of the wall points and their sizes)."""
    h = np.asarray(plan.pop("sizes"), float)
    pts = np.asarray(wall_points, float)
    if len(pts) > SIZE_POINTS_MAX:
        keep = np.linspace(0, len(pts) - 1, SIZE_POINTS_MAX).astype(np.int64)
        pts, h = pts[keep], h[keep]
    with open(ws / SIZE_FILE, "w", encoding="utf-8") as fh:
        fh.write(f"{len(pts)}\n")
        for p, s in zip(pts, h):
            fh.write(f"{p[0]:.10g} {p[1]:.10g} {p[2]:.10g} {s:.10g}\n")
        fh.write("0\n")
    plan["size_points"] = int(len(pts))
    (ws / SPEC_FILE).write_text(json.dumps(plan, indent=1, default=float))
    return plan


def size_at(ws: Path, places: list[dict], size: float) -> tuple[int, int]:
    """(the plan's own size points brought to `size`, the points added) for `places` (metres): {"box"}, {"sphere"},
    {"cylinder"}, {"cone"} as engines/snappy/sized_places has them, or {"triangles": (n, 3, 3)} of a surface. NETGEN HOLDS A
    SIZE ONLY AT THE POINTS OF ITS SIZE FILE and lets it grow by GRADING away from each, so a place is filled with points one
    cell apart (further apart where that would be more than SIZE_POINTS_MAX)."""
    from meshpipeline.engines.netgen.netgen_mesh import sample_triangles
    f = Path(ws) / SIZE_FILE
    rows = np.array([[float(v) for v in ln.split()] for ln in f.read_text().splitlines()[1:-1]]).reshape(-1, 4)
    near, new = np.zeros(len(rows), dtype=bool), []
    for w in places:
        gap = float(size)
        if (tris := w.get("triangles")) is not None:
            while True:
                p = sample_triangles(np.asarray(tris, float), gap)[0]
                p = p[np.unique(np.floor(p / gap).astype(np.int64), axis=0, return_index=True)[1]]
                if len(p) <= SIZE_POINTS_MAX:
                    break
                gap *= 1.5
            from scipy.spatial import cKDTree
            near |= cKDTree(p).query(rows[:, :3])[0] <= gap
        else:
            lo, hi, holds = _region(w)
            while float(np.prod(np.ceil((hi - lo) / gap) + 1)) > SIZE_POINTS_MAX:
                gap *= 1.1
            ax = [np.linspace(a, b, int(np.ceil((b - a) / gap)) + 1) for a, b in zip(lo, hi, strict=True)]
            p = np.stack(np.meshgrid(*ax, indexing="ij"), axis=-1).reshape(-1, 3)
            p = np.vstack([p[holds(p)], (lo + hi) / 2])
            near |= holds(rows[:, :3])
        new.append(p)
    pts = np.concatenate(new) if new else np.zeros((0, 3))
    rows[near, 3] = size
    rows = np.vstack([rows, np.column_stack([pts, np.full(len(pts), float(size))])])
    f.write_text(f"{len(rows)}\n" + "".join(" ".join(f"{v:.10g}" for v in r) + "\n" for r in rows) + "0\n")
    spec = json.loads((Path(ws) / SPEC_FILE).read_text())
    spec["min_edge"] = min(float(spec["min_edge"]), float(size) * MIN_EDGE_SHARE)
    (Path(ws) / SPEC_FILE).write_text(json.dumps(spec, indent=1, default=float))
    return int(near.sum()), len(pts)


def _region(w: dict) -> tuple[np.ndarray, np.ndarray, Callable[[np.ndarray], np.ndarray]]:
    """(the box round a region, metres, and which points lie in it)."""
    kind, v = next(iter(w.items()))
    v = np.asarray(v, float)
    if kind == "box":
        lo, hi = np.minimum(v[:3], v[3:]), np.maximum(v[:3], v[3:])
        return lo, hi, lambda p: ((p >= lo) & (p <= hi)).all(axis=1)
    if kind == "sphere":
        return v[:3] - v[3], v[:3] + v[3], lambda p: np.linalg.norm(p - v[:3], axis=1) <= v[3]
    a, along = v[:3], v[3:6] - v[:3]
    r1, r2 = v[6], v[7] if len(v) > 7 else v[6]
    long2 = float(along @ along) or 1e-300

    def holds(p: np.ndarray) -> np.ndarray:
        at = (p - a) @ along / long2
        off = np.linalg.norm(p - a - np.outer(at, along), axis=1)
        return (at >= 0) & (at <= 1) & (off <= r1 + (r2 - r1) * at)
    return np.minimum(a, v[3:6]) - max(r1, r2), np.maximum(a, v[3:6]) + max(r1, r2), holds


def plan_words(plan: dict) -> str:
    """The plan in one plain sentence for the run's record."""
    n = int(plan.get("layers") or 0)
    lay = (f"{n} prism layers, {plan['layer_stack_m'] * 1e3:.3g} mm thick" if n else "no prism layers")
    # cfd R9 (20 Dec): the sizes as built - each is handed to Netgen EDGE_PER_H times smaller, since its edges come
    # out that much longer than asked - and its shortest edge, said, so a commanded size reads as it is built
    k = float(plan["edge_per_h"])
    cells = (f"every cell about {plan['maxh_m'] * k * 1e3:.3g} mm, as it was set (" if k == 1.0 else
             f"about {plan['cells_across']:g} cells across every passage (cells about {plan['h_narrow_m'] * k * 1e3:.3g}-"
             f"{plan['maxh_m'] * k * 1e3:.3g} mm as built: each size is handed to Netgen {k:g} times smaller, as its edges "
             "come out that much longer than asked, and ")
    s = (f"Netgen: {cells}no edge under {MIN_EDGE_SHARE:g} of the smallest), {lay}, about "
         f"{int(plan['estimated_cells']):,} cells")
    if plan.get("notes"):
        s += "; " + "; ".join(plan["notes"])
    return s + "."


#: what the mesh machine receives of a planned case (the staged boundary, the plan, the size file, the case files)
PAYLOAD = ("fluid_boundary.stl", SPEC_FILE, SIZE_FILE, "system", "port_declaration.json", "patches_contract.txt",
           "engine_params.json",
           "flow_topology", "input_kind", "purpose", "port_openings.json", "netgen_staging.json")


def plan_staged(ws: Path, intake_patches: list | None, *, layers: int, **inputs) -> dict | None:
    """Measure the staged boundary in `ws` and write its plan there (NG-1..NG-5): `layers` and `inputs` (make_plan's
    keywords: size, soft_budget / user_budget / target_cells, first_layer / layer_stack / growth) are the
    engineer's commands, carried out by the plan; what is not given is the rules' own. None when the boundary cannot
    be read."""
    import meshpipeline.settings.policy as polcfg
    from meshpipeline.engines.netgen.staging import read_staging, staged_patch_files, staged_triangles
    from meshpipeline.engines.passage import staged_passage_field
    ws = Path(ws)
    rec = read_staging(ws)
    if not rec:
        return None
    solids, tris = staged_triangles(ws)
    if not len(tris):
        return None
    files = staged_patch_files(ws, rec)
    field = staged_passage_field(rec, {k: str(v) for k, v in files.items()}, "wall", list(intake_patches or []),
                                 read_sharp_edges=True, own_passage=True)
    if field is None:
        return None
    pts, faces, radius = field
    wall_name = str(rec.get("wall_name") or "wall")
    walls = sorted({wall_name, *[k for k in solids if k == "wall" or k == wall_name]})
    ports = [o for _k, o in (rec.get("openings") or {}).items() if isinstance(o, dict)]
    diam = [2.0 * float(np.sqrt(float(o.get("flow_area") or o.get("area") or 0.0) / np.pi))
            for o in ports if float(o.get("flow_area") or o.get("area") or 0.0) > 0.0]
    wall_tris = np.concatenate([v for k, v in solids.items() if k in walls]) if walls else tris
    wall_area = float(0.5 * np.linalg.norm(np.cross(wall_tris[:, 1] - wall_tris[:, 0],
                                                    wall_tris[:, 2] - wall_tris[:, 0]), axis=1).sum())
    plan = make_plan(wall_points=pts, wall_faces=faces, radius=radius, port_diameters=diam,
                     volume=closed_volume(tris), wall_area=wall_area, walls=walls,
                     cell_limit=int(polcfg.CELL_HARD_LIMIT), layers=int(layers), **inputs)
    return write_plan(ws, plan, pts)
