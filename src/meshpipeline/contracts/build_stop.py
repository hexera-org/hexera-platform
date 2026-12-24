# Responsibility: STOP ONE BUILD WHILE ITS RUN GOES ON: the question every place that waits on a mesher asks between two looks
#   ("has the user taken a mesh that is ready?"), carried to it by a context variable as mesh_execution's abandonment watch is.
# Owns: the watch (watching), the question (asked), the reader that asks a store at most once per few seconds (Reader), and
#   the reason and exit code a build stopped this way ends with.
# Boundaries: it reads nothing for meaning and stops nothing itself: a local program is stopped by engineer/routes/base.
#   run_watched, a remote one by its executor (contracts/mesh_execution.abandonment_reason). It never ends the run.
# Collaborates with: engineer/session.py (opens the watch round a build), engineer/ready_mesh.py (what is asked for).
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

logger = logging.getLogger(__name__)

#: why the build ended, in the words every record of it carries
STOPPED_BY_USER = "stopped: the user took the mesh that was ready"
#: the exit code of a program stopped for it (no signal's number, as routes/base.STALLED)
STOPPED = -1010
#: how often a waiting build asks the store (a program is looked at every 2 s, a remote run every 10 s)
ASK_EVERY_S = 3.0

_watch: ContextVar[Callable[[], bool] | None] = ContextVar("build_stop_watch", default=None)


class BuildStopped(RuntimeError):
    """A program of a build was stopped, or not started, because the user took a mesh that is ready: this build ends as
    a failed one does, and the run goes on to deliver."""


@contextmanager
def watching(ask: Callable[[], bool] | None) -> Iterator[None]:
    """Inside this block (and the threads started from it with its context) `ask` says whether the build is to stop."""
    token = _watch.set(ask)
    try:
        yield
    finally:
        _watch.reset(token)


def asked() -> bool:
    """Whether the build running now is to stop. Never raises: a question that cannot be answered is a no, and the build
    goes on."""
    ask = _watch.get()
    if ask is None:
        return False
    try:
        return bool(ask())
    except Exception as exc:  # noqa: BLE001 - see the docstring
        logger.warning("whether the build is to stop could not be read (%s) - it goes on", type(exc).__name__)
        return False


class Reader:
    """`read` asked at most once every `every_s` (`now`: whenever it was asked last); once it says yes it stays yes. `last` is what
    it read then. `forget` takes back in the store what `read` found (take_back)."""

    def __init__(self, read: Callable[[], object], *, every_s: float = ASK_EVERY_S,
                 clock: Callable[[], float] = time.monotonic, forget: Callable[[], object] | None = None) -> None:
        self._read, self._every, self._clock, self._forget = read, float(every_s), clock, forget
        self._at: float | None = None
        self.last: object = None

    def __call__(self, now: bool = False) -> bool:
        at = self._clock()
        if not self.last and (now or self._at is None or at - self._at >= self._every):
            self._at = at
            self.last = self._read()
        return bool(self.last)

    def take_back(self) -> None:
        """The yes was answered and is over: gone from the store, so the next one is heard."""
        if self._forget is None:
            raise RuntimeError("this mark cannot be taken back")
        self._forget()
        self.last = self._at = None


__all__ = ["ASK_EVERY_S", "STOPPED", "STOPPED_BY_USER", "Reader", "asked", "watching"]
