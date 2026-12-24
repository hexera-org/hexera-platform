# Responsibility: What the API does for a route Opus set (engineer/ws_tools/route_set's note, applied once the turn's
#   reply is collected: api/v1/chat._route_set and agents/intake/message.keep_route_set), as plain data: the one turn
#   nobody typed that may follow, its words and whether it is due, what the locked session's columns get, and what the
#   reply's poll says of it. (FOLLOW_KIND, FOLLOW_TEXT, follow_text and follow_due moved out of
#   engineer/ws_tools/route_set.py, text unchanged; route_kept out of message.keep_route_set and route_answer out of
#   chat._route_set; those modules import these names back.)
# Owns: nothing stored - every function takes what its caller read (the note, the turn's slot, the session's columns).
# Boundaries: no store, no database, no clock, no model call.
# Collaborates with: engineer/ws_tools/route_set.py, api/v1/chat.py, agents/intake/message.py, application/plan_record.py
#   (WHAT), application/purpose_map.py (with_route_set), application/engineer_state.py (has_card, via engineer_chat).
from __future__ import annotations

from typing import Any

from meshpipeline.application.plan_record import WHAT

#: the turn nobody typed when a turn set the route and ended with no plan on the card and no question asked
FOLLOW_KIND = "route set"
FOLLOW_TEXT = ("[Nobody typed this. The part is meshed for this now, from the user's words: {what}. No plan is on the card "
               "yet. If they asked for a mesh, make the plan now and show it. Otherwise answer anything still open in one "
               "short line, or ask what is missing. Repeat nothing they were told.]")


def follow_text(row: dict[str, Any]) -> str:
    """The follow-up turn's words for a route Opus set and meshes; "" when it does not mesh it (no follow-up)."""
    if not row.get("opus", True):
        return ""
    return FOLLOW_TEXT.format(what=WHAT.get(str(row.get("analysis") or ""), "the route you set"))


def follow_due(row: dict[str, Any], slot: dict[str, Any] | None, *, asked: bool) -> bool:
    """WHETHER THE ONE TURN NOBODY TYPED FOLLOWS the turn that set route `row`: only when that turn left no card and
    asked nothing (`slot`: its reply slot, `asked`: it ended on a question of Opus's) - never "the plan comes next" and
    nothing. Never for a route Opus does not mesh, nor for a flow with through or around not said, nor when the turn
    began while the part was being read (the chat flow's one continuation brings the plan when the reading ends)."""
    from meshpipeline.application import engineer_chat as EC
    if not follow_text(row) or str(row.get("analysis") or "") == "cfd" or (slot or {}).get("answered_unread"):
        return False
    return not EC._has_card(slot or {}) and not asked


def route_kept(row: dict[str, Any], messages: Any, dimensionality: Any, job_id: Any) -> dict[str, Any]:
    """What message.keep_route_set writes for route `row` (the note) on the locked session's columns (`messages`: its
    conversation as a list, `dimensionality`, `job_id`): {"messages": the conversation with the hand-over kept on the
    user's latest message (a part Opus hands over: purpose_map.with_route_set), None when it is left as it is;
    "dimensionality": what the part's dimensionality becomes (a 2D case handed over records 2D; a route Opus meshes set
    over its own 2D hand-off clears it), None when it is left as it is; "bookkeeping": whether the part check's
    bookkeeping runs (a part Opus meshes, with no run)}."""
    from meshpipeline.application import purpose_map as pm
    if not row.get("opus", True):
        dim = str(row.get("dimensionality") or "")
        return {"messages": pm.with_route_set(messages, str(row.get("analysis") or ""), opus=False, dimensionality=dim),
                "dimensionality": pm.TWO_D if dim.upper() == pm.TWO_D else None, "bookkeeping": False}
    taken_back = str(dimensionality or "").upper() == pm.TWO_D and any(
        isinstance(m, dict) and m.get(pm.DIMENSIONALITY_SET) == pm.TWO_D for m in messages)
    return {"messages": None, "dimensionality": "" if taken_back else None, "bookkeeping": not job_id}


def route_answer(row: dict[str, Any]) -> dict[str, Any]:
    """What the reply's poll says of route `row` once it is applied (chat._route_set): {"restage": True} when the part
    is measured for another route than its page showed (the console reads the check again); {} otherwise."""
    return {"restage": True} if row.get("was") and row["was"] != row.get("analysis") else {}


__all__ = ["FOLLOW_KIND", "FOLLOW_TEXT", "follow_due", "follow_text", "route_answer", "route_kept"]
