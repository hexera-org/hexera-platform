# Responsibility: Turn what the user confirmed on the geometry check into what the intake reads -
# the declaration message in the conversation and the session's declared patches - and re-read a
# stored confirmation in another unit when the user changes the file's unit afterwards.
# Owns: the declaration's words (and the mark the intake prompt names), the patch shape the port
# binding reads, and the one rule for re-reading a confirmation's lengths.
# Boundaries: reads the stored confirmation for the run (the object store), and re-reads one in another unit. The pure
# parts - the openings, the declaration's words, what holds Proceed, the stored record - live in
# application/confirmation_openings, confirmation_words, confirmation_holds and confirmation_records, and are
# imported back here, so every caller keeps its address.
# Collaborates with: api/v1/geometry.py (the confirm route), application/unit_change.py (a unit
# changed later, in the chat or on the stage).
from __future__ import annotations

from meshpipeline.application.confirmation_holds import (  # noqa: F401 - moved; the old address stands
    CAD_REPAIR_MESSAGE,
    NO_INSIDE_QUESTION,
    ONE_MOUTH_QUESTION,
    PREVIEW_HOLD_S,
    SAID_INSIDE_NO_ENDS,
    SAID_INSIDE_STILL_MEASURING,
    STILL_MEASURING,
    STILL_MEASURING_FEA,
    flow_question,
    needs_cad_repair,
    preview_hold,
    said_flow_held,
)
from meshpipeline.application.confirmation_openings import (  # noqa: F401 - moved; the old address stands
    _RECORD_ONLY,
    BUILT_IN_WALL,
    LEAK_RULE,
    _centre_body_mm,
    _num_or_none,
    body_of,
    closed_holes_of,
    declared_reason_kept,
    distinct_opening_names,
    leak_closing_of,
    patches_from,
    renamed_openings_sentence,
    with_locations,
)
from meshpipeline.application.confirmation_records import (  # noqa: F401 - moved; the old address stands
    air_region_found,
    air_region_said,
    check_said_lines,
    opening_names_of,
    port_locations_of,
    reference_length_typed_of,
    repair_goal_of,
    sizeless_record,
    up_axis_of,
)
from meshpipeline.application.confirmation_words import (  # noqa: F401 - moved; the old address stands
    _KIND_WORDS,
    _REGIONS_NAMED,
    ASSEMBLY_HOW,
    DETAIL_WORDS,
    FEA_APART_WORDS,
    FEA_RULE_JOIN_WORDS,
    REPAIR_BYPASS_WORDS,
    REPAIR_CHOICE_WORDS,
    THERMAL_SIDES,
    _mm,
    assembly_sentence,
    check_said,
    confirmation_message,
    detail_sentence,
    fea_confirmation_message,
    leak_closing_answer,
    reference_length_along_the_flow,
    repair_choice_sentence,
    setup_said,
    thermal_confirmation_message,
    unit_sentence,
)
from meshpipeline.application.geometry_declaration import (  # noqa: F401 - the readers keep their old address too
    CHECK_MARK,
    CHECK_RE,
    CONFIRMED_MARK,
    FEA_CASE,
    FEA_CHECK,
    FEA_LEAD,
    ROLES_MARK,
    THERMAL_CASE,
    THERMAL_LEAD,
    check_said_of,
    declared_case,
    declared_unit,
    fea_declared,
    is_declaration,
    replace_declaration,
    roles_reason_of,
    thermal_declared,
    with_declaration,
)


def confirmed_check_said(session_id: str) -> list[str]:
    """What the check told the user about the part and they went on with (`check_said`), as the stored confirmation
    keeps it: its lines in order, read for the run's result ("Checked before meshing: ..."). [] when the check said
    nothing, there is no confirmation, or it cannot be read."""
    import json

    if not session_id:
        return []
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        record = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - a line on the result is never worth a run
        return []
    return check_said_lines(record)


def confirmed_air_region(session_id: str) -> bool:
    """AIR-tmp4: whether the run meshes the PART inside a file the check read as the air round it - the user's answer
    on the stage (the confirmation's `air_region`), else the check's own reading. False when the check read no air
    region, the user said the file is the part itself, or nothing can be read (the file is meshed as uploaded)."""
    import json

    if not session_id:
        return False
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    store = get_object_store()
    try:
        record = json.loads(store.get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - no confirmation: the file as uploaded
        return False
    said = air_region_said(record)
    if said is not None:
        return said
    try:
        scout = json.loads(store.get_bytes(object_key=check_object_key(session_id, "scout.json")))
    except Exception:  # noqa: BLE001 - the file as uploaded
        return False
    return air_region_found(scout)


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
        from meshpipeline.application.geometry_check import decide_up
        from meshpipeline.contracts.geometry_fields import external_defaults

        up = decide_up(str(facts.get("flow") or ""), facts.get("up_evidence"), None)["up_axis"]
        return float(external_defaults(facts, None, up)["reference_length_mm"])
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def confirmed_leak_closing(session_id: str) -> dict | None:
    """The leak closing the user confirmed on the stage (INS-8), as the run carries it:
    {"close_up_to_m", "rule"} - None when the check found no leaks, the user switched it off, or
    the confirmation cannot be read (the surface is then meshed as drawn)."""
    import json

    if not session_id:
        return None
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        record = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown is "as drawn", never a refusal
        return None
    return leak_closing_of(record)


def confirmed_repair_goal(session_id: str) -> dict:
    """The repair choice the user confirmed on the stage: {"goal": meshing|standalone|off,
    "auto_accept_repairs": bool} - {} when the form said nothing or it cannot be read (the run
    is then "Repair + mesh", the default). The bypass is AS ASKED: the approval checks the
    organisation's permission again before it reaches a payload."""
    import json

    if not session_id:
        return {}
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        record = json.loads(get_object_store().get_bytes(
            object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown is the default choice, never a refusal
        return {}
    return repair_goal_of(record)


def confirmed_up_axis(session_id: str) -> str:
    """Which way is up in the file, as the user confirmed it on the stage ("+z", "-y", ...): the
    ground is laid under it (INS-9). "" when nothing was confirmed or it cannot be read - the run
    then takes +z up, as before."""
    import json

    if not session_id:
        return ""
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        record = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown is +z up, never a refusal
        return ""
    return up_axis_of(record)


def confirmed_reference_length_typed(session_id: str) -> bool | None:
    """LAD-cfd-913: True when the user TYPED the reference length on the stage (the stored confirmation's
    `reference_length_typed`), so the far field is said in their length; None otherwise - a length left to the check,
    or given in the chat, is then compared with the body's own by the engine (never called ours by this flag alone)."""
    import json

    if not session_id:
        return None
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        record = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown is "compare with the body", never a refusal
        return None
    return reference_length_typed_of(record)


def confirmed_closed_holes(session_id: str) -> list[dict]:
    """The holes the user marked not an opening on the stage (closed_holes_of), [] when none or unreadable."""
    import json

    if not session_id:
        return []
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        record = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown: none closed, as before
        return []
    return closed_holes_of(record)


def confirmed_opening_names(session_id) -> tuple[str, ...]:
    """The boundary patches the uploaded file declares, as the user confirmed them on the geometry
    stage (the stored confirmation's openings, "not an opening" left out). Empty when nothing was
    confirmed or the store cannot be read - and then nothing is judged against it."""
    import json

    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store

    try:
        record = json.loads(get_object_store().get_bytes(
            object_key=check_object_key(str(session_id), "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown, never a refusal
        return ()
    return opening_names_of(record)


def confirmed_port_locations(session_id) -> list[dict]:
    """The openings the user confirmed on the geometry stage with where the check measured each: [{"name", "type",
    "near_mm"}] (the stored confirmation's openings, their centroids in the file's millimetres - the near_mm
    patches_from declares). [] when nothing was confirmed or the store cannot be read."""
    import json

    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store

    if not session_id:
        return []
    try:
        record = json.loads(get_object_store().get_bytes(
            object_key=check_object_key(str(session_id), "confirmed.json")))
    except Exception:  # noqa: BLE001 - unknown: nothing filled, the question as before
        return []
    return port_locations_of(record)


def reread_record(record: dict, *, scale_to_metres: float, unit: str,
                  confirmed_scale: float | None = None) -> dict | None:
    """A stored confirmation re-read in another unit: every length scaled by the ratio of the new
    scale to the one it was confirmed under (areas by its square; far-field margins are body
    lengths and stay), the words and patches made again from the result. The scale is the
    record's own; `confirmed_scale` stands in for a record stored without one (the unit in force
    when it was confirmed). None when neither says, so nothing can be re-read safely."""
    from meshpipeline.application.geometry_check import rescaled_lengths

    was = record.get("scale_to_m") or confirmed_scale
    try:
        was_f = float(was) if was is not None else 0.0
    except (TypeError, ValueError):
        return None
    if not was_f > 0:
        return None
    k = float(scale_to_metres) / was_f
    plain = {key: v for key, v in record.items() if key not in _RECORD_ONLY and key != "scale_to_m"}
    reread = rescaled_lengths(plain, k) if abs(k - 1.0) > 1e-12 else dict(plain)
    reread.update(scale_to_m=float(scale_to_metres), unit=unit)
    body = body_of(reread)
    return {**{key: record[key] for key in ("confirmed_at", "owner_id") if key in record},
            **reread, "message": confirmation_message(body), "patches": patches_from(body),
            "reread": {"from_scale_to_m": was_f, "factor": k}}


__all__ = ["BUILT_IN_WALL", "CONFIRMED_MARK", "assembly_sentence", "body_of", "confirmation_message", "declared_case", "distinct_opening_names",
           "renamed_openings_sentence",
           "patches_from", "replace_declaration",
           "reread_record", "sizeless_record", "thermal_confirmation_message", "thermal_declared",
           "unit_sentence", "with_declaration"]
