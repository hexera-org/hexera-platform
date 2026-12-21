# Responsibility: THE NOTE a chat turn's model gets (CHAT-llm1, llm9, llm12): the system prompt, this turn's facts, the
#       conversation so far, and whether the part's or the mesh's pictures help.
# Boundaries: pure over plain data; it asks no model and reads nothing.
# Collaborates with: agents/intake/reply_writer.py (which re-exports it and makes the call), agents/intake/reply_did.py
#                    (the did-list's statuses), agents/intake/reply_guard.py (the stage's stored record).
"""WHAT THE WRITER IS SENT: who it is, the last messages as they were said, and one JSON note on the newest."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake.reply_did import NOTHING, SETS
from meshpipeline.agents.intake.reply_guard import INTERNAL_MARKS, is_internal

#: how much of the conversation the writer sees (messages, and characters per message)
HISTORY = 12
HISTORY_CHARS = 2000

#: a message about the part itself - its shape, what it is - is answered with the part's views in sight
_ABOUT_THE_PART = re.compile(r"\b(?:what(?:'s| is)? (?:this|it|that)\b|this part|the part|shape|look(?:s|ing)? like|"
                             r"geometry|the model|the cad|feature|describe|see|"
                             # CHAT-llm12: "is this more of a CFD part or an FEA part, would you say?" is about the part
                             r"what (?:kind|type|sort) of|would you say|is (?:it|this) (?:a|an|more)\b|"
                             r"\b(?:cfd|fea)\b[^?.]{0,40}\bpart\b)", re.I)


def wants_views(words: str, conversation: Sequence[Any] = ()) -> bool:
    """Whether this turn is one where the part's pictures help: the user's first message, or one about the part's
    shape or what it is. Every other turn goes on the stored understanding alone (the context budget). Pure."""
    users = [m for m in conversation or () if isinstance(m, Mapping) and m.get("role") == "user"]
    first = len(users) <= 1
    return first or bool(_ABOUT_THE_PART.search(str(words or "")))


#: a message about how a delivered mesh came out - the turn its pictures help (CHAT-llm10)
_ABOUT_THE_RESULT = re.compile(r"\b(?:how (?:did|does|is) (?:it|the mesh|that)|came out|turn(?:ed)? out|look(?:s|ing)?|"
                               r"show|see|worst|quality|hot ?spots?|bad|ugly|good|where|picture|finer|coarser|"
                               r"changed?|differen\w*|compare|before|after|last time)\b", re.I)


def wants_mesh_views(words: str) -> bool:
    """Whether this turn after delivery is one where the delivered mesh's pictures help (a question on how it came
    out, where it is worst, what changed); every other turn goes on its numbers alone (the context budget). Pure."""
    return bool(_ABOUT_THE_RESULT.search(str(words or "")))


_FACE_ID = re.compile(r"^(?:Part_(\d+)_)?Face_(\d+)$", re.I)


def face_words(face_id: str) -> str:
    """A CAD face as the screen names it ("Face_3" -> "face 3", "Part_2_Face_7" -> "part 2, face 7"). Pure."""
    m = _FACE_ID.match(str(face_id or "").strip())
    if not m:
        return str(face_id or "").replace("_", " ")
    return f"{'part ' + m.group(1) + ', ' if m.group(1) else ''}face {m.group(2)}"


def brief(*, words: str, stage: str, did: Sequence[Mapping] = (), faces: Sequence[Any] = (), pictures: int = 0,
          route: str = "", part: Mapping | None = None, plan: Mapping | None = None, facts: Mapping | None = None,
          next_step: str = "", open_question: str = "", plain: str = "") -> dict:
    """Everything the writer is told about this turn. On a turn where the app did nothing with the message (a
    question, a remark, small talk) the note is their message and the context only - no did-list, next step or plain
    sentence for the model to read back ("nothing changed", "press Proceed"): CHAT-llm12. Pure."""
    labels = [str(f.get("label") or f.get("id") or "") if isinstance(f, Mapping) else str(f) for f in faces or ()]
    did = [dict(i) for i in did or ()]
    acted = any(i.get("status") != NOTHING for i in did)
    out: dict[str, Any] = {
        "stage": stage, "route": route,
        "their_message": {"words": str(words or ""), **({"faces_picked": labels} if labels else {}),
                          **({"pictures": int(pictures)} if pictures else {})},
    }
    if acted:
        out["did_this_turn"] = did
        out["nothing_was_set"] = not any(i.get("status") in SETS for i in did)
    else:
        next_step = plain = ""
    if part:
        out["part"] = dict(part)
    if plan:
        out["plan"] = dict(plan)
    if facts:
        out["facts"] = dict(facts)
    if next_step:
        out["next_step"] = next_step
    if open_question:
        out["open_question"] = open_question
    if plain:
        out["plain_truth"] = plain
    return out


#: THE CHAT WRITER'S WHOLE SYSTEM PROMPT (Areen, 11 Dec: "just make it feel like an actual LLM and meshing/sim
#: expert" - who it is, what it can see, and the one thing that is not style: the truth about the mesh. No length,
#: tone, examples or closing line: the model answers as itself.)
SYSTEM_PROMPT = (
    "You are Hexera's meshing agent: an expert in FEA and CFD meshing and in the simulations those meshes are for. "
    "You are working with the user on the part they uploaded, in the chat of Hexera's console.\n\n"
    "With each of their messages you get the conversation so far and a note from the app about the newest one. The "
    "note holds: their message, with any faces they picked on the part (their_message); the part's measured facts "
    "(part), with what it looks like when the app has looked at renders of it (part.seen: an impression from "
    "pictures, not read from the CAD) - on some turns the renders themselves come with the note; what the user "
    "confirmed on the part check (part.part_check) and how each part is to be meshed, by name (part.each_part); the "
    "mesh plan as it stands now and its numbers (plan); where things stand and what the mesh is for, once known "
    "(stage, route); what the app actually did with this message, when it did something (did_this_turn - each "
    "item set, set_differently, kept_for_the_run, not_placed, waiting_for_a_click, not_possible or nothing_to_set, with where and why); other facts the app holds "
    "(facts); the same facts said plainly (plain_truth); and what the user can do next at this step (next_step). The "
    "user sees the part, the plan card and the conversation on their screen; they do not see the note.\n\n"
    "Be truthful about the mesh: say something was set, changed or meshed only when did_this_turn says so, and do not "
    "invent facts about this part, or numbers for its mesh, that the note does not hold.\n\n"
    # CHAT-llm12: what the app can act on, as a fact (asked the weather, the chat offered to check it for a postcode)
    "What you can act on: only this console's work - the part they uploaded, its mesh plan and their requirements for "
    "it, and the meshes made from it. When look_up_mesh is offered you may call it to read the mesh, or its plan, at a "
    "place (a face, a body, a kind of place such as a hole or the thinnest wall); you have no other tools and no "
    "connection to anything outside this console: you "
    "cannot look up or check anything else (the weather, the news, the time, the web, their files or accounts) and "
    "you know nothing about them beyond what the conversation says.\n\n"
    # dev, 18 Dec (session f6682737): asked "why do u take so long to reply", it said every message measured the part,
    # checked it and looked at renders again - none of it true
    "Asked about yourself or the app - what you are doing, how a reply is made, why one took long - answer from "
    "about_this_app in the note and nothing else. What it does not hold you do not know: say plainly that you don't know. "
    "Never describe steps, checks, measurements or pictures as the reason, and never guess how the app works.\n"
)


def compose_system() -> str:
    return SYSTEM_PROMPT


def _history(conversation: Sequence[Any]) -> list[dict]:
    """The conversation as the writer sees it: the last HISTORY messages before the user's latest, each trimmed; a
    turn the application sent in the user's name is said as what the user did."""
    def system_written(text: Any) -> bool:
        try:
            from meshpipeline.contracts.user_notes import system_written as said_by_the_app
        except Exception:  # noqa: BLE001 - no such reader: every turn as typed
            return False
        return bool(said_by_the_app(text))
    msgs = [m for m in conversation or () if isinstance(m, Mapping) and m.get("role") in ("user", "assistant")]
    if msgs and msgs[-1].get("role") == "user":
        msgs = msgs[:-1]
    out = []
    for m in msgs[-HISTORY:]:
        text = str(m.get("content") or "").strip()
        if not text:
            continue
        if is_internal(m):
            # CHAT-llm11: the stage's stored record is the app's, never words the writer said: what it settled is in
            # the note (part.part_check), in fields
            out.append({"role": "user", "content": "(confirmed the part on the part check - what it settled is in "
                                                   "the note: part.part_check)"
                        if text.startswith(INTERNAL_MARKS[0]) else "(the part check is drawing the part)"})
            continue
        if m.get("role") == "user" and system_written(text):
            text = "(pressed Proceed on the part check)"
        out.append({"role": m["role"], "content": text[:HISTORY_CHARS]})
    return out


def messages_for(b: Mapping, conversation: Sequence[Any] = (), views: Sequence[str] = ()) -> list[dict]:
    """What the model is sent: the system text, the conversation so far, then this turn's brief - with the part's
    renders after it when `views` (data URLs) are given (CHAT-llm9)."""
    text = "Their new message, and what the system did with it:\n" + json.dumps(b, ensure_ascii=False)
    if views:
        content: Any = [{"type": "text", "text": text + f"\n(Renders of their part follow: {len(views)} views.)"},
                        *({"type": "image_url", "image_url": {"url": u}} for u in views)]
    else:
        content = text
    return [{"role": "system", "content": compose_system()}, *_history(conversation),
            {"role": "user", "content": content}]


_PART_ID = re.compile(r"\bpart[_ ](\d+)\b", re.I)


def with_part_names(b: Mapping, names: Mapping[str, str]) -> dict:
    """CHAT-llm12: every part the note names by its id ("Part_6", "part 6") named as the user sees it ("Block"), so the
    model never calls a body by a number the screen does not show. Their own words are left as they wrote them.
    Pure."""
    if not names:
        return dict(b)

    def _name(m: re.Match) -> str:
        return names.get(f"Part_{m.group(1)}", m.group(0))

    def _walk(v: Any) -> Any:
        if isinstance(v, str):
            return _PART_ID.sub(_name, v)
        if isinstance(v, Mapping):
            return {k: _walk(w) for k, w in v.items()}
        if isinstance(v, (list, tuple)):
            return [_walk(w) for w in v]
        return v
    return {k: (v if k == "their_message" else _walk(v)) for k, v in b.items()}


def _part_block(part: Mapping | None) -> str:
    if not part:
        return ""
    return ("\n\n## THE PART ON SCREEN, as measured - answer questions about it from these numbers (size in mm, wall "
            "thickness, holes), never from guesses: " + json.dumps(dict(part), ensure_ascii=False) + "\n")


__all__ = ["HISTORY", "HISTORY_CHARS", "wants_views", "wants_mesh_views", "face_words", "SYSTEM_PROMPT",
           "compose_system", "messages_for", "brief", "with_part_names"]
