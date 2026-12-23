# Responsibility: END A RUN THAT HAS GONE SILENT WITH WHAT IT HAS. Whoever holds something worth giving back waits on its
#   work through `unless_silent`; the job's heartbeat says when nothing has moved for too long (`end`).
# Owns: the wait, who is told (the innermost wait first, each once), and the exception it raises.
# Boundaries: it reads no clock and decides nothing: what counts as silence is application/pipeline_budget.SilenceWatch's.
# Collaborates with: agents/builder/agent.py (an attempt), engines/fea_engineer.py (Opus's turn: its best mesh),
#   application/post_gate_rescue.py (the whole graph: a mesh the checks passed).
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any, TypeVar

from meshpipeline.errors import FailureClass, SystemFailure

T = TypeVar("T")

#: How long stopped work gets to unwind before the wait goes on without it (a program stuck in a thread never does).
UNWIND_S = 15.0

#: The waits going on, innermost last. The heartbeat and the run share one event loop, one job to a worker.
_WAITING: list[asyncio.Future[float]] = []


def quiet_words(quiet_s: float) -> str:
    """How long nothing moved, as it is said to a person."""
    n = max(1, round(float(quiet_s) / 60.0))
    return f"nothing moved in it for {n} minute{'' if n == 1 else 's'}"


class JobSilent(SystemFailure):
    """Nothing moved in the run for `quiet_s`: the work waited on was stopped."""

    def __init__(self, quiet_s: float) -> None:
        self.quiet_s = float(quiet_s)
        super().__init__("pipeline", FailureClass.WENT_QUIET, f"nothing moved for {self.quiet_s:.0f} s")

    def __reduce__(self):
        return (type(self), (self.quiet_s,))

    @property
    def said(self) -> str:
        """Why the run ended, as one plain sentence."""
        return f"This run was ended because {quiet_words(self.quiet_s)}."


def end(quiet_s: float) -> bool:
    """Tell the innermost wait that the job has been silent for `quiet_s`. False when nobody is left to tell: the job
    then has nothing more to give back. Each wait is told once, so giving back that hangs too reaches the next one."""
    while _WAITING:
        told = _WAITING.pop()
        if not told.done():
            told.set_result(float(quiet_s))
            return True
    return False


async def unless_silent(work: Awaitable[T], *, unwind_s: float = UNWIND_S) -> T:
    """`work`'s own result - unless the job goes silent first: then the work is stopped and JobSilent raised, so the
    caller gives back what it holds."""
    task: asyncio.Future[T] = asyncio.ensure_future(work)
    told: asyncio.Future[float] = asyncio.get_running_loop().create_future()
    _WAITING.append(told)
    try:
        both: set[asyncio.Future[Any]] = {task, told}
        await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        # (the run is stopped from outside: its work unwinds before the cancel goes on, as if it were awaited itself)
        task.cancel()
        await asyncio.wait({task}, timeout=unwind_s)
        if task.done() and not task.cancelled():
            task.exception()
        raise
    finally:
        if told in _WAITING:
            _WAITING.remove(told)
    if task.done():
        return task.result()
    task.cancel()
    await asyncio.wait({task}, timeout=unwind_s)
    if task.done() and not task.cancelled():
        task.exception()          # retrieved, so an unwinding error is not reported as unhandled
    raise JobSilent(told.result())


__all__ = ["UNWIND_S", "JobSilent", "end", "quiet_words", "unless_silent"]
