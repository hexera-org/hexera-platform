# Responsibility: WHAT A CHANGE RUN ON A KEPT ROUTE STARTS WITH (split out of application/change_request.py and
#   api/v1/simulation.py, text moved unchanged): the change's own note and the reviewer's brief line, the new run's fields
#   for a change and for a second look (change_payload / review_payload build these), the engine that delivered the
#   finished run, and a second look's amended brief.
# Owns: change_note, brief_line, change_fields, review_fields, delivered_engine, _amended_brief, and the data wrappers
#   change_note_at, delivered_engine_of and amended_brief_of over them.
# Boundaries: pure but for change_note's clock (user_notes.make stamps now; change_note_at is given the time). The run
#   contract's build of the fields stays with change_request.change_payload / review_payload; application/change_request
#   and api/v1/simulation import these names back, so every caller keeps its address.
"""The new run a change or a second look on a delivered mesh starts (see application/change_request.change_payload,
review_payload and api/v1/simulation._change_request / _second_look)."""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any


def _words(text: Any) -> str:
    return " ".join(str(text or "").split())


# ------------------------------------------------------------------------------------- the new run ----
def change_note(comment: str, faces: Sequence[Mapping], *, of_job_id: str = "") -> dict:
    """The user's words as one more of their notes, carrying the faces the marks tie (NOTE-17): word for word
    (NOTE-1), from the console - stamped with the finished run it was asked on (`change_of`, VER-9), so its "finer"
    or "coarser" is against the size that run had at those faces (PLAN-fea-36), never the mesh round them."""
    from meshpipeline.contracts import user_notes as UN

    return UN.make(str(comment or "")[:UN.MAX_NOTE_CHARS], source=UN.SOURCE_CONSOLE, faces=list(faces),
                   change_of=str(of_job_id or ""))


def change_note_at(comment: str, faces: Sequence[Mapping], *, of_job_id: str = "", at: str) -> dict:
    """change_note with the note's time given (user_notes.make is make_at at now): the same note, never the clock."""
    from meshpipeline.contracts import user_notes as UN

    return UN.make_at(str(comment or "")[:UN.MAX_NOTE_CHARS], source=UN.SOURCE_CONSOLE, turn=None, at=at,
                      faces=list(faces), change_of=str(of_job_id or ""))


#: the head of brief_line, with the finished run's id cut to its first 8 characters
CHANGE_BRIEF_HEAD = "CHANGE ASKED ON THE PREVIOUS RESULT (job "


def brief_line(comment: str, faces: Sequence[Mapping], *, of_job_id: str) -> str:
    """What the reviewer of the NEW mesh is told about the change (it reviews the new mesh as any mesh, with this
    in its brief)."""
    where = ", ".join(str(f.get("label") or f.get("id")) for f in faces[:6]) or "the places they marked"
    return ("\n\n" + CHANGE_BRIEF_HEAD + str(of_job_id)[:8] + "): the engineer marked "
            + where + " on the delivered mesh and asked: " + _words(comment)[:600]
            + "\nThis run was built with that as a requirement on those faces only. Check the mesh there "
              "and say what you measured; everything else was meant to stay as it was.")


def change_fields(parent_payload: Mapping, *, job_id: str, note: Mapping | None = None, brief: str,
                  notes: Sequence[Mapping] = (), engine: str = "") -> dict:
    """change_payload's fields, before the run contract builds them (dispatch_contract.build): the finished run's own
    payload with this note (or these notes) added, the change in the review brief and the engine that delivered it."""
    from meshpipeline.contracts.user_notes import merge

    fields = copy.deepcopy({k: v for k, v in dict(parent_payload or {}).items() if k != "schema_version"})
    fields.pop("user_dispute", None)
    fields["job_id"] = str(job_id)
    added = [dict(n) for n in notes or ()] + ([dict(note)] if note else [])
    fields["user_notes"] = merge(fields.get("user_notes") or [], added)
    fields["review_brief_txt"] = str(fields.get("review_brief_txt") or "") + brief
    if engine and not _notes_name_engine(added):
        fields["mesh_engine"] = str(engine)
    return fields


# VER-mark6: a change run starts with the engine that delivered the finished run


def _notes_name_engine(notes: Sequence[Mapping]) -> bool:
    from meshpipeline.engines.notes_acted import engine_asked

    try:
        return any(engine_asked(str(n.get("text") or ""))[0] for n in notes)
    except Exception:  # noqa: BLE001 - an unreadable note names no engine
        return False


def delivered_engine(parent) -> str:
    """VER-mark6: the engine that delivered the finished run (its final result), else the one it was dispatched with,
    else "" - only a registered engine name."""
    from meshpipeline.engines.registry import engine_names

    names = set(engine_names())
    fr = getattr(parent, "final_result", None)
    for d in (fr, (fr or {}).get("summary") if isinstance(fr, Mapping) else None):
        e = str((d or {}).get("engine") or "").strip().lower() if isinstance(d, Mapping) else ""
        if e in names:
            return e
    e = str(getattr(parent, "mesh_engine", "") or "").strip().lower()
    return e if e in names else ""


def review_fields(parent_payload: Mapping, *, job_id: str, user_dispute: Mapping, brief: str) -> dict:
    """review_payload's fields, before the run contract builds them (dispatch_contract.build): the finished run's own
    payload with the dispute added and the review brief as amended."""
    fields = copy.deepcopy({k: v for k, v in dict(parent_payload or {}).items() if k != "schema_version"})
    fields["job_id"] = str(job_id)
    fields["user_dispute"] = copy.deepcopy(dict(user_dispute))
    fields["review_brief_txt"] = brief
    return fields


def _amended_brief(parent_session, mode: str, comment: str) -> str:
    base = (parent_session.review_brief_txt or "") if parent_session else ""
    if mode != "accept" or not (comment or "").strip():
        return base
    return (base + "\n\nUSER ACCEPTANCE (authoritative - the engineer who owns this "
            "study has inspected the mesh and stated what is acceptable for it):\n"
            + comment.strip()[:2000])


# ------------------------------------------------------------------------------------------- the wrappers ----
def delivered_engine_of(final_result: Any) -> str:
    """delivered_engine of a finished run whose final result is this (all it reads of a SimulationJob, which has no
    mesh_engine)."""
    from types import SimpleNamespace

    return delivered_engine(SimpleNamespace(final_result=final_result))


def amended_brief_of(review_brief_txt: str, mode: str, comment: str) -> str:
    """_amended_brief of the parent's intake (simulation._ParentIntake, whose review_brief_txt is always a str)."""
    from types import SimpleNamespace

    return _amended_brief(SimpleNamespace(review_brief_txt=review_brief_txt), mode, comment)


__all__ = ["amended_brief_of", "brief_line", "change_fields", "change_note_at", "delivered_engine_of", "review_fields"]
