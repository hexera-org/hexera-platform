# Responsibility: What the engineer chat's stored state means, as plain data (moved out of engineer_chat.py, which
#   imports these names back): a reply slot's and the latest view's status, the worker's line of turns, the words of a
#   turn with no typed words, and the card's requirement rows.
# Owns: nothing stored - every function here takes the values engineer_chat.py read (and the clock) and decides.
# Boundaries: no store, no clock, no session object, no model call.
# Collaborates with: application/engineer_chat.py (reads the objects and calls these), application/chat_extras_view.py.
from __future__ import annotations

import json
from typing import Any

#: A TURN'S OWN CLOCK: the chat's worker runs its turns as threads (runtime/celery_worker), which a task's time limit
#: cannot stop. Past it the user is told, as for any turn that fails.
TURN_STOP_S = 900
#: the engineer's first turn at the plan step, when the conversation has no talk yet: told to Opus as a fact of a turn
#: nobody typed (the `pressed` slot), never as the user's words (wave 12 decision 1)
FIRST_ASK = "[The user just set up this job. Their words so far are above. Reply with your plan, as targets.]"


def unworded(images: list | None, picks: list | None) -> str:
    """What a turn with no typed words is, told to Opus as a fact of the turn (never kept as the user's words): the
    pictures or picked faces they sent with no words, else the first turn at the plan step (FIRST_ASK)."""
    sent = ([f"{len(images)} picture{'s' if len(images) != 1 else ''}"] if images else []) + \
        (["faces they picked"] if picks else [])
    if sent:
        return f"[The user sent {' and '.join(sent)} with no words. Look at what they sent and answer it.]"
    return FIRST_ASK


#: a slot's statuses: asked, the worker not on it yet -> the worker on it -> its end
QUEUED, RUNNING, DONE, STOPPED = "queued", "thinking", "done", "stopped"
GOING = (QUEUED, RUNNING)
ENDED = (DONE, "failed", STOPPED)


#: WHETHER THE USER HAS SEEN A PLAN OF OPUS'S (dev, 18 Dec, session 518ad6c4: "Proceed" typed while Opus was still on
#: its first answer started a plain mesh nobody had been shown). card_state's values:
UP = "up"                  # a plan was given: Proceed has something to build
THINKING = "thinking"      # Opus is working (or the message is queued for it) and no plan has been given yet
FAILED = "failed"          # its turn failed (or is stuck past its limit) and no plan has been given yet
ANSWERED = "answered"      # it answered without a plan (a question of its own, or another kind of card)
NOT_ASKED = "not_asked"    # it was never asked in this conversation
UNKNOWN = "unknown"        # the record cannot be read: the caller keeps the old behaviour


def has_card(row: dict) -> bool:
    return bool(row.get("card") or row.get("plan") or (row.get("status") == "done" and row.get("proceed")))


#: how long after it was asked a thinking turn counts as lost: the turn's own clock (TURN_STOP_S) and some slack for its
#: queue and its write. Before (TALK_LIMIT_S + 120 = 720 s) a turn still inside its 900 s clock was read as lost, its
#: NO_ANSWER kept once, and a real late reply dropped (re-audit #2 side note). (TALK_LIMIT_S itself is gone.)
OVERDUE_S = TURN_STOP_S + 120


def image_rows(images) -> list[dict]:
    return [{k: r.get(k) for k in ("id", "kind", "mime", "name")} for r in images or ()
            if isinstance(r, dict) and r.get("kind") == "image"]


def overdue_at(row: dict, now: float) -> bool:
    """overdue at clock `now`: a turn past its limit, from when the worker began it, or (still queued) from when it was
    sent."""
    return now - float(row.get("began") or row.get("since") or 0.0) > OVERDUE_S


def going_at(row: dict | None, now: float) -> bool:
    """going at clock `now`: a slot (or the latest view) still queued or being answered, not past its limit."""
    return row is not None and bool(row) and str(row.get("status") or "") in GOING and not overdue_at(row, now)


def slot_of(key: str, own: dict | None, old: dict | None) -> dict | None:
    """slot as data: message `key`'s own slot as read (`own`), else - a conversation from before the per-key slots -
    the latest pointer (`old`) when it is that key's."""
    got = own
    if got is None:
        old = old or {}
        got = old if old.get("key") == key and old.get("status") else None
    return got


def latest_of(pointer: dict, own: dict | None, plan: dict) -> dict:
    """_latest as data: the newest message's pointer with its own slot (`own`, read when the pointer has a key) read in,
    and the conversation's plan row (`plan`, {} with none) when that slot has none."""
    key = str(pointer.get("key") or "")
    out = {**pointer, **(own or {})}
    if plan:
        # (a plan another turn gave after this one's own - or this one has given none yet - is the chat's plan now)
        newer = plan.get("key") != key and float(plan.get("at") or 0.0) > float(out.get("ended") or 0.0)
        if plan.get("plan") and (not str(out.get("plan") or "") or newer):
            out["plan"] = str(plan["plan"])
            if newer:
                out["proceed"] = bool(plan.get("proceed"))
        if plan.get("card"):
            out["card"] = True
    return out


def superseded_of(now: dict, key: str) -> bool:
    """superseded as data, given the latest view (`now`, {} with none): a newer message than `key` has been answered."""
    return bool(now.get("key")) and str(now["key"]) != str(key) and str(now.get("status") or "") in ENDED


def card_state_of(row: Any, now: float) -> str:
    """card_state as data, given the latest view as read (`row`) and the clock."""
    if not isinstance(row, dict):
        return UNKNOWN
    if has_card(row):
        return UP
    status = str(row.get("status") or "")
    if status in GOING:
        return FAILED if overdue_at(row, now) else THINKING
    return FAILED if status == "failed" else ANSWERED


def turns_of(got: dict | None) -> dict:
    """The worker's line of turns as kept (TURNS, None when none): its turns with a key, and the one running."""
    got = got or {}
    return {"turns": [t for t in got.get("turns") or [] if isinstance(t, dict) and t.get("key")],
            "running": got.get("running") or None}


def running_key_of(line: dict, now: float) -> str:
    """running_key as data, given the line (turns_of) and the clock."""
    run = line.get("running") or {}
    if not run.get("key") or now - float(run.get("at") or 0.0) > TURN_STOP_S + 120:
        return ""
    return str(run["key"])


def turn_keys_of(line: dict, pointer: dict | None) -> list[str]:
    """turn_keys as data, given the line (turns_of) and the latest pointer as read (None when none)."""
    began = [str(t["key"]) for t in line["turns"] if not t.get("kind")]
    pointer = pointer or {}
    asked = [str(k) for k in pointer.get("asked") or [] if k]
    return list(dict.fromkeys([*began, *asked]))


def last_answered_of(line: dict) -> dict | None:
    """The last turn of the line (turns_of) that ended, None when none has."""
    ended = [t for t in line["turns"] if t.get("ended")]
    return ended[-1] if ended else None


def through_confirmed_data(intake_patches: Any, input_kind: Any) -> bool:
    """through_confirmed as data: the session's intake_patches and input_kind."""
    kinds = {str(p.get("type") or "") for p in intake_patches or [] if isinstance(p, dict)}
    return {"inlet", "outlet"} <= kinds and bool(str(input_kind or "").strip())


def followup_line(messages: Any, job: str, note: str) -> dict | None:
    """The line a run's end said about the message kept as `note` during run `job` ({"line", "job_id", "change_of"}),
    the newest first; None when it said none."""
    for m in reversed(list(messages or [])):
        if (isinstance(m, dict) and m.get("role") == "assistant" and str(m.get("followup_of") or "") == job
                and note in [str(i) for i in m.get("followup") or []]):
            return {"line": str(m.get("content") or ""), "job_id": m.get("job_id") or None,
                    "change_of": m.get("change_of") or None}
    return None


#: what a command sets, as a card row's label when it applies to no place
_OP_WORDS = {"quality_limits": "Quality limits", "growth": "Growth", "elements": "Elements",
             "exports": "Export", "joints": "Joints", "flow": "Flow", "domain": "Domain", "engine": "Mesher",
             "layers": "Layers", "auto_refinement": "Refinement", "optimise": "Shape pass", "ground": "Ground"}


def _count_noun(purpose: Any) -> str:
    """What the mesh's count is counted in on this job (wave 11, decision 13): cells on a CFD job, elements on FEA - as
    the run box says it (engines/fea_engineer)."""
    return "cells" if str(purpose or "").lower().startswith("cfd") else "elements"


def _op_label(op: str, purpose: Any) -> str:
    """A command's row label when it applies to no place. count_target is a target Opus aims at, never a limit:
    "Element target" on FEA, "Cell target" on CFD."""
    if op == "count_target":
        return "Cell target" if _count_noun(purpose) == "cells" else "Element target"
    return _OP_WORDS.get(op, op.replace("_", " ").capitalize())


def _user_quotes(command: dict) -> list[str]:
    """The user's own words a command's numbers came from (its sources that quote the user)."""
    src = command.get("sources")
    found = [src] if isinstance(src, dict) and "from" in src else list((src or {}).values()) if isinstance(src, dict) \
        else []
    return list(dict.fromkeys(str(s.get("quote")).strip() for s in found
                              if isinstance(s, dict) and s.get("from") == "user" and str(s.get("quote") or "").strip()))


def _place(where: Any, names: dict[str, str]) -> str:
    """Where a command applies, in the user's terms: a named group, the whole part, or what it was called."""
    items = where if isinstance(where, (list, tuple)) else [where] if where else []
    said = []
    for w in items:
        w = w.get("name") or w.get("label") or "" if isinstance(w, dict) else str(w)
        word = "the whole part" if w == "all" else names.get(w, w)
        if word and word not in said:
            said.append(word)
    text = ", ".join(said)
    return text[:1].upper() + text[1:]


def requirement_rows(controls: list[dict] | None, purpose: str = "fea") -> list[list[str]]:
    """EVERY REQUIREMENT THE USER GAVE, A ROW EACH IN THEIR OWN WORDS (18 Dec: the card is the only place the list
    shows): each command whose numbers came from the user's words, labelled by the place it applies to (a named group,
    the whole part) or by what it sets ("Element target" on FEA, "Cell target" on CFD). A later command on the same place and kind replaces the earlier."""
    controls = [c for c in controls or [] if isinstance(c, dict)]
    names: dict[str, str] = {}
    for c in controls:
        if c.get("op") == "group" and c.get("name"):
            for f in [*(c.get("faces") or []), *(c.get("parts") or [])]:
                names[str(f)] = str(c["name"])
    rows: dict[str, list[str]] = {}
    for c in controls:
        quotes = _user_quotes(c)
        if c.get("op") == "group" or not quotes:
            continue
        where = c.get("where") or c.get("faces") or c.get("parts")
        label = _place(where, names) or _op_label(str(c.get("op") or ""), purpose)
        rows[json.dumps([c.get("op"), where], sort_keys=True, default=str)] = [label, "; ".join(quotes)[:200]]
    return list(rows.values())


__all__ = ["ANSWERED", "DONE", "ENDED", "FAILED", "FIRST_ASK", "GOING", "NOT_ASKED", "OVERDUE_S", "QUEUED", "RUNNING",
           "STOPPED", "THINKING", "TURN_STOP_S", "UNKNOWN", "UP", "card_state_of", "followup_line", "going_at", "has_card",
           "image_rows", "last_answered_of", "latest_of", "overdue_at", "requirement_rows", "running_key_of", "slot_of",
           "superseded_of", "through_confirmed_data", "turn_keys_of", "turns_of", "unworded"]
