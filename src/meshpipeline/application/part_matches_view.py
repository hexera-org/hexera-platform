# Responsibility: THE PARTS CHECKLIST AS THE CARD SHOWS IT, as plain data: from the stored reading, the check and the
#   user's notes as they were read - the rows (each tied to its parts, or to the faces picked with the words), the
#   count and the cost kept with the reading, every ask the notes' reader holds and how the run will meet it, and the
#   last reading's rows kept on the card while the notes are read again.
# Boundaries: pure; nothing here reads the store, the clock or a model. What the CFD reader's lines say
#   (part_matches.notes_lines, engines/notes_acted) is handed in.
# Collaborates with: application/part_matches.py (reads the check and the reading, starts a reading, and imports these
#   back), application/part_matches_notes.py and part_matches_rows.py (the rows and lines), engines/mesh_requirements.py
#   (picked faces, what a mesh never takes), rust/part-matches-view-rs (the port).
"""The parts checklist's view (moved out of application/part_matches.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from meshpipeline.application.part_matches_asks import (  # noqa: F401 - moved there unchanged; read here as before
    mesh_kind,
    reader_asks,
)
from meshpipeline.application.part_matches_faces import (  # noqa: F401 - moved there unchanged; read here as before
    with_faces,
)
from meshpipeline.application.part_matches_notes import (
    ROUTE_CFD,
    ask_lines,
    covered,
    listed_once,
    with_cost,
    with_counts,
    with_note_ids,
    with_notes,
)


def shown_reading(current: bool, stored: Mapping | None) -> Mapping | None:
    """The reading whose rows the card shows: the reading of the notes as they stand once it is done (`current`: its
    key is theirs), else the last reading done (its rows stay on the card while the words are read again), else
    None."""
    if current and stored is not None and stored.get("status") == "done":
        return stored
    last = stored if stored is not None and stored.get("status") == "done" else (stored or {}).get("previous")
    return last if isinstance(last, dict) and last.get("status") == "done" else None


def shown(own: Any, seen: Mapping, notes_only: bool, stored: Mapping | None, current: bool, waits: str,
          faced: dict | None, asks: list, lines: list) -> dict:
    """application/part_matches._view past its reads: the card for the reading `stored` of the notes as they stand
    (`current`: its key is theirs; `waits`: part_matches.waits_for_sizing), the parts `seen` (`notes_only`: the flow
    route's stand-in, NOTES_ONLY, no parts to tie the words to) and the user's own notes `own`. What the readings say
    is handed in, as _view reads it: `faced`, the rows of `shown_reading` with the faces picked with the words
    (with_faces(rows_of(...))); `asks`, every ask the notes' reader holds (reader_asks; [] when the reading is not
    done); `lines`, the CFD reader's lines (part_matches.notes_lines; [] when it is not done)."""
    if current and stored is not None and stored.get("status") == "done":
        got = with_notes(faced, own) or {"status": "done", "rows": [], "unsure": []}
        got = with_counts(got, own, flow=seen.get("route") == ROUTE_CFD) or got
        got = with_cost(got, stored.get("cost"))
        if stored.get("cost_pending") or waits:
            # NOTE-26: the cost is still being worked out - the console keeps asking, and its line follows the reply
            # (CHAT-N8: or it waits for the part's sizing, and is read again when that lands)
            got = {**got, "cost_pending": True}
        if str((stored.get("section") or {}).get("status") or "") == "failed":
            # the model step did not answer: said so plainly (the run reads the notes again)
            got = {**got, "failed": True}
        # CHAT-new1: every ask the notes' reader holds (the run's own reader, kept with this reading), each tied to the
        # note it was read from - so the reply to a message says EVERY ask in it, at once, with how it will be met
        asks = with_note_ids(asks, own)
        if asks:
            got = {**got, "asks": asks}
            if seen.get("route") != ROUTE_CFD and not lines:
                # a solid or shell: the asks no parts row already shows are listed too (the tray counts them all)
                lines = ask_lines([a for a in asks if not covered(a, got.get("rows"))])
        if seen.get("route") == ROUTE_CFD:
            # NOTE-24: a count the checklist shows as its own row is not listed again as the reader's line
            lines = listed_once(lines, got.get("rows"))
            # a flow mesh: the run's own CFD reader reads every note again, so what is not in this checklist is
            # still kept for the run (the reply says it is kept, never that it was unreadable -
            # agents/intake/plan_talk.reply_for); `notes_only`: no parts to tie words to at all
            got = {**got, "flow": True, **({"notes_only": True} if notes_only else {})}
        return {**got, "lines": lines} if lines else got
    # NOT READ FOR THESE WORDS (yet): the last reading's rows stay on the card until the new one lands
    status = "reading" if current and stored is not None and stored.get("status") == "reading" else "ready"
    out: dict[str, Any] = {"status": status}
    old = with_notes(faced, own) if faced is not None else None
    if old:
        old = with_counts(old, own, flow=seen.get("route") == ROUTE_CFD) or old
        out = {**old, "status": status, "stale": True}
    return out


#: (with_faces, reader_asks and mesh_kind ask engines/mesh_requirements and application/shell_check: application/
#: part_matches re-exports them; the port takes their answers as `faced` and `asks`)
__all__ = ["shown", "shown_reading"]
