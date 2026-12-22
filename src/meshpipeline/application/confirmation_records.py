# Responsibility: THE STORED CONFIRMATION AS VALUES (split out of application/geometry_confirmation.py, text
#   unchanged): what a confirm records and fills in, what the run reads back of a stored one (the check's lines, the air
#   region, the repair choice, which way is up, a typed reference length, the openings), and one re-read without sizes.
# Owns: the record's shape and its readers; the confirm's own decisions (a thermal model's fields, an assembly's
#   regions, parts that stand apart, the unit corrected on the stage).
# Boundaries: pure - the record comes in as read; the store, the session and the clock stay in
#   application/geometry_confirmation and api/v1/geometry.confirm_check.
"""THE STORED CONFIRMATION (see application/geometry_confirmation.py for the confirmation as a whole)."""
from __future__ import annotations

import math
import re

from meshpipeline.application.confirmation_openings import _RECORD_ONLY, body_of, patches_from
from meshpipeline.application.confirmation_words import confirmation_message
from meshpipeline.application.geometry_declaration import CHECK_RE


def check_said_lines(record) -> list[str]:
    """What the check told the user and they went on with, from a stored confirmation (`confirmed_check_said`): its
    lines in order; [] when it said nothing."""
    said = str((record or {}).get("check_said") or "") if isinstance(record, dict) else ""
    found = CHECK_RE.search(said)
    return re.findall(r"\"([^\"]+)\"", found.group(1)) if found else []


def air_region_said(record) -> bool | None:
    """AIR-tmp4, from a stored confirmation (`confirmed_air_region`): the user's answer on the stage, False for a
    flow that is not around the part; None when the check's own reading decides (`air_region_found`)."""
    said = record.get("air_region") if isinstance(record, dict) else None
    if said is not None:
        return bool(said)
    if isinstance(record, dict) and record.get("flow") not in (None, "external"):
        return False
    return None


def air_region_found(scout) -> bool:
    """AIR-tmp4: whether the stored check (`scout.json`) read the file as the air round a part."""
    air = ((scout or {}).get("facts") or {}).get("air_region") if isinstance(scout, dict) else None
    return bool(isinstance(air, dict) and air.get("found"))


def repair_goal_of(record) -> dict:
    """The repair choice a stored confirmation carries (`confirmed_repair_goal`): {"goal", "auto_accept_repairs"},
    {} when the form said nothing."""
    if not isinstance(record, dict):
        return {}
    goal = record.get("repair_goal")
    bypass = record.get("repair_auto_accept") is True
    if goal not in ("meshing", "standalone", "off"):
        goal = None
    if goal is None and not bypass:
        return {}
    out: dict = {"goal": goal or "meshing"}
    if bypass and goal != "off":
        out["auto_accept_repairs"] = True
    return out


def up_axis_of(record) -> str:
    """Which way is up in a stored confirmation (`confirmed_up_axis`): "+z", "-y", ...; "" when it says none."""
    from meshpipeline.contracts.geometry_fields import UP_AXES

    up = str((record or {}).get("up_axis") or "").strip().lower() if isinstance(record, dict) else ""
    return up if up in UP_AXES else ""


def reference_length_typed_of(record) -> bool | None:
    """LAD-cfd-913, from a stored confirmation (`confirmed_reference_length_typed`): True when the user typed the
    reference length, None otherwise."""
    return True if isinstance(record, dict) and record.get("reference_length_typed") is True else None


def opening_names_of(record) -> tuple[str, ...]:
    """The boundary patches a stored confirmation declares (`confirmed_opening_names`): its openings' names, "not an
    opening" left out."""
    return tuple(str(o.get("name")) for o in (record.get("openings") or [])
                 if isinstance(o, dict) and o.get("name") and o.get("role") != "not_an_opening")


def port_locations_of(record) -> list[dict]:
    """The openings a stored confirmation declares with where the check measured each (`confirmed_port_locations`):
    [{"name", "type", "near_mm"}]."""
    out = []
    for o in record.get("openings") or []:
        c = o.get("centroid_mm") if isinstance(o, dict) else None
        if (o.get("role") in ("inlet", "outlet") and o.get("name") and isinstance(c, (list, tuple)) and len(c) == 3
                and all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in c)):
            # to a thousandth of a millimetre, and never a negative zero: the approved intent is fingerprinted on these
            # numbers and stored as JSON in the database, which keeps no -0.0 - a centroid at (657, 660, -0) read
            # back as 0 and the run was refused at dispatch ("the run's approved intent does not match its
            # fingerprint", s_duct_004 and bend_elbow_004 after an engine switch, m483 round 10)
            out.append({"name": str(o["name"]), "type": str(o["role"]), "near_mm": [round(float(v), 3) + 0.0 for v in c]})
    return out


#: The lengths a confirmation carries, dropped when they cannot be re-read in a new unit.
_OPENING_LENGTHS = ("centroid_mm", "diameter_mm", "width_mm", "height_mm", "inner_diameter_mm",
                    "flow_area_mm2")
_BODY_LENGTHS = ("seed_point_mm", "size_mm", "reference_length_mm")


def sizeless_record(record: dict, *, scale_to_metres: float, unit: str) -> dict:
    """A stored confirmation with every length taken out and the rest kept - the kind, the flow,
    each opening's name and role, the flow axis, the far-field margins (body lengths, unit-free).
    For a confirmation that does not say what unit its sizes are in: rather than refuse a change
    of unit, or carry sizes in a unit nobody can name, the sizes go and the intake asks for them
    in the new unit."""
    plain = {key: v for key, v in record.items() if key not in _RECORD_ONLY and key not in _BODY_LENGTHS}
    plain["openings"] = [{k: v for k, v in dict(o).items() if k not in _OPENING_LENGTHS}
                         for o in plain.get("openings") or []]
    plain.update(scale_to_m=float(scale_to_metres), unit=unit)
    body = body_of(plain)
    message = confirmation_message(body)
    message += (" The sizes confirmed on the picture could not be carried over to the new unit: ask "
                "the user for each opening's size and the reference length, in that unit.")
    return {**{key: record[key] for key in ("confirmed_at", "owner_id") if key in record},
            **plain, "message": message, "patches": patches_from(body), "reread": {"sizes_dropped": True}}


def confirmed_record(confirmed_at: float, owner_id: str, message: str, patches: list, body: dict, scale: float,
                     source_id) -> dict:
    """What a confirm stores (api/v1/geometry.confirm_check, `confirmed.json`): when and by whom, the declaration and
    the patches, the confirmation's own fields, the scale its sizes are in - the unit in force, which every length was
    re-read into, so a later change of unit re-reads it from that, never from a guess - and the upload it was for."""
    return {"confirmed_at": confirmed_at, "owner_id": owner_id, "message": message,
            "patches": patches, **body, "scale_to_m": float(scale),
            "source_id": str(source_id or "")}


def thermal_fields(part: str, size_mm: list | None, scale_to_m: float | None, stored_check: dict) -> dict:
    """A WHOLE THERMAL MODEL'S confirmation, filled by the server (api/v1/geometry.confirm_check): the panel sends only
    the detail level - a thermal model is always an assembly of solid parts with the air among them, so its kind and
    flow are the server's to fill, and its name and size are the file's, as the check read them."""
    proposed = stored_check.get("proposal") or {}
    return {"input_kind": "solid-assembly", "flow": "internal",
            "part": part or str(proposed.get("part") or "")[:80],
            "size_mm": size_mm or proposed.get("size_mm"),
            "scale_to_m": scale_to_m or proposed.get("scale_to_m")}


def source_regions(facts: dict) -> list[str]:
    """An assembly's regions as the check read them from the file (the scout's `source_regions`), named in the
    declaration: each region's name, blank ones left out."""
    return [str(n) for n in facts.get("source_regions") or [] if str(n).strip()]


def parts_apart(asm: dict | None) -> bool:
    """PLAN-fea-17: the stage MEASURED an assembly's parts and none touches another - said on the card, never
    "bonded"."""
    return bool(asm and asm.get("measured") and asm.get("parts") and not asm.get("interfaces"))


def unit_corrected(interpretation: dict | None, unit: str | None) -> str | None:
    """The unit the stage's box corrects the file to: the box's unit when it differs from the one the session holds
    (the interpretation's), else None - a unit corrected beside the sizes counts as the user's."""
    current = str(interpretation.get("unit")) if interpretation else None
    return unit if unit and unit != current else None


def unit_in_force(corrected: str | None, interpretation: dict | None) -> str | None:
    """The unit the declaration says the file is in: the one corrected on the stage, else the session's."""
    return corrected or (str(interpretation["unit"]) if interpretation else None)


__all__ = ["air_region_found", "air_region_said", "check_said_lines", "confirmed_record", "opening_names_of",
           "parts_apart", "port_locations_of", "reference_length_typed_of", "repair_goal_of", "sizeless_record",
           "source_regions", "thermal_fields", "unit_corrected", "unit_in_force", "up_axis_of"]
