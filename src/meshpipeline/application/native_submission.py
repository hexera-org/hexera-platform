# Responsibility: Let at most one worker submit a native mesh run, and say honestly what became of it.
# Owns: the ownership precondition, the claim decision, and the disposition recorded for its outcome.
# Boundaries: it decides and records; the provider call itself belongs to the executor it wraps.
# Collaborates with: execution_fence.py for the ownership a claim needs, and native_submission_repository.py to hold it.
from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from meshpipeline.contracts.mesh_execution import (
    CANCELLED_BY_OWNER,
    HANDED_ON,
    NATIVE_PASS_FACT,
    RC_INFRASTRUCTURE,
    abandonment_watch,
    vm_hold,
)
from meshpipeline.contracts.mesh_machine import MACHINE_FILE

logger = logging.getLogger(__name__)

#: How often a run asks the database whether the job is still its own: at every look at its mesh (cloud_run_client.POLL_S,
#: routes/base.run_watched), one primary-key read each. At 30 s a mesh ran on for up to half a minute after its Stop.
OWNERSHIP_RECHECK_SECONDS = 1.5



@runtime_checkable
class ProviderMeshExecutor(Protocol):
    # The INNER contract: the same call, plus the operation identity, because the provider
    # exchange must land in a namespace a replacement worker can re-derive.
    def run(self, workspace: Any, *, engine: str, timeout: int,
            operation_key: str) -> dict: ...


#: files of a submission that say where it runs and which try it is, never what is meshed: the machine chosen for it and why, and
#: its number (contracts/mesh_machine, contracts/mesh_execution.NATIVE_PASS_FACT). Every other file counts.
NOT_OF_THE_MESH = frozenset({MACHINE_FILE, NATIVE_PASS_FACT})


def workspace_digest(workspace: Any) -> str:
    # THE BUNDLE, not the path: sorted relative names and their content hashes. Stored with the
    # claim so a replay that would upload different content is refused as an identity conflict
    # rather than quietly overwriting the accepted operation's input.
    #
    # "The bundle" is what is UPLOADED, so when the workspace declares its submission payload
    # (contracts.mesh_execution.NATIVE_PAYLOAD_FACT) the digest covers exactly the files the
    # executor's archive carries - resolved by the same enumerator, so the two scopes cannot
    # drift. That is also what makes a replayed pass deterministic: hashing every file in the
    # attempt's shared workspace made the digest depend on the PREVIOUS pass's collected
    # outputs and on anything written after dispatch, content the submission never uploads -
    # an honest replay would have been refused as an identity conflict over bytes the provider
    # never saw. No declaration means every file, exactly the old behaviour.
    #
    # WHERE IT RUNS AND WHICH TRY IT IS say nothing of the mesh (NOT_OF_THE_MESH): the same case on another
    # machine is the same case, and a worker that takes a run up finds what the lost one had meshed.
    from meshpipeline.contracts.mesh_execution import submission_payload_files
    root = Path(workspace)
    payload = submission_payload_files(root)
    from meshpipeline.contracts.mesh_execution import NATIVE_LOGS_DIR
    # the kept logs of earlier runs are never part of what is submitted (contracts/mesh_execution)
    files = payload if payload is not None else sorted(
        p for p in root.rglob("*") if p.is_file() and NATIVE_LOGS_DIR not in p.relative_to(root).parts)
    parts = [
        f"{path.relative_to(root)}:{hashlib.sha256(_content(path)).hexdigest()}"
        for path in files if path.name not in NOT_OF_THE_MESH
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


#: A STEP file's header names the moment it was WRITTEN (FILE_NAME's time stamp): the same shape
#: staged again an hour later is the same payload. Found on the lab (RUN-4, 28 Oct): a new owner
#: re-staging the job's CAD saw a "different" payload, by its time stamp alone, and could not adopt
#: the run the lost worker had started.
_STEP_STAMP = re.compile(rb"(FILE_NAME\s*\(\s*'(?:[^']|'')*'\s*,\s*)'[^']*'")


def _content(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix.lower() not in (".step", ".stp"):
        return data
    head, sep, rest = data.partition(b"ENDSEC;")
    return _STEP_STAMP.sub(rb"\1''", head, count=1) + sep + rest


def abandonment_watch_for(own: Any, *, recheck_seconds: float = OWNERSHIP_RECHECK_SECONDS,
                          clock: Callable[[], float] = time.monotonic) -> Callable[[], str | None]:
    """The question the provider's poll loop asks between polls: should this run stop waiting?

    Yes when the worker is shutting down (its job is handed back and runs again elsewhere, so this
    run's result would never be read), and yes when the job is no longer this worker's: the
    owner's cancel clears the worker token (persistence/lease.evict_owner), a takeover rotates it,
    and the reaper ends the status. The cancel itself never waits on any of this - it is already
    durable when the worker notices.

    The drain mark is in memory and read every time; ownership is a database read, taken at most
    every `recheck_seconds` (or at once, `fresh`: before a model call or a build is started). A read
    that fails is "keep waiting", never "stop": it is logged, the next one may answer, and the fence
    still refuses the result of a run that truly lost its job. A job once lost stays lost: the token
    that owned it is gone, so everything that asks after that is told at once.
    """
    return _OwnershipWatch(own, recheck_seconds, clock)


class _OwnershipWatch:
    """abandonment_watch_for's question, with what it last learned."""

    def __init__(self, own: Any, recheck_seconds: float, clock: Callable[[], float]) -> None:
        self._own, self._recheck_s, self._clock = own, recheck_seconds, clock
        self._checked_at: float | None = None
        self._lost: str | None = None

    def __call__(self) -> str | None:
        return self._ask(fresh=False)

    def fresh(self) -> str | None:
        return self._ask(fresh=True)

    def _ask(self, *, fresh: bool) -> str | None:
        from meshpipeline.contracts.worker_drain import drain_requested
        if drain_requested():
            return "the worker is shutting down; the job is being handed back to run elsewhere"
        if self._lost is not None:
            return self._lost
        now = self._clock()
        if not fresh and self._checked_at is not None and now - self._checked_at < self._recheck_s:
            return None
        self._checked_at = now
        self._lost = self._read()
        return self._lost

    def _read(self) -> str | None:
        from meshpipeline.persistence.repositories import native_submission_repository as claims
        own = self._own
        try:
            owned = claims.still_owned(job_id=own.job_id,
                                       execution_generation=own.execution_generation,
                                       worker_token=own.worker_token)
        except Exception as exc:  # noqa: BLE001 - see the docstring: unanswered means keep waiting
            logger.warning("could not check whether job %s is still this worker's (%s) - still "
                           "waiting on its mesh", own.job_id, type(exc).__name__)
            return None
        if owned:
            return None
        # WHY it is no longer ours decides what becomes of the remote run (RUN-4, 28 Oct): only an
        # owner's cancel stops it; a job handed on - taken over, or its lease lapsed - leaves it to
        # finish, so its result lands in the exchange for whoever owns the job next
        try:
            cancelled = claims.cancelled_by_owner(job_id=own.job_id)
        except Exception:  # noqa: BLE001 - not known to be a cancel: the work is kept
            cancelled = False
        return CANCELLED_BY_OWNER if cancelled else HANDED_ON


def _infrastructure_failure(engine: str, detail: str) -> dict:
    logger.error("native submission unresolved for %s: %s", engine, detail)
    return {"rc": RC_INFRASTRUCTURE, "timed_out": False,
            "log_tail": f"[CLOUD_RUN_FAILED] {engine}: {detail}"}


#: the longest name the claims table holds (persistence.models: native_submissions.semantic_operation)
OPERATION_LENGTH = 64


def attempt_scoped_operation(workspace: Any) -> str:
    """The semantic operation for THIS planned attempt - and THIS meshing pass of it, when the
    workspace records one.

    The identity used to be job + generation alone, which encodes "one native submission per
    generation". The builder, meanwhile, re-plans within a generation: a failed gate produces a
    new plan in a new attempt_N workspace, whose digest no longer matches the claim from attempt
    one, and the claim answers identity_conflict. Every retry therefore died before dispatch -
    the whole retry ladder was dead by construction, and it turned each recoverable rejection
    into a terminal job.

    The attempt index is part of the operation's identity in the same sense the generation is:
    attempt 2 is attempt 2 on every replay, because the builder numbers attempts itself and a
    replacement worker never resumes another's - it acquires a new generation. So scoping the
    identity per attempt keeps every guarantee, per attempt: the same attempt still cannot submit
    twice (same key, digest compared), a stale worker is still refused by the ownership predicate,
    and total spend stays bounded by the attempt cap the graph already enforces.

    The SAME collapse then re-appeared one level down. The deterministic snappy driver runs
    several planned meshing passes inside one attempt - plan, mesh, judge, re-plan - all in the
    attempt's single workspace, so the attempt-scoped identity made pass 2's revised case a
    "different payload" for pass 1's claim: every pass after the first was refused before
    dispatch as an identity conflict, and the driver's whole repair ladder was dead by
    construction again. The pass index therefore joins the identity by the same argument the
    attempt did: the driver numbers passes from its own control flow, so a re-executed node
    re-derives the same number for the same pass - a replay of pass 2 is pass 2 and
    deduplicates, while a revised plan is pass 3 and claims a run of its own, still bounded by
    the pass cap the driver already enforces. The driver records the pass in the workspace
    (contracts.mesh_execution.note_native_pass) because the workspace is the only thing that
    crosses this seam.

    An engine with no driver records no pass, and the same collapse hit it a third time: the
    shared builder tool loop (cfMesh, gmsh, the multi-region engine) is told to change the case
    and run_mesh again within the attempt, and that second run was refused as a conflicting replay
    of the first. For such a workspace the run number the run_mesh seam counts
    (contracts.mesh_execution.NATIVE_RUN_FACT) joins the identity from the SECOND run on. The
    first run keeps the attempt-scoped identity unchanged, so a claim made before this rule still
    names the same operation.

    A workspace that names no attempt and records no pass keeps the generation-scoped identity -
    exactly the old behaviour, fail closed.
    """
    from meshpipeline.contracts.mesh_execution import read_native_pass, read_native_run
    from meshpipeline.persistence.repositories.native_submission_repository import (
        NATIVE_MESH_SUBMISSION,
    )

    # the attempt this workspace is, or lies in (a build of Opus's: attempt_2/engineer/builds/b1/case): each attempt
    # numbers its builds from 1
    ws = Path(workspace)
    m = next((m for p in (ws, *ws.parents) if (m := re.fullmatch(r"attempt_(\d+)", p.name))), None)
    operation = (NATIVE_MESH_SUBMISSION if m is None
                 else f"{NATIVE_MESH_SUBMISSION}:attempt_{int(m.group(1))}")
    pass_index = read_native_pass(workspace)
    if pass_index is not None:
        operation = f"{operation}:pass_{pass_index}"
    else:
        run_index = read_native_run(workspace)
        if run_index is not None and run_index > 1:
            operation = f"{operation}:run_{run_index}"
    # THE MACHINE joins the identity when the run is sent to a VM (contracts/mesh_machine): the SAME
    # pass run again one machine up (RUN-3, out of memory) or off the Cloud Run wall (RUN-5) is a
    # run of its own, never a replay of the run that ran out of memory or time - a replay would
    # collect that run's result again instead of meshing. A Cloud Run run keeps its old identity.
    from meshpipeline.contracts import mesh_machine
    machine = mesh_machine.read(workspace) or {}
    if machine.get("where") == "gce" and machine.get("machine"):
        operation = f"{operation}:on_{machine['machine']}"
    if len(operation) > OPERATION_LENGTH:
        operation = f"{operation[:OPERATION_LENGTH - 13]}:{hashlib.sha256(operation.encode()).hexdigest()[:12]}"
    return operation


class ClaimingMeshExecutor:
    # THE SUBMISSION AUTHORITY, wrapped around whichever provider executor is composed. It holds
    # the one rule the crash window needs: a worker may contact the provider only if it created
    # the claim. A replacement that finds an existing claim never submits again - it reuses what
    # is durably known, or says plainly that the outcome is not known.

    def __init__(self, inner: ProviderMeshExecutor) -> None:
        self._inner = inner

    def _adopt(self, own: Any, workspace: Any, *, engine: str, timeout: int, digest: str,
               operation: str) -> dict | None:
        """THE NEW OWNER ADOPTS THE RUNNING MESH (RUN-4, 28 Oct). A job taken over - its lease lapsed,
        its worker lost - may still have its mesh running, or finished, on the machine the earlier
        generation started: the same payload, whatever number, attempt or machine it ran under. The new
        owner collects that run instead of meshing again (the cyclone's 7 hours would have been). A run
        that FAILED is this run's answer only when it was this very operation: on another machine the same
        payload may go through. None when there is none to adopt - nothing running and no result: the run
        is submitted as usual."""
        from meshpipeline.persistence.repositories import native_submission_repository as claims
        probe = getattr(self._inner, "remote_state", None)
        collect = getattr(self._inner, "collect", None)
        if probe is None or collect is None:
            return None
        try:
            runs = claims.earlier_runs(job_id=own.job_id, execution_generation=own.execution_generation,
                                       payload_digest=digest, engine=engine)
        except Exception as exc:  # noqa: BLE001 - not known: mesh as usual
            logger.warning("could not look for an earlier run of job %s to adopt (%s)", own.job_id,
                           type(exc).__name__)
            return None
        for key, was in runs:
            try:
                state = probe(key)
            except Exception:  # noqa: BLE001 - an unanswerable probe is no run to adopt
                state = None
            if state not in ("result", "running") and not (state == "failed" and was == operation):
                continue
            logger.warning("job %s generation %s adopts the mesh an earlier generation started (%s, "
                           "operation %s) instead of meshing again", own.job_id,
                           own.execution_generation, state, key[:16])
            with abandonment_watch(abandonment_watch_for(own)), vm_hold(own.job_id):
                result = collect(workspace, engine=engine, timeout=timeout, operation_key=key)
            claims.mark_accepted(job_id=own.job_id, execution_generation=own.execution_generation,
                                 worker_token=own.worker_token,
                                 provider_reference=str(result.get("provider_reference") or "")
                                 or f"adopted:{key}", semantic_operation=operation)
            return {**result, "adopted_from": key}
        return None

    def renew_job(self, job_id: str, *, due: bool | None = None) -> None:
        """The job's meshing run still holds its machines (RUN-4, contracts/mesh_execution.hold_job_machines)."""
        renew = getattr(self._inner, "renew_job", None)
        if renew is not None:
            renew(job_id, due=due)

    def warm_session(self, session_id: str) -> str:
        """A machine ready before Proceed (RUN-20): no run is submitted by it, so it needs no claim. None is made ready
        while a run of the conversation goes on: that run has its machine, or goes without one."""
        from meshpipeline.persistence.repositories.native_submission_repository import session_running
        if session_running(session_id):
            return "running"
        fn = getattr(self._inner, "warm_session", None)
        return str(fn(session_id)) if fn is not None else "none"

    def adopt_session(self, job_id: str, session_id: str) -> str:
        fn = getattr(self._inner, "adopt_session", None)
        return str(fn(job_id, session_id)) if fn is not None else ""

    def ask_for_job(self, job_id: str, session_id: str) -> str:
        fn = getattr(self._inner, "ask_for_job", None)
        return str(fn(job_id, session_id)) if fn is not None else ""

    def machine_replaced(self, job_id: str) -> str:
        fn = getattr(self._inner, "machine_replaced", None)
        return str(fn(job_id)) if fn is not None else ""

    def ready_machine(self, job_id: str) -> str:
        fn = getattr(self._inner, "ready_machine", None)
        return str(fn(job_id)) if fn is not None else ""

    def machine_up_now(self) -> str:
        """The machine this run's own job holds, when it is up now."""
        from meshpipeline.application import execution_fence as fence
        own, fn = fence.current_ownership(), getattr(self._inner, "machine_up_now", None)
        return str(fn(own.job_id)) if fn is not None and own is not None else ""

    def machine_had(self) -> str:
        """The type of the machine this run's own job had up last."""
        from meshpipeline.application import execution_fence as fence
        own, fn = fence.current_ownership(), getattr(self._inner, "machine_had", None)
        return str(fn(own.job_id)) if fn is not None and own is not None else ""

    def has_machines(self) -> bool:
        fn = getattr(self._inner, "has_machines", None)
        return fn is not None and bool(fn())

    def run_aside(self, workspace: Any, *, engine: str, timeout: int, session_id: str = "",
                  only_there: bool = False) -> dict:
        """A run of no job (contracts/mesh_execution): no claim, for it is nobody's submission, and one made twice only
        writes its one file twice."""
        return self._inner.run_aside(workspace, engine=engine, timeout=timeout,  # type: ignore[attr-defined]
                                     session_id=session_id, only_there=only_there)

    def release_results(self, job_id: str) -> None:
        """The job is over: what its runs left in the exchange goes (contracts/mesh_execution.release_job_results)."""
        release = getattr(self._inner, "release_results", None)
        if release is not None:
            from meshpipeline.persistence.repositories.native_submission_repository import operation_keys_of
            release(operation_keys_of(job_id))

    def release_job(self, job_id: str) -> None:
        """The job has ended: the machines held for it (RUN-4) are released (contracts/mesh_execution)."""
        release = getattr(self._inner, "release_job", None)
        if release is not None:
            release(job_id)

    def run(self, workspace: Any, *, engine: str, timeout: int) -> dict:
        from meshpipeline.application import execution_fence as fence
        from meshpipeline.persistence.repositories import (
            native_submission_repository as claims,
        )

        own = fence.current_ownership()
        if own is None:
            # FAIL CLOSED. Without ownership there is no operation identity, so there is no claim
            # to make this submission at-most-once and no namespace of its own to exchange
            # through - every unowned run would share one set of object keys and overwrite the
            # next. The composition root installs this authority around the Cloud Run executor and
            # nothing else, so reaching here means a caller escaped the ownership binding, which
            # is a fault to report rather than a mesh to launch.
            return _infrastructure_failure(
                engine, "no execution ownership is bound, so this run cannot claim an operation "
                        "identity; it will not be submitted")

        digest = workspace_digest(workspace)
        operation = attempt_scoped_operation(workspace)
        outcome = claims.claim(job_id=own.job_id, execution_generation=own.execution_generation,
                               worker_token=own.worker_token, engine=engine,
                               payload_digest=digest, semantic_operation=operation)

        if outcome.result is claims.ClaimResult.existing_accepted:
            # ALREADY SUBMITTED, durably. The provider is working under the same deterministic
            # coordinates, so continue reading from them rather than starting a second run.
            logger.info("native submission already accepted for job %s generation %s - reusing "
                        "operation %s", own.job_id, own.execution_generation,
                        outcome.provider_reference)
            collect = getattr(self._inner, "collect", None)
            if collect is None:
                return _infrastructure_failure(
                    engine, "a previous worker's submission was accepted and this executor "
                            "cannot collect its result without submitting again")
            with abandonment_watch(abandonment_watch_for(own)), vm_hold(own.job_id):
                return collect(workspace, engine=engine, timeout=timeout,
                               operation_key=outcome.operation_key)

        if outcome.result is claims.ClaimResult.existing_failed:
            return _infrastructure_failure(
                engine, f"a previous worker's submission failed definitively "
                        f"({outcome.failure_class})")

        if not outcome.may_submit:
            # `claimed`, `indeterminate`, an identity conflict, or a superseded worker. None of
            # them may submit, and none of them may report success: the honest answer is that the
            # outcome is not known here.
            return _infrastructure_failure(engine, outcome.detail or str(outcome.result))

        adopted = self._adopt(own, workspace, engine=engine, timeout=timeout, digest=digest,
                              operation=operation)
        if adopted is not None:
            return adopted

        try:
            # THE WATCH the provider waits under: a run whose job was cancelled, moved or ended
            # stops waiting and stops its execution, instead of paying for a mesh nobody reads.
            with abandonment_watch(abandonment_watch_for(own)), vm_hold(own.job_id):
                result = self._inner.run(workspace, engine=engine, timeout=timeout,
                                         operation_key=outcome.operation_key)
        except Exception as exc:  # noqa: BLE001 - classified below, never swallowed
            if _is_indeterminate(exc):
                # The request may have reached the provider. Recording that is the whole point:
                # a replacement must not decide for itself that nothing was submitted.
                claims.mark_indeterminate(
                    job_id=own.job_id, execution_generation=own.execution_generation,
                    worker_token=own.worker_token, failure_class=type(exc).__name__,
                    semantic_operation=operation)
                return _infrastructure_failure(
                    engine, "the submission may have been accepted and its acknowledgement was "
                            "lost; it will not be resubmitted automatically")
            claims.mark_failed(job_id=own.job_id,
                               execution_generation=own.execution_generation,
                               worker_token=own.worker_token,
                               failure_class=type(exc).__name__,
                               semantic_operation=operation)
            raise
        else:
            reference = str(result.get("provider_reference", "") or "")
            if reference:
                claims.mark_accepted(
                    job_id=own.job_id, execution_generation=own.execution_generation,
                    worker_token=own.worker_token, provider_reference=reference,
                    semantic_operation=operation)
            else:
                # The executor completed without naming an operation - a local runner, or a
                # provider whose reference we could not read. Neither may be recorded as accepted.
                claims.mark_indeterminate(
                    job_id=own.job_id, execution_generation=own.execution_generation,
                    worker_token=own.worker_token, failure_class="no_provider_reference",
                    semantic_operation=operation)
            return result


def _is_indeterminate(exc: BaseException) -> bool:
    from meshpipeline.contracts.mesh_execution import SubmissionIndeterminate
    return isinstance(exc, SubmissionIndeterminate)
