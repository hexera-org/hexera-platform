# Responsibility: WHAT A MESSAGE TO OPUS IS QUEUED WITH, as plain data (moved out of application/engineer_chat.py and
#   api/v1/chat.py, which build the data and import these back): every word the user said (the first turn's text),
#   whether the plan's approval still leaves room for Opus's first plan, the turn's own fields, the line of keys asked
#   lately, whether the words answer the question the last turn ended on, the faces named with a role, an older
#   session's flow through the part, and the talk task's arguments.
# Owns: nothing stored.
# Boundaries: no store, no database, no clock, no session object, no Celery: engineer_chat.ask reads and writes, and
#   calls these with what it read.
# Collaborates with: application/engineer_chat.py (ask, _named_of, flow_of), api/v1/chat.py (_users_words,
#   _no_card_yet), contracts/user_notes.py (system_written), engines/fea_engineer.py (named_roles),
#   agents/intake/approval.py (AWAITING), application/engineer_state.py (ENDED).
from __future__ import annotations

from typing import Any

from meshpipeline.application.engineer_state import ENDED

#: a talk turn's slot mark: nobody typed its text (a card's press) - the turn tells it to Opus as a fact (run_talk)
NOBODY_TYPED = "nobody_typed"
#: a talk turn's slot field: what the app did for the message (ask's `told`) - told to Opus as a fact of the turn,
#: never joined to the user's words (wave 12 decision 1)
TOLD = "told"
#: how many turns the line remembers
MAX_TURNS = 60


def users_words(messages: Any) -> str:
    """Every word the user said so far, verbatim, for the engineer's first turn (a turn the app sent in their name is
    none of them): api/v1/chat._users_words over the session's messages."""
    from meshpipeline.contracts.user_notes import system_written
    return "\n".join(str(m.get("content") or "") for m in messages or []
                     if isinstance(m, dict) and m.get("role") == "user" and str(m.get("content") or "").strip()
                     and not system_written(m.get("content")))


def plan_waits(gate: Any) -> bool:
    """api/v1/chat._no_card_yet's read of the plan's approval (the session's intake_gate): none yet, or one still
    waiting - no plan of the older authority has moved past waiting. Raises where that read raises."""
    from meshpipeline.agents.intake import approval as ap
    approval = (gate or {}).get("approval") or {}
    return approval.get("status") in (None, "", ap.AWAITING)


def turn_mine(now: float, ctx: dict | None, pressed: bool, told: str, running: bool, job_id: str) -> dict:
    """What engineer_chat.ask keeps of the message in its slot and in the latest pointer alike: when it was sent, what
    the workspace's chip said it is about, a press's mark, what the app did for it, and the run going."""
    return {"since": now, **({"context": ctx} if ctx else {}), **({NOBODY_TYPED: True} if pressed else {}),
            **({TOLD: str(told)} if str(told or "").strip() else {}),
            **({"job_id": str(job_id)} if running and job_id else {})}


def asked_line(before: dict, key: str) -> list[str]:
    """The keys asked lately, in order, with message `key`'s last (engineer_chat.ask: a reload collects each turn's
    reply, a queued one's too). `before`: the conversation's latest view before this message ({} with none)."""
    return [str(k) for k in (before.get("asked") or []) if k][-(MAX_TURNS - 1):] + [key]


def answers_question(before: dict, pressed: bool) -> bool:
    """THE ANSWER KEEPS ITS QUESTION (8.8): whether these words answer the question the last turn ended on
    (engineer_chat.ask) - that turn has ended, and the words were typed (a press's text never is)."""
    return bool(before.get("key") and before.get("status") in ENDED and not pressed)


def talk_kwargs(session_id: str, owner_id: str, key: str, text: str, faces: Any, source: dict | None, purpose: str,
                named: list, flow: dict, images: list, running: bool, job_id: str) -> dict:
    """The talk task's arguments for message `key` (engineer_chat.ask -> contracts/geometry_check.enqueue_engineer_talk),
    in the order the task is sent them. `images`: the pictures' rows as the worker reads them (engineer_state.image_rows)."""
    return dict(session_id=session_id, owner_id=str(owner_id), key=key, text=str(text or ""),
                faces=[dict(f) for f in faces or ()], source=source,
                **({"purpose": purpose} if purpose != "fea" else {}),
                **({"named": named} if named else {}),
                **({"flow": flow} if flow else {}),
                images=images,
                **({"running": True, "job_id": str(job_id or "")} if running else {}))


def named_of_data(purpose: str, on_record: bool, intake_patches: Any) -> list[dict]:
    """engineer_chat._named_of as data (`purpose`: engineer_chat.purpose_of; `on_record`: engineer_chat.on_record, read
    only off a CFD session): the faces the user named with a role on an FEA session, for Opus to place - [] on any other
    session, or with none."""
    if purpose == "cfd" or on_record:
        return []           # (Opus's plan keeps none: what a flow run was given is no named face of an FEA mesh)
    from meshpipeline.engines.fea_engineer import named_roles
    return named_roles({"intake_patches": list(intake_patches or [])})


def older_flow(intake_patches: Any) -> dict:
    """engineer_chat.flow_of on a session from before the plan's record: a flow through the part, with the openings its
    last plan named (the session's intake_patches)."""
    return {"flow_topology": "internal", "intake_patches": [
        dict(p) for p in intake_patches or [] if isinstance(p, dict)]}


__all__ = ["MAX_TURNS", "NOBODY_TYPED", "TOLD", "answers_question", "asked_line", "named_of_data", "older_flow",
           "plan_waits", "talk_kwargs", "turn_mine", "users_words"]
