# Responsibility: The worker's side of "stop reading this part": a remote command the geometry and the chat's workers answer by
#   ending what they have at work on the session's part - the check's pool process, or the reading's own program - and every
#   program it started.
# Boundaries: those workers only (by name: deploy/gcp/worker/startup.sh `geometry@`, `talk@`), and only that session's part: a chat
#   turn is never ended here. A task still in the queue is not touched: it reads the mark and ends (application/reading_stop.stopped).
"""STOP READING A PART.

It is the worker's MAIN process that stops the task, never the task itself: a CAD kernel call can hold a process for minutes
without letting a thread of its own run. The programs a reading starts are often in groups of their own (sandbox/safe_exec), so
they are listed before the task's process is ended, and ended after it."""
from __future__ import annotations

import contextlib
import logging
import os
import signal

from meshpipeline.adapters.pipeline_execution.celery_app import (
    celery_app,
    requests_at_work,
    worker_command,
)

logger = logging.getLogger(__name__)

NAME = "stop_reading"
WORKERS = r"(geometry|talk)@"
#: how long the request waits for the workers' answers
ANSWER_S = 2.0


@worker_command(name=NAME, args=[("session_id", str)], signature="<session_id>")
def stop_reading_here(state, session_id: str, **_):
    from meshpipeline.application.engineer_part import end_reading
    from meshpipeline.sandbox.liveness import descendants
    ended = ["reading"] * end_reading(session_id)
    for req in requests_at_work():
        pid = req.worker_pid
        if str((req.kwargs or {}).get("session_id") or "") != str(session_id) or pid == os.getpid():
            continue                    # (this process: a thread of the chat's worker, whose reading was ended above)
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
    """Ask every worker that reads parts; the number of tasks they ended."""
    got = celery_app.control.broadcast(NAME, arguments={"session_id": str(session_id)}, reply=True, timeout=ANSWER_S,
                                       pattern=WORKERS, matcher="pcre") or []
    return sum(len((r or {}).get("ended") or []) for node in got for r in node.values() if isinstance(r, dict))
