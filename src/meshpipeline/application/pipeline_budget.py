# Responsibility: ONLY SILENCE ENDS A RUN. Own the run's one deadline and say when nothing moves in it any more.
# Owns: the deadline anchored when a worker takes the job, what moves it on, and the heartbeat's look (SilenceWatch).
# Boundaries: every sign of the job going on moves the deadline (a mesher's output, a call of Opus in flight, a machine
#   starting, the worker's own work); no part of the run is given less time because of it. What a silent run still gives
#   back is contracts/job_silence's.
from __future__ import annotations

import os
import time
from datetime import datetime
from typing import NamedTuple

import meshpipeline.settings.runtime as rtcfg

#: PROGRESS KEEPS A RUN GOING PAST ITS DEADLINE. A run that showed progress (a mesher's new output, a new
#: step, a call of Opus in flight: contracts/progress_clock) less than this long ago is not out of time: its deadline is
#: moved to this long after that progress. It is the longest quiet a mesher's step may have (engines/progress_watch.
#: FLOOR_S, 900 s) plus two heartbeats of slack, so the deadline never ends a run the stall watch would have let go on.
#: (dev-areen 25 Oct: a pass still meshing was cut at "the hard limit of 110 minutes" and its retry
#: got 1 minute - the clock, not the mesh, ended the job.)
PROGRESS_GRACE_S = 900 + 120

#: Deadlines moved on by progress in THIS process, by the deadline the run was anchored with. The
#: run's state carries the anchored value (seeded once, checkpointed), and every reader asks
#: through effective_deadline, so one extension reaches all of them. A worker runs one job at a time.
_EXTENDED: dict[float, float] = {}


def effective_deadline(deadline_epoch: float) -> float:
    """The run's deadline as progress has moved it (never earlier than the anchored one)."""
    d = float(deadline_epoch)
    return max(d, _EXTENDED.get(d, d))


def extend(deadline_epoch: float, to_epoch: float) -> float:
    """Move the run anchored at `deadline_epoch` on to `to_epoch` (never back). Returns the deadline now."""
    d = float(deadline_epoch)
    _EXTENDED[d] = max(effective_deadline(d), float(to_epoch))
    return _EXTENDED[d]


def progress_extension(*, now: float | None = None) -> float | None:
    """Where progress would move the deadline to: PROGRESS_GRACE_S after the last sign of progress
    this process saw; None when it saw none that recent (the deadline stands)."""
    from meshpipeline.contracts import progress_clock
    age = progress_clock.seconds_since()
    if age is None or age > PROGRESS_GRACE_S:
        return None
    return (time.time() if now is None else now) - age + PROGRESS_GRACE_S


def deadline_epoch_from_created_at(created_at: datetime | None) -> float:
    base = created_at.timestamp() if created_at is not None else time.time()
    return base + float(rtcfg.PIPELINE_TOTAL_TIMEOUT_SECONDS)


def remaining_seconds(deadline_epoch: float, *, now: float | None = None) -> float:
    return effective_deadline(deadline_epoch) - (time.time() if now is None else now)


def is_exhausted(deadline_epoch: float, *, now: float | None = None) -> bool:
    return remaining_seconds(deadline_epoch, now=now) <= 0.0


class SilenceWatch:
    """The heartbeat's look at the running job: whether it is going on, and where its deadline is now."""

    def __init__(self, deadline_epoch: float, *, life=None) -> None:
        if life is None:
            from meshpipeline.sandbox.liveness import LivenessWatch
            life = LivenessWatch(os.getpid())
        self._deadline, self._life = float(deadline_epoch), life

    def look(self, *, now: float | None = None) -> float | None:
        """The epoch the deadline moves on to; None when it stands.

        The worker's own work counts (this process and what it started burning CPU or changing memory): the part being
        read, a check, pictures, files being written. Past its deadline and silent, the run is told to give back what
        it has, the innermost holder first (contracts/job_silence.end) - and giving it back is the run going on again.
        With nobody left to tell the deadline stands, and the lease is refused as before."""
        from meshpipeline.contracts import job_silence, progress_clock
        if self._life.poll() is not None:
            progress_clock.touch()
        to = progress_extension(now=now)
        if to is None and is_exhausted(self._deadline, now=now):
            quiet = progress_clock.seconds_since()
            if job_silence.end(PROGRESS_GRACE_S if quiet is None else quiet):
                progress_clock.touch()
                to = progress_extension(now=now)
        return to if to is not None and to > effective_deadline(self._deadline) else None


__all__ = ["PROGRESS_GRACE_S", "SilenceWatch", "deadline_epoch_from_created_at", "effective_deadline", "extend",
           "progress_extension", "remaining_seconds", "is_exhausted"]


# #
# THE START DECISION - may this run begin at all?
# Extracted from application/pipeline_run._run_async. The budget POLICY lives here; the durable
# refusal that follows an exhausted verdict lives in terminal_finalize, because persisting a
# terminal state is that authority's role and not this module's. `_run_async` routes between them.
# #

#: What the user is told when the whole logical budget was already spent before the run started.
#: Blameless and free of internals - the cause is our scheduling, not their geometry.
EXHAUSTED_MESSAGE = "The job ran out of its total time budget before it could run."


class StartDecision(NamedTuple):

    exhausted: bool
    deadline_epoch: float
    reason: str = ""


def anchor_deadline(ownership, job_created_at) -> float:
    if ownership is not None and getattr(ownership, "pipeline_deadline_at", None) is not None:
        return ownership.pipeline_deadline_at.timestamp()
    return deadline_epoch_from_created_at(job_created_at)


def decide_start(ownership, job_created_at, *, now: float | None = None) -> StartDecision:
    deadline = anchor_deadline(ownership, job_created_at)
    if is_exhausted(deadline, now=now):
        return StartDecision(True, deadline, "pipeline_timed_out")
    return StartDecision(False, deadline)
