# Responsibility: WHAT A SEND-BACK SAYS (split out of api/v1/simulation.py, text unchanged): the words and facts Opus
#   reads for a send-back on a finished run (_send_back_words) and when the run began as the person saw it (_run_start).
# Owns: _send_back_words, _run_start, and the data wrappers send_back_told, send_back_lost_told,
#   send_back_marks_told and last_run_minutes.
# Boundaries: pure - no store, no session, no clock; it reads only what it is given. api/v1/simulation imports these
#   names back, so every caller keeps its address.
"""What a send-back on a finished run says to Opus (see api/v1/simulation._to_opus)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any


def _run_start(parent):
    """VER-mark14: when the delivered run began as the person saw it - sent (created), not when a worker picked it up -
    so "the last one took N min" is the time they waited (a run of 13 min 44 s was said as 10 min)."""
    return getattr(parent, "created_at", None) or getattr(parent, "started_at", None)


def _send_back_words(comment: str, flags: list[dict], marks, *, mode: str, of_job: str, marks_lost: bool,
                     pressed: bool = False) -> tuple[str, str]:
    """What Opus reads for a send-back, as (the person's words as typed, the facts told with them). THE WORDS ARE ONLY
    WHAT THEY TYPED (lead decision 1, wave 13): the comment alone - "" when nothing was typed, or when a card's press
    sent it (the card's held text is not words of theirs). Everything code writes - where it was sent from, "(no words,
    only the marks)", a line per mark (the faces it ties and what they put on it: its own words, its button, a size
    typed beside it, as sent) - is the turn's fact slot (engineer_chat.ask `told`), never the user's words. Facts only:
    nothing here reads what they mean - that is Opus's to read."""
    from meshpipeline.cad.face_map import plain_label

    n = len(flags)
    if mode == "accept":
        head = (f"[Sent on the delivered mesh (run {of_job}) from its box \"Is this mesh good enough for your study?\" "
                "(shown when the mesh was held back): they say why it is good enough for them. Their words:]")
    else:
        head = (f"[Sent back on the delivered mesh (run {of_job})"
                + (f", with {n} mark{'' if n == 1 else 's'} on it" if n else "") + ". Their words:]")
    if pressed:
        head = ("[They pressed Proceed on a change card put up for this part before you had it; it starts nothing "
                "by itself. What the card held follows.]\n" + head)
    typed = "" if pressed else str(comment or "").strip()
    if not typed:
        # (a press's held text, or no words: told as what was sent, never as typed)
        lines = [head, str(comment or "").strip() or "(no words, only the marks)"]
    else:
        lines = [head.replace(" Their words:]", " Their words are this turn's message; the marks follow.]")]
    for i, f in enumerate(flags, 1):
        m = marks[i - 1] if i - 1 < len(marks) else None
        if m is not None and m.tied:
            where = "on " + ", ".join(plain_label(str(x.get("label") or x.get("id"))) for x in m.faces[:4])
        elif marks_lost:
            where = "not tied to a face (the upload's face list is no longer kept)"
        else:
            where = "on no face of the part (off it, or on a cut through it)"
        put = [f'their words there: "{" ".join(str(f.get("note")).split())}"'] if f.get("note") else []
        put += [f"button: {f['ask']}"] if f.get("ask") else []
        put += [f"size typed: {f['size_mm']:g} mm"] if f.get("size_mm") else []
        lines.append(f"Mark {i} {where}" + (f"; {'; '.join(put)}" if put else ""))
    return typed, "\n".join(lines)


#: the epoch last_run_minutes counts a run's times from
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def send_back_told(comment: str, mode: str, of_job: str, pressed: bool = False) -> tuple[str, str]:
    """_send_back_words of a send-back with no mark: (the person's words as typed, the facts told with them). Marks are
    tied to the upload's faces first, from the face map in the store (api/v1/simulation._tied_marks)."""
    return _send_back_words(comment, [], [], mode=mode, of_job=of_job, marks_lost=False, pressed=pressed)


def send_back_lost_told(comment: str, flags: Any, mode: str, of_job: str, pressed: bool = False) -> tuple[str, str]:
    """_send_back_words of a send-back with marks when the upload's face list is no longer kept (api/v1/simulation
    ._tied_marks finds no face map: no mark is tied and the list is gone): (the person's words as typed, the facts told
    with them). Each mark is said untied, with what was put on it."""
    return _send_back_words(comment, flags, [], mode=mode, of_job=of_job, marks_lost=True, pressed=pressed)


def send_back_marks_told(comment: str, flags: Any, faces: Any, mode: str, of_job: str, pressed: bool = False) -> tuple[str, str]:
    """_send_back_words of a send-back whose marks the session's face map tied (api/v1/simulation._tied_marks): `faces`
    holds each mark's faces ({id, label, ...}; [] for a mark on no face of the part): (the words as typed, the facts)."""
    from meshpipeline.application.change_request import MarkFaces

    marks = [MarkFaces(i, tuple(f)) for i, f in enumerate(faces, 1)]
    return _send_back_words(comment, flags, marks, mode=mode, of_job=of_job, marks_lost=False, pressed=pressed)


def last_run_minutes(created_us: int | None, started_us: int | None, ended_us: int | None) -> int | None:
    """DisputeOut.last_run_minutes: change_request.minutes_of(_run_start(parent), parent.ended_at) of a run whose
    created_at, started_at and ended_at are given in microseconds since the epoch (None: the column is empty)."""
    from meshpipeline.application.change_request import minutes_of

    def at(us):
        return None if us is None else _EPOCH + timedelta(microseconds=us)

    parent = SimpleNamespace(created_at=at(created_us), started_at=at(started_us), ended_at=at(ended_us))
    return minutes_of(_run_start(parent), parent.ended_at)


__all__ = ["last_run_minutes", "send_back_lost_told", "send_back_marks_told", "send_back_told"]
