# Responsibility: Say in plain words what the mesher did to a wall inside a part by itself, so that nothing it did is left untold
#   (THE PIPELINE, 22 Dec: anything missed or changed is a plain list for the user).
# Owns: TOLD (each key of the wall stage's record that is something done or left undone, with its words) and NOT_TOLD (those
#   that change nothing the user has, with the reason). A key in neither fails a test.
# Boundaries: it reads the record and changes nothing; the steps themselves are internal_mesh's and internal_run's.
# Collaborates with: engineer/routes/hexcore_internal.py (local_fixes tells the lines), internal_run.py (each space's own).
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any


def _words(key: str) -> Callable[[Mapping[str, Any]], str]:
    """A step that writes its own words."""
    return lambda rec: str((rec.get(key) or {}).get("words") or "") if isinstance(rec.get(key), Mapping) else ""


NARROW = "where a passage has few cells across"
TOLD: dict[str, Callable[[Mapping[str, Any]], str]] = {
    "pieces_dropped": _words("pieces_dropped"),
    "graft": _words("graft"),
    "volumes_beyond_openings_dropped": lambda r: (f"{int(r['volumes_beyond_openings_dropped'])} closed space(s) on the outer side of "
                                                  "the openings are not in the mesh."),
    "gate_skipped_at_limit": lambda r: f"The wall was not made finer {NARROW}: it would have passed the cell limit.",
    "gate_points_cut_to_fit": lambda r: (f"{int(r['gate_points_cut_to_fit']):,} of the places {NARROW} were not made finer: the cell "
                                         "limit had no room for them."),
}
NOT_TOLD = {
    "closed_faces_split": "the same surface, in more faces",
    "closed_faces_split_refused": "the solid is meshed as it was built",
    "closed_faces_split_error": "the solid is meshed as it was built",
}


def kept(rec: Mapping[str, Any] | None) -> dict[str, Any]:
    """What of a wall's record these lines are read from (a space's own wall is told like the only one)."""
    return {k: v for k, v in (rec or {}).items() if v and k in TOLD}


def lines(rec: Mapping[str, Any] | None) -> list[str]:
    """What was done to this wall, a sentence each."""
    return [said for k, say in TOLD.items() if (rec or {}).get(k) and (said := say(rec or {}))]
