# Responsibility: Declare the fence that stops long-running work once it no longer owns the run.
# Owns: the stale-worker exception and the owner-check seam every side effect is expected to pass first.
# Boundaries: it defines the check.
# Collaborates with: application/execution_fence.py and persistence/lease.py.
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from contextvars import ContextVar

from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts.build_stop import STOPPED_BY_USER, BuildStopped

#: Installed by application/execution_fence.execution_ownership for the life of a fenced run.
_CHECKER: ContextVar[Callable[[], Awaitable[bool]] | None] = ContextVar(
    "execution_owner_checker", default=None)


class StaleWorkerFenced(RuntimeError):

    def __init__(self, where: str, job_id: str = "", execution_generation: int = 0,
                 token_hash: str = "") -> None:
        # The token HASH is operator observability - it identifies which worker lost without ever
        # exposing the raw token, which never leaves the process that minted it. Passed in as a
        # string rather than derived here: contracts/ does not import the lease.
        detail = (f"stale worker fenced at {where}: job {job_id} is no longer owned by "
                  f"generation {execution_generation}")
        super().__init__(f"{detail} (token {token_hash})" if token_hash else detail)
        self.where = where
        self.job_id = str(job_id)
        self.execution_generation = execution_generation
        self.token_hash = token_hash


class JobGivenUp(BaseException):
    """The run was stopped because its job is KNOWN to be no longer this worker's: its owner cancelled it, or
    another worker has it. Never raised for a check that could not be made (StaleWorkerFenced is). Not a failure:
    the job's record is written by whoever ended it or runs it now. A BaseException, as a cancelled task's own is:
    a run is full of steps that carry on after an error (another try, a coarser mesh, a safety mesh), and none of
    them may carry on after this."""

    def __init__(self, where: str, why: str) -> None:
        super().__init__(f"{where}: {why}")
        self.where, self.why = where, why


def stopped(where: str, why: str) -> BaseException:
    """What a program stopped for `why` (mesh_execution.abandonment_reason) raises: BuildStopped when only its build
    ends (the user took a mesh that is ready), else JobGivenUp."""
    return BuildStopped(f"{where}: {why}") if STOPPED_BY_USER in why else JobGivenUp(where, why)


#: How long the question below may hold up what it is asked before. Unanswered means go on: the run's own watch
#: asks again, and the fence refuses whatever a lost run delivers.
GIVEN_UP_ASK_S = 5.0


async def assert_not_given_up(where: str) -> None:
    """Asked before anything new is started for a job - a model call, a build: raises JobGivenUp when the job was
    cancelled, handed on, or its worker is shutting down. Nothing is asked outside a job's run."""
    if not ME.watched():
        return
    try:
        why = await asyncio.wait_for(asyncio.to_thread(ME.job_given_up, fresh=True), GIVEN_UP_ASK_S)
    except TimeoutError:
        return
    if why:
        raise JobGivenUp(where, why)


@contextmanager
def owner_checker(check: Callable[[], Awaitable[bool]] | None):
    token = _CHECKER.set(check)
    try:
        yield
    finally:
        _CHECKER.reset(token)


async def still_owner() -> bool:
    check = _CHECKER.get()
    return True if check is None else await check()


async def assert_still_owner(where: str) -> None:
    if not await still_owner():
        raise StaleWorkerFenced(where)


__all__ = ["JobGivenUp", "StaleWorkerFenced", "assert_not_given_up", "assert_still_owner", "owner_checker", "still_owner",
           "stopped"]
