# Responsibility: THE PART CHECK AS IT SHOULD BE REPORTED NOW, AND WHAT A CHAT TURN DOES ABOUT IT, decided from what was
#   read: the check through its time box (time_boxed, with the limits a step runs under and the preview it keeps), the
#   step a retry runs and the one that runs again by itself (retry_step, rerun_due), the chat's hold on the check
#   (hold_decision), and the part check's bookkeeping on a part Opus owns before the plan step composed from them
#   (hold_now, bookkeeping_due: agents/intake/message._part_check_bookkeeping's steps before it reads the route).
# Boundaries: pure (the clock read only where a caller gives none). Text moved unchanged out of
#   application/geometry_check.py and application/geometry_hold.py, which import these names back; the reads (the
#   check, the naming's marker, the worker's record, the confirmation) and every write stay there. rust/check-hold-rs
#   ports hold_now and bookkeeping_due for the Rust app, which reads the same objects and hands every turn whose
#   bookkeeping writes to Python.
from __future__ import annotations

import json
import time

from meshpipeline.application.reading_stop_rules import (
    PREVIEW_KEPT,
    RETRY_NAMING,
    RETRY_SCOUT,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_READY,
    STATUS_SCOUTED,
    is_preview,
    naming_pending,
)

#: THE WORKER'S LIMITS for the two steps, in seconds, FOR A SMALL FILE. Past the soft one the task
#: is told to stop and stores what it has itself; past the hard one it is killed and stores
#: nothing - and a worker whose VM is deleted mid-task stores nothing either.
#: NO GUESSED CLOCK BLOCKS A CLEAN FILE (jubilee_frame, a 46 MB printer frame of 145 solids, was
#: failed at 22 min by these numbers while the worker was still working on it): the limits a check
#: runs under grow with the file (`step_limits`), are passed to the task when it is queued and
#: written on the pending marker, so the time box the API reads the check through (`time_boxed`)
#: holds the check to its own numbers - and while the worker's heartbeat is fresh a check is never
#: called stuck at all. These numbers are only the backstop for a call that never returns.
SCOUT_SOFT_LIMIT_S, SCOUT_HARD_LIMIT_S = 900, 1200
NAMING_SOFT_LIMIT_S, NAMING_HARD_LIMIT_S = 600, 900
#: What each megabyte of upload adds to a step's limits (reading, tessellating and measuring a
#: STEP grow with its size: about 1 s/MB to read, minutes for an assembly of hundreds of solids).
SCOUT_S_PER_MB, NAMING_S_PER_MB = 60.0, 30.0
#: The backstop's ceiling, whatever the size: a step past it is a call that will never return.
LIMIT_CEILING_S = 6 * 3600
#: How long past its hard limit a step is still believed to be running: queue time on a busy
#: fleet, and clock skew between the API and the worker.
STALE_MARGIN_S = 120.0


def step_limits(step: str, size_bytes: float | int | None) -> tuple[int, int]:
    """(soft, hard) seconds for a scout or naming step on a file this big: the small-file limits
    plus `*_S_PER_MB` for every megabyte, hard a fixed margin past soft, under LIMIT_CEILING_S. A
    file whose size is unknown gets the small-file limits."""
    if step == RETRY_NAMING:
        soft0, hard0, per_mb = NAMING_SOFT_LIMIT_S, NAMING_HARD_LIMIT_S, NAMING_S_PER_MB
    else:
        soft0, hard0, per_mb = SCOUT_SOFT_LIMIT_S, SCOUT_HARD_LIMIT_S, SCOUT_S_PER_MB
    try:
        mb = max(0.0, float(size_bytes or 0) / 1e6)
    except (TypeError, ValueError):
        mb = 0.0
    extra = per_mb * mb
    soft = int(min(soft0 + extra, LIMIT_CEILING_S - (hard0 - soft0)))
    return soft, soft + (hard0 - soft0)


def limits_of(stored: dict | None, step: str = "scout") -> tuple[float, float]:
    """The (soft, hard) limits a stored check runs under: the ones written on its marker when it
    was queued, else the small-file limits (a marker written before the limits grew with the file)."""
    s = stored or {}
    soft0, hard0 = step_limits(step, None)
    prefix = "naming_" if step == RETRY_NAMING else ""
    try:
        soft = float(s.get(f"{prefix}soft_limit_s") or soft0)
        hard = float(s.get(f"{prefix}hard_limit_s") or hard0)
    except (TypeError, ValueError):
        soft, hard = float(soft0), float(hard0)
    return soft, hard


#: The plain reasons a time-boxed check reports, and the step a retry runs again.
SCOUT_TOO_LONG = "the drawing took too long"
NAMING_TOO_LONG = "the naming step did not answer"
#: ...and when the worker stopped beating mid-step (killed, or its VM went away).
SCOUT_STOPPED = "the worker drawing your part stopped"
NAMING_STOPPED = "the worker naming your part stopped"


def jsonable(value):
    """The payload with every numpy scalar and array turned into the plain Python it stands for.
    The mesh scout measures with numpy, and one stray numpy bool in a face record made the store
    refuse the whole check - and because the status write failed too, the stage waited forever."""
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - numpy is a hard dependency of the scout
        np = None
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if np is not None:
        if isinstance(value, np.bool_):
            return bool(value)
        if isinstance(value, np.integer):
            return int(value)
        if isinstance(value, np.floating):
            return float(value)
        if isinstance(value, np.ndarray):
            return jsonable(value.tolist())
    return value


def time_boxed(stored: dict | None, requested: dict | None, now: float | None = None,
               progress: dict | None = None) -> dict | None:
    """THE CHECK AS IT SHOULD BE REPORTED NOW. A scout still `pending` whose worker has stopped
    beating (geometry_progress: the worker's heartbeat) was killed, or lost its VM: nothing will
    ever write its result, so it is reported `failed` with a plain reason and the step a retry
    runs. A `scouted` check whose naming's worker stopped the same way is reported failed too,
    with the scout's proposal and skin still on it so the user can fill the names in by hand.

    PROGRESS, NOT A CLOCK: while the worker's heartbeat is fresh the check is working, however
    long a big file takes - its own limits (written on its marker, sized to the file) end it if a
    call never returns, and the beat stops then. Without a heartbeat (no worker has picked it up,
    or a worker from before the heartbeat) the check is held to its own hard limit plus the margin.
    Pure, and the one rule every reader applies; it stores nothing, so a worker that was merely
    slow still lands its result and the next read serves it."""
    from meshpipeline.application import geometry_progress as gp

    if stored is None:
        return None
    at = time.time() if now is None else now
    status = stored.get("status")
    rec = progress if isinstance(progress, dict) else {}
    if status == STATUS_PENDING:
        since = float(stored.get("written_at") or 0.0)
        scout = rec.get("scout") if isinstance(rec.get("scout"), dict) else None
        beating = gp.beating(scout, at, marker=since) if scout is not None else None
        if beating is False:
            return {**stored, "status": STATUS_FAILED, "reason": SCOUT_STOPPED, "named": False,
                    "step": RETRY_SCOUT, "retry": RETRY_SCOUT}
        if beating is None and at - since > limits_of(stored)[1] + STALE_MARGIN_S:
            return {**stored, "status": STATUS_FAILED, "reason": SCOUT_TOO_LONG, "named": False,
                    "step": RETRY_SCOUT, "retry": RETRY_SCOUT, "timed_out": True}
    elif status == STATUS_SCOUTED and is_preview(stored):
        # A PREVIEW WHOSE SCOUT STOPPED (killed past its limit, or its VM went away) is the
        # check's result: the quick drawing stands, said so, and the user goes on with it
        scout = rec.get("scout") if isinstance(rec.get("scout"), dict) else None
        beating = gp.beating(scout, at) if scout is not None else None
        since = float(stored.get("written_at") or 0.0)
        if beating is False:
            return kept_preview(stored, SCOUT_STOPPED)
        if beating is None and at - since > limits_of(stored)[1] + STALE_MARGIN_S:
            return kept_preview(stored, SCOUT_TOO_LONG)
    elif status == STATUS_SCOUTED and naming_pending(requested):
        asked = float((requested or {}).get("requested_at") or 0.0)
        naming = rec.get("naming") if isinstance(rec.get("naming"), dict) else None
        if naming is not None and float(naming.get("picked_at") or 0.0) < asked - 30.0:
            naming = None                                 # an earlier naming's record
        beating = gp.beating(naming, at) if naming is not None else None
        if beating is False:
            return {**stored, "status": STATUS_FAILED, "reason": NAMING_STOPPED, "named": False,
                    "step": RETRY_NAMING, "retry": RETRY_NAMING}
        if beating is None and at - asked > limits_of(requested, RETRY_NAMING)[1] + STALE_MARGIN_S:
            return {**stored, "status": STATUS_FAILED, "reason": NAMING_TOO_LONG, "named": False,
                    "step": RETRY_NAMING, "retry": RETRY_NAMING, "timed_out": True}
    elif status == STATUS_READY and isinstance(stored.get("facts"), dict):
        # TIME-11: AN FEA SIZING THAT WILL NEVER END (its clock past, its worker gone) is served as not sized, so the
        # stage and the chat stop waiting; the run sizes it itself, as the stage's line promises
        from meshpipeline.application.fea_check import sizing_now
        naming = rec.get("naming") if isinstance(rec.get("naming"), dict) else None
        facts = sizing_now(stored["facts"], naming, at)
        if facts is not stored["facts"]:
            return {**stored, "facts": facts}
    return stored


def retry_step(reported: dict | None) -> str | None:
    """Which step a retry runs for a check as reported: the scout for one that never measured the
    part, the naming for one that did; None when there is nothing to run again."""
    if not reported:
        return None
    status = reported.get("status")
    if status == STATUS_PENDING:
        return RETRY_SCOUT
    if status == STATUS_SCOUTED:
        return RETRY_NAMING
    if status == STATUS_FAILED:
        if reported.get("retry") in (RETRY_SCOUT, RETRY_NAMING):
            return str(reported["retry"])
        return RETRY_NAMING if reported.get("step") == RETRY_NAMING or reported.get("facts") else RETRY_SCOUT
    return None


#: A STEP WHOSE WORKER WENT AWAY - its VM deleted under it, its container killed - is a passing failure, not the
#: part's: it runs again by itself, ONCE, and the stage says "still checking" meanwhile (dev-areen 2026-12-01: a
#: tail plane's naming died with a retiring VM and the user was handed a failed check). A second stop is told,
#: with Check again (application/geometry_hold.CHECK_FAILED_LINE).
LOST_WORKER_REASONS = (SCOUT_STOPPED, NAMING_STOPPED)


def rerun_due(reported: dict | None, stored: dict | None) -> str | None:
    """The step to run again by itself for a check as reported (`time_boxed`), or None: only a step whose worker
    went away, and only once per check (`auto_rerun` on the stored record)."""
    if not reported or reported.get("status") != STATUS_FAILED:
        return None
    if reported.get("reason") not in LOST_WORKER_REASONS or (stored or {}).get("auto_rerun"):
        return None
    return retry_step(reported)


def kept_preview(record: dict, reason: str) -> dict:
    """A preview record as the check's standing result: the full reading did not come (`reason`),
    so the quick drawing is what the user confirms - said on the facts and the proposal, the clean
    check said to run again at the mesh. Pure: a copy, the record given is not touched."""
    out = json.loads(json.dumps(jsonable(record)))
    said = (f"The full check did not finish ({_plain(reason)}): the part is shown from its quick "
            "drawing and goes on with it - say in the chat if its size or unit is wrong. It is measured again when "
            "it is meshed.")
    for holder in (out.setdefault("facts", {}), out.setdefault("proposal", {})):
        notes = holder.setdefault("notes", [])
        if said not in notes:
            notes.append(said)
    validity = out["facts"].get("validity")
    if isinstance(validity, dict) and validity.get("kind") == "unchecked":
        validity["summary"] = "The clean check did not finish on this file; it runs again when the part is meshed."
    out.update(status=STATUS_SCOUTED, preview=PREVIEW_KEPT, preview_reason=str(reason)[:240])
    return out


def _plain(reason: str) -> str:
    text = str(reason or "").strip()
    head, sep, rest = text.partition(": ")
    if sep and " " not in head and head[:1].isupper():
        text = rest
    return text.rstrip(" .") or "it stopped"


#: How long after the naming was requested a message is still answered with the wait line when
#: nothing says a worker is at it. A naming that never comes (a broken store, a dead worker) must
#: not trap the conversation: past this the intake answers as it always did. While the worker's
#: heartbeat is fresh (a big file still being drawn or measured) the wait goes on: PROGRESS, NOT A
#: CLOCK - and the stage, open on the preview, is where the user goes on meanwhile.
WAIT_GRACE_S = 180.0


def hold_decision(stored: dict | None, requested: dict | None, confirmed: dict | None,
                  now: float | None = None, *, working: bool = False) -> str | None:
    """What this chat turn does about the geometry check: "queue" - the first answer, hand the
    words to the naming and hold; "wait" - the naming is already running, hold again; None -
    let the intake answer (no check, a finished or failed one, a confirmed one, or a naming that
    has taken too long). Pure, so the rule is testable without a store."""
    import time as _time

    if stored is None or confirmed is not None:
        return None
    if stored.get("status") == "failed" and _can_check_again(stored):
        # A CHECK THAT DID NOT FINISH IS SAID, with the way to run it again - never passed over into flow
        # questions with a guessed engine (dev-areen 2026-12-01, the tail plane)
        return "failed"
    if stored.get("status") not in ("pending", "scouted"):
        return None
    if requested is None:
        return "queue"
    if requested.get("withdrawn"):
        # the naming gave up waiting for the scout: asked again once the part is measured, and
        # never held again for a scout that is still not there
        return "queue" if stored.get("status") == "scouted" else None
    asked_at = float(requested.get("requested_at") or 0.0)
    if working or (now if now is not None else _time.time()) - asked_at <= WAIT_GRACE_S:
        return "wait"
    return None


#: A check that could not even be queued (no worker configured) says so itself and the intake asks instead.
_NOT_STARTED = "the geometry check could not be started"


def _can_check_again(reported: dict) -> bool:
    return retry_step(reported) is not None and not str(reported.get("reason") or "").startswith(_NOT_STARTED)


def hold_now(stored, requested, progress, confirmed: bool, now: float) -> str | None:
    """geometry_hold.hold_applies over what it reads, at the clock reading `now`: `stored` the check as stored
    (geometry_check.read_check), `requested` the naming's marker (naming_requested), `progress` the worker's record
    (geometry_progress.read_progress, or {}), `confirmed` whether the confirmation is stored. "queue", "wait",
    "failed" or None."""
    from meshpipeline.application import geometry_progress as gp

    working = any(gp.beating(progress.get(phase), now) is True for phase in ("scout", "naming"))
    return hold_decision(time_boxed(stored, requested, now=now, progress=progress), requested,
                         {} if confirmed else None, now, working=working)


def bookkeeping_due(stored, requested, progress, confirmed: bool, now: float) -> str:
    """What _part_check_bookkeeping does before it reads the route, over what hold_applies and rerun_due_now read:
    "" nothing (no check, a confirmed or finished one, a naming on its way, a failed check with no step to run again by
    itself), the step that runs again by itself ("scout" or "naming": its worker went away, once), or "queue": the
    naming is queued once the route is set and the unit allows it."""
    decision = hold_now(stored, requested, progress, confirmed, now)
    if not decision or decision == "wait":
        return ""
    if decision == "failed":
        return rerun_due(time_boxed(stored, requested, now=now, progress=progress), stored) or ""
    return "queue"


__all__ = ["bookkeeping_due", "hold_now"]
