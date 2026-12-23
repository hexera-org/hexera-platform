# Responsibility: Turn a closed CAD body in external flow into the body-fitted plan: the wall cell size, the growth into the air, the far-field and wake boxes, the prism-layer stack, the cell estimate - and say which route's mesh is delivered.
# Owns: the sizing rule (PLAN-cfd-9), the layer stack on this route (CFDREQ-55), the plain words, bodyfit_spec.json.
# Boundaries: pure and deterministic - numbers in, numbers out; it reads and writes no mesh. The measuring is engines/bodyfit/staging.py's, the meshing engines/bodyfit/bodyfit_mesh.py's.
# Collaborates with: engines/bodyfit/driver.py (makes the plan), engines/bodyfit/runner.py (builds it), engineer/routes/hexcore.py (Opus's layer commands).
"""THE BODY-FITTED PLAN, in rules.

PLAN-cfd-9  THE WALL CELL FROM THE BODY, ITS THIN PARTS AND ITS CURVES. The wall triangles are
            D / WALL_DIVISIONS on a body whose largest extent is D (its size, never its length along
            the flow: a rotor is thin along the flow and wide across it, and sizing it on its 19 mm
            length gave 10.5 M cells in the lab), no wider than 1 / WIDTH_CELLS (4) times the body's
            narrowest width (the 5th percentile by area of the solid's thickness or a gap between
            its parts, measured on the staged surface; the thin parts' edges are finer by
            PLAN-cfd-10), and never under D / MIN_WALL_DIVISIONS.
            Curved faces get CURVATURE_POINTS triangles round a full circle; short CAD edges carry
            their own small size inward. Into the air the cells grow by GROWTH_RATE of the distance
            from the wall, to FAR_RULERS of the body's ruler at the far field; the near wake (the
            body's cross-section, WAKE_RULERS long behind it) keeps cells of the ruler over
            WAKE_CELLS_PER_RULER. THE PART DECIDES THE CELLS (founder, 30 Nov; RUN-18): no fixed aim of
            hex core's own - the plan is built to what the part needs up to the cells built without asking
            (settings CELL_BUILD_WITHOUT_ASKING, 20 M, held to the largest machine: cell_aim); a cell count the
            user typed wins. Only past that is the wall cell made coarser until the estimate fits, and the plan
            says so with the number the part needs.
PLAN-cfd-10 THE WALL IS FINER AT THE BODY'S SHARP EDGES AND TIGHT CURVES (engines/bodyfit/edge_sizing).
            A CAD curve between two wall faces turning by more than 30 degrees gets a quarter of the
            wall cell (half the local thickness when thinner, never under an eighth), growing back at
            GROWTH_RATE and nothing past that reach (no spreading across faces). Curved faces get
            CURVATURE_POINTS (48) per turn. The wall refit never raises the smallest size past the
            finest edge cell. The estimate counts the edge bands (edge_triangles).
CFDREQ-55   THE LAYER STACK. Every hex core build is Opus's: the engineer's layer commands set the
            stack (engineer/routes/hexcore), written over this plan's own. With nothing set:
            DEFAULT_LAYERS layers growing DEFAULT_GROWTH, the last one LAST_LAYER_REL of the wall cell
            (a count or growth set without a height keeps that last layer: follow_wall).
LAD-cfd-17  ONE WAY, ONCE. The layers are built the one way the plan and Opus's commands say (spot_fill._way); no second
            method is run beside it and none is picked over it. A mesh with no broken cell is delivered with its
            checks said; anything else stops the build at its place.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

SPEC_FILE = "bodyfit_spec.json"
RULE_SIZE = "PLAN-cfd-9"
RULE_EDGES = "PLAN-cfd-10"
RULE_LAYERS = "CFDREQ-55"
RULE_ROUTES = "LAD-cfd-17"

#: PLAN-cfd-9
WALL_DIVISIONS = 64.0
MIN_WALL_DIVISIONS = 400.0
#: the wall cell against the body's narrowest width: at most 4 times it (0.25 cells across). The thin parts' own
#: edges are finer still: PLAN-cfd-10's edge cell there is half the local thickness (edge_sizing.edge_size, floored
#: at the wall cell / 8 = width / 2), so the whole wall need not be that fine. At 0.5 (twice the width) a
#: 7-blade propeller's 0.054 mm blade edges made every wall cell 0.108 mm (about 13 M cells), and the edge test's
#: finer bands came on top (the wide test of 2 Dec: external parts x2.5 cells, heat sinks x4, rotors x3.9)
WIDTH_CELLS = 0.25
MIN_SIZE_DIVISIONS = 4000.0
#: PLAN-cfd-10: triangles round a full circle on curved faces (0.13 x the radius where that is under the wall cell:
#: leading edges, fillets). The wall cell caps every triangle, so big panels are untouched. Under the old 4 M aim the
#: lab wing's wall then passed its budget and the refit coarsened every curved detail (leading edge 0.06 -> 0.47 mm);
#: with the aim at what the part needs (cell_aim) and the refit stopped at the finest edge cell, the curves keep it
CURVATURE_POINTS = 48
GROWTH_RATE = 0.15
FAR_RULERS = 0.5
FAR_SPAN_DIVISIONS = 15.0
WAKE_RULERS = 2.0
WAKE_CELLS_PER_RULER = 32.0
#: how much coarser the wall cell may be made to keep the plan to its cells (cell_aim, or the user's count)
MAX_COARSEN = 4.0
#: CFDREQ-55, with nothing asked
DEFAULT_LAYERS = 5
DEFAULT_GROWTH = 1.2
LAST_LAYER_REL = 0.4

#: the cell estimate: a wall triangle of size h covers TRI_AREA_PER_H2 h^2 and carries its prisms; a regular
#: tetrahedron of edge s fills TET_VOLUME_PER_S3 s^3, and gmsh's fill makes about TETS_PER_VOLUME times as many
#: (calibrated on the lab bodies)
TRI_AREA_PER_H2 = 0.433
TET_VOLUME_PER_S3 = 0.118
TETS_PER_VOLUME = 0.4


def wall_size(extent_m: float, width_p5_m: float | None) -> tuple[float, str]:
    """PLAN-cfd-9: (the wall cell in metres, what set it)."""
    d = float(extent_m)
    h = d / WALL_DIVISIONS
    why = f"the body's size ({_mm(d)}) over {WALL_DIVISIONS:g}"
    if width_p5_m and width_p5_m > 0.0 and width_p5_m / WIDTH_CELLS < h:
        h = float(width_p5_m) / WIDTH_CELLS
        why = f"four times the body's narrowest width ({_mm(width_p5_m)}), its thin edges finer"
    floor = d / MIN_WALL_DIVISIONS
    if h < floor:
        h, why = floor, f"the body's size over {MIN_WALL_DIVISIONS:g} (its narrowest width asked for finer)"
    return h, why


def far_size(ruler_m: float, wall_m: float, span_m: float | None = None) -> float:
    """The far cell: FAR_RULERS of the ruler, or the box's largest span over FAR_SPAN_DIVISIONS when that is larger
    (the shared box is 30 rulers long; the cells grow to it from the body, as gmsh's external fill always has)."""
    far = FAR_RULERS * float(ruler_m)
    if span_m:
        far = max(far, float(span_m) / FAR_SPAN_DIVISIONS)
    return max(float(wall_m), far)


def wake_size(ruler_m: float, wall_m: float) -> float:
    return max(2.0 * float(wall_m), float(ruler_m) / WAKE_CELLS_PER_RULER)


def wake_box(body_min, body_max, axis: int, sign: int, ruler_m: float, dmin, dmax) -> tuple[list, list]:
    """The near wake: the body's cross-section grown by a tenth of the ruler, from the body's back to
    WAKE_RULERS rulers behind it, inside the domain."""
    lo = [float(v) for v in body_min]
    hi = [float(v) for v in body_max]
    pad = 0.1 * float(ruler_m)
    for j in range(3):
        if j != axis:
            lo[j] -= pad
            hi[j] += pad
    if sign > 0:
        lo[axis] = float(body_min[axis])
        hi[axis] = float(body_max[axis]) + WAKE_RULERS * float(ruler_m)
    else:
        hi[axis] = float(body_max[axis])
        lo[axis] = float(body_min[axis]) - WAKE_RULERS * float(ruler_m)
    lo = [max(a, float(b)) for a, b in zip(lo, dmin, strict=True)]
    hi = [min(a, float(b)) for a, b in zip(hi, dmax, strict=True)]
    return lo, hi


def estimate_cells(*, wall_area_m2: float, wall_m: float, layers: int, far_m: float, domain_min, domain_max,
                   wake_min, wake_max, wake_m: float, growth_rate: float = GROWTH_RATE, edge_m: float = 0.0,
                   curve_triangles: float = 0.0) -> int:
    """The planned cells: the prisms on the wall triangles; the tetrahedra of the graded fill, counted shell by
    shell round a sphere of the body's wetted area (cell h + rate x distance) out to the far cells, then the rest
    of the box at the far cell; and the near wake's box at its own cell. PLAN-cfd-10: `edge_m` metres of sharp edge
    add their finer bands' triangles (edge_triangles); PLAN-cfd-902: `curve_triangles` the curved faces' finer cells
    (edge_sizing.curve_extra_triangles) - both as the wall meshes them (FINE_WALL_FACTOR), each with its prisms and
    FILL_PER_FINE_TRIANGLE fill cells over it."""
    h, g, far = float(wall_m), float(growth_rate), max(float(far_m), float(wall_m))
    area = float(wall_area_m2)
    tris = area / (TRI_AREA_PER_H2 * h ** 2)
    r = math.sqrt(area / (4.0 * math.pi))
    d_far = (far - h) / g if g > 0 else 0.0
    steps = 400
    dd = d_far / steps if d_far > 0 else 0.0
    near = 0.0
    for k in range(steps):
        d = (k + 0.5) * dd
        near += 4.0 * math.pi * (r + d) ** 2 * dd / (TET_VOLUME_PER_S3 * (h + g * d) ** 3)
    box = 1.0
    for a, b in zip(domain_min, domain_max, strict=True):
        box *= max(0.0, float(b) - float(a))
    inside = 4.0 / 3.0 * math.pi * (r + d_far) ** 3
    rest = max(0.0, box - inside) / (TET_VOLUME_PER_S3 * far ** 3)
    wake_vol = 1.0
    for a, b in zip(wake_min, wake_max, strict=True):
        wake_vol *= max(0.0, float(b) - float(a))
    wake = wake_vol / (TET_VOLUME_PER_S3 * float(wake_m) ** 3)
    edge = fine_triangles(edge_m, h, curve_triangles, g) * (max(0, int(layers)) + FILL_PER_FINE_TRIANGLE)
    return int(tris * max(0, int(layers)) + TETS_PER_VOLUME * (near + rest + wake) + edge)


#: PLAN-cfd-902: the wall as gmsh meshes it against the count read off the staged triangles - the sharp edges' bands
#: and the curved faces' cells together, 1.54 / 1.33 / 1.27 times that count on the Windsor body, the notched body
#: and the car with wheels (lab, 3 Dec: 112,962 / 69,438 / 151,254 wall triangles built; at 1.4 the walls are read
#: at 0.92 / 1.04 / 1.09 of what was built); the plain wall cells read 1.13 times their count and are left as they are
FINE_WALL_FACTOR = 1.4
#: ...and the cells each such finer wall triangle brings besides its prisms: the fill's tetrahedra over it, graded back
#: to the plain wall's (the Windsor body's route P on the old wall: 4.1 tetrahedra per wall triangle past the plan)
FILL_PER_FINE_TRIANGLE = 4.0


def fine_triangles(edge_m: float, wall_m: float, curve_triangles: float = 0.0, growth_rate: float = GROWTH_RATE
                   ) -> float:
    """PLAN-cfd-10 + PLAN-cfd-902: the wall triangles past the plain wall cells - the sharp edges' bands and the curved
    faces' finer cells - as the wall meshes them."""
    return FINE_WALL_FACTOR * (edge_triangles(edge_m, wall_m, growth_rate) + max(0.0, float(curve_triangles)))


def edge_triangles(edge_m: float, wall_m: float, growth_rate: float = GROWTH_RATE) -> float:
    """PLAN-cfd-10: the wall triangles `edge_m` metres of sharp edge add over a wall of `wall_m` (its edge cells a
    quarter of the wall cell, growing back at the plan's rate)."""
    from meshpipeline.engines.bodyfit.edge_sizing import extra_triangles
    return extra_triangles(float(edge_m or 0.0), float(wall_m), float(growth_rate))


def own_first(wall_m: float, growth: float, n: int, room_m: float = math.inf, last_rel: float = LAST_LAYER_REL) -> float:
    """The first layer where nobody asked for one: the last layer `last_rel` of the wall cell, and the whole stack
    no taller than `room_m`, what the wall's columns have room for - so the first layer said is the one built. (22 Dec:
    cells of 8 mm in a bore 10 mm in radius planned 11.5 mm of layers from 1.54 mm; the wall got 4.0 from 0.80.)"""
    return min(last_rel * float(wall_m) / float(growth) ** (n - 1), float(room_m) / stack_height(1.0, growth, n))


def asked_first(wall_m: float | None, growth: float, n: int, *, first: float | None = None, total: float | None = None,
                room_m: float = math.inf, last_rel: float = LAST_LAYER_REL) -> tuple[float, bool]:
    """(the first layer of a stack, whether it is the mesher's own): the one asked, else the one that makes the height
    asked, else own_first. Lengths all in one unit; 0.0 with no layers, or while the wall cell is not known."""
    if n <= 0:
        return 0.0, False
    if first or total:
        return (float(first), False) if first else (float(total or 0.0) / stack_height(1.0, growth, n), False)
    return (own_first(wall_m, growth, n, room_m, last_rel) if wall_m else 0.0), True


def follow_wall(spec: dict[str, Any]) -> dict[str, Any]:
    """THE FIRST LAYERS NOBODY ASKED FOR, FOR THE WALL CELL THE PLAN HAS NOW (`first_own`, a group's and the rest's
    alike), and the plan's words for its layers. (22 Dec, a propeller's 15 layers growing 1.25 on 2.1 mm cells were
    given the first layer of 5 growing 1.2: 45 mm of layers, the last 4.4 cells tall, where the rule Opus reads - the
    last 0.4 of the wall cell - makes 4.1 mm; and a size set on the wall left it where it was.)"""
    wall, room = float(spec.get("wall_m") or 0.0), float(spec.get("layer_room_m") or math.inf)
    groups = [dict(g) for g in spec.get("layer_groups") or []]
    rest = {"count": spec.get("layers_rest"), "growth": spec.get("layers_rest_growth"), "first_own": spec.get("layers_rest_first_own"),
            "first_m": spec.get("layers_rest_first_m")} if groups else \
        {"count": spec.get("layers"), "growth": spec.get("layer_growth"), "first_own": spec.get("first_own"), "first_m": spec.get("first_m")}
    stacks = [s for s in (*groups, rest) if int(s.get("count") or 0) > 0]
    for s in stacks:
        if s.get("first_own") and wall > 0.0:
            s["first_m"] = own_first(wall, float(s["growth"]), int(s["count"]), room)
    if groups:
        spec.update(layer_groups=groups, layers_rest_first_m=rest["first_m"])
    if stacks:
        spec["first_m"] = max(float(s["first_m"] or 0.0) for s in stacks)
    spec["layer_words"] = layers_said(spec, stacks)
    return spec


def layers_said(spec: Mapping[str, Any], stacks: list[Any]) -> str:
    """The plan's layers in words, each place's own when they differ."""
    whose = " (the engineer's layers)" if spec.get("layers_typed") or spec.get("layer_treatment") == "engineer" else ""
    if not stacks:
        return "no boundary layers"
    if not spec.get("layer_groups"):
        s = stacks[0]
        return f"{int(s['count'])} layers growing {float(s['growth']):.3g}, the first {_mm(float(s['first_m'] or 0.0))} high{whose}"
    each = [f"{int(s['count'])} on {', '.join(s['faces']) if s.get('faces') else 'the rest of the wall'} (first "
            f"{_mm(float(s['first_m'] or 0.0))}, growing {float(s['growth']):g})" for s in stacks]
    bare = [", ".join(g["faces"]) for g in spec["layer_groups"] if int(g.get("count") or 0) <= 0]
    if not int(spec.get("layers_rest") or 0):
        bare.append("the rest of the wall")
    return f"layers {'; '.join([*each, *(f'none on {b}' for b in bare)])}{whose}"


def default_stack(wall_m: float, room_m: float = math.inf) -> tuple[int, float, float]:
    """CFDREQ-55 with nothing asked: (layers, first height, growth). `room_m`: own_first."""
    n, g = DEFAULT_LAYERS, DEFAULT_GROWTH
    return n, own_first(wall_m, g, n, room_m), g


def stack_height(first_m: float, growth: float, n: int) -> float:
    g = float(growth)
    return float(first_m) * n if g <= 1.0001 else float(first_m) * (g ** n - 1.0) / (g - 1.0)


def layer_plan(wall_m: float, room_m: float = math.inf) -> dict:
    """CFDREQ-55: {layers, first_m, first_own, growth, treatment} - the default stack for this wall cell (the engineer's
    layers are written over it: engineer/routes/hexcore.plan_overrides, hexcore_internal; the words: follow_wall)."""
    n, first, g = default_stack(wall_m, room_m)
    return {"layers": n, "first_m": first, "first_own": True, "growth": g, "treatment": "ours"}


def cell_aim() -> int:
    """PLAN-cfd-9 + RUN-18: the cells a hex core plan grows to with no question - the cells built without asking
    (settings CELL_BUILD_WITHOUT_ASKING, 20 M), held to what the largest machine carries. Hex core had its own fixed
    aim of 4 M (half the standard machine): on the 6-blade impeller of 1 Dec it made the wall cells 3.1 times
    coarser (1.74 to 5.47 mm) for a plan of 4.5 M."""
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.engines import cell_need as CN
    return int(min(CN.build_without_asking(), MM.ceiling_cells()))


def fit_budget(*, wall_m: float, budget: int, estimate) -> tuple[float, int, str]:
    """PLAN-cfd-9 over the cells: (wall cell, estimate, words) - the wall cell made coarser (at most MAX_COARSEN
    times) until `estimate(wall_m)` fits `budget` (cell_aim). The words say what the part needs at the wall cell it
    asked for - the engineer's count or wall size, written over the plan, has it finer."""
    h0 = float(wall_m)
    need = int(estimate(h0))
    h, est = h0, need
    while est > budget and h < MAX_COARSEN * h0:
        h *= 1.1
        est = int(estimate(h))
    words = ""
    if h > h0 * 1.0001:
        words = (f"the wall cells were made {h / h0:.2g} times coarser ({_mm(h0)} to {_mm(h)}): at {_mm(h0)} "
                 f"this part needs about {_cells(need)} cells, more than the {_cells(budget)} built without "
                 "asking; a count target or a wall size set on the build has it finer")
    return h, est, words


def cell_ceiling(spec: Mapping | None = None) -> int:
    """LAD-cfd-17 amended (RUN-18): the most cells a delivered route's mesh may have - the cells built without asking
    (cell_aim), or the user's own count (the plan's budget) when that is larger."""
    return max(cell_aim(), int((spec or {}).get("budget") or 0))


def past_ceiling(spec: Mapping, cells) -> dict:
    """A finished mesh past cell_ceiling, as facts ({} when it is within it): its cells, the ceiling, the wall cell it
    was built with and about the wall cell that would come to the ceiling (the cells go as its inverse square)."""
    n, most, h = int(cells or 0), cell_ceiling(spec), float(spec.get("wall_m") or 0.0)
    if n <= most:
        return {}
    return {"cells": n, "ceiling": most, **({"wall_mm": round(1e3 * h, 4), "wall_mm_at_ceiling":
                                             round(1e3 * h * (n / most) ** 0.5, 4)} if h > 0 else {})}


#: the ways the layers are built, and the plain name of each in the user's line
ROUTE_WORDS = {"A": "the layers grown on the wall",
               "P": "the layers built cell by cell", "P1": "the layers built cell by cell",
               "A2": "the layers thinned at the spots named",
               "T": "no layers", "T1": "no layers"}


def no_layer_words(any_pct) -> str:
    """The plain line on the wall left without layers (the census's share with at least one layer), or nothing."""
    if any_pct is None:
        return ""
    bare = max(0.0, 100.0 - float(any_pct))
    if bare < 0.1:
        return ""
    said = f"{bare:.1f}" if bare < 10 else f"{bare:.0f}"
    return (f"The layers stop at the sharp edges and tight corners of your part: {said}% of the wall has no "
            "layers there.")


#: LAD-cfd-tmp39, A THIN STACK IS SAID AS A PROBLEM: a delivered mesh with at least half the asked layers on less than
#: THIN_WALL_SHARE of its wall says so in its outcome words as a problem to fix, with the count asked, the median built
#: and that share - not only as figures in the record (joined rerun, 5 Dec: eight external meshes were delivered with a
#: median of 0-4 layers built of 3-14 asked, and nothing in their words said so)
THIN_WALL_SHARE = 50.0


def thin_layers_words(built) -> str:
    """LAD-cfd-tmp39: the problem sentence for a stack built thin (layer_census.built_layers' record), or ""."""
    if not isinstance(built, Mapping) or not built.get("asked"):
        return ""
    n = int(built["asked"])
    half = built.get("half_area_pct")
    tall = built.get("stack_half_height_pct")
    few = n >= 1 and half is not None and float(half) < THIN_WALL_SHARE
    # LAD-cfd-tmp40: the count kept on a stack far thinner than planned is a thin stack too
    low = tall is not None and float(tall) < THIN_WALL_SHARE and float(built.get("stack_planned_m") or 0.0) > 0
    if not few and not low:
        return ""
    bits = []
    if few and half is not None:                 # (few implies half)
        need = int(built.get("half_of_asked") or math.ceil(n / 2))
        med = built.get("median_built")
        bits.append(f"{n} layer{'s were' if n != 1 else ' was'} asked; only {float(half):.0f}% of the wall has at "
                    f"least {need}" + (f", and the middle value built is {int(med)}" if med is not None else ""))
    if low and tall is not None:                 # (low implies tall)
        bits.append(f"the layers were planned {_mm(float(built['stack_planned_m']))} deep; only {float(tall):.0f}% of "
                    f"the wall has at least half that, and the middle depth built is "
                    f"{_mm(float(built.get('stack_built_p50_m') or 0.0))}")
    text = "; ".join(bits)
    return ("Problem to fix: the wall layers came out thin on this mesh. " + text[0].upper() + text[1:]
            + ". The flow next to the wall will be less accurate where the layers are missing.")


def not_closed_words(loose_faces: int, open_edges: int) -> str:
    """The plain words when the CAD is not one closed solid (no other mesher is tried in its place: the engineer is
    told and decides)."""
    bits = []
    if loose_faces:
        bits.append(f"{loose_faces} loose face{'s' if loose_faces != 1 else ''}")
    if open_edges:
        bits.append(f"{open_edges} open edge{'s' if open_edges != 1 else ''}")
    has = f" (it has {' and '.join(bits)})" if bits else ""
    lead = f"Your file is not one closed solid{has}, so hex core cannot wrap it."
    return lead + " No other mesher was tried in its place: the file needs closing first, or another mesher."


def plan_words(plan: Mapping) -> str:
    # LAD-cfd-tmp3: "Hex core plan" only when the cubes are chosen for this plan (hexcore.choose); else what it builds
    from meshpipeline.engines import cell_census as CC
    from meshpipeline.engines.bodyfit import hexcore as HX
    # SETUP-tmp8: the line that says which way the flow was taken and how to change it, beside the size line
    flow = f". {plan['flow_words']}" if plan.get("flow_words") else ""
    if plan.get("ruler_flat") and plan.get("ruler_words"):
        # PLAN-cfd-new2: a body flat across the flow is measured across it, and the plan says so
        flow += f". The far field is measured in {plan['ruler_words']}"
    # cfd R8 (20 Dec): the planner's own coarsening of the default wall cell (fit_budget) is said while the wall cell is
    # still the one it coarsened to - a size or count the engineer set over the plan replaces both
    coarse = plan.get("coarsened") if plan.get("coarsened_m") and math.isclose(
        float(plan["wall_m"]), float(plan["coarsened_m"]), rel_tol=1e-6) else ""
    flow += f". {str(coarse)[:1].upper()}{str(coarse)[1:]}" if coarse else ""
    return (f"{CC.plan_lead(HX.choose(plan)[0])}: wall cells {_mm(plan['wall_m'])} ({plan.get('wall_why')}), growing into the air "
            f"to {_mm(plan['far_m'])}; {plan.get('layer_words')}; about {_cells(plan['estimated_cells'])} cells{flow}")


def write_spec(ws, plan: Mapping) -> dict:
    p = Path(ws) / SPEC_FILE
    p.write_text(json.dumps(dict(plan), indent=1, sort_keys=True, default=float))
    return dict(plan)


def read_spec(ws) -> dict:
    try:
        d = json.loads((Path(ws) / SPEC_FILE).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _mm(m: float) -> str:
    v = float(m) * 1000.0
    return f"{v:.3g} mm"


def _cells(n: float) -> str:
    n = float(n)
    return f"{n / 1e6:.2g} million" if n >= 1e6 else f"{int(round(n / 1000.0))} thousand"


__all__ = ["RULE_LAYERS", "RULE_ROUTES", "RULE_SIZE", "SPEC_FILE",
           "cell_aim", "cell_ceiling", "past_ceiling", "estimate_cells", "far_size", "fit_budget",
           "layer_plan", "not_closed_words", "plan_words", "read_spec", "wake_box", "wake_size",
           "wall_size", "write_spec"]
