# Responsibility: OPUS CAN'T BE REACHED: a run waits for it and goes on by itself where it was (Areen, 22 Dec: no mesh is built
#   in Opus's place, and a run never ends because the service was away).
# Owns: which failed calls are worth waiting for (away), when a call nothing comes back for is one (QUIET_S), how long a pause
#   between two asks is (pauses), and the waiting itself
#   (Reach): it says so to the user, keeps the run's sign of life, looks for the user's word that they take a ready mesh, and
#   lets the job's mesh machine go when the wait is long.
# Boundaries: it asks nothing by itself and knows no tool, mesh or message: the session gives it the call to make. A stopped or
#   lost job ends the wait as it ends any other step (the task is cancelled); the next worker asks Opus again.
# Collaborates with: engineer/session.py (every call of a build's turn), contracts/progress_clock.py (a pause is no silence),
#   contracts/mesh_execution.py (the machine), contracts/model_routing.py (why a call failed).
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

from meshpipeline.contracts import live_reply, progress_clock
from meshpipeline.contracts.model_inference import ModelRoundResult, ProviderAttemptInfo
from meshpipeline.contracts.model_routing import FailureCategory

logger = logging.getLogger(__name__)

#: the first pauses (s) between two asks, past the route's own tries inside one ask; then each is twice the last
AGAIN_S = (5.0, 20.0, 60.0)
#: ... up to this: the most a run goes on waiting after Opus answers again
LONGEST_PAUSE_S = 300.0
#: a call the service has sent nothing back for in this time is given up and is Opus out of reach (dev box, 22 Dec: a service that
#: held its requests open for 15 minutes read as "still thinking", and the user was told nothing). Opus's first word takes
#: seconds, however long it thinks after it. Twice as long for each such call in a row, so one that is only slow gets its answer
QUIET_S = 60.0
#: ... and once the user has ended the wait: one request more, with none of the route's own tries after it
LEAVING_S = 20.0
#: how often a pause looks whether the user takes a ready mesh or stopped the turn
LOOK_S = 3.0
#: how long the job's mesh machine stays up for a run that waits: as long as one made ready waits for its conversation
#: (adapters/mesh_execution/gce_vm.WARM_IDLE_S). The next build starts another, in the minutes this one was kept for
MACHINE_KEPT_S = 600.0
#: failures the same request meets again however long it waits: the request is at fault, not the way to Opus. Every other one
#: (down, busy, slow, a limit or a balance used up, a key that is refused) can be over the next time it is asked
THE_REQUEST = frozenset({FailureCategory.INVALID_REQUEST, FailureCategory.TOOL_SCHEMA, FailureCategory.POLICY_REJECTION,
                         FailureCategory.APPLICATION_DEFECT, FailureCategory.INVALID_OUTPUT, FailureCategory.QUALITY_FAILED})
#: ... of these, the ones where what we sent was wrong. Sent again as it was it is refused again, and it is told as our fault
OURS = frozenset({FailureCategory.INVALID_REQUEST, FailureCategory.TOOL_SCHEMA, FailureCategory.APPLICATION_DEFECT})

#: the marker of a call given up because nothing came back for it
SILENT = "the service sent nothing back"

WAITING = "Opus can't be reached right now. Nothing is lost: the run waits and goes on by itself when Opus answers."
WAITING_READY = ("Opus can't be reached right now. Nothing is lost: the run waits and goes on by itself when Opus answers. "
                 "One mesh of this run is ready: press Stop and you get it as it is.")
#: a sign of life at each pause: no step, and no word the page shows (it counts the time itself)
STILL = "Still waiting for Opus"
BACK = "Opus answers again. The run goes on where it was."


def away(reply: ModelRoundResult | None) -> bool:
    """Whether a failed call is Opus out of reach (asked again until it answers), not a request it will never take. None: the
    call raised something of ours."""
    if reply is None:
        return False
    why = str(getattr(reply.provider, "category", "") or "")
    if why:
        return why not in {c.value for c in THE_REQUEST}
    return "non_transient" not in str(reply.failure_marker)      # (a reply that carries no category: its marker says it)


def ours(reply: ModelRoundResult | None) -> bool:
    """Whether a call failed because what we sent was wrong."""
    return reply is not None and str(getattr(reply.provider, "category", "") or "") in {c.value for c in OURS}


def pauses() -> Iterator[float]:
    yield from AGAIN_S
    pause = AGAIN_S[-1]
    while True:
        pause = min(LONGEST_PAUSE_S, 2.0 * pause)
        yield pause


class Reach:
    """The way to Opus of one session. `left`: whether the user has ended the wait (they take a ready mesh, or stopped it);
    `line`: the run box's line; `said`: a line in the chat, and whether it still waits; `keep`: stores the run's record as it
    stands; `ready`: whether a mesh of this run is ready; `job`: whose mesh machine a long wait lets go."""

    def __init__(self, *, left: Callable[[], bool], line: Callable[[str], Awaitable[None]],
                 said: Callable[[str, bool], Awaitable[None]], keep: Callable[[], None], ready: Callable[[], bool], job: Callable[[], str],
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        self.left, self.line, self.said, self.keep, self.ready, self.job = left, line, said, keep, ready, job
        self.clock, self.sleep = clock, sleep
        self.over = False               #: the user ended the wait while Opus was away: nothing more is waited for
        self.refused = False            #: the last call that was given up on was refused, not out of reach
        self.ours = False               #: ... because the request we wrote was wrong (OURS)
        self.waits: list[dict[str, float]] = []        #: every wait of this session: {from, seconds}, for the record
        self._since: float | None = None
        self._told = self._let_go = False
        self._next: Iterator[float] = iter(())

    async def ask(self, once: Callable[[], Awaitable[ModelRoundResult | None]], *, wait: bool = True,
                  lighter: Callable[[int], bool | None] | None = None) -> ModelRoundResult | None:
        """`once` until it answers. None when the request itself was refused each time (`lighter`: changes it after each, told
        how many were refused; False: nothing is left to change. A request that was wrong is not sent again unchanged), when
        the user ended the wait (`over`), or, not to `wait` for ever, past the first pauses."""
        again = iter(AGAIN_S)
        refused = silent = 0
        while True:
            began = self.clock()
            reply = await self.answer(once, LEAVING_S if self.over else min(LONGEST_PAUSE_S, QUIET_S * 2.0 ** silent) if wait else QUIET_S,
                                      tries=1 if self.over else 0)
            silent = silent + 1 if reply is not None and not reply.ok and reply.failure_marker == SILENT else 0
            if reply is not None and reply.ok:
                await self._back()
                return reply
            if self.over:
                return None
            if away(reply) and wait:
                if not await self._wait(began, silent=bool(silent)):
                    return None
                continue
            self.refused, self.ours, changed = not away(reply), ours(reply), None
            if self.refused:
                refused += 1
                if lighter is not None:
                    changed = lighter(refused)
                if self.ours and (lighter is None or changed is False):
                    return None
            # (a request that did change is worth sending once more, past the pauses too: its changes come to an end)
            pause = next(again, AGAIN_S[-1] if self.ours and changed else None)
            if pause is None:
                return None
            with progress_clock.waiting(pause + LOOK_S):
                await self.sleep(pause)

    async def answer(self, once: Callable[[], Awaitable[ModelRoundResult | None]], quiet_s: float, *, tries: int = 0
                     ) -> ModelRoundResult | None:
        """`once`, given up when a request of it has stood for `quiet_s` with nothing at all sent back, or, with `tries`, when
        that many failed. One that has begun to answer is left alone: it has the route's own limit."""
        with live_reply.listening() as sign:
            call = asyncio.ensure_future(once())
        sent, since = 0, self.clock()
        try:
            while not call.done():
                look = asyncio.ensure_future(self.sleep(LOOK_S))
                try:
                    await asyncio.wait({call, look}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    look.cancel()
                if tries and sign.sent > tries and not call.done():
                    return ModelRoundResult(failure_marker="the request failed", provider=ProviderAttemptInfo(
                        category=FailureCategory.SERVICE_UNAVAILABLE.value))
                if not sign.open or sign.sent != sent:
                    sent, since = sign.sent, self.clock()
                elif not call.done() and self.clock() - since >= quiet_s:
                    logger.warning("Opus has sent nothing back for %.0f s: the call is given up - job_id=%s", quiet_s, self.job())
                    return ModelRoundResult(failure_marker=SILENT, provider=ProviderAttemptInfo(category=FailureCategory.TIMEOUT.value))
            return call.result()
        finally:
            if not call.done():
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)

    async def _wait(self, asked: float, *, silent: bool = False) -> bool:
        """One pause. False when the user ended the wait in it. `asked`: when the call that failed was made: the wait began
        there (its own tries can take most of a minute). `silent`: nothing came back for it, and that time is part of this pause."""
        now = self.clock()
        first = self._since is None
        if self._since is None:
            self._since, self._next = asked, pauses()
            self.waits.append({"from": round(time.time() - (now - self._since), 1), "seconds": 0.0})
            self.keep()
        if not self._told and (not first or now - asked >= AGAIN_S[0]):            # (a gap of a few seconds is not worth a word)
            self._told = True
            logger.warning("Opus is not reached: the run waits - job_id=%s", self.job())
            await self.said(WAITING_READY if self.ready() else WAITING, True)
        elif self._told:
            await self.line(STILL)
        so_far = now - self._since
        if so_far >= MACHINE_KEPT_S and not self._let_go and self.job():
            self._let_go = True
            from meshpipeline.contracts.mesh_execution import release_job_machines
            logger.warning("Opus is away for %.0f s: the job's mesh machine is let go - job_id=%s", so_far, self.job())
            await asyncio.to_thread(release_job_machines, self.job())
        pause = max(LOOK_S, next(self._next) - (now - asked if silent else 0.0))
        ends = now + pause
        with progress_clock.waiting(pause + 2 * LOOK_S):
            while True:
                await self.sleep(max(0.0, min(LOOK_S, ends - self.clock())))
                if await asyncio.to_thread(self._left):
                    self.over = True
                    return False
                if self.clock() >= ends:
                    break
        self.waits[-1]["seconds"] = round(self.clock() - self._since, 1)
        return True

    def _left(self) -> bool:
        try:
            return bool(self.left())
        except Exception:      # noqa: BLE001 - looked at again in a few seconds
            logger.warning("whether the user ended the wait was not read", exc_info=True)
            return False

    async def _back(self) -> None:
        if self._since is None:
            return
        logger.warning("Opus answers again after %.0f s - job_id=%s", self.clock() - self._since, self.job())
        self.waits[-1]["seconds"] = round(self.clock() - self._since, 1)
        told, self._since, self._told, self._let_go = self._told, None, False, False
        if told:
            await self.said(BACK, False)


__all__ = ["AGAIN_S", "BACK", "LONGEST_PAUSE_S", "LOOK_S", "MACHINE_KEPT_S", "OURS", "QUIET_S", "Reach", "SILENT", "STILL", "THE_REQUEST", "WAITING", "WAITING_READY",
           "away", "ours", "pauses"]
