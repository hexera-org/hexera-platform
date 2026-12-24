# Responsibility: Let a running job ask whether the worker it runs on is shutting down.
# Owns: the drain probe binding, the rule that an unanswerable question reads as "no", and by when the job must be given back.
# Boundaries: a question only; the runtime decides how the answer is known, the application what to do with it.
"""Is this worker going away?

A worker VM is deleted on purpose all the time: the autoscaler scales in, a fleet deploy rolls the
group onto a new template, an operator removes an instance from the console. Until this seam
existed nothing told the job running there. The VM went down in under a minute, the job's lease
stopped being renewed, and the stalled-job reaper failed it half an hour later as "worker lost" -
three of six runs on shared dev on 2026-09-29, all to autoscaler scale-in.

The runtime installs a probe in each worker process (runtime/celery_worker.py) that answers from
the worker's own shutdown signal; the pipeline run polls it while the graph runs and, on a yes,
hands its job back to the queue (application/worker_handoff.py). Anything that is not a celery
worker - the API, a one-shot `run_job`, a test - installs nothing, and the answer is always no.
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterable

import meshpipeline.settings.runtime as rtcfg

logger = logging.getLogger(__name__)

DrainProbe = Callable[[], bool]

_probe: DrainProbe | None = None
_marks: Callable[[], tuple[str, ...]] | None = None


def set_drain_probe(probe: DrainProbe | None, marks: Callable[[], tuple[str, ...]] | None = None) -> None:
    """`marks` names the files whose appearance means yes, for a process beside this one that can only look
    (application/lease_keeper)."""
    global _probe, _marks
    _probe, _marks = probe, marks


def release_in(marks: Iterable[str] | None = None) -> float:
    """Seconds left for the run's own stop before its job must be given back: half of what the machine gives this worker
    to stop (settings.runtime.WORKER_STOP_SECONDS), counted from the shutdown's mark. The other half is the hand-back's
    own - a few seconds, more on a machine that is still meshing."""
    told = []
    for mark in drain_marks() if marks is None else marks:
        try:
            told.append(os.path.getmtime(mark))
        except OSError:
            continue
    half = rtcfg.WORKER_STOP_SECONDS / 2
    return min(half, max(0.0, half - (time.time() - min(told)))) if told else half


def drain_marks() -> tuple[str, ...]:
    """Where a process beside this one can see that this worker is shutting down; () when it cannot be seen."""
    try:
        return _marks() if _marks is not None else ()
    except Exception as exc:  # noqa: BLE001 - the run's own look is still there
        logger.warning("the worker's drain mark could not be named (%s)", type(exc).__name__)
        return ()


def drain_requested() -> bool:
    """True once the worker this process belongs to has begun shutting down.

    Never raises. A probe that cannot answer reads as "not draining": the cost of a wrong no is
    the old behaviour (the reaper re-runs the job once its lease lapses), while a wrong yes would
    hand back a healthy run on a worker that is staying up."""
    if _probe is None:
        return False
    try:
        return bool(_probe())
    except Exception as exc:  # noqa: BLE001 - see the docstring: an unanswerable probe is a no
        logger.warning("worker drain probe failed (%s) - treating the worker as staying up",
                       type(exc).__name__)
        return False


__all__ = ["DrainProbe", "drain_marks", "drain_requested", "release_in", "set_drain_probe"]
