# Responsibility: THE PARTS CHECKLIST'S POLL, as plain data (GET /api/v1/geometry/{session_id}/check/parts): whether a
#   reply is still owed to the user's last requirement, whether the cost line of the notes as they stand is owed, and
#   whether a reading waits for the stage's sizing of the part - each decided over what was read (the session's
#   fields, the stored reading, the check, the clock as read).
# Boundaries: pure; nothing here reads the store, the database, the clock or a model, and nothing is written.
# Collaborates with: agents/intake/plan_reply.py (owed_note), application/part_matches.py (count_owed,
#   waits_for_sizing) and application/plan_cost.py (stage_sized, sizing_under_way), which import these back;
#   rust/parts-poll-rs (the port).
"""The parts checklist poll's decisions (moved out of plan_reply.py, part_matches.py and plan_cost.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.application.part_matches_notes import key_of

#: CHAT-N8 (application/part_matches): a reading kept with no cost while the stage still sized the part keeps what
#: reads it again under this key
RULE_COST_AFTER_SIZING = "CHAT-N8"
COST_AFTER_SIZING = "cost_after_sizing"


def own_turns(messages: Sequence[Any]) -> int:
    from meshpipeline.contracts.user_notes import system_written
    return sum(1 for m in messages or () if isinstance(m, Mapping) and m.get("role") == "user"
               and not m.get("_synthetic") and not system_written(m.get("content")))


def owed_note_of(messages, user_notes) -> dict | None:
    """agents/intake/plan_reply.owed_note past its two guards (no run, the plan still stands): the requirement a reply
    is still owed to - the conversation ends on the user's message, and that message was kept as the user's chat note
    (agents/intake/message._keep_requirement). None otherwise."""
    from meshpipeline.contracts.user_notes import SOURCE_CHAT
    messages = list(messages or [])
    if not messages or not isinstance(messages[-1], Mapping) or messages[-1].get("role") != "user":
        return None
    turn = own_turns(messages)
    return next((dict(n) for n in reversed(list(user_notes or []))
                 if isinstance(n, Mapping) and n.get("source") == SOURCE_CHAT and n.get("turn") == turn), None)


def cost_owed(seen: Mapping | None, stored: Mapping | None, notes: str) -> dict | None:
    """application/part_matches.count_owed over what it read: {"key", "cost"} when the reading of the notes as they
    stand (`notes`, for the parts `seen`) is done and costed, else None. Whether its line was said already is the
    caller's read (part_matches.COUNT_SAID). `notes` may be given as a zero-argument function: it is called only once
    the reading is done and costed, as count_owed read the notes."""
    if seen is None or stored is None or stored.get("status") != "done" or not stored.get("cost"):
        return None
    if stored.get("key") != key_of(_called(notes), seen["table"]):
        return None
    return {"key": stored["key"], "cost": dict(stored["cost"])}


def stage_sized_of(stored: Mapping | None) -> bool:
    """application/plan_cost.stage_sized over the check as read: whether the stage sized this session's FEA part
    (PLAN-fea-22). Never raises."""
    try:
        from meshpipeline.application import fea_check as FC
        stored = stored or {}
        got = (stored.get("facts") or {}).get(FC.PLAN_FACT_KEY)
        return bool(stored.get("source")) and isinstance(got, Mapping) and bool(got.get("sized"))
    except Exception:  # noqa: BLE001 - not known: not costed
        return False


def sizing_under_way_of(check: Mapping | None, now: float) -> bool:
    """application/plan_cost.sizing_under_way over the check as read and the clock `now`: the stage's sizing marker
    on the check ("sizing", PLAN-fea-22) and that marker's own clock not past (TIME-11). `now` may be given as a
    zero-argument function (the clock): it is read only for a marker with its own clock. Never raises."""
    try:
        from meshpipeline.application import fea_check as FC
        mark = ((check or {}).get("facts") or {}).get(FC.PLAN_FACT_KEY)
        if not isinstance(mark, Mapping) or not mark.get("sizing"):
            return False
        until = float(mark.get("until") or 0.0)
        return not until or float(_called(now)) <= until
    except Exception:  # noqa: BLE001 - not known: not under way
        return False


def waits_of(stored: Mapping | None, check: Mapping | None, now: float) -> str:
    """application/part_matches.waits_for_sizing over the check read once (it reads the check for each of its two
    questions): "sizing", "sized" or "". Never raises."""
    try:
        if not isinstance(stored, Mapping) or stored.get("cost") or not isinstance(stored.get(COST_AFTER_SIZING), Mapping):
            return ""
        if stage_sized_of(check):
            return "sized"
        return "sizing" if sizing_under_way_of(check, now) else ""
    except Exception:  # noqa: BLE001 - not known: as before
        return ""


__all__ = ["COST_AFTER_SIZING", "RULE_COST_AFTER_SIZING", "cost_owed", "own_turns", "owed_note_of", "sizing_under_way_of",
           "stage_sized_of", "waits_of"]


def _called(v: Any) -> Any:
    """A value given as itself, or as a zero-argument function to call when it is needed."""
    return v() if callable(v) else v
