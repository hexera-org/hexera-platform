# Responsibility: A CASE PLANNED WHILE OPUS STARTS THE BUILD (RUN-22; Areen, 22 Dec: 35 s from Proceed to the mesher, 16 of
#   them the case's plan on the small worker, begun only once Opus had made its calls): begun when the run has taken the
#   card, on a thread, and used by the build when it is the plan of exactly what is built.
# Boundaries: never begun before Proceed, so no card seen earlier is ever planned. The build compares everything the plan
#   read (its job, and the contents of its files: inputs) and plans again on any difference; this file plans nothing.
# Collaborates with: engineer/routes/hexcore.py (before, build), engineer/session.plan_ahead (which begins it).
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import shutil
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: contents already read, by file, size and time (a file written again is read again)
_READ: dict[tuple[str, int, int], str] = {}


def _content(f: Path) -> str:
    st = f.stat()
    key = (str(f), st.st_size, st.st_mtime_ns)
    if key not in _READ:
        with f.open("rb") as fh:
            _READ[key] = hashlib.file_digest(fh, "sha256").hexdigest()
    return _READ[key]


def inputs(files: Iterable[Path]) -> dict[str, str]:
    """What a plan reads from disk: each file's name and contents."""
    return {f"{f.parent.name}/{f.name}": _content(f) for f in sorted(files) if f.is_file()}


def as_written(job: dict[str, Any]) -> dict[str, Any]:
    """A job as its file holds it: what is changed in place afterwards is not changed in it."""
    return dict(json.loads(json.dumps(job, default=str)))


class Early:
    """One plan begun before its build."""

    def __init__(self, job: dict[str, Any], plan: Callable[[dict[str, Any]], Any]) -> None:
        self.job = as_written(job)
        self._stop = threading.Event()
        around = contextvars.copy_context()         # (the run's own watch and its job, as the build would have them)
        self._thread = threading.Thread(target=contextvars.copy_context().run, args=(self._run, lambda: plan(self.job), around),
                                        name="plan-early", daemon=True)
        self._thread.start()

    def _run(self, plan: Callable[[], Any], around: contextvars.Context) -> None:
        from meshpipeline.contracts import mesh_execution as ME
        from meshpipeline.contracts.execution_guard import JobGivenUp

        def over() -> str | None:
            return "another plan is wanted" if self._stop.is_set() else around.run(ME.abandonment_reason)
        try:
            with ME.abandonment_watch(over):
                plan()
        except JobGivenUp:
            pass
        except Exception:      # noqa: BLE001 - the build plans it itself and says what is wrong
            logger.warning("a case planned early was not planned", exc_info=True)

    def settle(self, job: dict[str, Any]) -> None:
        """Before `job` is planned or built: waited for when it is this one's, else stopped."""
        job = as_written(job)
        if job != self.job:
            was, now = self.job.get("inputs") or {}, job.get("inputs") or {}
            logger.warning("the case is planned again: changed since it was planned early: %s", ", ".join(
                [k for k in job if k != "inputs" and job[k] != self.job.get(k)]
                + sorted(f for f in {*was, *now} if was.get(f) != now.get(f))))
            self._stop.set()
        self._thread.join()

    def drop(self) -> None:
        """Another mesher builds: stopped, and its folder gone before that build writes there."""
        self._stop.set()
        self._thread.join()
        shutil.rmtree(self.job["out"], ignore_errors=True)


__all__ = ["Early", "as_written", "inputs"]
