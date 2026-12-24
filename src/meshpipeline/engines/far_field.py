# Responsibility: Size an external flow's far-field box the way the domain-extent gate will measure it.
# Owns: the ruler (the stated reference length, else the body's extent along the flow), the flow-axis orientation of the
#       margins, and the plan's distances as margins (none is assumed).
# Boundaries: engine-neutral arithmetic on a body box; it reads no file and builds no mesh.
# Collaborates with: engines/domain_extent_gate.py (the judge this agrees with by construction), the engines that build
#       a box around a body (cfMesh; gmsh's external fluid domain).
"""One box, sized in the unit it is judged in.

The domain-extent gate measures every margin in the user's reference length when they stated one,
else in the body's extent ALONG THE FLOW, with upstream/downstream on the declared flow axis and
lateral/vertical on the two remaining axes in (x, y, z) order (domain_extent_gate._axis_margins).
A box built in any other unit fails that gate on a correct request: cfMesh multiplied its margins by
the body's LARGEST extent along a fixed +x, and a rotor whose streamwise extent is a sixth of its
diameter came back with 47.8 lengths downstream where 8 were asked (2026-10-04, blade_row_rotor_002).
"""
from __future__ import annotations

from collections.abc import Mapping

_AXES = {"x": 0, "y": 1, "z": 2}

#: the box's margins (in rulers), and each in words
SIDES = {"up": "ahead of the part", "down": "behind it", "side": "to its sides", "vert": "above it"}


class FarFieldNotSet(ValueError):
    """A box is to be laid and nobody set how far it reaches on some side."""


#: the request's typed directions (approved intent) -> the box's margin keys
_REQUEST_KEYS = {"upstream": "up", "downstream": "down", "lateral": "side", "vertical": "vert"}


def flow_axis_of(flow_axis: str | None) -> tuple[int, int]:
    """(axis index, sign) of a declared flow axis like '+x' / '-y' / 'z'. One that nobody set is no +x: FarFieldNotSet."""
    ax = str(flow_axis or "").strip().lower()
    sign, letter = (ax[0], ax[1:2]) if ax[:1] in ("+", "-") else ("+", ax[:1])
    if letter not in _AXES:
        raise FarFieldNotSet("the way the flow runs is not set, and nothing is assumed")
    return _AXES[letter], (1 if sign == "+" else -1)


#: PLAN-cfd-new2: A BODY FLAT ACROSS THE FLOW IS MEASURED ACROSS IT. A propeller's far field was sized in its 113 mm
#: thickness along its axis while it is 1.4 m across: the box's sides stood under one diameter from the blade tips. With
#: no reference length typed, a body whose extents across the flow are both FLAT_RATIO times its length along it (a
#: rotor disc, a plate or a dish facing the flow; never a wing) is measured in its largest extent across the flow,
#: said in the plan
RULE_FLAT = "PLAN-cfd-new2"
FLAT_RATIO = 3.0


def across_extent(bbox_min, bbox_max, flow_axis: str | None) -> tuple[float, float]:
    """(the body's length along the flow, its largest extent across it)."""
    i, _ = flow_axis_of(flow_axis)
    ext = [float(bbox_max[k]) - float(bbox_min[k]) for k in range(3)]
    return ext[i], max(ext[k] for k in range(3) if k != i)


def is_flat_across(bbox_min, bbox_max, flow_axis: str | None) -> bool:
    """PLAN-cfd-new2: whether the body is flat across the flow - BOTH its extents across the flow FLAT_RATIO times its
    length along it (a rotor disc, a plate or a dish facing the flow). A wing is not: its thickness across the flow is
    under its chord, and a wing is measured in its chord."""
    i, _ = flow_axis_of(flow_axis)
    ext = [float(bbox_max[k]) - float(bbox_min[k]) for k in range(3)]
    across = [ext[k] for k in range(3) if k != i]
    return min(across) > 0 and min(across) >= FLAT_RATIO * max(ext[i], 0.0)


def _typed(ff: Mapping, along_m: float) -> bool:
    """Whether the request's reference length is the user's own (typed, or not the body's own length along the flow)."""
    if ff.get("reference_length_typed") is not None:
        return bool(ff.get("reference_length_typed"))
    if ff.get("reference_length_proposed") is not None:
        return not bool(ff.get("reference_length_proposed"))
    ref = float(ff.get("reference_length_m") or 0.0)
    return along_m <= 0 or abs(ref - along_m) > 0.02 * along_m


def chosen_ruler(bbox_min, bbox_max, flow_axis: str | None, ff: Mapping | None) -> tuple[float | None, bool, str]:
    """PLAN-cfd-new2: (the reference length the box is sized in - None for the body's length along the flow -, whether
    the body is flat across the flow, the words saying which length was used). A reference length the user typed always
    stands; else a body flat across the flow is measured across it; else as before."""
    ff = ff or {}
    along, across = across_extent(bbox_min, bbox_max, flow_axis)
    ref = ff.get("reference_length_m")
    try:
        ref = float(ref) if ref else None
    except (TypeError, ValueError):
        ref = None
    if ref and ref > 0 and _typed(ff, along):
        return ref, False, f"your reference length ({ref * 1000:,.0f} mm)"
    if is_flat_across(bbox_min, bbox_max, flow_axis):
        return across, True, (f"the body's largest extent across the flow ({across * 1000:,.0f} mm), not its "
                              f"{along * 1000:,.0f} mm along it ({RULE_FLAT})")
    return ref, False, "the body's length along the flow (the default)"


def margins_from(strategy_margin: Mapping | None, requested_extents: Mapping | None) -> dict:
    """{up, down, side, vert} in rulers: what the strategy states, else the plan's own distances - key by key. A side nobody set has no number, and none is put in its place: FarFieldNotSet
    names it (Areen, 23 Dec: no distance of code's own; Opus sets each for the kind of flow, or the user does)."""
    out: dict[str, float] = {}

    def take(key: str | None, v) -> None:
        try:
            if key and v is not None and float(v) >= 0.0:
                out[key] = float(v)
        except (TypeError, ValueError):
            pass
    for k, v in (requested_extents or {}).items():
        take(_REQUEST_KEYS.get(str(k)), v)
    for k, v in (strategy_margin or {}).items():
        take(k if k in SIDES else None, v)
    if missing := [words for k, words in SIDES.items() if k not in out]:
        raise FarFieldNotSet(f"how far the far field reaches {' and '.join(missing)} is not set, and nothing is assumed")
    return out


def ruler_of(bbox_min, bbox_max, flow_axis: str | None, reference_length_m: float | None) -> float:
    """The unit every margin multiplies: the stated reference length, else the body's extent along
    the flow (the gate's body_streamwise_extent)."""
    if reference_length_m:
        try:
            r = float(reference_length_m)
            if r > 0.0:
                return r
        except (TypeError, ValueError):
            pass
    i, _ = flow_axis_of(flow_axis)
    ext = float(bbox_max[i]) - float(bbox_min[i])
    if ext > 0.0:
        return ext
    return max(float(bbox_max[k]) - float(bbox_min[k]) for k in range(3)) or 1.0


#: LAD-cfd-913: the rule the side and vertical margins' axes are set by (side_and_vertical)


def up_index(up_axis) -> int | None:
    """The axis index of a confirmed up axis ('+y', 'z', 1), or None when none is given or it cannot be read."""
    if up_axis is None or isinstance(up_axis, bool):
        return None
    if isinstance(up_axis, int):
        return up_axis if 0 <= up_axis <= 2 else None
    s = str(up_axis).strip().lower().lstrip("+-")
    return _AXES.get(s[:1]) if s else None


def side_and_vertical(flow: int, up_axis=None) -> tuple[int, int]:
    """(the side axis, the vertical axis) across a flow along `flow`: the vertical is the confirmed UP axis when it is
    not the flow's (LAD-cfd-913: a Y-up file had its `side` margin put on y, its height, and `vert` on z, its width);
    else, as before, the two remaining axes in (x, y, z) order - the gate's legacy reading, Z up."""
    rest = [j for j in range(3) if j != int(flow)]
    u = up_index(up_axis)
    if u is not None and u in rest:
        return next(j for j in rest if j != u), u
    return rest[0], rest[1]


def far_field_box(bbox_min, bbox_max, margins: Mapping, *, flow_axis: str | None = None,
                  reference_length_m: float | None = None, up_axis=None) -> tuple[list[float], list[float]]:
    """(domain_min, domain_max): the body box grown by `margins` (in rulers) - upstream against the
    flow, downstream with it, `side` across the flow and level, `vert` along the up axis
    (side_and_vertical), exactly as the gate reads them. Two different distances need the up axis: FarFieldNotSet."""
    i, sign = flow_axis_of(flow_axis)
    r = ruler_of(bbox_min, bbox_max, flow_axis, reference_length_m)
    up, down = float(margins.get("up", 0.0)), float(margins.get("down", 0.0))
    side, vert = float(margins.get("side", 0.0)), float(margins.get("vert", 0.0))
    if side != vert and up_index(up_axis) is None:
        raise FarFieldNotSet("the sides and the top are set apart, but which way is up is not set, and nothing is assumed")
    dmin = [float(v) for v in bbox_min]
    dmax = [float(v) for v in bbox_max]
    lo, hi = (up, down) if sign > 0 else (down, up)
    dmin[i] -= lo * r
    dmax[i] += hi * r
    rest = list(side_and_vertical(i, up_axis))
    dmin[rest[0]] -= side * r
    dmax[rest[0]] += side * r
    dmin[rest[1]] -= vert * r
    dmax[rest[1]] += vert * r
    return dmin, dmax


def box_reach(bbox_min, bbox_max, dmin, dmax, *, flow_axis: str | None, up_axis=None, ground: bool = False) -> dict[str, float]:
    """How far a box lies from the body it is round, in metres: {upstream, downstream, sides (the nearer), top, bottom}. With a
    `ground` the body stands on the box's floor, so there is no bottom."""
    from meshpipeline.engines.ground_plane import floor_of
    i, sign = flow_axis_of(flow_axis)
    side, vert = side_and_vertical(i, up_axis)
    lo = [float(a) - float(b) for a, b in zip(bbox_min, dmin, strict=True)]
    hi = [float(b) - float(a) for a, b in zip(bbox_max, dmax, strict=True)]
    under, over = (lo[vert], hi[vert]) if floor_of(up_axis)[1] == "min" else (hi[vert], lo[vert])
    return {"upstream": lo[i] if sign > 0 else hi[i], "downstream": hi[i] if sign > 0 else lo[i], "sides": min(lo[side], hi[side]),
            "top": over, **({} if ground else {"bottom": under})}


#: the most of the far field's cross-section a body may block (frontal area over the box's section across the flow) before it
#: is said: COST Action 732's best-practice guideline (Franke et al. 2007) and the usual wind-tunnel correction limit. It
#: changes nothing
BLOCKAGE_MAX = 0.03


def projected_areas(triangles) -> list[float]:
    """The body's frontal area seen along x, y and z: half the summed absolute projection of every wall triangle (a
    closed surface's front and back each project once; the CFD board's own measure). [0, 0, 0] for no triangles."""
    import numpy as np

    t = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
    if not len(t):
        return [0.0, 0.0, 0.0]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]) * 0.5
    return [float(v) for v in 0.5 * np.abs(n).sum(axis=0)]


def blocked_share(frontal_m2: float, dmin, dmax, axis: int) -> float:
    """The share of the section the flow passes through that a body of this frontal area fills (at most 1)."""
    a, b = (float(dmax[j]) - float(dmin[j]) for j in range(3) if j != int(axis))
    return min(1.0, float(frontal_m2) / (a * b)) if a > 0 and b > 0 else 1.0


def blocked_words(share: float) -> str:
    """A share of the flow blocked past the usual limit, said; "" within it."""
    if share <= BLOCKAGE_MAX:
        return ""
    pct = share * 100.0
    return f"{pct:.0f}%" if pct >= 10 else f"{pct:.1f}%"


__all__ = ["BLOCKAGE_MAX", "SIDES", "FarFieldNotSet", "blocked_share", "blocked_words", "far_field_box",
           "flow_axis_of", "margins_from", "projected_areas", "ruler_of"]
