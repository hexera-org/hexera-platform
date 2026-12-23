# Responsibility: A CONVERSATION WITH OPUS IS WHOLE BEFORE IT IS SENT: every call of Opus's has its answer right after it (dev box,
#   22 Dec: Proceed was pressed while a call was still out, the run took the conversation over like that, and the service
#   refused it four times: "tool_use ids were found without tool_result blocks immediately after").
# Owns: what a call that never got its answer is told (cut_off), and putting the answers where they belong (whole).
# Boundaries: it changes no reply of Opus's and no message of the user's, and hands back the very same list when nothing is
#   open, so what was sent before is sent again unchanged. It decides nothing about the job.
# Collaborates with: engineer/session.py (each stored conversation taken up, each request, a fault of ours between two calls).
from __future__ import annotations

import json
from typing import Any

#: what a call that never got its answer is told, in the answer's place
CUT_OFF = ("{why} before this had an answer. It may not have been done, and words in it may not have reached the "
           "user. What is set now stands in the facts; ask for it again if it is still needed.")


def cut_off(why: str) -> str:
    return json.dumps({"not_finished": CUT_OFF.format(why=why)})


def _calls(m: dict[str, Any]) -> list[dict[str, Any]]:
    return list(m.get("tool_calls") or []) if m.get("role") == "assistant" else []


def is_whole(thread: list[dict[str, Any]]) -> bool:
    """Whether each reply's calls all have one answer right after it, and no answer stands anywhere else."""
    owed: list[Any] = []
    for m in thread:
        if m.get("role") == "tool":
            if m.get("tool_call_id") not in owed:
                return False
            owed.remove(m.get("tool_call_id"))
        elif owed:
            return False
        else:
            owed = [c.get("id") for c in _calls(m)]
    return not owed


def whole(thread: list[dict[str, Any]], told: str) -> tuple[list[dict[str, Any]], int]:
    """`thread` with every call answered right after the reply that made it, and how many had no answer at all: those are told
    `told`. An answer that came late moves to its call; one that answers nothing is left out."""
    if is_whole(thread):
        return thread, 0
    out: list[dict[str, Any]] = []
    taken: set[int] = set()
    made = 0
    for i, m in enumerate(thread):
        if m.get("role") == "tool":
            continue
        out.append(m)
        for c in _calls(m):
            at = _answer(thread, i, c.get("id"), taken)
            if at is None:
                made += 1
                out.append({"role": "tool", "tool_call_id": c.get("id"), "name": (c.get("function") or {}).get("name"),
                            "content": told})
            else:
                taken.add(at)
                out.append(thread[at])
    return out, made


def _answer(thread: list[dict[str, Any]], i: int, call: Any, taken: set[int]) -> int | None:
    """Where the answer to `call`, made by the reply at `i`, stands (ids of two replies may be the same: the nearer one's)."""
    for j in range(i + 1, len(thread)):
        if j not in taken and thread[j].get("role") == "tool" and thread[j].get("tool_call_id") == call:
            return j
        if any(c.get("id") == call for c in _calls(thread[j])):
            return None
    return None


__all__ = ["CUT_OFF", "cut_off", "is_whole", "whole"]
