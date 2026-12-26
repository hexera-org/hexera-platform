# Responsibility: WHAT THE OLDER CHANGE CARD'S PROCEED STARTS WITH on a route with no Opus path: the line said once it
#   started (split out of application/card_press._start_change, text moved unchanged), and the change run's words and
#   notes made from the messages sent while a run was going as engineer_followup.start_change makes them, with the
#   notes' time given.
# Owns: change_notes_at and changing_line.
# Boundaries: pure; no database, store or clock. card_press calls changing_line; start_change keeps its own lines (its
#   notes stamped now by user_notes.make), which change_notes_at mirrors for the Rust start (rust/app press_kept.rs).
# Collaborates with: application/followup_card.py (a message's own words, the quoted words), contracts/user_notes.py
#   (the note), rust/followup-start-rs (its Rust port).
"""The older change card's messages as the change run's notes, and the line said once that run started (see
application/engineer_followup.start_change and application/card_press._start_change)."""
from __future__ import annotations

from typing import Any

from meshpipeline.application.followup_card import CHANGING, _typed, quoted


def change_notes_at(notes: list[dict[str, Any]], parent_id: Any, at: str) -> tuple[str, list[dict]]:
    """engineer_followup.start_change's words (its brief's) and notes from the messages, with the notes' time given
    (start_change's user_notes.make is make_at at now): only what the user typed becomes their notes, each stamped with the
    finished run (`parent_id`) it changes."""
    from meshpipeline.contracts import user_notes as UN

    # (only what the user typed becomes their notes: a message nobody typed - engineer/record.TOLD - is the app's text)
    words = "; ".join(_typed(n) for n in notes if _typed(n))
    made = [UN.make_at(_typed(n), source=UN.SOURCE_CONSOLE, turn=None, at=at, change_of=str(parent_id))
            for n in notes if _typed(n)]
    return words, made


def changing_line(notes: list[dict[str, Any]]) -> str:
    """What is said once the older change card's Proceed started its change run: the messages' own words, quoted."""
    return CHANGING + quoted(notes) + "."


__all__ = ["change_notes_at", "changing_line"]
