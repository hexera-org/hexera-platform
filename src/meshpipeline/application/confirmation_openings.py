# Responsibility: THE CONFIRMED OPENINGS AS VALUES (split out of application/geometry_confirmation.py, text unchanged):
#   their names kept apart, the reason the file gave for their roles, the patches the intake is declared, where each
#   port is, the holes and the leaks a stored confirmation closes, and a stored confirmation read as a body.
# Owns: BUILT_IN_WALL, LEAK_RULE, the patch shape the port binding reads, body_of; the `*_data` adapters (an opening or a
#   confirmation given as a dict of its fields).
# Boundaries: pure - no store, no session, no clock. application/geometry_confirmation imports these names back.
"""THE CONFIRMED OPENINGS (see application/geometry_confirmation.py for the confirmation as a whole)."""
from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any


def declared_reason_kept(facts: dict, openings) -> str:
    """The check's reason for its openings (geometry_check.declared_openings_reason), when the user
    confirmed the file's openings with the file's roles - '' when the file declared nothing, or
    the user changed a role, removed one or added one: the reason would then claim the file said
    what the user decided."""
    reason = str((facts or {}).get("openings_reason") or "").strip()
    if not reason:
        return ""
    declared = {int(o["id"]): o.get("role") for o in (facts.get("openings") or [])
                if isinstance(o, dict) and "id" in o}
    confirmed = {int(getattr(o, "id", -1)): getattr(o, "role", None) for o in (openings or [])}
    return reason if declared and confirmed == declared else ""


def renamed_openings_sentence(before, after) -> str:
    """What the confirmation says when openings were named apart: "Openings shared a name, so
    opening 7 is called Outlet_2 ...". Empty when nothing was renamed."""
    moved = [(a.id, a.name) for b, a in zip(before, after) if a.name != b.name]
    if not moved:
        return ""
    said = ", ".join(f"opening {i} is called {n}" for i, n in moved)
    # the chat shows the whole confirmation to the user, so this says it to them, not to the model
    return (f"Openings shared a name (with each other or with the walls), so {said}; any of them "
            "can be renamed on the picture.")


def distinct_opening_names(openings) -> list:
    """The openings with every real opening's name its own. Two that would reach a mesher as one
    name ("inlet" and "Inlet", "outlet 1" and "outlet_1") keep the first and number the rest
    ("inlet_2", "inlet_3") - what patch_names does for a declaration - instead of refusing the
    confirmation. The built-in wall an internal flow adds (patches_from) is taken before any
    sticker, so a sticker called "wall" or "Wall" becomes wall_2 here, where it is said, rather
    than a second "wall" the intake has to ask about. A sticker marked not an opening never
    becomes a patch, so its name is left as it is and compared with nothing."""
    from meshpipeline.contracts.patch_names import same_patch_name

    longest = 40                                      # the stage form's name box (ConfirmedOpening)
    out = []
    kept: list[str] = [BUILT_IN_WALL]
    for o in openings:
        if getattr(o, "role", None) == "not_an_opening":
            out.append(o)
            continue
        name = str(o.name)
        if any(same_patch_name(name, k) for k in kept):
            n = 2
            while True:
                suffix = f"_{n}"
                candidate = f"{name[:longest - len(suffix)]}{suffix}"
                if not any(same_patch_name(candidate, k) for k in kept):
                    break
                n += 1
            o = o.model_copy(update={"name": candidate}) if hasattr(o, "model_copy") else {**o, "name": candidate}
            name = candidate
        kept.append(name)
        out.append(o)
    return out


# ---------------------------------------------------------------------- the leaks (INS-8) ----
LEAK_RULE = "INS-8"


# WRAP-7 / INS-54: the holes the user marked "not an opening" on the stage reach the run, so a run that builds the
# fluid by the inside wrap closes the ones that open into it (the staging seals every opening not declared already)


def closed_holes_of(record) -> list[dict]:
    """The holes the user confirmed as NOT an opening, with where the check measured each and its size, from a stored
    confirmation: [{"name", "near_mm", "diameter_mm" | "width_mm"+"height_mm"}]; [] when none (or external flow)."""
    if not isinstance(record, dict) or record.get("flow") != "internal":
        return []
    out: list[dict] = []
    for o in record.get("openings") or []:
        if not isinstance(o, dict) or o.get("role") != "not_an_opening":
            continue
        c = o.get("centroid_mm")
        if not (isinstance(c, (list, tuple)) and len(c) == 3):
            continue
        try:
            near = [round(float(v), 3) + 0.0 for v in c]
        except (TypeError, ValueError):
            continue
        h: dict = {"name": str(o.get("name") or f"hole_{len(out) + 1}"), "near_mm": near}
        w, ht, d = _num_or_none(o.get("width_mm")), _num_or_none(o.get("height_mm")), _num_or_none(o.get("diameter_mm"))
        if w and ht:
            h.update(width_mm=w, height_mm=ht)
        elif d:
            h["diameter_mm"] = d
        else:
            continue
        out.append(h)
    return out


def leak_closing_of(record) -> dict | None:
    """The run's leak closing from a stored confirmation (its size is in the confirmed unit's
    millimetres, which are millimetres), in metres; None when there is none."""
    if not isinstance(record, dict) or record.get("flow") != "internal":
        return None
    try:
        size_mm = float(record.get("close_leaks_mm") or 0.0)
    except (TypeError, ValueError):
        return None
    if not 0.0 < size_mm < float("inf"):
        return None
    return {"close_up_to_m": size_mm / 1000.0, "rule": LEAK_RULE}


def with_locations(patches: list, located: list[dict]) -> list:
    """INS-10: each inlet / outlet sent with no near_mm takes the measured location of the confirmed opening it is -
    the one of its name, else the only confirmed opening of its role when it is the only port of that role. A port
    with a location of its own keeps it; nothing else changes (the same list back when nothing is filled)."""
    if not located or not isinstance(patches, list):
        return patches
    from meshpipeline.contracts.patch_names import same_patch_name

    ports = [p for p in patches if isinstance(p, dict) and str(p.get("type") or "").strip() in ("inlet", "outlet")]
    out, changed = [], False
    for p in patches:
        if p in ports and p.get("near_mm") is None:
            role = str(p.get("type") or "").strip()
            hit = next((o for o in located if same_patch_name(str(p.get("name") or ""), o["name"])), None)
            if hit is None:
                same_role = [o for o in located if o["type"] == role]
                if len(same_role) == 1 and sum(1 for q in ports if str(q.get("type") or "").strip() == role) == 1:
                    hit = same_role[0]
            if hit is not None and hit["type"] == role:
                p = {**p, "near_mm": list(hit["near_mm"])}
                changed = True
        out.append(p)
    return out if changed else patches


#: The one wall an internal flow's confirmation declares for every surface that is not an opening.
BUILT_IN_WALL = "wall"


def patches_from(body) -> list[dict]:
    """The session's declared patches, in the shape the intake's submit tool already takes:
    name and role, plus the size and location fields the port binding reads. The openings come
    named apart from the built-in wall (distinct_opening_names, at the stage); a caller that did
    not name them apart still never gets two boundaries one mesher name - the wall then takes the
    next free name instead."""
    patches: list[dict] = []
    if body.flow == "external":
        return patches
    for o in body.openings:
        if o.role == "not_an_opening":
            continue
        entry: dict = {"name": o.name, "type": o.role}
        inner = _centre_body_mm(o)
        flow_area = _num_or_none(getattr(o, "flow_area_mm2", None))
        # AN ANNULUS - a centre rod or hub standing in the bore - is declared as the bore and the
        # body in it, which every reader of a declaration takes as the ring between them (the
        # port binding, the port gate, the hydraulic diameter D - d the mesh is sized by). The
        # scout measured both, so pi/4 (D^2 - d^2) is the flow area it measured. A ring of
        # another shape round a body states that area alone (one size form per port).
        if inner:
            entry["diameter_mm"], entry["inner_diameter_mm"] = float(o.diameter_mm), inner
        elif flow_area and o.width_mm and o.height_mm:
            entry["area_mm2"] = flow_area
        # a rectangle keeps its sides: the form sends width and height only for a rectangular
        # opening (with its equal-area diameter beside them, which would turn it into a circle)
        elif o.width_mm and o.height_mm:
            entry["width_mm"], entry["height_mm"] = float(o.width_mm), float(o.height_mm)
        elif o.diameter_mm:
            entry["diameter_mm"] = float(o.diameter_mm)
        if o.centroid_mm and len(o.centroid_mm) == 3:
            entry["near_mm"] = [float(v) for v in o.centroid_mm]
        patches.append(entry)
    if body.flow == "internal" and patches:
        from meshpipeline.contracts.patch_names import same_patch_name

        wall, n = BUILT_IN_WALL, 2
        while any(same_patch_name(wall, p["name"]) for p in patches):
            wall, n = f"{BUILT_IN_WALL}_{n}", n + 1
        patches.append({"name": wall, "type": "wall"})
    return patches


def _num_or_none(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def _centre_body_mm(o) -> float | None:
    """The diameter of the centre body standing in a round opening's bore (the scout's
    inner_diameter_mm), or None for a plain bore - and for a bore said to be no wider than the
    body in it, which no annulus can be (a diameter retyped below it on the form)."""
    if o.width_mm and o.height_mm:
        return None
    inner, bore = _num_or_none(getattr(o, "inner_diameter_mm", None)), _num_or_none(o.diameter_mm)
    return inner if inner and bore and inner < bore else None


#: The fields of a stored confirmation that are not the user's body: when it was stored, by whom,
#: and what was derived from it.
_RECORD_ONLY = ("confirmed_at", "owner_id", "message", "patches", "reread")
_OPENING_DEFAULTS: dict[str, object] = {"centroid_mm": None, "diameter_mm": None, "width_mm": None,
                                         "height_mm": None, "inner_diameter_mm": None,
                                         "flow_area_mm2": None}
_BODY_DEFAULTS: dict[str, object] = {"openings": [], "seed_point_mm": None, "size_mm": None, "part": "",
                                     "flow_axis": None, "reference_length_mm": None, "extents": None,
                                     "grounded": False, "up_axis": None, "scale_to_m": None, "unit": None,
                                     "unit_fixed": False, "unit_fixed_reason": "", "regions": None, "openings_reason": "",
                                     "check_mode": "", "detail": None}


def body_of(record: dict) -> SimpleNamespace:
    """A stored confirmation as the body the words and patches are made from."""
    plain = {k: v for k, v in record.items() if k not in _RECORD_ONLY}
    body: dict[str, Any] = {**_BODY_DEFAULTS, **plain}
    body["openings"] = [SimpleNamespace(**{**_OPENING_DEFAULTS, **dict(o)}) for o in body.get("openings") or []]
    return SimpleNamespace(**body)


class Fields(SimpleNamespace):
    """A confirmation, or one of its openings, as plain data for the `*_data` adapters: what the route's pydantic
    models are to the functions here, copied as they are (`model_copy`)."""

    def model_copy(self, *, update: dict | None = None) -> Fields:
        return type(self)(**{**vars(self), **(update or {})})


def fields(value) -> Fields:
    """`value` (a mapping, or its pairs) as Fields: `dict(value)`'s errors, and "keywords must be strings" for a key
    that is no str."""
    return Fields(**dict(value))


def declared_reason_kept_data(facts: dict, openings: list) -> str:
    """`declared_reason_kept` with the openings as dicts of their fields (a ConfirmedOpening's model_dump)."""
    return declared_reason_kept(facts, [fields(o) for o in openings or ()])


def renamed_openings_sentence_data(before: list, after: list) -> str:
    """`renamed_openings_sentence` with the openings as dicts of their fields."""
    return renamed_openings_sentence([fields(o) for o in before or ()], [fields(o) for o in after or ()])


def distinct_opening_names_data(openings: list) -> list[dict]:
    """`distinct_opening_names` with the openings as dicts of their fields, and back as dicts."""
    return [dict(vars(o)) for o in distinct_opening_names([fields(o) for o in openings or ()])]


def patches_from_data(body: dict) -> list[dict]:
    """`patches_from` for a confirmation given as its fields (the route's model_dump, or a stored record): body_of
    reads it."""
    return patches_from(body_of(body))


__all__ = ["BUILT_IN_WALL", "LEAK_RULE", "closed_holes_of", "declared_reason_kept_data",
           "distinct_opening_names_data", "leak_closing_of", "patches_from_data", "renamed_openings_sentence_data",
           "with_locations"]
