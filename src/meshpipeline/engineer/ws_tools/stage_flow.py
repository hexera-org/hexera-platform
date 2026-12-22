# Responsibility: OPUS SETS HOW A FLOW AROUND THE PART MEETS IT (older-routes clean-out, 20 Dec): on a part Opus owns no word
#   rule reads the user's words (application/setup_words.from_opus) - "the nose points +x", "z is up", "it sits on the
#   ground" are Opus's to read, in any language and phrasing, and its set_stage_flow keeps them: which way is up, the
#   flow's direction, on the ground or in free air. The measured shape and the pictures still propose what was not said.
# Owns: the set_stage_flow tool.
# Boundaries: whether the flow is around the part or through it is set_route's (engineer/ws_tools/route_set) alone. Writes
#   only the plan's record (application/plan_record) and draws the part check's proposal again: no model, no measuring,
#   no database. Not while a run goes.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/plan_record.py, application/
#   geometry_check.py (keep_opus_stage), application/card_rule.py (quoted), application/setup_words.py (AXES).
from __future__ import annotations

import time
from typing import Any

from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.tools import _tool

AXES = ("+x", "-x", "+y", "-y", "+z", "-z")


def settings_from(args: dict[str, Any], said: str) -> tuple[dict[str, Any], str]:
    """What this call sets, in the stage's fields (geometry_check.OPUS_STAGE), each with the words it was set from; or
    the refusal in words for Opus. Pure."""
    out: dict[str, Any] = {}
    for arg, field in (("up_axis", "up_axis"), ("flow_direction", "flow_axis")):
        value = str(args.get(arg) or "").strip().lower()
        if value:
            if value not in AXES:
                return {}, f"{arg} is one of {', '.join(AXES)}, not '{value}'"
            out.update({field: value, field + "_said": said})
    if isinstance(args.get("on_ground"), bool):
        out.update(grounded=bool(args["on_ground"]), grounded_said=said)
    if not out:
        return {}, "nothing to set: give up_axis, flow_direction or on_ground"
    up, along = out.get("up_axis"), out.get("flow_axis")
    if up and along and up[1] == along[1]:
        return {}, "the flow cannot run along the up axis: say one of them as the user did, and ask about the other"
    return out, ""


@REG.tool(_tool(
    "set_stage_flow",
    "On a flow around the part (set_route external_cfd): keep what the user's words say about how the flow meets it. No "
    "code reads their words; what they did not say comes from the measured shape and the pictures. up_axis: which of the "
    "part's axes points up ('z is up'). flow_direction: the way the fluid travels in the part's axes (the fluid travels "
    "away from the nose: 'the nose points -x' is flow_direction +x). on_ground: true when it sits on the ground (a car, "
    "a building), false when they say free air. Give only what they said. In the plan's commands a direction or a ground "
    "is set_flow / set_ground, and those stand.",
    {"said": {"type": "string", "description": "the user's own words from this message that say it"},
     "why": {"type": "string", "description": "what you read, in a few plain words"},
     "up_axis": {"type": "string", "enum": list(AXES)},
     "flow_direction": {"type": "string", "enum": list(AXES)},
     "on_ground": {"type": "boolean"}},
    ["said", "why"], {"said": "z is up and the car sits on the road", "why": "z up, on the ground",
                      "up_axis": "+z", "on_ground": True}))
def set_stage_flow(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    sid = str(session.session_id)
    said = str(args.get("said") or "").strip()
    refused = CR.quoted(session, said)
    if refused:
        return {"refused": refused}
    if bool((getattr(session, "t", None) or {}).get("running")):
        return {"refused": "a run of this part is going: this is set before a run, not during one"}
    record = PLAN.read(sid)
    if PLAN.flow(record) != "external":
        return {"refused": "a direction, which way is up and the ground belong to a flow around the part: set that first "
                           "(set_route external_cfd) if that is what they mean"}
    setting, refused = settings_from(args, said)
    if refused:
        return {"refused": refused}
    if not GC.keep_opus_stage(sid, {**record, **setting, "at": round(time.time(), 1)}):
        return {"refused": "it could not be kept just now, so nothing changed: ask the user to send the message again"}
    PLAN.draw(sid)
    return {"kept": True, "set": [w for w in (
        f"up is {setting['up_axis']}" if setting.get("up_axis") else "",
        f"the flow travels along {setting['flow_axis']}" if setting.get("flow_axis") else "",
        ("on the ground" if setting["grounded"] else "in free air") if "grounded" in setting else "") if w],
        "says": "it is on the card now: say in one short line what you set"}


__all__ = ["AXES", "set_stage_flow", "settings_from"]
