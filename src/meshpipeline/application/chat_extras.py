# Responsibility: Keep what an Opus reply carries beside its words in the chat history (workspace-v1 8.8): the step
#   lines of its turn, the cards it showed, the question it asked and the answer it got; and the context a message
#   was sent with (8.3), the stop asked for a running talk turn, and the cards that land outside any turn.
# Owns: the extras objects under the session's engineer folder (one per turn, one per answer, the contexts, the loose
#   cards, the stop), the turn now running in this process, and the history's decoration with them.
# Boundaries: no transport (api/v1/chat.py serves it), no model call, no word reading: the step lines are the tools'
#   own status words, the cards come from emit_card already filled from the record, the answer is the user's words.
# Collaborates with: application/engineer_chat.py (begins and ends a turn, adds its steps), engineer/ws_tools/
#   chat_screen.py (the hooks: turn_context, between_calls, card_emitted, turn_end), api/v1/chat.py (history, stop).
"""THE CHAT KEEPS ITS STEPS, CARDS AND ANSWERS (spec F2, 17 Dec).

Today a talk turn's step lines are only pushed live (`thinking {doing}`) and vanish on reload. Now each turn keeps:
  - steps: the tools it ran, in its status line's own words, said past tense ("Looked at the part");
  - cards: every card emitted while it ran (build, step, plot ... - any package's, through the card_emitted hook);
  - asked: the question it ended on (ask_user) and the readings it offered as choices;
and the history hands them back on the Opus message that carries the turn's `reply_key`, with `answered` once the
user's next message came. A card emitted outside any turn (a study round, a version) is kept loose, anchored to the
turn that was last owed when it came, so a reload draws it where it began: never lower, never higher.

Each turn's object is written only by the worker running that turn; an answer only by the next message's request.
The loose cards and the contexts are one object each, written read-modify-write (rare, and a lost card is logged).
"""
from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.application.chat_extras_view import (  # noqa: F401 - moved there; every caller reads them here
    CARD_FIELDS,
    CARD_KINDS,
    CONTEXT_CHARS,
    CONTEXT_FIELDS,
    MAX_STEPS,
    NOT_STEPS,
    PAST,
    SAID_DONE,
    answered_of,
    asked_of,
    clean_card,
    clean_context,
    clean_view,
    context_text,
    decorated,
    ended_in_order,
    reply_extras,
    reply_keys,
    step_to_add,
    step_words,
    stop_keys,
)
from meshpipeline.application.chat_history import answer_asked

logger = logging.getLogger(__name__)

#: the folder under the session's engineer key where the extras live
FOLDER = "extras"
#: the most cards one turn or the loose list keeps
MAX_CARDS = 60
MAX_LOOSE = 400
# --------------------------------------------------------------------------------------------------------- store
def _key(session_id: str, name: str) -> str:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), f"{FOLDER}/{name}")


def _read(session_id: str, name: str) -> Any:
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        return json.loads(get_object_store().get_bytes(object_key=_key(session_id, name)))
    except Exception:  # noqa: BLE001 - nothing kept yet
        return None


def _write(session_id: str, name: str, value: Any) -> None:
    from meshpipeline.contracts.object_storage import get_object_store
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.json"
        p.write_text(json.dumps(value, default=str), encoding="utf-8")
        get_object_store().upload_file(local_path=p, object_key=_key(session_id, name),
                                       content_type="application/json")


_lock = threading.Lock()


# ------------------------------------------------------------------------------------------------- the turn now
@dataclass
class Turn:
    session_id: str
    key: str
    context: dict[str, Any] | None = None
    steps: list[str] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    views: list[dict[str, Any]] = field(default_factory=list)
    asked: dict[str, Any] | None = None
    stopped: bool = False

    def record(self) -> dict[str, Any]:
        return {"key": self.key, "steps": self.steps, "cards": self.cards,
                **({"views": self.views} if self.views else {}),
                **({"asked": self.asked} if self.asked else {}),
                **({"context": self.context} if self.context else {}),
                **({"stopped": True} if self.stopped else {})}


#: the talk turn running in this process, by session (a worker runs one turn of a session at a time)
_turns: dict[str, Turn] = {}


def begin_turn(session_id: str, key: str, context: Any = None) -> Turn:
    t = Turn(str(session_id), str(key), clean_context(context))
    with _lock:
        _turns[str(session_id)] = t
    return t


def current(session_id: str | None = None) -> Turn | None:
    """The turn now running for this session in this process; with no session named, the only one running."""
    with _lock:
        if session_id:
            return _turns.get(str(session_id))
        return next(iter(_turns.values())) if len(_turns) == 1 else None


def save_turn(t: Turn) -> None:
    try:
        _write(t.session_id, f"turn-{t.key}.json", t.record())
    except Exception:  # noqa: BLE001 - the reply still comes; the history then lacks this turn's extras
        logger.warning("chat extras: turn %s not kept - session=%s", t.key, t.session_id, exc_info=True)


def end_turn(session_id: str, key: str) -> None:
    with _lock:
        t = _turns.get(str(session_id))
        if t is None or t.key != str(key):
            return
        del _turns[str(session_id)]
    save_turn(t)


def add_step(session_id: str, key: str, doing: str, tool: str = "") -> None:
    t = current(session_id)
    if t is None or t.key != str(key):
        return
    words = step_to_add(t.steps, doing, tool)
    if words:
        t.steps.append(words)


def set_asked(session_id: str | None, question: str, choices: Any = None) -> None:
    t = current(session_id)
    if t is None:
        return
    asked = asked_of(question, choices)
    if asked is not None:
        t.asked = asked


# ------------------------------------------------------------------------------------------------------- cards
def keep_card(session_id: str, card: Any) -> None:
    """THE CARD STORE (the card_emitted hook): a card shown during this process's turn joins that turn; any other
    lands loose, anchored to the turn owed when it came (running: before its reply; done: after it)."""
    got = clean_card(card)
    if got is None:
        logger.info("chat extras: not a card, not kept - session=%s", session_id)
        return
    t = current(session_id)
    if t is not None and len(t.cards) < MAX_CARDS:
        t.cards.append(got)
        save_turn(t)           # (kept at once: a turn that dies still has its cards)
        return
    from meshpipeline.application.engineer_chat import GOING, owed
    o = owed(str(session_id)) or {}
    anchor = {"key": str(o.get("key") or ""), "running": str(o.get("status") or "") in GOING}
    with _lock:
        loose = _read(session_id, "loose.json")
        loose = loose if isinstance(loose, list) else []
        loose.append({"card": got, "anchor": anchor, "at": round(time.time(), 3)})
        try:
            _write(session_id, "loose.json", loose[-MAX_LOOSE:])
        except Exception:  # noqa: BLE001 - a card not kept is said in the log; the page showed it live
            logger.warning("chat extras: a loose card was not kept - session=%s", session_id, exc_info=True)


def keep_view(session_id: str, view: Any) -> None:
    """THE VIEW STORE (the view_emitted hook): what Opus showed during this process's turn joins that turn, so the page
    draws its viewer card in the same place after a reload. One shown outside a turn is not kept."""
    got = clean_view(view)
    t = current(session_id)
    if got is None or t is None:
        logger.info("chat extras: a view not kept (%s) - session=%s", "no turn" if got else "not a view", session_id)
        return
    if len(t.views) < MAX_CARDS:
        t.views.append(got)
        save_turn(t)


# ----------------------------------------------------------------------------------------- contexts and answers
def keep_context(session_id: str, user_ordinal: int, context: Any) -> None:
    """The context the session's `user_ordinal`-th user message (from 1, counted over the stored messages) was sent
    with."""
    ctx = clean_context(context)
    if not ctx or user_ordinal < 1:
        return
    with _lock:
        got = _read(session_id, "contexts.json")
        got = got if isinstance(got, dict) else {}
        got[str(int(user_ordinal))] = ctx
        try:
            _write(session_id, "contexts.json", got)
        except Exception:  # noqa: BLE001 - the message still goes; the history then lacks its context
            logger.warning("chat extras: a context was not kept - session=%s", session_id, exc_info=True)


def turn_record(session_id: str, key: str) -> dict[str, Any]:
    got = _read(session_id, f"turn-{key}.json") if key else None
    return got if isinstance(got, dict) else {}


def keep_answer(session_id: str, asked_key: str, answer: str) -> bool:
    """The user's next words answer the question turn `asked_key` ended on (once: a later message does not)."""
    if not asked_key or not str(answer or "").strip():
        return False
    rec = turn_record(session_id, asked_key)
    if not rec.get("asked") or isinstance(_read(session_id, f"answer-{asked_key}.json"), dict):
        return False
    try:
        _write(session_id, f"answer-{asked_key}.json", {"answer": " ".join(str(answer).split())[:400]})
    except Exception:  # noqa: BLE001 - the history then shows the question without its answer
        logger.warning("chat extras: an answer was not kept - session=%s", session_id, exc_info=True)
        return False
    return True


def answered(session_id: str, key: str, rec: dict[str, Any] | None = None) -> dict[str, Any] | None:
    rec = rec if rec is not None else turn_record(session_id, key)
    return answered_of(rec, _answer(session_id, key, rec))


def _answer(session_id: str, key: str, rec: dict[str, Any]) -> Any:
    """The answer object of turn `key`, read only when its record asked a question (None otherwise)."""
    if not answer_asked(rec):
        return None
    return _read(session_id, f"answer-{key}.json")


def for_reply(session_id: str, key: str) -> dict[str, Any]:
    """What one Opus reply carries beside its words (8.8): {steps, cards, answered}; empty lists and None when its
    turn kept nothing."""
    rec = turn_record(session_id, key)
    return reply_extras(rec, _answer(session_id, key, rec))


# ----------------------------------------------------------------------------------------- turns nobody typed
#: the most turns nobody typed one session remembers (a long study wakes its lead once a round)
MAX_UNASKED = 200


def mark_unasked(session_id: str, key: str, kind: str, *, context: dict | None = None) -> None:
    """A turn nobody typed (package 05: the lead woken after a study round), before it is queued: its own slot."""
    _write(session_id, f"unasked-{key}.json", {"kind": str(kind)[:40], "at": round(time.time(), 3),
                                               **({"context": context} if context else {})})
    with _lock:
        keys = _read(session_id, "unasked.json")
        keys = keys if isinstance(keys, list) else []
        keys.append(str(key))
        _write(session_id, "unasked.json", keys[-MAX_UNASKED:])


def unasked(session_id: str, key: str) -> dict[str, Any] | None:
    """The slot of turn `key` when nobody typed it, else None. It carries `reply` and `status` once it ended."""
    got = _read(session_id, f"unasked-{key}.json") if key else None
    return got if isinstance(got, dict) else None


def unasked_said(session_id: str, key: str, row: dict[str, Any]) -> None:
    """The turn's end: its reply in its own slot."""
    got = unasked(session_id, key) or {}
    _write(session_id, f"unasked-{key}.json", {**got, "status": str(row.get("status") or "failed"),
                                               "reply": str(row.get("reply") or ""), "ended": round(time.time(), 3)})


def _unasked_rows(session_id: str) -> list[dict[str, Any]]:
    keys = _read(session_id, "unasked.json")
    rows = []
    for k in keys if isinstance(keys, list) else []:
        got = unasked(session_id, str(k))
        if got is not None:
            rows.append({**got, "key": str(k)})
    return rows


def unasked_done(session_id: str) -> list[dict[str, Any]]:
    """Every turn nobody typed that has ended, in the order they ended."""
    return ended_in_order(_unasked_rows(session_id))


# -------------------------------------------------------------------------------------------------------- stop
def request_stop(session_id: str) -> bool:
    """Stop the talk turn running now (POST /chat/engineer/{sid}/stop) - the user's own, or one nobody typed: Opus
    is stopped before its next call, and the next queued message then runs (20 Dec). True when a turn was running to
    stop."""
    from meshpipeline.application.engineer_chat import owed, running_key
    key = running_key(str(session_id))
    keys = [key] if key else []
    if not keys:
        # (the worker's line not known: the newest message's turn when it is being answered, and any turn nobody typed
        # that has not ended)
        keys = stop_keys(owed(str(session_id)), _unasked_rows(session_id))
    if not keys:
        return False
    _write(session_id, "stop.json", {"keys": keys, "at": round(time.time(), 3)})
    return True


def stop_asked(session_id: str | None) -> bool:
    """Whether a stop was asked for the turn running here (the between_calls hook)."""
    t = current(session_id)
    if t is None:
        return False
    if t.stopped:
        return True
    got = _read(t.session_id, "stop.json")
    if isinstance(got, dict) and t.key in [str(k) for k in got.get("keys") or []]:
        t.stopped = True
        save_turn(t)
        return True
    return False


# ------------------------------------------------------------------------------------------------------ history
def decorate(session_id: str, messages: list[Any]) -> list[Any]:
    """The stored conversation as the history serves it (8.8): each Opus message with its steps, cards and answered;
    each user message with the context it was sent with; the loose cards placed where they began. Same order, nothing
    dropped; a message the extras cannot be read for is served as stored."""
    msgs = list(messages or [])
    try:
        contexts = _read(session_id, "contexts.json")
        loose = _read(session_id, "loose.json")
    except Exception:  # noqa: BLE001
        contexts, loose = {}, []
    keys = reply_keys(msgs)
    # (each turn's object read at once, a few at a time: a long conversation is one wait, not one per reply)
    from concurrent.futures import ThreadPoolExecutor

    def read(k: str) -> tuple[str, dict]:
        try:
            return k, for_reply(session_id, k)
        except Exception:  # noqa: BLE001 - that reply is served without its extras
            logger.info("chat extras: turn %s not read - session=%s", k, session_id, exc_info=True)
            return k, {"steps": [], "cards": [], "answered": None}
    with ThreadPoolExecutor(max_workers=8) as pool:
        extras_of = dict(pool.map(read, keys)) if keys else {}
    return decorated(msgs, contexts, loose, extras_of)


__all__ = ["PAST", "Turn", "add_step", "answered", "begin_turn", "clean_card", "clean_context", "context_text",
           "clean_view", "current", "decorate", "end_turn", "for_reply", "keep_answer", "keep_card", "keep_context",
           "keep_view", "mark_unasked",
           "request_stop", "save_turn", "set_asked", "step_words", "stop_asked", "turn_record", "unasked", "unasked_done",
           "unasked_said"]
