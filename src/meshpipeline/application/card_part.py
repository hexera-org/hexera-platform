# Responsibility: WHAT THE PART IS MESHED FOR, ON THE CARD (22 Dec: everything configurable is on the card): the file's unit,
#   what the file is, a flow around the part (its direction, the ground, the reference length, the far field) or through
#   it (its openings) - and what a press of Proceed gives the run, made from the card's revision alone.
# Owns: the part as each revision of the card holds it (part_of), its rows, what a Save of them sets on the plan's record,
#   and the run's inputs from a revision (run_of).
# Boundaries: one record says it (application/plan_record; what was measured is the part check's): the card holds a copy
#   per revision, taken again when the record or the check moves on (application/card_press), so what is drawn, what is
#   pressed and what runs are the same. No HTTP, no database, no model.
# Collaborates with: application/plan_record.py, engineer/ws_tools/stage_inputs.py (the openings), application/card_form.py
#   (the form, its checks), application/card_press.py (draws, saves and presses), engines/far_field.py (the default
#   margins), agents/intake/approval.engineer_payload (takes run_of).
from __future__ import annotations

import logging
import time
from typing import Any

from meshpipeline.application.card_part_rows import (  # noqa: F401 - moved there; every caller reads them here
    _MARGINS,
    CHOOSE,
    FILE,
    FILES,
    FLOW,
    FLOWS,
    OPENING,
    PLAN_OF_OTHER,
    REFERENCE,
    ROLES,
    SET_OPENINGS,
    SET_UNIT,
    UNIT,
    UNIT_ALONE,
    UNITS,
    _choices,
    _positive,
    _ruler,
    _size,
    default_rows,
    flow_direction,
    is_part,
    lacks,
    live_rows,
    part_rows,
    part_size_of,
    up_of,
)
from meshpipeline.application.card_run import (  # noqa: F401 - moved there; every caller reads them here
    _OPENING_FIELDS,
    _no_ground,
    _Opening,
    openings_of,
    patches_of,
    run_of_at,
)

logger = logging.getLogger(__name__)

#: the turn nobody typed that plans again after a change of the flow or the unit
REPLAN_KIND = "card changed"
REPLAN_TEXT = ("[Nobody typed this. The user changed the part on the card and saved it: {said}. The plan was for the part "
               "as it was. Make the plan again for the part as it is now: choose the mesher "
               "and set the commands that fit, drop the ones that do not, and show the new plan. If something it needs "
               "is not known, ask for that in one short line.]")


def stage_of(session_id: str) -> dict[str, Any]:
    """The part as measured, for the flow that is set, with what Opus and the user set; {} on FEA or with no flow set.
    Never raises."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    try:
        return SI._stage(str(session_id))[0] or {}
    except Exception:  # noqa: BLE001 - the card is drawn without the part's rows
        logger.warning("card part: the stage was not read - session=%s", session_id, exc_info=True)
        return {}


#: of the measured part, what the card's rows and its run are made from
_STAGE = ("part", "input_kind", "flow", "openings", "seed_point_mm", "size_mm", "scale_to_m", "up_axis", "flow_axis",
          "grounded", "reference_length_mm", "reference_length_typed", "air_region", "leaks", "perforated_answer")


def part_of(session_id: str) -> dict[str, Any]:
    """THE PART AS THE CARD HOLDS IT: {"analysis" (application/plan_record), "unit", "scale_to_m", "stage"} - the unit it
    is read in, and for a flow what was measured with what is set."""
    import json

    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application.engineer_part import bound_unit
    sid = str(session_id)
    stage = stage_of(sid)
    unit = bound_unit(sid) or {}
    got = {"analysis": PLAN.analysis(PLAN.read(sid)), "unit": str(unit.get("unit") or ""),
           "scale_to_m": unit.get("scale_to_metres"), "stage": {k: stage[k] for k in _STAGE if stage.get(k) is not None}}
    return json.loads(json.dumps(got, default=str))


def settle_record(session: Any) -> None:
    """A PART FROM BEFORE ITS RECORD KEPT THE ANALYSIS (application/plan_record): what the session was planned for, and
    the openings, direction and length it was confirmed with, are written on the record once, so its card and the next
    run read the one place (only on a part Opus owns: card_press asks first). Nothing on a part whose record says it.
    Never raises."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    sid = str(session.id)
    try:
        record = PLAN.read(sid)
        if record.get("analysis"):
            return
        _kind, reading = EC.route_read(session)
        to = PLAN.analysis(record) or {pm.ROUTE_FEA: PLAN.FEA, pm.ROUTE_FLOW: PLAN.OF_FLOW.get(reading.topology, "")}.get(
            reading.route, "") or next((a for a, p in PLAN.RUN_PURPOSE.items()
                                        if p == str(getattr(session, "purpose", "") or "")), "")
        if not to:
            return
        inputs = dict(record.get(SI.INPUTS) or {})
        was = _confirmed(sid)
        if was.get("flow") and was["flow"] == PLAN.ANALYSES[to][1]:
            scale = was.get("scale_to_m")
            edits = {str(k): dict(v) for k, v in (inputs.get("openings") or {}).items() if isinstance(v, dict)}
            for o in was.get("openings") or []:
                if isinstance(o, dict) and o.get("id") is not None and o.get("role") in SI.ROLES:
                    edits[str(o["id"])] = {**edits.get(str(o["id"]), {}), "role": o["role"], "at": SI.place_of(o, scale),
                                           **({"name": str(o["name"])[:40]} if o.get("name") else {})}
            if edits and to == PLAN.INTERNAL:
                inputs["openings"] = edits
            if was.get("input_kind"):
                inputs.setdefault("input_kind", was["input_kind"])
            if was.get("reference_length_typed") and _positive(was.get("reference_length_mm")):
                inputs.setdefault("reference_length_mm", _positive(was["reference_length_mm"]))
        if GC.keep_opus_stage(sid, {**record, "analysis": to, "flow": PLAN.ANALYSES[to][1],
                                    **({SI.INPUTS: inputs} if inputs else {})}):
            PLAN.draw(sid)
    except Exception:  # noqa: BLE001 - the next read of the card does it
        logger.warning("card part: the part's record was not settled - session=%s", sid, exc_info=True)


def _confirmed(session_id: str) -> dict[str, Any]:
    import json

    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        got = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json")))
    except Exception:  # noqa: BLE001 - none
        return {}
    return got if isinstance(got, dict) else {}


# ------------------------------------------------------------------------------------------------------ the rows
def part_size(session_id: str, stage: dict[str, Any]) -> dict[str, Any]:
    """THE PART'S OWN SIZE, for the values it cannot have (card_form.edit_form): {"size_mm", "opening_mm": the narrowest
    inlet or outlet of a flow through it}; what is not known is left out (card_part_rows.part_size_of), the part check
    read only when the stage has no size. Never raises."""
    from meshpipeline.application import geometry_check as GC
    try:
        check = None if _size(stage) else GC.read_check(str(session_id))
    except Exception:  # noqa: BLE001 - what is not known is not checked
        logger.warning("card part: the part's size was not read - session=%s", session_id, exc_info=True)
        return {}
    return part_size_of(stage, check)


# ------------------------------------------------------------------------------------------------------ the Save
def stage_edits(ops: list[dict[str, Any]]) -> dict[str, Any]:
    """What checked ops set: {"unit", "flow", "inputs": {input_kind, reference_length_mm}, "roles": {id: role}}."""
    out: dict[str, Any] = {"inputs": {}, "roles": {}}
    for op in ops:
        key, value = op.get("key"), op.get("value")
        if key == UNIT:
            out["unit"] = value
        elif key == FLOW:
            out["flow"] = value
        elif key == FILE:
            out["inputs"]["input_kind"] = value
        elif key == REFERENCE:
            out["inputs"]["reference_length_mm"] = _positive(value)
        elif key == OPENING:
            out["roles"][str((op.get("where") or [""])[0])] = value
    return out


def set_on_record(session_id: str, edits: dict[str, Any], said: str) -> bool:
    """The user's edits kept on the plan's record, as Opus's tools keep theirs: False when they could not be kept
    (nothing changed)."""
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    sid = str(session_id)
    if edits.get("flow") and PLAN.set_analysis(sid, PLAN.OF_FLOW[edits["flow"]], said=said,
                                               why="set on the card") is None:
        return False
    if edits["inputs"] or edits["roles"]:
        held = {**SI._held(sid), **edits["inputs"]}
        openings = {str(k): dict(v) for k, v in (held.get("openings") or {}).items() if isinstance(v, dict)}
        for oid, role in edits["roles"].items():
            openings[oid] = {**openings.get(oid, {}), "role": role, "by": SI.USER}
            openings[oid].pop("gone", None)
        if openings:
            stage = stage_of(sid)
            SI.keep_places(openings, [], {str(o.get("id")): o for o in stage.get("openings") or []}, [],
                           stage.get("scale_to_m"))
            held["openings"] = openings
        if not GC.keep_opus_stage(sid, {**PLAN.read(sid), SI.INPUTS: {**held, "said": said, "why": "set on the card",
                                                                      "at": round(time.time(), 1)}}):
            return False
        PLAN.draw(sid)
    return True


# ------------------------------------------------------------------------------------------------------- the run
def around_of(session_id: str) -> dict[str, Any]:
    """WHAT A STUDY'S OR FAMILY'S BUILD NEEDS OF A FLOW AROUND THE PART, from the plan's record: which way the fluid goes,
    the typed reference length and which way is up. (Its own commands carry the ground and the far field, as a single
    run's do; a direction among them stands over this one.)"""
    stage = stage_of(session_id)
    ref = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None
    up = stage.get("up_axis") or None
    return {"flow_topology": "external", **({"up_axis": up} if up else {}), "far_field": {
        "flow_axis": flow_direction(stage), **({"reference_length_m": ref / 1000.0} if ref else {}),
        **({"up_axis": up} if up else {})}}


def run_of(form: dict[str, Any] | None, part: dict[str, Any]) -> dict[str, Any]:
    """WHAT PROCEED GIVES THE RUN, from one revision of the card: {"analysis", "input_kind", "patches"} and, for a flow
    around the part, "flow_axis", "reference_length_m" (a typed one: otherwise the mesher measures the body, as the card
    shows it) and "requested_extents" (in body lengths, each side as shown); with "record", what the run's staging reads
    of the part (which way is up, the holes and leaks to close). Pure."""
    return run_of_at(form, part, time.time())


__all__ = ["FLOW", "OPENING", "PLAN_OF_OTHER", "REPLAN_KIND", "REPLAN_TEXT", "SET_OPENINGS", "SET_UNIT", "UNIT", "around_of",
           "UNIT_ALONE", "default_rows", "flow_direction", "is_part", "lacks", "live_rows", "openings_of", "part_of", "part_rows",
           "part_size", "patches_of", "run_of", "set_on_record", "settle_record", "stage_edits", "stage_of"]
