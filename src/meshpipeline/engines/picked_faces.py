# Responsibility: NOTE-17, THE ONE RULE the run and the checklist both use for words sent with faces picked on the
#   model: those words are for those faces, whatever place they name, unless they say the whole mesh - the faces a
#   quote belongs to (word for word, else the note holding most of its words and all its numbers), and the place as
#   the user saw it in the face picker's words.
# Boundaries: pure; plain data in, faces and words out. It reads no store, no clock and no model.
# Collaborates with: engines/mesh_requirements.py (which imports these back: bind_picks and its callers read them
#   there), application/part_matches_faces.py (the checklist), contracts/user_notes.py (the notes' words),
#   cad/part_words.py (a face's words), rust/picked-faces-rs (the port).
"""NOTE-17: what is typed with faces picked on the model is for those faces (moved out of
engines/mesh_requirements.py, text unchanged)."""
from __future__ import annotations

import re
from collections.abc import Mapping

from meshpipeline.contracts.ask_words import says_whole_mesh
from meshpipeline.engines.notes_rules import _squash


def picked_where(faces) -> str:
    """The place as the user saw it, in the face picker's own words: "the face you picked (the round face, Ø15 mm)";
    a face known only by its id is not named ("the face you picked")."""
    from meshpipeline.cad.part_words import face_said
    faces = list(faces or ())
    said = [w for w in (face_said(str(f.get("label") or "")) for f in faces) if w]
    head = "the face you picked" if len(faces) == 1 else f"the {len(faces)} faces you picked"
    return f"{head} ({'; '.join(said[:3])}{'; ...' if len(said) > 3 else ''})" if said else head


def _carrying(notes) -> list[tuple[str, list]]:
    # the note's own words and (NOTE-22) the earlier words its click answers
    from meshpipeline.contracts.user_notes import said
    return [(_squash(said(n)), list(n.get("faces") or ()))
            for n in notes or () if isinstance(n, Mapping) and n.get("faces")]


def _faces_in(carrying: list[tuple[str, list]], quote, notes=None) -> list | None:
    q = _squash(str(quote or ""))
    hit = next((f for text, f in carrying if len(q) >= 2 and q in text), None)
    if hit is not None or notes is None:
        return hit
    owner = owner_note(quote, notes)
    return list(owner.get("faces") or ()) if owner is not None else None


#: NOTE-34: a quote the reader paraphrased (a typo mended, two sentences joined, a word dropped) still belongs to the
#: note it was read from: the note with faces that holds this share of its words and every one of its numbers
OWNER_SHARE = 0.75
_TOKEN = re.compile(r"[a-z]{3,}|\d+(?:[.,]\d+)?")


def _tokens(text) -> set[str]:
    return {t.replace(",", ".") for t in _TOKEN.findall(str(text or "").lower())}


def owner_note(quote, notes) -> Mapping | None:
    """NOTE-34: the own note sent with faces picked that the reading's `quote` was read from - word for word, else the
    one holding OWNER_SHARE of its words and all its numbers (the reader mends typos and joins sentences: "selected"
    for "sslected" is still the pick's) - or None. Never a mark's note (scope_marks owns those). Pure."""
    from meshpipeline.contracts.user_notes import mark_of, said
    cands = [n for n in notes or () if isinstance(n, Mapping) and n.get("faces") and not mark_of(n)]
    q = _squash(str(quote or ""))
    hit = next((n for n in cands if len(q) >= 2 and q in _squash(said(n))), None)
    if hit is not None:
        return hit
    qt = _tokens(quote)
    nums = {t for t in qt if t[0].isdigit()}
    if len(qt) < 2:
        return None
    best, share = None, 0.0
    for n in cands:
        nt = _tokens(said(n))
        s = len(qt & nt) / len(qt)
        if nums <= nt and s > share:
            best, share = n, s
    return best if share >= OWNER_SHARE else None


def faces_for(quote, notes) -> list | None:
    """NOTE-17: the faces picked with the own note whose words hold `quote` - the match bind_picks makes - or None.
    `notes` as bind_picks takes them."""
    return _faces_in(_carrying(notes), quote, notes)


def picked_for(quote, notes) -> list | None:
    """NOTE-17, THE ONE RULE the run (bind_picks) and the checklist (application/part_matches.with_faces) both use:
    words in a note sent with faces picked are for those faces - whatever place the words name - unless they say
    the whole mesh. The faces, or None."""
    return None if says_whole_mesh(quote) else faces_for(quote, notes)


__all__ = ["faces_for", "owner_note", "picked_for", "picked_where"]
