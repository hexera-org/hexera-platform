# Responsibility: What GET /api/v1/chat/history/{session_id} decides, as plain data (moved out of api/v1/chat.py,
#   application/engineer_chat.py, application/chat_extras.py, agents/intake/message.py and engineer/ws_tools/route_set.py,
#   which import these names back): which owed and unasked replies are kept and how, what a collected reply says, the
#   messages the browser is shown, the conversation's latest run, whether the part check is open again, and the answer.
# Owns: nothing stored - every function here takes what its caller read (store objects, the session's columns, the clock)
#   and decides.
# Boundaries: no store, no database, no clock, no thread, no model call.
# Collaborates with: api/v1/chat.py (the route), application/engineer_chat.py (collect, keep_unasked, doing_now),
#   application/chat_extras.py, application/engineer_state.py, agents/intake/message_runs.py, contracts/user_notes.py.
from __future__ import annotations

import uuid
from typing import Any

from meshpipeline.agents.intake.message_runs import marked_runs as _marked_runs
from meshpipeline.application.engineer_state import (
    DONE,
    GOING,
    RUNNING,
    STOPPED,
    has_card,
    overdue_at,
)
from meshpipeline.contracts.user_notes import for_browser, system_written

#: said when a talk turn could not be answered (the plan still stands; the user may send again or Proceed). A plain
#: notice of the code's, never in Opus's first person (wave 4 decision 2)
NO_ANSWER = ("Opus could not answer that just now. Send the message again, or press Proceed to build the plan as it "
             "stands.")
#: the same before any plan was given: there is nothing to press Proceed on
NO_PLAN_YET = "Opus could not finish that just now, so there is no plan yet. The next message asks Opus again."

#: the kept message of a turn stopped before it wrote anything
STOPPED_WORD = "Stopped."

#: card_rule's and route_set's request states (application/card_rules, engineer/ws_tools/route_set)
ASKED, FAILED = "asked", "failed"


# ------------------------------------------------------------------------------------------------ the answer
def waits(card: dict | None) -> bool:
    """Whether a single mesh plan waits for its Proceed and can be pressed now."""
    return card is not None and bool(card) and card["kind"] == "plan" and bool(card["can_approve"])


#: OPUS'S BRIEF, whole (19 Dec): the console reads only the engineer flag on it (render/stage.js Stage.brief returns at
#: once, approvedCard draws nothing; no title, purpose, engine, input, check rows, Proceed line or planner sizes are
#: read) - Opus's plan is its own chat message and the one live card above the chat box
def opus_brief() -> dict:
    return {"mesh_plan": {"engineer": True}}


def history_messages(messages: list) -> list:
    """The decorated conversation as the browser is shown it: a turn the APPLICATION sent in the user's name (the
    stage's Proceed handing back to the intake) is never shown as the user's words, and each message goes as
    contracts/user_notes.for_browser serves it (an attached file's read text stays on the server)."""
    return [for_browser(m) for m in messages
            if not (isinstance(m, dict) and m.get("role") == "user"
                    and system_written(m.get("content")))]


def history_body(session_id: str, messages: list, choices: list, brief: dict | None, filename: Any,
                 card: dict | None, job_id: str | None, last_job_id: str | None, engineer_reply: str | None,
                 restage: bool, opus: bool) -> dict:
    """The history's answer from what the route read, in its fields' order (api/v1/chat.get_chat_history)."""
    return {
        "session_id": session_id,
        "messages": messages,
        "choices": choices,
        "brief": brief,
        "geometry_filename": str(filename or ""),
        "card": card,
        "awaiting_confirmation": waits(card),
        "job_id": job_id,
        "last_job_id": last_job_id,
        "engineer_reply": engineer_reply,
        "restage": restage,
        "opus": opus,
    }


def _dispatched_job_id(gate: dict) -> uuid.UUID | None:
    """The job the gate's approval snapshot dispatched, if it ever did. Only the approval
    transaction writes `job_id` onto a snapshot (agents/intake/approval.py), and a later
    invalidation keeps it, so its presence - not the status - is the record that a run was made.
    A fresh snapshot from a new submission carries none."""
    raw = (gate.get("approval") or {}).get("job_id")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def last_job_of(job_id: Any, messages: Any, gate: Any) -> str | None:
    """The conversation's newest run (the session's job_id, messages and intake_gate): the one it is linked to, else the
    newest the conversation marks, else the one the plan's approval dispatched. None before any run."""
    if job_id:
        return str(job_id)
    marked = _marked_runs(messages or [])
    if marked:
        return marked[-1]
    got = _dispatched_job_id(dict(gate or {}))
    return str(got) if got else None


def open_again(row: dict | None, declared: str) -> bool:
    """Whether the part check Opus opened again still waits (card_rule.part_again's `row`, and the conversation's latest
    declaration, flow.latest_declaration): a reload opens its stage, after a finished run too."""
    return row is not None and bool(row) and row.get("state") == DONE and not declared


# ------------------------------------------------------------------------------------- the replies kept by a read
def owed_keys(owed: dict | None, messages: Any, keys: list) -> list:
    """The turns whose replies the history collects, in order (engineer_chat.owed's latest view, the stored messages and
    engineer_chat.turn_keys): every turn the worker began that is not kept yet, then the newest message's."""
    latest = str((owed or {}).get("key") or "")
    have = {str(m.get("reply_key")) for m in messages or [] if isinstance(m, dict) and m.get("reply_key")}
    return [k for k in keys if k != latest and k not in have] + ([latest] if latest else [])


def owed_result(collected: list) -> tuple:
    """(the key still being answered or None, whether a finished reply was kept now) from each collected turn's
    [key, status], in order: the turn being answered now, else the next queued one (the page's one mark goes under
    that message)."""
    kept, going = False, []
    for key, status in collected:
        kept = kept or status in ("done", "failed", "stopped")
        if status in ("queued", "thinking"):
            going.append((status, key))
    running = next((k for st, k in going if st == "thinking"), None)
    return (running or (going[0][1] if going else None)), kept


def unasked_kept(done: list, messages: Any) -> list:
    """The replies of turns nobody typed to keep in the conversation (chat_extras.unasked_done's rows, in the order they
    ended): each finished one not kept yet, as {"key", "reply", "extra"} (`extra`: the message's own marks)."""
    have = {str(m.get("reply_key")) for m in messages or [] if isinstance(m, dict) and m.get("reply_key")}
    out = []
    for row in done:
        if row["key"] in have or not row.get("reply"):
            continue
        out.append({"key": row["key"], "reply": str(row["reply"]),
                    "extra": {"stopped": True} if row.get("status") == STOPPED else None})
    return out


def reply_kept(messages: Any, key: str) -> bool:
    """Whether the conversation already holds the reply of turn `key` (message.keep_reply_once keeps it once)."""
    return any(isinstance(m, dict) and m.get("reply_key") == key for m in messages or [])


# ----------------------------------------------------------------------------------------- one reply collected
def doing_of(got: Any, key: str) -> str:
    """The status line of message `key`'s turn in the stored doing object ('' when none, or it is another message's)."""
    return str(got.get("doing") or "") if isinstance(got, dict) and got.get("key") == key else ""


def collect_step(key: str, got: dict | None, un: dict | None, now: float) -> dict:
    """engineer_chat.collect's reading of message `key`'s own slot (`got`, None when it has none; then `un`, the slot of a
    turn nobody typed, None when there is none either) at time `now`: {"answer": ..., "doing": whether its status line
    is read into it} while nothing is kept, else {"status": how the turn ended, "row": the slot as it ended}."""
    if got is None:
        if un is None:
            return {"answer": {"status": "gone"}, "doing": False}
        if not un.get("reply"):
            # (a turn nobody typed, still working: its status line as for any other)
            return {"answer": {"status": RUNNING}, "doing": True}
        got = {**un, "key": key, "plan": "", "card": True}
    status = str(got.get("status") or "")
    if status in GOING:
        if overdue_at(got, now):
            status, got = "failed", {**got, "reply": NO_ANSWER}
        else:
            # (with what it is doing now, in the tool's own plain words: the page's status line)
            return {"answer": {"status": status}, "doing": status == RUNNING}
    return {"status": status, "row": got}


def with_doing(answer: dict, words: str) -> dict:
    """A going turn's answer with its status line, when there is one."""
    return {**answer, **({"doing": words} if words else {})}


def ended_reply(status: str, got: dict) -> dict:
    """The words an ended turn keeps: {"reply", "plan": whether the conversation's plan is read to tell a turn that
    never gave a plan (planless_reply), "stopped"}."""
    stopped = status == STOPPED
    reply = str(got.get("reply") or "") or (STOPPED_WORD if stopped else NO_ANSWER)
    return {"reply": reply, "plan": reply == NO_ANSWER and not has_card(got), "stopped": stopped}


def planless_reply(reply: str, plan: Any) -> str:
    """A failed turn's words when the conversation holds no plan of Opus's either: there is nothing to press Proceed on."""
    return NO_PLAN_YET if not has_card(plan) else reply


def collect_answer(status: str, reply: str, got: dict, extras: dict) -> dict:
    """What collect hands back once the turn's reply is kept: its words, its plan and the turn's extras."""
    stopped = status == STOPPED
    return {"status": status if status in (DONE, STOPPED) else "failed", "reply": reply,
            "plan": str(got.get("plan") or ""),
            # (the turn's steps, cards and answered question: the page draws them now, as a reload would)
            **extras,
            **({"stopped": True} if stopped else {}),
            # (the words that streamed were not the words kept: the page replaces the bubble and says so)
            **({"corrected": True} if got.get("corrected") else {})}


def answer_asked(rec: dict) -> bool:
    """Whether a turn's record asked a question, so its answer object is read (chat_extras._answer)."""
    asked = rec.get("asked")
    return isinstance(asked, dict) and bool(asked.get("question"))


# ---------------------------------------------------------------------- what a collected reply set going (peeks)
def again_due(row: dict | None) -> str:
    """What the history does with turn's "open the part check again" (card_rule.part_again of that turn): "" nothing (none,
    or it failed), "done" (opened already: the stage opens), "open" (it is opened now - a write)."""
    if row is None or row.get("state") == FAILED:
        return ""
    return "open" if row.get("state") != DONE else "done"


def pending_of(row: dict | None, key: str | None = None) -> dict | None:
    """The route Opus set and the API has not applied yet (route_set's stored row; of turn `key` when given)."""
    if not row or row.get("state") != ASKED or not row.get("key"):
        return None
    return row if key is None or str(row.get("key")) == str(key) else None


__all__ = ["NO_ANSWER", "NO_PLAN_YET", "STOPPED_WORD", "again_due", "answer_asked", "collect_answer", "collect_step",
           "doing_of", "ended_reply", "history_body", "history_messages", "last_job_of", "open_again", "opus_brief",
           "owed_keys", "owed_result", "pending_of", "planless_reply", "reply_kept", "unasked_kept", "waits",
           "with_doing"]
