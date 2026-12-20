# Responsibility: Write the answer to "Request a change" on a delivered mesh (kept routes) - by the one reply writer, with a change request's own truth check, the plain sentence its fallback.
# Boundaries: it decides nothing about the run; it says what application/change_request already did, from those facts alone.
# Collaborates with: agents/intake/reply_writer (the model call, its guard and fallback), agents/intake/plan_reply (the source names), application/change_request (the facts and the plain sentence).
"""VER-12: THE REPLY TO A CHANGE REQUEST IS WRITTEN BY THE ONE REPLY WRITER, WITH A CHANGE REQUEST'S OWN TRUTH CHECK.

`written` hands the facts to `reply_writer.write` (CHAT-llm1) with the did-list (`did_of`) and `own_check` beside its
guard: no run said to start when only the card's Proceed starts it, and the rest of the mesh never promised kept when
the whole part is meshed again. Failed or slower than the writer's timeout: the plain sentence. Only the kept routes
reach it (api/v1/simulation hands a change on Opus's part to Opus first).
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from meshpipeline.agents.intake import plan_reply as PR

SOURCE_MODEL = PR.SOURCE_MODEL
SOURCE_FALLBACK = PR.SOURCE_FALLBACK

_NEW_RUN = re.compile(r"\b(?:new run|re-?run|rebuild\w*|re-?mesh\w*|start(?:ing|ed|s)?\b[^.]{0,30}\b(?:run|mesh))",
                      re.I)
#: VER-mark24: a promise that the rest of the mesh stays as it is (a hedge - "should stay" - is no promise)
_REST_KEPT = re.compile(r"\b(?:the rest|everything else|all else|every other element)\b(?:(?!\bshould\b)[^.;]){0,25}?"
                        r"\b(?:stays|will stay|remains|is kept|won'?t (?:change|move)|is unchanged|stays unchanged)\b"
                        r"|\bnothing else (?:will )?(?:change|move)s?\b", re.I)
_NOTHING_STARTED = re.compile(r"\b(?:nothing (?:has )?start|haven'?t started|didn'?t start|not started|no (?:new )?run)",
                              re.I)


#: A CHANGE STARTS ONLY BY ITS CARD'S PROCEED (Areen, 18 Dec): a reply that speaks of the run names the button
_BUTTON = re.compile(r"\bproceed\b", re.I)


def _says_started(text: str, facts: Mapping) -> bool:
    """The reply says the change's run starts by itself, while it waits on the card."""
    return "has not started" in str(facts.get("what_happens") or "") and bool(_NEW_RUN.search(text)) \
        and not _BUTTON.search(text) and not _NOTHING_STARTED.search(text)


def own_check(reply: str, facts: Mapping) -> str:
    """A change request's own truth check, run beside the reply writer's (CHAT-llm1): only claims about what the app
    does - a new run said to start when none does, or the rest of the mesh promised kept when the whole part is meshed
    again. What a reply leaves unsaid is the model's call (Areen, 11 Dec). "" when nothing false is claimed."""
    text = " ".join(str(reply or "").split())
    cannot = dict(facts["cannot_at_a_spot"]) if isinstance(facts.get("cannot_at_a_spot"), Mapping) else {}
    if cannot.get("nothing_starts") or "nothing starts" in str(facts.get("what_happens") or ""):
        if _NEW_RUN.search(text) and not _NOTHING_STARTED.search(text):
            return "it says a new run starts, but none does (did_this_turn)"
        return ""
    if _says_started(text, facts):
        return "it says the run starts, but only Proceed on the card starts it (did_this_turn)"
    if _REST_KEPT.search(text):
        return "it promises the rest of the mesh stays as it is, but the whole part is meshed again"
    return ""


def did_of(facts: Mapping) -> list[dict]:
    """CHAT-llm1: what the system did with a change request, as the reply writer's did-list: the change on the card
    (or nothing, and why), each ask aimed at its marks for that run, a mark left out. Pure."""
    from meshpipeline.agents.intake import reply_writer as RW
    happens = str(facts.get("what_happens") or "")
    out: list[dict] = []
    if happens.startswith("nothing starts"):
        cannot = isinstance(facts.get("cannot_at_a_spot"), Mapping)
        out.append(RW.item("no new run", RW.NOT_POSSIBLE if cannot else RW.NOT_PLACED, why=happens))
    else:
        out.append(RW.item("put the change on the card (nothing has started: its Proceed starts it)"
                           if "new run" in happens else "put a second look at the marked spots on the card (nothing has "
                           "started: its Proceed starts it)", RW.SET, why=happens))
    for a in facts.get("applied") or ():
        if isinstance(a, Mapping):
            out.append(RW.item(str(a.get("what") or ""), RW.KEPT, where=str(a.get("where") or ""),
                               why="asked of the new run at their marks; the result says what came of it"))
    for key in ("marks_not_on_the_part", "marks_not_used", "flow_limit"):
        if facts.get(key):
            out.append(RW.item(key.replace("_", " "), RW.NOT_POSSIBLE, why=str(facts.get(key))))
    return out


async def written(facts: Mapping, *, session_id: str = "", user_id: str = "", job_id: str = "") -> dict[str, Any]:
    """{"text": what is said, "source": model | fallback, "why": the guard's refusal or the failure}. `job_id`: the
    delivered job they marked. Never raises (the reply writer falls back to the plain sentence)."""
    plain = str(facts.get("plain_version_that_is_exactly_right") or "")
    # CHAT-llm1: the one reply writer, with this request's own truth checks beside its guard
    from meshpipeline.agents.intake import reply_writer as RW
    from meshpipeline.application import run_context
    # CHAT-llm10: the mesh they marked, as it was delivered (measured, the asks, the reviewer's notes, the runs
    # before it), so the reply says what will change and why from what it saw
    delivered = await run_context.for_chat(job_id, session_id) if job_id else {}
    told = {k: v for k, v in facts.items() if k not in ("message", "plain_version_that_is_exactly_right")}
    if delivered:
        told["the_mesh_they_marked"] = delivered
    b = RW.brief(words=str((facts.get("message") or {}).get("words") or ""), stage="a finished mesh: they asked "
                 "for a change on it", did=did_of(facts), faces=list((facts.get("message") or {}).get(
                     "faces_picked") or ()), facts=told, next_step=RW.AFTER_RUN_NEXT, plain=plain)
    got = await RW.write(b, fallback=plain, where="change_request", session_id=session_id, user_id=user_id,
                         extra_check=lambda t: own_check(t, facts))
    return {"text": got["text"], "source": SOURCE_FALLBACK if got["source"] == RW.SOURCE_FALLBACK
            else SOURCE_MODEL, "why": got["why"]}


__all__ = ["SOURCE_FALLBACK", "SOURCE_MODEL", "did_of", "own_check", "written"]
