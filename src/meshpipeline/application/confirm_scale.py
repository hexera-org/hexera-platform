# Responsibility: THE CONFIRMATION'S LENGTHS AND SCALE (split out of api/v1/geometry.py, application/geometry_check.py
#   and application/geometry_confirmation.py, text unchanged): the confirm form's own field rules (a direction, a
#   positive size, the far-field margins), the form re-read in the unit that stands, every length of a facts dict
#   re-read by a factor, the part's size and proposed reference lengths re-read from the stored check, and which way
#   is up as the code decides it from the shape's and the pictures' readings.
# Owns: rescaled_lengths, decide_up, stored_lengths, confirmed_unit_form and the form's field rules.
# Boundaries: pure - no store, no session, no clock. api/v1/geometry (ConfirmIn, in_confirmed_unit),
#   application/geometry_check and application/geometry_confirmation import these names back, so every caller keeps
#   its address.
"""THE CONFIRMATION'S LENGTHS AND SCALE (see api/v1/geometry.confirm_check for the route)."""
from __future__ import annotations

import math


# ------------------------------------------------------------------ the confirm form's field rules ----
def normal_direction(v: list[float] | None) -> list[float] | None:
    """ConfirmedOpening.normal: which way the mouth faces, stored as a unit vector; three numbers that are no
    direction are dropped (None)."""
    import math
    if v is None or len(v) != 3 or not all(math.isfinite(x) for x in v):
        return None
    length = math.sqrt(sum(x * x for x in v))
    return [x / length for x in v] if length > 0 else None


def positive_size(v: float | None) -> float | None:
    """ConfirmedOpening.inner_diameter_mm / flow_area_mm2: anything that is no positive length or area is dropped."""
    import math
    return v if v is not None and math.isfinite(v) and v > 0 else None


def extents_checked(v: dict[str, float] | None) -> dict[str, float] | None:
    """ConfirmIn.extents: the far-field margins, each a positive number of body lengths (ValueError otherwise)."""
    if v is None:
        return v
    import math
    allowed = {"upstream", "downstream", "lateral", "vertical"}
    bad = sorted(k for k in v if k not in allowed)
    if bad:
        raise ValueError(f"unknown far-field margin(s): {', '.join(bad)}")
    for k, x in v.items():
        if not (isinstance(x, (int, float)) and math.isfinite(x) and x > 0):
            raise ValueError(f"the {k} margin must be a positive number of body lengths")
    return {k: float(x) for k, x in v.items()}


# ------------------------------------------------------------------ lengths re-read by a factor ----
def rescaled_lengths(value, k: float):
    """Every length in a facts dict re-read by factor k: `*_mm` and `*_m` scale by k, areas by k
    squared, nested lists and dicts alike. Keys that carry no unit are left alone. The naming
    re-reads the scout's facts with it; the confirm re-reads the user's answers the same way."""
    if isinstance(value, dict):
        out = {}
        for key, v in value.items():
            if key.endswith("_mm2") or key.endswith("_m2"):
                out[key] = _scale_numbers(v, k * k)
            elif key.endswith("_mm") or key.endswith("_m") or key in ("bbox_min_m", "bbox_max_m"):
                out[key] = _scale_numbers(v, k)
            else:
                out[key] = rescaled_lengths(v, k)
        return out
    if isinstance(value, list):
        return [rescaled_lengths(v, k) for v in value]
    return value


def _scale_numbers(v, k: float):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return round(v * k, 6)
    if isinstance(v, list):
        return [_scale_numbers(x, k) for x in v]
    return v


def confirmed_unit_form(plain: dict, scale_to_metres: float | None) -> dict | None:
    """in_confirmed_unit's re-reading, on the form as ConfirmIn.model_dump() gives it: the fields to build the
    confirmation again from (every length re-read in the unit that stands, `scale_to_m` that unit's scale), or None
    when the form is kept as it is - it carried no scale, there is none in force, or the two agree."""
    if scale_to_metres is None or not plain.get("scale_to_m"):
        return None
    k = float(scale_to_metres) / float(plain["scale_to_m"])
    if abs(k - 1.0) <= 1e-9:
        return None
    kept = {key: v for key, v in plain.items() if key != "scale_to_m"}
    return {**rescaled_lengths(kept, k), "scale_to_m": float(scale_to_metres)}


# ------------------------------------------------------------------ which way is up ----
#: How sure a reading must be to turn a part. The shape's are 0.75 (a scene) and 0.8 (feet). The
#: model, asked about a body the shape says nothing about, must be surer: it names a panel with
#: confidence where a person would hesitate.
CODE_TURNS_AT, MODEL_TURNS_AT = 0.6, 0.8


def decide_up(flow: str, code: dict | None, vision: dict | None) -> dict:
    """WHICH WAY IS UP, decided by the code from both readings: the shape's (cad/up_axis) and the
    pictures' (_up_with_vision). They agree: that, surer. The shape found feet or a scene: that -
    a measured contact outranks a picture read (the shape's reading was never wrong on 89 corpus
    parts turned all six ways; the model took the Ahmed body's stilts for a roof rack). The shape is
    silent and the model is sure: the model. Anything else: +z, the file as drawn - never a guess.
    A part the fluid flows through keeps +z: which way is up changes nothing about its mesh."""
    from meshpipeline.contracts.geometry_fields import DEFAULT_UP, UP_AXES

    def said(axis, conf, words):
        return {"up_axis": axis, "up_axis_confidence": round(float(conf), 2), "up_axis_from": words}

    if flow != "external":
        return said(DEFAULT_UP, 0.0, "as drawn: the fluid flows through the part")
    code = code if isinstance(code, dict) else {}
    vision = vision if isinstance(vision, dict) else {}
    c_axis = code.get("axis") if code.get("axis") in UP_AXES else None
    v_axis = vision.get("up_axis") if vision.get("up_axis") in UP_AXES else None
    # each reading's sureness on its own: a bad number from the model costs the model's reading,
    # never the shape's
    c_conf = _unit_number(code.get("confidence")) or 0.0
    v_conf = _unit_number(vision.get("up_confidence")) or 0.0
    shape = str(code.get("reason") or "")
    if c_axis and v_axis == c_axis:
        return said(c_axis, 1.0 - (1.0 - c_conf) * (1.0 - v_conf), f"{shape}, and the pictures agree")
    if c_axis and c_conf >= CODE_TURNS_AT:
        if v_axis:
            return said(c_axis, 0.75 * c_conf, f"{shape} (in the pictures it looked {v_axis} up)")
        return said(c_axis, c_conf, shape)
    if v_axis and v_conf >= MODEL_TURNS_AT:
        return said(v_axis, v_conf, str(vision.get("up_from") or f"it looks the right way up with {v_axis} up"))
    return said(DEFAULT_UP, 0.0, "as drawn: nothing says otherwise")


def _unit_number(v) -> float | None:
    """A sureness from outside the code: a finite number in [0, 1], else None."""
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, x)) if math.isfinite(x) else None


# ------------------------------------------------------------------ the stored check's lengths ----
def stored_lengths(stored_check: dict | None, scale_to_m: float) -> tuple[list[float] | None, tuple[float, ...]]:
    """The part's size and every reference length the check proposed, from the stored check (read
    under the scout's own scale), re-read in `scale_to_m` - what a confirmation is compared with.
    The lengths are the stored proposal's and the measuring step's own guess, which the naming's
    proposal replaced in the store but a form drawn before it landed still shows. The size is
    None, and the lengths empty, when the check holds none."""
    facts = (stored_check or {}).get("facts") or {}
    proposal = (stored_check or {}).get("proposal") or {}
    try:
        was = float(facts.get("scale_to_m") or 0.001)     # what the scout and the form assume
        k = float(scale_to_m) / was
    except (TypeError, ValueError, ZeroDivisionError):
        return None, ()
    try:
        sizes: list[float] | None = [round(float(v) * k, 6) for v in (facts.get("size_mm") or proposal.get("size_mm") or [])]
    except (TypeError, ValueError):
        sizes = None
    offered = []
    for length in (proposal.get("reference_length_mm"), _measuring_steps_guess(facts)):
        try:
            if length:
                offered.append(round(float(length) * k, 6))
        except (TypeError, ValueError):
            continue
    return (sizes if sizes and len(sizes) == 3 else None), tuple(offered)


def _measuring_steps_guess(facts: dict) -> float | None:
    """The reference length the measuring step proposed before the naming answered: the part's
    length along its own guess of the flow axis, across the up axis the shape alone decides -
    what the scouted form showed. None when the facts cannot say."""
    try:
        from meshpipeline.contracts.geometry_fields import external_defaults

        up = decide_up(str(facts.get("flow") or ""), facts.get("up_evidence"), None)["up_axis"]
        return float(external_defaults(facts, None, up)["reference_length_mm"])
    except (KeyError, TypeError, ValueError, IndexError):
        return None


__all__ = ["CODE_TURNS_AT", "MODEL_TURNS_AT", "confirmed_unit_form", "decide_up", "extents_checked",
           "normal_direction", "positive_size", "rescaled_lengths", "stored_lengths"]
