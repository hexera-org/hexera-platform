# Responsibility: The worker's side of "stop reading this part": a remote command each geometry worker answers by ending the
#   session's tasks it has at work - the pool process, and every program that process started.
# Boundaries: the geometry workers only (by name: deploy/gcp/worker/startup.sh `geometry@`), and only tasks of that session. A task
#   still in the queue is not touched here: it reads the mark and ends (application/reading_stop.stopped).
"""STOP READING A PART.

It is the worker's MAIN process that stops the task, never the task itself: a CAD kernel call can hold a process for minutes
without letting a thread of its own run. The programs a reading starts are often in groups of their own (sandbox/safe_exec), so
they are listed before the task's process is ended, and ended after it."""
from __future__ import annotations

import contextlib
import logging
import os
import signal

from celery.worker import state as worker_state
from celery.worker.control import control_command

from meshpipeline.adapters.pipeline_execution.celery_app import celery_app

logger = logging.getLogger(__name__)

NAME = "stop_reading"
WORKERS = "geometry@*"
#: how long the request waits for the workers' answers
ANSWER_S = 2.0


@control_command(name=NAME, args=[("session_id", str)], signature="<session_id>")
def stop_reading_here(state, session_id: str, **_):
    from meshpipeline.sandbox.liveness import descendants
    ended = []
    for req in list(worker_state.active_requests):
        if str((req.kwargs or {}).get("session_id") or "") != str(session_id):
            continue
        pid = req.worker_pid
        below = descendants(pid) if pid else []
        req.terminate(state.consumer.pool, signal="KILL")
        for p in below:
            with contextlib.suppress(OSError):
                os.kill(p, signal.SIGKILL)
        ended.append(req.id)
    if ended:
        logger.info("stop reading: ended %s - session=%s", ", ".join(ended), session_id)
    return {"ended": ended}


def stop_reading(session_id: str) -> int:
    """Ask every geometry worker; the number of tasks they ended."""
    got = celery_app.control.broadcast(NAME, arguments={"session_id": str(session_id)}, reply=True, timeout=ANSWER_S,
                                       pattern=WORKERS, matcher="glob") or []
    return sum(len((r or {}).get("ended") or []) for node in got for r in node.values() if isinstance(r, dict))
