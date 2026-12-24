# Responsibility: WHAT A RETRY OF THE PART CHECK RUNS, decided from what was read (api/v1/geometry.retry_check): the
#   check through its time box, the step a retry runs or the 409 that refuses it (retry_decision), and the words a
#   naming run again is handed (naming_purpose).
# Boundaries: pure (the clock read only where a caller gives none). Text moved out of api/v1/geometry.retry_check,
#   which imports these names back and raises the refusal as its 409; the reads (the session, the check, the naming's
#   marker, the worker's record, whether Opus owns the part) and every write stay there. rust/check-retry-rs ports
#   naming_purpose for the Rust app; retry_decision is asked of the geometry service (runtime/geometry_service.py)
#   until check-hold-rs exposes its time box (`time_boxed`, `retry_step`), which a port of its own would carry whole.
from __future__ import annotations

STILL_RUNNING = ("This geometry check is still running. It can be run again once it reports failed - "
                 "which it does by itself when its time is up.")


def retry_decision(stored, requested, progress, asked: str | None, now: float | None = None) -> dict:
    """The step a retry runs for the stored check (`stored`, never None: the route's 404 comes first), its naming's
    marker (`requested`) and the worker's record (`progress`), `asked` the step the body named (None when it named none):
    {"step": "scout" | "naming"}, or {"refused": the 409's detail}.

    ONLY A CHECK REPORTED FAILED IS RUN AGAIN, and only its own step: a scout or a naming still within its time is a
    worker still at work, and a second one would race it for the record; a ready check has nothing to run again. The
    time box is what turns a lost worker into a failed check, so a retry is never refused for good."""
    from meshpipeline.application import geometry_check as gc

    # (the route's own call when no clock is given: the clock read there, and a stand-in time_boxed taking no `now`)
    reported = (gc.time_boxed(stored, requested, progress=progress) if now is None
                else gc.time_boxed(stored, requested, now=now, progress=progress)) or stored
    step = gc.retry_step(reported) if reported.get("status") == gc.STATUS_FAILED else None
    if step is None:
        return {"refused": STILL_RUNNING if reported.get("status") in (gc.STATUS_PENDING, gc.STATUS_SCOUTED)
                else "This geometry check has nothing to run again"}
    if asked and asked != step:
        return {"refused": f"The step to run again on this check is the {step}, not the {asked}"}
    return {"step": step}


def naming_purpose(messages, requested, opus: bool) -> str:
    """The words a naming run again is handed. ON OPUS'S PART THE NAMING GETS NO WORDS (wave 4, decision 3): only the
    analysis Opus set (its line, which the naming reads the route from: geometry_check._opus_route_said) - the picture
    models read the geometry alone. Off it, the words the earlier naming was handed (`requested`, the naming's marker),
    else everything the user has said (geometry_hold.purpose_from)."""
    if opus:
        from meshpipeline.application.purpose_map import set_analysis_line
        return set_analysis_line(messages, opus=True)
    from meshpipeline.application import geometry_hold as gh
    return str((requested or {}).get("purpose_text") or gh.purpose_from(messages))


__all__ = ["naming_purpose"]
