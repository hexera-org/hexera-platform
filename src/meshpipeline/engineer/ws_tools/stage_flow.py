# Responsibility: OPUS SETS THE FLOW ON THE PART CHECK'S STAGE (older-routes clean-out, 20 Dec): on a part Opus owns no
#   word rule reads the user's words any more (application/flow_kind FLOW-10, application/setup_words.from_opus) -
#   "it's internal flow", "the nose points +x", "z is up", "it sits on the ground" are Opus's to read, in any language
#   and phrasing, and its set_stage_flow puts them on the stage: the flow through or around the part, which way is up,
#   the flow's direction, on the ground or in free air. The measured shape and the pictures still propose what was not
#   said.
# Owns: the set_stage_flow tool.
# Boundaries: before the part check is confirmed only (after it, a change of flow is reopen_part_check's, engineer/
#   ws_tools/study_lead; the plan's own direction and ground are the plan's set_flow / set_ground). Writes only what
#   Opus set beside the check (application/geometry_check.OPUS_STAGE) and draws the named stage again from the stored
#   check (geometry_check.restage): no model, no measuring, no database.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/geometry_check.py (read_opus_stage,
#   keep_opus_stage, restage), application/card_rule.py (quoted), application/setup_words.py (AXES).
from __future__ import annotations

import logging
import time
from typing import Any

from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

#: the user's flow, as the stage records it
FLOW_KINDS = {"through": "internal", "around": "external"}
AXES = ("+x", "-x", "+y", "-y", "+z", "-z")


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    # (the shape engineer/tools.py's _tool makes)
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


def _confirmed(session_id: str) -> bool:
    """Whether the part check was confirmed (confirmed.json beside it). Unknown: not confirmed."""
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store
    try:
        get_object_store().get_bytes(object_key=check_object_key(session_id, "confirmed.json"))
        return True
    except ObjectNotFound:
        return False
    except Exception:  # noqa: BLE001 - unknown: the setting is kept, the confirm route reads the stage as it is
        return False


def settings_from(args: dict[str, Any], said: str, why: str) -> tuple[dict[str, Any], str]:
    """What this call sets, in the stage's fields (geometry_check.OPUS_STAGE), each with the words it was set from; or
    the refusal in words for Opus. Pure."""
    out: dict[str, Any] = {}
    flow = str(args.get("flow") or "").strip().lower()
    if flow:
        if flow not in FLOW_KINDS:
            return {}, f"flow is 'through' or 'around', not '{flow}'"
        out.update(flow=FLOW_KINDS[flow], flow_said=said, flow_why=why)
    for arg, field in (("up_axis", "up_axis"), ("flow_direction", "flow_axis")):
        value = str(args.get(arg) or "").strip().lower()
        if value:
            if value not in AXES:
                return {}, f"{arg} is one of {', '.join(AXES)}, not '{value}'"
            out.update({field: value, field + "_said": said})
    if isinstance(args.get("on_ground"), bool):
        out.update(grounded=bool(args["on_ground"]), grounded_said=said)
    if not out:
        return {}, "nothing to set: give flow, up_axis, flow_direction or on_ground"
    up, along = out.get("up_axis"), out.get("flow_axis")
    if up and along and up[1] == along[1]:
        return {}, "the flow cannot run along the up axis: say one of them as the user did, and ask about the other"
    if out.get("flow") == "internal" and (along or "grounded" in out):
        return {}, "a direction and the ground belong to a flow around the part, not through it"
    return out, ""


@REG.tool(_tool(
    "set_stage_flow",
    "Before the part check is confirmed: put what the user's words say about the flow on the part check's stage. "
    "Code reads none of their words any more on this part - only you do, in any language and phrasing - and the "
    "stage's proposal otherwise comes from the measured shape and the pictures. flow: 'through' (internal: the fluid "
    "flows through the part, between its openings) or 'around' (external: a body in a flow). up_axis: which of the "
    "part's axes points up ('z is up'). flow_direction: the way the fluid travels in the part's axes (the fluid travels "
    "away from the nose: 'the nose points -x' is flow_direction +x). on_ground: true when it sits on the ground (a car, "
    "a building), false when they say free air. Give only what they said; ask in your own words about what is still "
    "open. Never for a question that only mentions a flow. After the part check is confirmed, a change of flow is "
    "reopen_part_check; at the plan, a direction or ground is the plan's set_flow / set_ground.",
    {"said": {"type": "string", "description": "the user's own words from this message that say it"},
     "why": {"type": "string", "description": "what you read, in a few plain words"},
     "flow": {"type": "string", "enum": sorted(FLOW_KINDS)},
     "up_axis": {"type": "string", "enum": list(AXES)},
     "flow_direction": {"type": "string", "enum": list(AXES)},
     "on_ground": {"type": "boolean"}},
    ["said", "why"]))
def set_stage_flow(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import geometry_check as GC
    sid = str(session.session_id)
    said, why = str(args.get("said") or "").strip(), str(args.get("why") or "").strip()
    refused = CR.quoted(session, said)
    if refused:
        return {"refused": refused}
    if bool((getattr(session, "t", None) or {}).get("running")):
        return {"refused": "a run of this part is going: the part check's flow is set before a run, not during one"}
    if _confirmed(sid):
        return {"refused": "the part check is confirmed already: to change the flow through or around it, use "
                           "reopen_part_check; a direction or the ground at the plan is set_flow / set_ground"}
    setting, refused = settings_from(args, said, why)
    if refused:
        return {"refused": refused}
    current = GC.read_opus_stage(sid) or {}
    if setting.get("flow") == "internal":
        # through the part: an earlier direction or ground for a flow around it no longer applies
        current = {k: v for k, v in current.items() if not k.startswith(("flow_axis", "up_axis", "grounded"))}
    kept = {**current, **setting, "at": round(time.time(), 1)}
    if not GC.keep_opus_stage(sid, kept):
        return {"refused": "it could not be kept just now, so nothing changed: ask the user to send the message again"}
    try:
        drawn = GC.restage(sid) is not None
    except Exception:  # noqa: BLE001 - kept; the next read of the check draws it (geometry_check.sync_opus_stage)
        logger.warning("set_stage_flow: the stage was not drawn again - session=%s", sid, exc_info=True)
        drawn = False
    set_words = [w for w in (
        {"internal": "flow through the part", "external": "flow around the part"}.get(str(setting.get("flow") or "")),
        f"up is {setting['up_axis']}" if setting.get("up_axis") else "",
        f"the flow travels along {setting['flow_axis']}" if setting.get("flow_axis") else "",
        ("on the ground" if setting["grounded"] else "in free air") if "grounded" in setting else "") if w]
    return {"kept": True, "set": set_words, "stage": "shown now" if drawn else "shown once the part check has named "
            "the part", "says": "say in one short line what you set; ask about anything still open in your own words"}


__all__ = ["AXES", "FLOW_KINDS", "set_stage_flow", "settings_from"]
