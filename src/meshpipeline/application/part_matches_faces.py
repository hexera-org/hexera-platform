# Responsibility: THE CHECKLIST'S ROWS READ FROM WORDS SENT WITH FACES PICKED ON THE MODEL, shown with those faces as
#   their place, as the run applies them (NOTE-17).
# Boundaries: pure; nothing here reads the store, the clock or a model.
# Collaborates with: application/part_matches_view.py and application/part_matches.py (which import it back),
#   application/part_matches_rows.py (whole part or the rest), engines/mesh_requirements.py (picked_for, picked_where),
#   contracts/user_notes.py (the user's own notes), rust/part-matches-faces-rs (the port).
"""The checklist's rows with the faces picked with the words (moved out of application/part_matches_view.py, text
unchanged)."""
from __future__ import annotations

from collections.abc import Mapping

from meshpipeline.application.part_matches_rows import whole_or_rest


def with_faces(got: dict | None, user_notes) -> dict | None:
    """NOTE-17 on the checklist before approval: a row read from words sent with faces picked on the model shows
    those faces as its place ("2 mm · the face you picked (Face 12 · round Ø15 mm)"), as the run applies it
    (engines/mesh_requirements.bind_picks, cad/part_words.with_picks), not the parts or areas the reader tied the
    words to: the one rule both call is mesh_requirements.picked_for. A phrase the reader could not place is placed by
    the pick. Left as read: words that say the whole mesh. A face row is not re-tied to parts. Pure."""
    from meshpipeline.contracts.user_notes import own_notes
    from meshpipeline.engines import mesh_requirements as MR
    if not got:
        return got
    notes = [n for n in own_notes(user_notes) if n.get("faces")]
    if not notes:
        return got

    def faces_of(r: Mapping) -> list | None:
        return MR.picked_for(str(r.get("quote") or ""), notes)

    def face_row(r: Mapping, faces: list) -> dict:
        row = {k: v for k, v in r.items() if k not in ("lit", "text", "picked", "rest")}
        return {**row, "parts": [], "picked": True, "parts_text": MR.picked_where(faces),
                "faces": [{"id": str(f.get("id") or ""), "label": str(f.get("label") or f.get("id") or "")}
                          for f in faces]}

    rows, unsure = [], []
    for r in got.get("rows") or []:
        f = faces_of(r)
        rows.append(face_row(r, f) if f else r)
    for u in got.get("unsure") or []:
        f = faces_of(u) if u.get("size") else None
        if f:
            rows.append(face_row(u, f))
        else:
            unsure.append(u)
    return {**got, "rows": whole_or_rest(rows), "unsure": unsure}


__all__ = ["with_faces"]
