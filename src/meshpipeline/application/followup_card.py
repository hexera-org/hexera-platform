# Responsibility: The pure part of a run's end on a route with no Opus path (text moved out of
#   application/engineer_followup.py, which imports it back): which of the messages sent during the run are left to
#   take up, the card they go on, and the line the user reads.
# Owns: HANDED_OVER, NO_MESH, STOPPED, PRESS, CHANGING, _typed, quoted, left_of, card_of, ended_line.
# Boundaries: values in, values out; no store, no database (engineer_followup claims the messages, puts the card up
#   through application/card_rule.put_up and keeps the line in the chat).
# Collaborates with: application/engineer_followup.py, application/card_rules.py (the card's title and mark),
#   engineer/record.py (a message's own words), rust/followup-card-rs (its Rust port).
from __future__ import annotations

from typing import Any

# ---- the older card, on a route with no Opus path (a shell, a thermal model): the messages as they were sent
#: what the user reads when their message waits on the card (their words follow, then PRESS)
HANDED_OVER = "Here's the mesh. The change you sent while it was building is on the card: "
#: ... when the run delivered no mesh
NO_MESH = "This run did not deliver a mesh. The change you sent while it was building is on the card, to build it with: "
#: ... when the run was stopped
STOPPED = "The run was stopped, so the change you sent while it was building was not made. It is on the card: "
#: ... and how it starts
PRESS = " Press Proceed to start it."
#: what is said once that Proceed was pressed (their words follow)
CHANGING = "Now making the change you sent: "


def _typed(n: dict[str, Any]) -> str:
    """A message's own words as the user typed them: "" for one nobody typed (engineer/record.TOLD: the app's text,
    never quoted back to the user as theirs, nor made a note in their name)."""
    from meshpipeline.engineer.record import typed_words
    return typed_words(n).strip()


def quoted(notes: list[dict[str, Any]]) -> str:
    return "; ".join(f"“{_typed(n)}”" for n in notes if _typed(n))


def left_of(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The leftover messages a run's end takes up: not a question, and with words."""
    return [n for n in notes if n.get("about") != "question" and str(n.get("words") or "").strip()]


def card_of(job_id: str, notes: list[dict[str, Any]], delivered: bool) -> dict[str, Any]:
    """What application/card_rule.put_up is given for these messages on the card (engineer_followup._on_the_card):
    one change run of the same part, started by its Proceed."""
    from meshpipeline.application import card_rules as CR
    return {"kind": "change", "ref": job_id,
            "card_title": CR.title("change", "the delivered mesh" if delivered else "the last run, again"),
            "rows": [["Change", _typed(n)] for n in notes if _typed(n)],
            "what": CR.finger([n.get("id") for n in notes]),
            "data": {"of_job": job_id, "notes": [{"id": n.get("id"), "words": n.get("words")} for n in notes]}}


def ended_line(cancelled: bool, delivered: bool, mine: list[dict[str, Any]]) -> str:
    """What the user reads once the messages are on the card."""
    return (STOPPED if cancelled else HANDED_OVER if delivered else NO_MESH) + quoted(mine) + "." + PRESS


__all__ = ["CHANGING", "HANDED_OVER", "NO_MESH", "PRESS", "STOPPED", "_typed", "card_of", "ended_line", "left_of",
           "quoted"]
