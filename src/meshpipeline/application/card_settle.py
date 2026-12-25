# Responsibility: WHAT A PART FROM BEFORE ITS RECORD KEPT THE ANALYSIS IS SETTLED AS (application/card_part.settle_record):
#   the plan's record with what the session was planned for, and the openings, direction and length it was confirmed
#   with, from the reads settle_record makes.
# Owns: the settled record as plain data (settled_record).
# Boundaries: text moved out of application/card_part.py (settle_record's body), which imports it back and keeps the
#   reads and the write, and out of engineer/ws_tools/stage_inputs.py (an opening's place, a positive length), which
#   imports those back. No store, no database, no model.
# Collaborates with: application/card_part.py (settle_record), application/plan_record.py, application/purpose_map.py,
#   engineer/ws_tools/stage_inputs.py (the openings' roles and places).
from __future__ import annotations

import copy
import math
from typing import Any


def _positive(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


#: what an opening is, kept with the role it was given: a check drawn again (another unit, another reading) finds it by
#: its place, and never loses it
_GEOMETRY = ("shape", "kind", "centroid_mm", "normal", "diameter_mm", "width_mm", "height_mm", "inner_diameter_mm",
             "flow_area_mm2")


def place_of(o: dict[str, Any], scale_to_m: Any) -> dict[str, Any]:
    """An opening's measured geometry with the scale its millimetres were read in."""
    return {**{k: copy.deepcopy(o[k]) for k in _GEOMETRY if o.get(k) is not None}, "scale_to_m": _positive(scale_to_m),
            "across_mm": o.get("across_mm") or _across(o)}


def _across(o: dict[str, Any]) -> float:
    return max(float(o.get(k) or 0) for k in ("diameter_mm", "width_mm", "height_mm"))


def settled_record(record: dict[str, Any], route: str, topology: str, purpose: Any,
                   was: dict[str, Any]) -> dict[str, Any] | None:
    """THE RECORD settle_record keeps, from the plan's record as read (`record`), the route the session's messages say
    (engineer_chat.route_read: its reading's `route` and `topology`), the session's purpose and the earlier confirmation
    (`was`, {} with none): None when nothing is settled (the record says its analysis, or nothing tells it). Raises
    where settle_record's own `except` catches it (nothing is then settled)."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    if record.get("analysis"):
        return None
    to = PLAN.analysis(record) or {pm.ROUTE_FEA: PLAN.FEA, pm.ROUTE_FLOW: PLAN.OF_FLOW.get(topology, "")}.get(
        route, "") or next((a for a, p in PLAN.RUN_PURPOSE.items()
                            if p == str(purpose or "")), "")
    if not to:
        return None
    inputs = dict(record.get(SI.INPUTS) or {})
    if was.get("flow") and was["flow"] == PLAN.ANALYSES[to][1]:
        scale = was.get("scale_to_m")
        edits = {str(k): dict(v) for k, v in (inputs.get("openings") or {}).items() if isinstance(v, dict)}
        for o in was.get("openings") or []:
            if isinstance(o, dict) and o.get("id") is not None and o.get("role") in SI.ROLES:
                edits[str(o["id"])] = {**edits.get(str(o["id"]), {}), "role": o["role"], "at": place_of(o, scale),
                                       **({"name": str(o["name"])[:40]} if o.get("name") else {})}
        if edits and to == PLAN.INTERNAL:
            inputs["openings"] = edits
        if was.get("input_kind"):
            inputs.setdefault("input_kind", was["input_kind"])
        if was.get("reference_length_typed") and _positive(was.get("reference_length_mm")):
            inputs.setdefault("reference_length_mm", _positive(was["reference_length_mm"]))
    return {**record, "analysis": to, "flow": PLAN.ANALYSES[to][1], **({SI.INPUTS: inputs} if inputs else {})}


__all__ = ["settled_record"]
