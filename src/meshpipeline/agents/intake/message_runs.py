# Responsibility: THE RUNS AND THE PLAN ONE CHAT MESSAGE SEES, as values (split out of agents/intake/message.py, text
#   unchanged): the runs the conversation marks, an ended run as the intake turn is told it, whether a plan is the
#   older intake's submission, the line said while a run goes, and whether the user typed a requirement once the
#   plan stood.
# Owns: nothing durable - every function reads values it is given.
# Boundaries: pure - no store, no session row, no lock, no clock. agents/intake/message.py imports these names back;
#   what reads the session row (`typed_at_plan`, `PreviousRun.as_state`) hands its fields here.
"""THE RUNS AND THE PLAN OF ONE CHAT MESSAGE, read as values (see agents/intake/message.py)."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def previous_run_state(job_id: str, status: str = "", outcome: str = "", cells: int | None = None,
                       engine: str = "", purpose: str = "", earlier_job_id: str = "") -> dict:
    """PreviousRun.as_state over the run's fields: what the intake turn is told of the run this conversation made."""
    out: dict = {"job_id": job_id, "status": status, "outcome": outcome}
    out.update({k: v for k, v in (("cells", cells), ("engine", engine),
                                  ("purpose", purpose), ("earlier_job_id", earlier_job_id)) if v})
    return out


def marked_runs(messages: Sequence[Any]) -> list[str]:
    """The runs the conversation marks, in the order they started (a run's id rides on the message it started after:
    the approval's link, and a change run's kept reply - keep_change_request). Pure."""
    out: list[str] = []
    for m in messages or ():
        raw = m.get("job_id") if isinstance(m, dict) else None
        if raw and str(raw) not in out:
            out.append(str(raw))
    return out


#: said when Opus asked to open the part check again while a run of the part is going
REOPEN_WHILE_RUNNING = "A run of this part is going, so the part check cannot open again until that run ends or is stopped."


def while_running_line() -> str:
    """REOPEN_WHILE_RUNNING with Opus's way on (fea_engineer.NEXT_STEP): no word the user must type."""
    from meshpipeline.engines.fea_engineer import NEXT_STEP
    return f"{REOPEN_WHILE_RUNNING} {NEXT_STEP}"


def typed_at_plan_of(intake_gate: Any, messages: Any, user_notes: Any) -> bool:
    """CHAT-new5: whether the user typed a requirement once the plan stood - a note from the notes box, or a chat
    note of a turn after the plan was proposed (its approval's `proposal_msg_count`). The first answer and the
    answers before the plan are not: the run reads them itself. (message.typed_at_plan over the session's fields.)"""
    from meshpipeline.contracts.user_notes import SOURCE_CHAT, SOURCE_CONSOLE, own_notes, system_written
    approval = (intake_gate or {}).get("approval") or {}
    try:
        users_then = int(approval.get("proposal_msg_count") or 0)
    except (TypeError, ValueError):
        users_then = 0
    # a note's turn counts the user's OWN messages (contracts/user_notes); the proposal counted every user message
    planned_at, seen = 0, 0
    for m in messages or []:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        seen += 1
        if seen > users_then:
            break
        if not m.get("_synthetic") and not system_written(m.get("content")):
            planned_at += 1
    for n in own_notes(user_notes or []):
        if n.get("source") == SOURCE_CONSOLE:
            return True
        turn = n.get("turn")
        if n.get("source") == SOURCE_CHAT and isinstance(turn, int) and turn > planned_at:
            return True
    return False


def intake_submission(approval: dict | None) -> bool:
    """An approval whose payload the older intake submitted (its own request), not the engineer's routing payload
    (approval.engineer_payload). Pure."""
    from meshpipeline.agents.intake import approval as ap
    payload = (approval or {}).get("payload")
    return isinstance(payload, dict) and payload.get("request_txt") != ap.ENGINEER_REQUEST


__all__ = ["REOPEN_WHILE_RUNNING", "intake_submission", "marked_runs", "previous_run_state", "typed_at_plan_of",
           "while_running_line"]
