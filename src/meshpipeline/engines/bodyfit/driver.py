# Responsibility: The hex core's planner round a body: measure the staged body and plan it (far field, wall cells, layers, budget) - the defaults the engineer's commands are written over (engineer/routes/hexcore). No run here: every CFD run is the engineer's (engines/cfd_engineer).
# Boundaries: deterministic; the rules are engines/bodyfit/plan.py's, the mesh the runner's. It publishes nothing itself but its plain lines - what the user reads of the mesh comes through finalize and the manifest.
# Collaborates with: engineer/routes/hexcore (plans each build with plan_case), engines/far_field.py (the box every external engine builds), engines/cfd_requirements.py (the user's asks), engines/bodyfit/runner.py.
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

def _names(patches) -> dict:
    """The patch names the intake approved: the body's wall, the far field, and an inlet and outlet when the
    box is split into them."""
    from meshpipeline.engines.ground_plane import is_ground
    walls = [str(p["name"]) for p in patches or () if isinstance(p, dict) and p.get("name")
             and str(p.get("type") or "") == "wall" and not is_ground(str(p["name"]), "wall")]
    def first(kind: str) -> str:
        return next((str(p["name"]) for p in patches or () if isinstance(p, dict) and p.get("name")
                     and str(p.get("type") or "") == kind), "")
    out = {"wall_name": walls[0] if walls else "body", "far_name": first("farfield") or "farfield"}
    if first("inlet") and first("outlet"):
        out.update(inlet_name=first("inlet"), outlet_name=first("outlet"))
    return out


def _box_fields(patches, ground: dict | None) -> dict:
    """LAD-cfd-912: the plan's box patches ({"box_patches": names, "box_roles": name -> approved type}, when split) and
    the sentence of which box is built and why."""
    from meshpipeline.engines.bodyfit import box_patches as BP
    names, words = BP.box_choice(patches, ground)
    out: dict = {"box_words": words, "rule_box": BP.RULE}
    if names:
        types = {str(p.get("name")): str(p.get("type") or "") for p in patches if isinstance(p, dict)}
        out.update(box_patches=names, box_roles={n: types.get(n, "") for n in names.values()})
    return out


def reference_length_words(ff: dict, bmin, bmax, ax: int) -> str:
    """Whose reference length the far field is measured in: the user's (they typed one, or it is not the body's own
    length along the flow), else the body's length along the flow - our default. A plan that carries
    `reference_length_typed` (or `reference_length_proposed`) is read by that flag; else the length is compared with
    the body's own (within REF_SAME)."""
    ref = ff.get("reference_length_m")
    if not ref:
        return "the body's length along the flow"
    if ff.get("reference_length_typed") is not None:
        typed = bool(ff.get("reference_length_typed"))
    elif ff.get("reference_length_proposed") is not None:
        typed = not bool(ff.get("reference_length_proposed"))
    else:
        own = float(bmax[ax]) - float(bmin[ax])
        typed = own <= 0 or abs(float(ref) - own) > REF_SAME * own
    return "your reference length" if typed else "the body's length along the flow (our default)"


#: a reference length within this share of the body's own length along the flow is that length (our default)
REF_SAME = 0.02

#: SETUP-tmp8 in the run: a job that reaches the plan with no flow axis (no confirmed set-up) took +x, whatever the
#: body's shape - a hull drawn along z was meshed with its flow across it. Now a long or flat body (geometry_fields.
#: long_axis) flows along its length there; any other keeps +x. geometry_fields.LONG_AXIS_ON = [False]: +x as before.
RULE_FLOW_LINE = "SETUP-tmp8"
#: the way to change it, for the engineer who reads the plan (engineer/tools set_flow); never words for the user to type
CHANGE_FLOW_WORDS = "the engineer's set_flow changes it"


def flow_axis_said(ff: dict, bmin, bmax, state=None) -> tuple[str, str]:
    """SETUP-tmp8: (the flow axis the plan builds along, the one plain line that says which way and how to change it).
    A declared axis is kept as declared (what the user confirmed or typed always wins); with none, a long or flat body
    flows along its length (a ground declared under that axis keeps +x), anything else along +x."""
    from meshpipeline.contracts import geometry_fields as GF
    from meshpipeline.engines.bodyfit import plan as P
    size = [float(b) - float(a) for a, b in zip(bmin, bmax, strict=True)]
    declared = str(ff.get("flow_axis") or "").strip().lower()
    if declared:
        letter = declared[-1:]
        ext = size["xyz".index(letter)] if letter in "xyz" else 0.0
        return declared, (f"The flow runs along {declared} as set before the run (the body is {P._mm(ext)} along it); "
                          f"{CHANGE_FLOW_WORDS}")
    got = GF.long_axis(size) if GF.LONG_AXIS_ON[0] else None
    if got:
        from meshpipeline.engines.ground_plane import floor_of, ground_patch_name
        if ground_patch_name((state or {}).get("intake_patches") or []):
            floor = floor_of((state or {}).get("up_axis"))
            if "xyz"[int(floor[0])] == got[0]:
                got = None
    if got:
        axis = "+" + got[0]
        kind = "long" if got[1] == "slender" else "flat"
        return axis, (f"The flow was taken along {axis}, the body's {P._mm(size['xyz'.index(got[0])])} length: nothing "
                      f"set a direction, and a {kind} body flows along its length; {CHANGE_FLOW_WORDS}")
    return "+x", f"The flow was taken along +x: nothing set a direction; {CHANGE_FLOW_WORDS}"


def _review_stl(ws: Path, tris, wall: str, far: str, dmin, dmax, ground: dict | None = None) -> None:
    """The reviewer's surface: the body under its wall name and the box under the far field's, its floor under the
    ground's when the body stands on one (metres)."""
    import numpy as np

    from meshpipeline.engines.bodyfit.runner import REVIEW_STL

    def solid(name, T) -> str:
        rows = [f"solid {name}"]
        for a, b, c in T:
            n = np.cross(np.asarray(b) - a, np.asarray(c) - a)
            ln = float(np.linalg.norm(n)) or 1.0
            rows.append(" facet normal {:.6e} {:.6e} {:.6e}\n  outer loop".format(*(n / ln)))
            rows += ["   vertex {:.9e} {:.9e} {:.9e}".format(*v) for v in (a, b, c)]
            rows.append("  endloop\n endfacet")
        rows.append(f"endsolid {name}")
        return "\n".join(rows) + "\n"
    lo, hi = np.asarray(dmin, float), np.asarray(dmax, float)

    def C(i, j, k):
        return np.array([(lo, hi)[i][0], (lo, hi)[j][1], (lo, hi)[k][2]])
    quads = [(C(0, 0, 0), C(0, 0, 1), C(0, 1, 1), C(0, 1, 0)), (C(1, 0, 0), C(1, 1, 0), C(1, 1, 1), C(1, 0, 1)),
             (C(0, 0, 0), C(1, 0, 0), C(1, 0, 1), C(0, 0, 1)), (C(0, 1, 0), C(0, 1, 1), C(1, 1, 1), C(1, 1, 0)),
             (C(0, 0, 0), C(0, 1, 0), C(1, 1, 0), C(1, 0, 0)), (C(0, 0, 1), C(1, 0, 1), C(1, 1, 1), C(0, 1, 1))]
    floor = 2 * int(ground["axis"]) + (0 if ground["side"] == "min" else 1) if ground else -1
    box = [t for i, q in enumerate(quads) if i != floor for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]
    text = solid(wall, tris) + solid(far, box)
    if ground:
        q = quads[floor]
        text += solid(str(ground["name"]), [(q[0], q[1], q[2]), (q[0], q[2], q[3])])
    (ws / REVIEW_STL).write_text(text)


class GroundUnusable(ValueError):
    """The declared ground cannot be laid with the flow as declared (the flow runs into it)."""


def ground_of(tris, state, flow_ax: int) -> dict | None:
    """LAD-cfd-20: THE GROUND THE INTAKE DECLARED, laid as the product lays it (engines/ground_plane, engines/ground_contact): the
    wall named ground (its name as the user wrote it), the box face under the up axis the user confirmed (INS-9), at
    the height the contact measure gives in that up frame - the lowest point of a body whose sides rise steeply from
    the floor, a little into one that curls down onto it (MIN_/MAX_PENETRATION_SHARE of its height, to
    MIN_CONTACT_ANGLE_DEG). None when no ground was declared."""
    from meshpipeline.engines.ground_contact import measure_contact
    from meshpipeline.engines.ground_plane import floor_of, ground_patch_name, to_up_frame, up_word
    name = ground_patch_name((state or {}).get("intake_patches") or [])
    if not name:
        return None
    floor = floor_of((state or {}).get("up_axis"))
    axis, side = int(floor[0]), str(floor[1])
    if int(flow_ax) == axis:
        letter = "xyz"[axis]
        raise GroundUnusable(
            f"The ground '{name}' lies under the body, across {letter} (up is {up_word(floor)}), but the flow was "
            f"declared along {letter} - into the ground. Say which way along the ground the flow travels, or say "
            f"which way is up in the file, or drop '{name}' if the body is free in the flow.")
    c = measure_contact(to_up_frame(tris, floor))
    return {"name": name, "axis": axis, "side": side,
            "at_m": float(c.floor_z) if side == "min" else -float(c.floor_z),
            "contact": c.kind, "penetration_m": float(c.penetration_m),
            "contact_angle_deg": float(c.contact_angle_deg), "capped": bool(c.capped)}


def may_wrap(state) -> bool:
    """LAD-cfd-30: the run allows the wrapped path - external flow (the hex core's wrap is always on). Whether the file
    needs it is measured where the mesh is built (engines/bodyfit/runner)."""
    flow = str((state or {}).get("flow_topology") or "")
    return flow in ("", "external")


def plan_case(ws: Path, state, *, wrap_reason: str = "") -> dict | None:
    """Measure the staged body and write the plan; None when there is no body to plan. `wrap_reason`: the file will be
    wrapped (LAD-cfd-30) - its narrowest width is not measured on the file's own triangles (overlapping shells read
    as widths near zero there), the wrap's size field follows its thin parts instead. The plan is the mesher's own
    default for this body: the engineer's commands are written over it (engineer/routes/hexcore.plan_overrides) - no
    reading of the user's words here."""
    import meshpipeline.settings.policy as polcfg
    from meshpipeline.engines import far_field as FF
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import staging as S
    from meshpipeline.engines.workspace_facts import read_far_field_request
    ws = Path(ws)
    tris = S.body_triangles(ws)
    if not len(tris):
        return None
    facts = S.surface_facts(tris)
    bmin, bmax = facts["bbox_min"], facts["bbox_max"]
    ff = read_far_field_request(ws)
    # SETUP-tmp8: the flow axis declared, else the body's length when it has one (said in one line with the size)
    flow_axis, flow_words = flow_axis_said(ff, bmin, bmax, state)
    ax, sign = FF.flow_axis_of(flow_axis)
    # PLAN-cfd-new2: a body flat across the flow (a rotor) is measured in its largest extent across it, said
    ref_m, flat, flat_words = FF.chosen_ruler(bmin, bmax, flow_axis, ff)
    margins = FF.margins_from(None, ff.get("requested_extents"), flat=flat)
    ruler = FF.ruler_of(bmin, bmax, flow_axis, ref_m)
    ruler_from = flat_words if flat else reference_length_words(ff, bmin, bmax, ax)
    # the layers keep the length their Reynolds number was always read on: a rotor's diameter is no wall length
    ruler_layers = FF.ruler_of(bmin, bmax, flow_axis, ff.get("reference_length_m"))
    layers_from = reference_length_words(ff, bmin, bmax, ax)
    dmin, dmax = FF.far_field_box(bmin, bmax, margins, flow_axis=flow_axis,
                                  reference_length_m=ref_m,
                                  up_axis=ff.get("up_axis") or (state or {}).get("up_axis"))
    dmin, dmax = list(dmin), list(dmax)
    ground = ground_of(tris, state, ax)
    fixed: set = set()
    if ground:
        # INS-9 and the snappy route's floor (snappy_runner._lay_floor): the box's floor under the confirmed up axis,
        # at the height the contact measure gives (a seated body's lowest point, a little into a grazing one); the
        # blockage growth never moves it
        (dmin if ground["side"] == "min" else dmax)[ground["axis"]] = ground["at_m"]
        fixed.add((ground["axis"], ground["side"]))
    blockage = FF.grow_for_blockage(dmin, dmax, ax, FF.projected_areas(tris)[ax], fixed=fixed, ruler_m=ruler)
    width = None if wrap_reason else S.narrowest_width(tris)
    h, why = P.wall_size(facts["extent"], width)
    h_min = max(facts["extent"] / P.MIN_SIZE_DIVISIONS, 0.0)
    # PLAN-cfd-9 + RUN-18: the part decides, up to the cells built without asking (the engineer's count is written over
    # it: hexcore.plan_overrides count_target)
    budget = P.cell_aim()
    n_guess = 10
    wmin, wmax = P.wake_box(bmin, bmax, ax, sign, ruler, dmin, dmax)

    span = max(float(b) - float(a) for a, b in zip(dmin, dmax, strict=True))
    # PLAN-cfd-10: the body's sharp edges (metres), measured on the staged triangles - their finer bands are priced
    from meshpipeline.engines.bodyfit.edge_sizing import sharp_length
    edge_m = sharp_length(tris)
    # PLAN-cfd-902: the curved faces' finer cells, read on the staged triangles once per wall cell tried
    from meshpipeline.engines.bodyfit.edge_sizing import curve_extra_triangles, curve_sizes
    try:
        c_sizes = curve_sizes(tris, points=P.CURVATURE_POINTS)
    except Exception:  # noqa: BLE001 - a body the read cannot follow is planned as before
        logger.warning("curve sizes not read on the staged body", exc_info=True)
        c_sizes = None
    curve_memo: dict[float, float] = {}

    def curve_tris(hh: float) -> float:
        if c_sizes is None:
            return 0.0
        if hh not in curve_memo:
            curve_memo[hh] = curve_extra_triangles(c_sizes, hh, min(h_min, hh))
        return curve_memo[hh]

    rate = P.GROWTH_RATE

    def estimate(hh: float, n: int = n_guess) -> int:
        return P.estimate_cells(wall_area_m2=facts["area"], wall_m=hh, layers=n, far_m=P.far_size(ruler, hh, span),
                                domain_min=dmin, domain_max=dmax, wake_min=wmin, wake_max=wmax,
                                wake_m=P.wake_size(ruler, hh), growth_rate=rate, edge_m=edge_m,
                                curve_triangles=curve_tris(hh))
    h, _est, coarse_words = P.fit_budget(wall_m=h, budget=budget, estimate=estimate)
    lay = P.layer_plan(None, h, ruler_layers, layers_from)
    wake = P.wake_size(ruler, h)
    far = P.far_size(ruler, h, span)
    names = _names(state.get("intake_patches") or [])
    plan = {"rule_size": P.RULE_SIZE, "rule_layers": P.RULE_LAYERS, "rule_routes": P.RULE_ROUTES,
            **names, "flow_axis": ax, "flow_sign": sign, "ruler_m": ruler, "margins": margins,
            "flow_words": flow_words, "flow_declared": bool(ff.get("flow_axis")), "rule_flow_line": RULE_FLOW_LINE,
            # PLAN-cfd-new2: which length the far field is measured in, said when it is a flat body's diameter
            "ruler_words": ruler_from, "ruler_flat": bool(flat),
            "domain_min": list(dmin), "domain_max": list(dmax), "body_min": bmin, "body_max": bmax,
            "extent_m": facts["extent"], "wall_area_m2": facts["area"], "width_p5_m": width,
            "wall_m": h, "wall_why": why, "min_m": min(h_min, h), "far_m": far, "growth_rate": rate,
            "curvature_points": P.CURVATURE_POINTS, "wake_min": wmin, "wake_max": wmax,
            "wake_m": wake, "layers": int(lay["layers"]), "first_m": float(lay["first_m"]),
            "layer_growth": float(lay["growth"]), "layer_treatment": lay["treatment"], "layer_words": lay["words"],
            # LAD-cfd-tmp42: whether the engineer set the layer count (kept at every spot: plan_overrides sets it) or
            # the plan chose it (free); WALL-tmp35: a set count also wins over the wrapped run's count lowering
            "layers_typed": False,
            "estimated_cells": estimate(h, int(lay["layers"])),
            # PLAN-cfd-10: the sharp edges' length and the wall triangles their bands add (in the estimate above)
            "rule_edges": P.RULE_EDGES, "edge_m": edge_m, "edge_triangles": P.edge_triangles(edge_m, h),
            # PLAN-cfd-902: the curved faces' finer wall triangles read on the staged body, and every finer one as meshed
            "curve_triangles": round(curve_tris(h), 1), "fine_triangles": round(P.fine_triangles(edge_m, h, curve_tris(h)), 1),
            "budget": int(budget), "coarsened": coarse_words, "coarsened_m": h if coarse_words else None, "blockage": blockage, "ground": ground,
            # LAD-cfd-912: the box's own inlet, outlet, sides and top under a body on the ground, when approved
            **_box_fields(state.get("intake_patches") or [], ground),
            # LAD-cfd-30: whether the run may wrap the file when it is not one clean closed solid
            "wrap": {"allowed": may_wrap(state), **({"reason": wrap_reason} if wrap_reason else {}),
                     # LAD-cfd-30: the wrap stage keeps to the setting's cap (BODYFIT_WRAPPED_ATTEMPT_MAX_S) unless the
                     # engineer set its own time allowance (hexcore.plan_overrides "time_allowance": attempt_lifted)
                     "attempt_max_s": int(polcfg.BODYFIT_WRAPPED_ATTEMPT_MAX_S),
                     # a bare round past the cells a job builds without asking never replaces a sound round
                     "cell_ceiling": int(polcfg.CELL_BUILD_WITHOUT_ASKING),
                     "attempt_lifted": ""}}
    (ws / "geom_box.json").write_text(json.dumps({"domain_min": list(dmin), "domain_max": list(dmax)}))
    _review_stl(ws, tris, names["wall_name"], names["far_name"], dmin, dmax, ground)
    # VER-mark10 built: a thinner first layer asked at a mark - the layers rebuilt there (mark_sizing.layer_marks)
    from meshpipeline.engines.bodyfit import mark_sizing as MKS_L
    lay_marks = MKS_L.layer_marks(ws, plan.get("first_m"))
    if lay_marks:
        plan["layer_marks"] = lay_marks
    return P.write_spec(ws, plan)


async def _tell(publish, text: str, op: str) -> None:
    try:
        from meshpipeline.contracts import narration as _N
        await _N.asay(publish, text, op_id=op)
    except Exception:  # noqa: BLE001 - a line said is a courtesy; the outcome stands without it
        logger.debug("bodyfit: line not said", exc_info=True)


__all__ = ["GroundUnusable", "flow_axis_said", "ground_of", "may_wrap", "plan_case",
           "reference_length_words"]
