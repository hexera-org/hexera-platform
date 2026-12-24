# Responsibility: The pure part of the engineer record's mid-run messages (text moved out of engineer/record.py, which
#   imports it back): a kept note with its answer, the slots a restored record takes in, and the notes it still holds
#   untaken.
# Owns: TOLD, typed, answered, slot_start, take_in, taken_in, untaken.
# Boundaries: values in, values out; no store, no files (engineer/record reads the slots, the answers and the pictures,
#   and writes session.json).
# Collaborates with: engineer/record.py (_with_answer, _take_midrun, leftovers), application/engineer_followup.py (a
#   run's end takes the leftovers up), rust/record-merge-rs (its Rust port).
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any

#: A MESSAGE NOBODY TYPED (lead decision, wave 13: words nobody typed are never the user's words): a turn sent while a
#: run goes that is the app's text - a send-back card's press (api/v1/simulation._to_opus), a turn the app asks itself
#: (engineer_chat.ask with a kind) - is kept like any message, so the run sees the request, but its note carries
#: TOLD: True and its chat row is a "told" one. Every reader gives it to Opus as a fact of the turn, never as the user's
#: words: never in s["said"] (the quote and numbers checks' list), never quoted back to them as theirs.
TOLD = "told"


def typed(note: Any) -> bool:
    """Whether a message sent during a run is the user's own typing (not one marked TOLD)."""
    return isinstance(note, dict) and not note.get(TOLD)


def answered(note: Any, got: Any) -> Any:
    """_with_answer's note once its answer `got` is read: the note with the engineer's answer, its chat, its pictures
    and what it was read as."""
    if not isinstance(got, dict):
        return note
    pictures = list(note.get("pictures") or [])
    pictures += [p for p in got.get("pictures") or [] if p not in pictures]
    return {**note, "answer": str(got.get("answer") or ""), "chat": got.get("chat") or note.get("chat") or [],
            "pictures": pictures, "about": str(got.get("about") or "")}


def slot_start(s: Any) -> Any:
    """The first slot a record's session.json has not emptied (_take_midrun reads the slots from it)."""
    return int(s.get("midrun_slot_clean") or 0)


def take_in(s: Any, slots_from: Callable[[int], Iterable[tuple[int, Any]]],
            read: list[tuple[int, str]]) -> Iterator[Any]:
    """_take_midrun's merge of the slots into session.json's `s` (changed in place), the slots read from
    `slots_from(first)` as (n, note): each message once (by its id), its chat entries, the user's words (never a message
    nobody typed: TOLD) and the note itself. Appends (slot, id) of every slot read to `read`, and yields each note
    taken in as it is taken in, for its pictures to come in then. The chat is put in time order after it."""
    done = set(s.get("midrun_merged") or [])
    # from the first slot not yet emptied (a slot this record read may still hold its note: emptied at this save)
    nxt = slot_start(s)
    clean = None
    for n, note in slots_from(nxt):
        nxt = n + 1
        if note.get("taken"):
            continue
        clean = n if clean is None else clean
        read.append((n, str(note.get("id"))))
        if note.get("id") in done:
            continue
        s.setdefault("chat", []).extend(note.get("chat") or [])
        if typed(note):
            # (only the user's own typing: a message nobody typed is the app's text, never their words - TOLD)
            s.setdefault("said", []).append(str(note.get("words") or ""))
        s.setdefault("midrun", []).append({**{k: note.get(k) for k in ("id", "time", "words", "picks", "pictures",
                                                                        "answer", "about")},
                                           **({TOLD: True} if not typed(note) else {})})
        yield note
        done.add(note.get("id"))
    # (the chat's place among the keys, where _take_midrun's time order puts it: right after the slots)
    s.setdefault("chat", None)
    s["midrun_merged"] = sorted(str(i) for i in done if i)
    s["midrun_slot_next"] = max(nxt, int(s.get("midrun_slot_next") or 0))
    s["midrun_slot_clean"] = nxt if clean is None else clean


def taken_in(s: Any, slots: Any) -> dict[str, Any]:
    """take_in as data, the slots given: {"session": s as take_in leaves it, "read": ..., "pictured": the notes it
    yields}."""
    read: list[tuple[int, str]] = []
    pictured = list(take_in(s, lambda _first: slots, read))
    return {"session": s, "read": read, "pictured": pictured}


def untaken(s: Any) -> list[Any]:
    """The notes a record's session.json holds that no run or turn has taken up (engineer/record.leftovers)."""
    return [n for n in s.get("midrun") or [] if not n.get("taken")]


__all__ = ["answered", "slot_start", "taken_in", "untaken"]
