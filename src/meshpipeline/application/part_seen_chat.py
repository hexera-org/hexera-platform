# Responsibility: WHAT THE CHAT IS TOLD OF THE LOOK AT THE PART (CHAT-llm9), as plain data: the stored understanding
#   kept only when it holds a summary, and the understanding marked as read from pictures. Text moved out of
#   application/part_seen.py, which imports it back (its `load` reads the record and hands it to `loaded`).
# Boundaries: pure - the loaded record is handed in; no store, no session, no model.
# Collaborates with: application/part_seen.py (load, the look), agents/intake/reply_writer.py (part_seen_of),
#   rust/part-seen-chat-rs (the port).
"""The part's understanding as the chat is told it (moved out of part_seen.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping


def loaded(got: dict | None) -> dict | None:
    """The stored understanding as part_seen.load read it (`got`: the record, or None), kept only when it holds a
    summary. Pure."""
    return got if got and got.get("summary") else None


def for_chat(understanding: Mapping | None) -> dict | None:
    """What the chat is told: the understanding, marked as read from pictures (so it may say "looks like"). Pure."""
    if not understanding or not understanding.get("summary"):
        return None
    out = {k: understanding[k] for k in ("summary", "features", "likely_use", "confidence") if k in understanding}
    out["how_it_was_got"] = ("looked at from renders of the uploaded part (views: "
                             + ", ".join(understanding.get("views_used") or ()) + ") with its measured sizes - "
                             "an impression from pictures, not read from the CAD")
    return out


__all__ = ["for_chat", "loaded"]
