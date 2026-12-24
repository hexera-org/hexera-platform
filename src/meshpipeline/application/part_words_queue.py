# Responsibility: THE PARTS CHECKLIST'S READING AS IT IS QUEUED, as plain data: the mark kept beside the check while the
#   reading of the notes runs (the last reading done kept with it, so the card keeps its rows), and what the worker
#   task is handed.
# Boundaries: pure; nothing here reads the store, the clock, the database or the queue. The time of the mark and the
#   team's standard are handed in.
# Collaborates with: application/part_matches.py (enqueue_reading writes the mark and queues the reading with these,
#   in that order, and imports them back), rust/part-words-queue-rs (the port).
"""The reading of the notes as it is queued (moved out of application/part_matches.enqueue_reading, text unchanged)."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


def reading_mark(key: str, at: float, previous: Mapping | None = None, notes_only: bool = False) -> dict:
    """The mark of the reading of `key` begun at `at` (part_matches.MATCHES): `previous`, the last reading, whose
    rows the card keeps showing until this one lands (the reading itself when it is done, else the one it kept);
    `notes_only`, a flow model with no parts to tie the words to (NOTES-CFD-1)."""
    last = previous if (previous or {}).get("status") == "done" else (previous or {}).get("previous")
    return {"key": key, "status": "reading", "at": at,
            **({"notes_only": True} if notes_only else {}),
            **({"previous": dict(last)} if isinstance(last, Mapping) else {})}


def part_words_kwargs(session_id: str, key: str, owner_id: str, user_notes: Any, request_txt: Any,
                      standard: Mapping | None = None) -> dict:
    """What contracts/geometry_check.enqueue_part_words is handed for the reading of `key`: the notes and the plan as
    the worker reads them, and the team's standard when there is one."""
    return dict(session_id=session_id, key=key, owner_id=owner_id,
                user_notes=json.loads(json.dumps(list(user_notes or []), default=str)),
                request_txt=str(request_txt or ""),
                # NOTE-26: the team's standard, for the cost of an FEA solid's requirements
                **({"meshing_standard": json.loads(json.dumps(dict(standard), default=str))}
                   if isinstance(standard, Mapping) else {}))


__all__ = ["part_words_kwargs", "reading_mark"]
