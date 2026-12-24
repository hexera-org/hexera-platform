# Responsibility: Name, in one place, every fact the geometry check can fill in for the user - what
# it is called, what kind of answer it takes, when it applies, and how it reads once confirmed -
# so the model's answer form, the confirm endpoint, the console's form and the intake's
# declaration cannot drift apart.
# Boundaries: a registry and pure helpers. It reads no file, calls no model and stores nothing.
from __future__ import annotations

from dataclasses import dataclass

AXES = ("+x", "-x", "+y", "-y", "+z", "-z")
#: WHICH WAY IS UP: the axis of the part that points to the sky in the real world, in the order
#: the console lists them. None of them is taken when nobody has said which.
UP_AXES = ("+z", "-z", "+y", "-y", "+x", "-x")


@dataclass(frozen=True)
class GeometryField:
    key: str
    label: str
    kind: str                      # select | number | bool | text | openings | point | size
    applies: str = "both"          # internal | external | both
    options: tuple = ()            # (value, label) pairs for a select
    editable: bool = True
    help: str = ""


#: WHAT THE FILE CAN BE CONFIRMED AS, in the words the form shows. An assembly of solid parts is
#: one closed solid per region - each part, and the fluid around them - as a thermal model (ECXML)
#: arrives: the input a multi-region (conjugate heat transfer) mesh is built from.
INPUT_KIND_OPTIONS: tuple[tuple[str, str], ...] = (
    ("body-surface", "the part's wall, hollow inside for the fluid"),
    ("fluid-domain", "the fluid volume itself"),
    ("solid-body", "a solid body the fluid flows around"),
    ("solid-assembly", "an assembly of solid parts, each its own region"),
)


#: THE REGISTRY. Order is display order. Adding a fact the check can fill in starts here; the
#: tests hold the confirm model and the console form to this list.
FIELDS: tuple[GeometryField, ...] = (
    GeometryField("part", "The part", "text", help="what the part is, in a few words"),
    GeometryField("input_kind", "The file is", "select", options=INPUT_KIND_OPTIONS),
    GeometryField("flow", "The fluid flows", "select", options=(
        ("internal", "through the part"), ("external", "around the part"))),
    GeometryField("up_axis", "Up", "select", options=tuple((a, a.upper()) for a in UP_AXES),
                  help="the axis of the part that points up in the real world; the 3D views "
                       "open with it"),
    GeometryField("openings", "Openings", "openings", applies="internal",
                  help="one row per sticker: name and role; size and position are measured"),
    GeometryField("seed_point_mm", "A point inside the flow", "point", applies="internal", editable=False),
    GeometryField("flow_axis", "The fluid travels along", "select", applies="external",
                  options=tuple((a, a) for a in AXES) + (("unknown", "not sure"),),
                  help="the direction the flow moves past the part"),
    GeometryField("reference_length_mm", "Reference length (mm)", "number", applies="external",
                  help="the part's length along the flow, following the flow axis until the user "
                       "types their own; the margins below are multiples of it"),
    GeometryField("extents", "Far-field margins (body lengths)", "extents", applies="external",
                  help="upstream, downstream, to each side, above"),
    GeometryField("grounded", "The part stands on the ground", "bool", applies="external"),
    GeometryField("size_mm", "Overall size", "size", editable=False),
)


def form_spec() -> list[dict]:
    """The registry as the console reads it: one entry per field, in display order."""
    return [{"key": f.key, "label": f.label, "kind": f.kind, "applies": f.applies,
             "options": [list(o) for o in f.options], "editable": f.editable, "help": f.help}
            for f in FIELDS]


def length_along(size_mm, axis: str) -> float:
    idx = {"x": 0, "y": 1, "z": 2}.get(axis[-1:], 0)
    return float(size_mm[idx])


#: How close a length must be to the part's extent along an axis to BE that extent: the proposal
#: rounds it to 0.01 mm and a re-read in another unit to six decimals, so a thousandth of it is
#: the same number, and a length the user chose is never that close by accident.
_SAME_LENGTH = 1e-3


def same_length(a: float, b: float) -> bool:
    """Whether two lengths are the same number, to the rounding a length goes through."""
    return abs(a - b) <= _SAME_LENGTH * max(abs(a), abs(b))


def length_of_another_axis(reference_length_mm, flow_axis, size_mm) -> tuple[float, str] | None:
    """THE REFERENCE LENGTH LEFT BEHIND BY A WRONG AXIS. The check fills the reference length with
    the part's extent along the axis it guessed; a user who turns the axis keeps that number unless
    something changes it, and the far field - sized in reference lengths - silently shrinks or
    grows with it (the NASA CRM read along +y: its 30.4 m span instead of its 64.6 m length).

    When `reference_length_mm` is the part's extent along an axis the flow does NOT travel along,
    and not its extent along the flow, returns (the extent along the flow, the axis letter the
    length belongs to). None when the length is the one along the flow, belongs to no axis (a
    length the user chose, a chord), or cannot be compared: no length, an unsettled axis, no size."""
    try:
        ref = float(reference_length_mm)
        sizes = [float(v) for v in size_mm]
    except (TypeError, ValueError):
        return None
    k = {"x": 0, "y": 1, "z": 2}.get(str(flow_axis or "")[-1:]) if flow_axis in AXES else None
    if k is None or len(sizes) != 3 or not ref > 0 or not sizes[k] > 0:
        return None
    if same_length(ref, sizes[k]):
        return None
    other = next((i for i in range(3) if i != k and same_length(ref, sizes[i])), None)
    return None if other is None else (sizes[k], "xyz"[other])


def external_declaration(body) -> list[str]:
    """The sentences the intake reads for a body in a flow, from what the user confirmed."""
    axis = getattr(body, "flow_axis", None) or ""
    if axis not in AXES:
        return ["The flow direction was not settled on the picture; ask for it."]
    lines = [f"The fluid travels along {axis}."]
    ref = getattr(body, "reference_length_mm", None)
    ext = getattr(body, "extents", None) or {}
    if ref:
        lines.append(f"Reference length: {float(ref):.0f} mm along the flow.")
        size = getattr(body, "size_mm", None)
        if getattr(body, "reference_length_typed", False):
            lines.append("The user typed that reference length.")
        elif size and len(size) == 3 and same_length(float(ref), length_along(size, axis)):
            # (never called the user's when they gave none (the Windsor run's "your reference length"))
            lines.append("That is the part's length along the flow: the default, not a length the user gave.")
    if ext:
        words = {"upstream": "upstream", "downstream": "downstream", "lateral": "to each side", "vertical": "above"}
        lines.append("Far-field margins in reference lengths: "
                     + ", ".join(f"{float(ext[k]):g} {w}" for k, w in words.items() if ext.get(k)) + ".")
    up = getattr(body, "up_axis", None)
    if not getattr(body, "grounded", False):
        lines.append("The part is free in the flow; every far-field face is open.")
    elif up not in UP_AXES:
        lines.append("The part stands on the ground. Which way is up in this file was not settled on the picture; ask for it.")
    else:
        # INS-9: the floor follows the confirmed up axis - a Y-up file stands on the ground too
        lines.append(f"The part stands on the ground. Up in this file is {up}: the floor of the "
                     f"far-field box, under the part's lowest point along {up}, is a wall patch "
                     "named ground, which the domain builds - it is not a region of the geometry. "
                     f"The flow runs along the ground, so never along the {up[-1]} axis.")
    return lines


__all__ = ["AXES", "FIELDS", "INPUT_KIND_OPTIONS", "GeometryField", "UP_AXES", "external_declaration", "form_spec",
           "length_along", "length_of_another_axis", "same_length"]
