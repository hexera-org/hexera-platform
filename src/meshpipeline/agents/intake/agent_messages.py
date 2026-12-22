# Responsibility: THE MODEL'S MESSAGES for an intake turn (split out of agents/intake/agent.py, text unchanged): the
#   conversation as the model is sent it, the faces a message picked named after its words, the user's pictures and
#   the part's or the mesh's renders placed, and the no-vision line.
# Boundaries: pure over plain data - no store, no model call; `with_pictures` takes the picture loader as a callable
#   (`with_pictures_data` is the same with the loaded pictures given as data).
# Collaborates with: agents/intake/agent.py (which imports these names back), agents/intake/turn.py (the nudges).
"""THE MODEL'S MESSAGES for an intake turn (see agents/intake/agent.py for the turn itself)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any


def mark_of_turn(state: Mapping[str, Any], last_user: Mapping[str, Any]) -> dict | None:
    """CHAT-llm13: the mark on the delivered mesh the newest message was made at (VER-mark1: a note with its mark, the
    same words as the message), or None."""
    words = str((last_user or {}).get("content") or "").strip()
    if not words:
        return None
    for note in reversed(list(state.get("user_notes") or [])):
        if isinstance(note, Mapping) and isinstance(note.get("mark"), Mapping)                 and str(note.get("text") or "").strip() == words:
            return dict(note["mark"])
    return None


#: CHAT-llm13 (dev, 11 Dec, db73348c: a chip on "what's the element size on this face?" after delivery was answered
#: "Which face do you mean? Click it on the model"): THE PICK IS PART OF WHAT THE USER SAID. The faces or bodies a
#: message carries are named in brackets after its words, in the model's own copy of the turn - "this face" and
#: "here" then point at them - and on the newest turn after a run, where that place's measured numbers are
PICKED_LINE = "[Picked on the model with this message: {picks}.]"
PICKED_NUMBERS = (" [Their measured numbers on the delivered mesh are in the system text under "
                  "at_the_place_they_picked: \"this face\", \"here\" and \"this hole\" mean these.]")


def picks_named(m: Mapping) -> str:
    out = []
    for f in m.get("faces") or ():
        if isinstance(f, Mapping) and f.get("id"):
            label, fid = str(f.get("label") or "").strip(), str(f["id"])
            out.append(f"{label} ({fid})" if label and fid not in label else (label or fid))
        elif isinstance(f, str) and f:
            out.append(f)
    return "; ".join(out[:20])


def build_llm_messages(system: str, state_messages: list, *, place_held: bool = False) -> list[dict]:
    """The model's messages: the system text, then the conversation's user and assistant turns as said - a user turn
    with picks names them after its words (PICKED_LINE); `place_held`: the newest user turn's place has its numbers in
    the system text (a turn after a run)."""
    messages: list[dict] = [{"role": "system", "content": system}]
    users = [i for i, m in enumerate(state_messages) if isinstance(m, dict) and m.get("role") == "user"]
    newest = users[-1] if users else -1
    for i, m in enumerate(state_messages):
        if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
            text = str(m.get("content", ""))
            picks = picks_named(m) if m.get("role") == "user" else ""
            if picks:
                text = (text.rstrip() + "\n" if text.strip() else "") + PICKED_LINE.format(picks=picks)
                if place_held and i == newest:
                    text += PICKED_NUMBERS
            messages.append({"role": m["role"], "content": text})
    return messages


# THE USER'S PICTURES (NOTE-16). The newest user turn's pictures (at most MAX_TURN_PICTURES, already downscaled by
# the store) reach the model as content parts - only when the intake route declares vision. Without it the turn says,
# in brackets after the user's words, that a picture came and the model cannot see it, and the reply says so in one
# line. Older turns name their pictures in a bracket line: the model knows they exist, never sees them again. The
# data URLs are built here, at call time, from the stored file; nothing that is kept (the transcript) holds them.
MAX_TURN_PICTURES = 4
NO_VISION_LINE = "The picture could not be looked at here; it is kept with your notes."


def pictures_of(m: Any) -> list[dict]:
    return [a for a in (m.get("attachments") or ()) if isinstance(a, dict) and a.get("kind") == "image"
            and a.get("id")] if isinstance(m, dict) else []


def with_pictures(llm_messages: list[dict], state_messages: list, *, vision: bool,
                   load: Callable[[dict], str | None]) -> list[dict]:
    """`llm_messages` with the user's pictures placed (see above). `load(row)` gives a picture's data URL, or None
    when it cannot be read now (it is then only named). Pure but for `load`; the list is a new one."""
    from meshpipeline.agents.intake.turn import SYNTHETIC_NUDGES

    users = [m for m in state_messages if isinstance(m, dict) and m.get("role") == "user" and not m.get("_synthetic")]
    if not any(pictures_of(m) for m in users):
        return llm_messages
    newest = users[-1] if users else None
    out = [dict(m) for m in llm_messages]
    real = [i for i, m in enumerate(out) if m.get("role") == "user" and not m.get("_synthetic")
            and m.get("content") not in SYNTHETIC_NUDGES]
    # the llm user turns are the state's user turns in order (nudges, appended by the application, are skipped)
    for i, m in zip(real, users, strict=False):
        pics = pictures_of(m)
        if not pics:
            continue
        names = ", ".join(str(p.get("name") or "picture") for p in pics)
        words = str(out[i].get("content") or "")
        if m is not newest:
            out[i]["content"] = (words + "\n" if words else "") + f"[the user attached a picture earlier: {names}]"
            continue
        if not vision:
            out[i]["content"] = (words + "\n" if words else "") + (
                f"[the user attached a picture: {names}. You cannot see pictures here; the application tells "
                f"the user so. A number they want applied must be typed.]")
            continue
        urls = [u for u in (load(p) for p in pics[:MAX_TURN_PICTURES]) if u]
        parts: list[dict] = [{"type": "text", "text": words or f"(a picture: {names})"}]
        parts += [{"type": "image_url", "image_url": {"url": u}} for u in urls]
        out[i]["content"] = parts if urls else words + f"\n[the user attached a picture that could not be read now: {names}]"
    return out


def with_part_views(llm_messages: list[dict], views: list[str], *, caption: str = "") -> list[dict]:
    """CHAT-llm9 / llm10: `llm_messages` with pictures (the part's renders, or the delivered mesh's) after the newest
    user turn's words, under `caption` (a new list). Pure."""
    if not views:
        return llm_messages
    out = [dict(m) for m in llm_messages]
    i = next((k for k in range(len(out) - 1, -1, -1) if out[k].get("role") == "user"), None)
    if i is None:
        return llm_messages
    content = out[i].get("content")
    parts = list(content) if isinstance(content, list) else [{"type": "text", "text": str(content or "")}]
    parts.append({"type": "text", "text": f"({caption})" if caption else
                  f"(Renders of their part, {len(views)} views, as the app drew it after the upload.)"})
    parts += [{"type": "image_url", "image_url": {"url": u}} for u in views]
    out[i]["content"] = parts
    return out


def shows_a_picture(llm_messages: list[dict]) -> bool:
    """Whether a picture itself (an image part) is in what the model is sent."""
    return any(isinstance(m.get("content"), list) and any(
        isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"]) for m in llm_messages
        if isinstance(m, dict))


def with_no_vision_line(reply: str, state_messages: list, *, shown: bool) -> str:
    """THE NO-VISION LINE, IN CODE (NOTE-16): when this turn's user message carried a picture the model was not
    shown (the route has no vision, or the picture could not be read now), the reply ends with NO_VISION_LINE -
    once: not when the reply already says it, and never on a later turn (only the user message this turn answers
    counts: one an assistant reply already follows is an earlier turn's)."""
    said = [m for m in state_messages or () if isinstance(m, dict) and not m.get("_synthetic")]
    last_user = max((i for i, m in enumerate(said) if m.get("role") == "user"), default=-1)
    if shown or last_user < 0 or not pictures_of(said[last_user]) or NO_VISION_LINE in reply:
        return reply
    if any(m.get("role") == "assistant" for m in said[last_user + 1:]):
        return reply
    return f"{reply.rstrip()}\n\n{NO_VISION_LINE}" if reply.strip() else NO_VISION_LINE


def with_pictures_data(llm_messages: list[dict], state_messages: list, *, vision: bool,
                       loaded: Mapping[str, str | None]) -> list[dict]:
    """with_pictures AS PLAIN DATA: each picture's data URL given by its id (`loaded`; a missing or empty one could
    not be read now) instead of a loader."""
    return with_pictures(llm_messages, state_messages, vision=vision,
                         load=lambda row: loaded.get(str(row.get("id"))))


__all__ = ["MAX_TURN_PICTURES", "NO_VISION_LINE", "PICKED_LINE", "PICKED_NUMBERS", "build_llm_messages",
           "mark_of_turn", "pictures_of", "picks_named", "shows_a_picture", "with_no_vision_line", "with_part_views",
           "with_pictures_data"]
