# Responsibility: Declare how a mesh job is executed, wherever it runs.
# Owns: the outer executor Protocol, its process-wide binding, the error kinds a caller must tell apart, and the abandonment watch.
# Boundaries: a Protocol and its binding; the local and Cloud Run implementations live in adapters/mesh_execution/.
from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

#: The infrastructure failure the product already speaks. A run whose submission cannot be
#: resolved is not a mesh verdict and not a success - it is the same class of outcome as the
#: provider being unreachable, and the builder already knows how to report it.
#:
#: It lives HERE, with the other error kinds a caller must tell apart, because both sides of the
#: exchange need the same number: application/ returns it, and engines/ has to recognise it to
#: avoid describing an infrastructure fault as a geometry one. engines/ may not import
#: application/, so a constant only application/ owned forced that edge.
RC_INFRASTRUCTURE = -3

#: A run that WAS dispatched and did not come back within its time limit. Not an outage and not
#: a crash: the mesh was too big or too slow for the budget, and the one repair is a SMALLER mesh.
#: It always travels with timed_out=True, which every judge reads before the exit code, and it is
#: the code a local stage timeout already reports (engines/snappy/parallel_stages). It lives here
#: beside RC_INFRASTRUCTURE because the two used to be one: a remote run that outlived the
#: worker's deadline was reported as -3, "the mesh run never started", and the planner was told
#: to resubmit the same plan - which ran out of time again (job 470c3eb9, 2 x 50 minutes).
RC_TIMED_OUT = -1

#: Set on a run's result when its machine was lost and not its mesher (taken back, stopped or deleted, twice; or silent for
#: good): it says nothing about the mesh or the part.
MACHINE_LOST_KEY = "machine_lost"

#: A run REFUSED before launch because the written case does not build the patches the user
#: approved (engines/case_contract.py). Not a mesh verdict and not an outage: nothing ran.
RC_CASE_CONTRACT = -5

#: The tag an RC_INFRASTRUCTURE result's log opens with when the run NEVER STARTED (the remote
#: runner could not be dispatched or polled). RC_INFRASTRUCTURE alone does not say that: a run
#: whose output could not be collected ran, and snappyHexMesh's own stage verdict reports -3 for a
#: run that ran and left no valid mesh. Only this tag, or a run that raised, is the outage; it
#: lives here because the adapter writes it and the executor's account reads it.
RUN_NOT_STARTED_TAG = "[CLOUD_RUN_FAILED]"

#: The tag an RC_INFRASTRUCTURE result's log opens with when the run FINISHED but its result could
#: not be brought back. The mesher ran; what failed is the return trip - ours, not the case's.
RUN_UNCOLLECTED_TAG = "[CLOUD_RUN_RESULT_UNCOLLECTED]"

#: THE WORKER <-> MESH JOB CONTRACT: what the worker puts in the submitted workspace and the mesh
#: job's runner reads (the plan files, INPUT_URI/OUTPUT_URI/ENGINE/TIMEOUT, the result document
#: and the returned archive). BUMP IT BY HAND when either side changes that shape. The worker sends
#: its number with every run (MESH_CONTRACT_ENV); a mesh job that speaks another does not mesh: it
#: answers with a PLATFORM_UPDATING result, and the worker waits and submits again
#: (application/platform_contract has the API <-> worker half, 25 Oct).
#: 3: a case names its big files (engines/bucket_files.HELD_FILE), and the mesh job brings them.
MESH_EXCHANGE_VERSION = 3
MESH_CONTRACT_ENV = "HEXERA_MESH_CONTRACT"
#: The gzip level of the payload's archive (the returned workspace is packed on every core of the
#: mesher, engines/bucket_files.bundle_chunks). Not the tarfile default of 9: on a 3.5 M-cell car's ASCII polyMesh + volume VTK (1.08 GB), level 9 took
#: 417 s on one core for 332 MB and level 6 took 82 s for 333 MB; the small files the returned
#: archive carries once the big ones left on their own (engines/bucket_files) took 14.1 s at 9 and
#: 3.7 s at 6 for the same 20.7 MB. Any level reads back the same, so this is not a shape change.
EXCHANGE_GZIP_LEVEL = 6
#: The result-document key, and the log tag, of a run the mesh job refused for that reason.
PLATFORM_UPDATING_KEY = "platform_updating"
PLATFORM_UPDATING_TAG = "[PLATFORM_UPDATING]"


#: The workspace fact naming WHICH planned meshing pass of the current attempt the next native
#: submission belongs to. An engine driver runs several plan->mesh->judge passes inside one
#: attempt, all in the attempt's one workspace, and the submission authority sees nothing but
#: that workspace - so the pass index crosses the seam the same way the attempt does: recorded
#: in the workspace, read back where the operation identity is composed. It lives HERE for the
#: same reason RC_INFRASTRUCTURE does: engines/ writes it and application/ reads it, engines/
#: may not import application/, and two spellings of one file name is how the two sides stop
#: describing the same pass.
NATIVE_PASS_FACT = ".native_pass"  # noqa: S105 - a workspace file name, not a credential

#: HOW MANY NATIVE RUNS this process has sent from each workspace (run_mesh, below). Only an
#: engine DRIVER numbers its passes (NATIVE_PASS_FACT); an engine meshed by the shared builder tool
#: loop - cfMesh, gmsh, the multi-region engine - records none, yet its builder is told to change
#: the case and call run_mesh again inside the same attempt. Without a number of its own, that
#: second run carried the first run's identity with a different payload, and the submission
#: authority refused it as an identity conflict: every in-attempt retry of those engines died as
#: "[CLOUD_RUN_FAILED] ... the same identity cannot describe two different runs".
#:
#: Counted by the seam every engine passes, so no engine has to remember to keep it, and kept in
#: the process rather than the workspace: the workspace's bytes are the submission's identity, so
#: a count written there would change the digest of the very run it numbers. It is never reset by
#: a new attempt record (open_native_record): an infrastructure replay of the same attempt is a new
#: run and gets the next number. A new process starts again at 1, and a new process is a new
#: execution generation, whose identities are its own anyway.
_NATIVE_RUN_COUNTS: dict[str, int] = {}


def note_native_run(workspace: Any) -> int:
    """Count one more native run sent from this workspace and return its number (1-based)."""
    key = _key(workspace)
    n = _NATIVE_RUN_COUNTS.pop(key, 0) + 1
    _NATIVE_RUN_COUNTS[key] = n
    while len(_NATIVE_RUN_COUNTS) > _NATIVE_RUNS_KEPT:
        _NATIVE_RUN_COUNTS.pop(next(iter(_NATIVE_RUN_COUNTS)))
    return n


def read_native_run(workspace: Any) -> int | None:
    """The number of the native run being sent from `workspace` now; None before the first."""
    return _NATIVE_RUN_COUNTS.get(_key(workspace))


def note_native_pass(workspace: Any, pass_index: int) -> None:
    # Recorded BEFORE dispatch, overwritten per pass. The driver numbers its passes from its own
    # control flow, so a re-executed node re-derives the same number for the same pass - which is
    # exactly what lets a replay deduplicate while a revised pass claims a run of its own.
    from pathlib import Path
    Path(workspace, NATIVE_PASS_FACT).write_text(str(int(pass_index)), encoding="utf-8")


def read_native_pass(workspace: Any) -> int | None:
    # Fail closed: an absent or unreadable fact means "no pass recorded", never a guessed one -
    # the caller then keeps the identity it composed without it, exactly the old behaviour.
    from pathlib import Path
    try:
        text = Path(workspace, NATIVE_PASS_FACT).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return int(text) if text.isascii() and text.isdigit() else None


#: The workspace fact naming WHAT the next native submission carries: the workspace-relative
#: paths (files or directories) that are the remote case's INPUT. A retry pass shares its
#: attempt's one workspace with the pass before it, and that pass's COLLECTED outputs - the
#: built polyMesh, feature-edge meshes, VTK exports, converted meshes, logs - land right back
#: in it. Tarring "the workspace" then ships a prior mesh to the mesher: the payload balloons
#: from tens of MB to most of a GB and the upload dies in transport, which is how every retry
#: pass of a real job burned its attempt on "the mesh run never started". The fact crosses the
#: executor seam the same way the pass fact does - engines/ writes it (only the driver knows
#: which entries are its case and which are a returned result), application/ and adapters/
#: read it - and it lives HERE for the same reason NATIVE_PASS_FACT does.
NATIVE_PAYLOAD_FACT = ".native_payload"  # noqa: S105 - a workspace file name, not a credential


def note_native_payload(workspace: Any, members: Any) -> None:
    # Recorded BEFORE dispatch, overwritten per pass, exactly like the pass fact. Members are
    # workspace-relative POSIX paths; a directory means "every file under it". Sorted and
    # de-duplicated so the fact's bytes - which travel in the payload and its digest - are a
    # deterministic function of what was declared, not of declaration order.
    import json
    from pathlib import Path
    rels = sorted({str(m).replace("\\", "/").strip("/") for m in members if str(m).strip("/")})
    Path(workspace, NATIVE_PAYLOAD_FACT).write_text(json.dumps(rels), encoding="utf-8")


def read_native_payload(workspace: Any) -> tuple[str, ...] | None:
    # Fail closed: absent, unreadable or malformed means "no payload declared" - the caller
    # then treats the WHOLE workspace as the payload, exactly the old behaviour.
    import json
    from pathlib import Path
    try:
        raw = Path(workspace, NATIVE_PAYLOAD_FACT).read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if (not isinstance(data, list) or not data
            or not all(isinstance(x, str) and x.strip("/").strip() for x in data)):
        return None
    return tuple(data)


def submission_payload_files(workspace: Any) -> list | None:
    """THE ONE ENUMERATION of a declared submission payload's files - None when none is declared.

    Both readers of the fact resolve it through here: the archive the executor uploads
    (adapters/mesh_execution/cloud_run_client) and the digest the claim pins the payload with
    (application/native_submission.workspace_digest). One enumerator is what keeps those two
    scopes the same set of bytes by construction - a digest over files the tar does not carry,
    or a tar of files the digest never saw, is how a replay gets refused for content that never
    differed, or accepted for content that did.

    The pass and payload facts themselves are always members: the pass index is part of the
    submission's identity and must stay pinned in the digest, and the declared scope is part of
    what makes two payloads "the same payload". A declared member that is MISSING is a loud
    error, never a silently smaller upload - the driver just staged the case, so a missing
    member is a mis-declaration, and the remote failing on an absent surface hours later is the
    expensive way to learn that.
    """
    from pathlib import Path
    root = Path(workspace)
    members = read_native_payload(root)
    if members is None:
        return None
    files: dict[str, Path] = {}
    for name in members:
        parts = [seg for seg in name.replace("\\", "/").split("/") if seg not in ("", ".")]
        if not parts or ".." in parts:
            raise ValueError(f"submission payload member escapes the workspace: {name!r}")
        member = root.joinpath(*parts)
        if member.is_dir():
            for f in (q for q in member.rglob("*") if q.is_file()):
                files.setdefault(f.relative_to(root).as_posix(), f)
        elif member.is_file():
            files.setdefault(member.relative_to(root).as_posix(), member)
        else:
            raise ValueError(f"submission payload member is missing from the workspace: {name!r}")
    for fact in (NATIVE_PASS_FACT, NATIVE_PAYLOAD_FACT):
        fp = root / fact
        if fp.is_file():
            files.setdefault(fact, fp)
    return [files[k] for k in sorted(files)]


class MeshExecutionError(RuntimeError):
    pass


class SubmissionIndeterminate(MeshExecutionError):
    # The provider MAY have accepted the run and its acknowledgement did not reach us. A distinct
    # class because it demands the opposite response to a definitive refusal: one may be retried,
    # the other must never be.
    pass


@runtime_checkable
class MeshExecutor(Protocol):

    def run(self, workspace: Any, *, engine: str, timeout: int) -> dict: ...


_executor: MeshExecutor | None = None

#: THE LAST CHECK BEFORE A MESHER STARTS: (workspace, engine) -> None to launch, or a refusal
#: result shaped like a native one (rc RC_CASE_CONTRACT). Every engine's native run reaches the
#: executor through run_mesh below, so a check here cannot be skipped by one engine forgetting
#: it. Installed by the composition root beside the executor (engines/ may not be imported here).
_launch_check: Callable[[Any, str], dict | None] | None = None


def set_mesh_executor(executor: MeshExecutor | None) -> None:
    global _executor
    _executor = executor


def mesh_executor_bound() -> bool:
    """Whether a mesh executor is bound (a run can be sent to the mesh machine)."""
    return _executor is not None


def set_launch_check(check: Callable[[Any, str], dict | None] | None) -> None:
    global _launch_check
    _launch_check = check


#: THE ABANDONMENT WATCH: () -> why the run should stop waiting on its remote mesh, or None to
#: keep waiting. A worker waiting on a Cloud Run execution sits in a poll loop for up to its whole
#: deadline, and that loop used to ask nothing: on shared dev, 2026-10-01, job 470c3eb9 was
#: cancelled at 08:56 UTC and its execution dev-mesh-796ll ran on for another 54 minutes, paid
#: for, with nobody left to read its result. The submission authority (application/
#: native_submission) binds a watch around its provider call; the provider's poll loop reads it.
#: A ContextVar, like the execution guard's owner check, so it follows the run into the thread
#: the mesher is waited on from.
_abandon_watch: ContextVar[Callable[[], str | None] | None] = ContextVar(
    "mesh_abandon_watch", default=None)


@contextmanager
def abandonment_watch(check: Callable[[], str | None] | None) -> Iterator[None]:
    token = _abandon_watch.set(check)
    try:
        yield
    finally:
        _abandon_watch.reset(token)


#: THE JOB A BIG-MACHINE VM IS HELD FOR (RUN-4): bound by the submission authority (application/
#: native_submission) around every provider call, read by the VM route. A job keeps ONE VM per machine
#: type for as long as its meshing run needs it (hold_job_machines) - a remesh, a step up's return or a rerun
#: takes the VM that is already up instead of booting another and pulling the image again - and the job's end
#: releases it (release_job_machines). Unbound ("") means no holder: the VM ends with its run, as before.
_vm_holder: ContextVar[str] = ContextVar("mesh_vm_holder", default="")


@contextmanager
def vm_hold(job_id: Any) -> Iterator[None]:
    token = _vm_holder.set(str(job_id or ""))
    try:
        yield
    finally:
        _vm_holder.reset(token)


def vm_holder() -> str:
    return _vm_holder.get()


#: How often a job in its meshing run renews its hold on its big-machine VMs (hold_job_machines).
VM_HOLD_RENEW_S = 60


class _Held:
    """Whether the run needs the machine it holds: a mesh step is on it, or one is due (machine_due)."""

    def __init__(self, due: bool) -> None:
        import threading
        self.due, self.on = due, 0
        self.lock, self.changed, self.over = threading.Lock(), threading.Event(), False

    @property
    def needed(self) -> bool:
        return self.due or self.on > 0

    def set(self, *, due: bool | None = None, on: int = 0) -> bool:
        """What it was due before."""
        with self.lock:
            was, needed = self.due, self.needed
            self.due, self.on = self.due if due is None else due, self.on + on
            if self.needed != needed:
                self.changed.set()
        return was


_held: ContextVar[_Held | None] = ContextVar("mesh_machines_held", default=None)


def machine_due(due: bool) -> bool:
    """WHAT THE RUN DOES NEXT NEEDS ITS MACHINE, OR NOT AS FAR AS IS KNOWN (RUN-4). Due: the first mesh step of a run, a build
    on its way, and the measuring and trial solve of a mesh that is built. Not due: a build that failed and is Opus's to
    mend, a mesh whose checks are done, a wait for Opus. The machine then stands for its normal idle time (gce_vm.WARM_IDLE_S)
    and ends itself. What it was before."""
    held = _held.get()
    return held is not None and held.set(due=due)


@contextmanager
def _on_the_machine() -> Iterator[None]:
    """A run is on a machine: it is needed until that run is back, whatever is due after it."""
    held = _held.get()
    if held is not None:
        held.set(on=1)
    try:
        yield
    finally:
        if held is not None:
            held.set(on=-1)


@contextmanager
def hold_job_machines(job_id: Any, *, due: bool = True, every_s: float = VM_HOLD_RENEW_S) -> Iterator[None]:
    """THE MESHING RUN'S LOCK ON ITS VMS (RUN-4): while the job's graph runs and needs its machine (machine_due: from the start
    until its first mesh step, during each one, and until the mesh is measured and solved on), its hold is renewed every
    `every_s`, so the VM stays up however long a step takes. Not needed, the hold is written once more and left: the VM ends
    itself gce_vm.WARM_IDLE_S later, the one idle time every ready machine has, unless a step comes before that. The same
    when the worker dies. The job's end releases it at once (release_job_machines). A thread, not a task: a step that holds
    the event loop must not cost the job its VM. `due`: False for a run that builds no mesh."""
    import threading

    renew = getattr(_executor, "renew_job", None)
    if renew is None or not job_id:
        yield
        return
    held = _Held(due)

    def _keep() -> None:
        wrote: bool | None = None
        while True:
            held.changed.wait(every_s)
            if held.over:
                return
            held.changed.clear()
            needed = held.needed
            if not needed and wrote is False:
                continue
            try:
                renew(str(job_id), due=needed)
                wrote = needed
            except Exception as exc:  # noqa: BLE001 - a missed renewal is retried; the hold outlasts several
                logger.warning("the hold on job %s's machines was not renewed (%s)", job_id, type(exc).__name__)

    keeper = threading.Thread(target=_keep, name=f"vm-hold-{job_id}", daemon=True)
    keeper.start()
    token = _held.set(held)
    try:
        yield
    finally:
        _held.reset(token)
        held.over = True
        held.changed.set()
        # a renewal in flight finishes before the run goes on to release the hold, or it would write it back
        keeper.join(timeout=60)


def release_job_results(job_id: Any) -> None:
    """The job is over: what its runs left on the way home is deleted. Until then it stays, whatever became of the worker that
    fetched it. Best effort, never raises: the exchange's own lifecycle takes what is left."""
    release = getattr(_executor, "release_results", None)
    if release is None or not job_id:
        return
    try:
        release(str(job_id))
    except Exception as exc:  # noqa: BLE001 - tidying, after the run
        logger.warning("the results of job %s were not cleared (%s)", job_id, type(exc).__name__)


def release_job_machines(job_id: Any) -> None:
    """The job's meshing is over: release the machines held for it (RUN-4). Best effort, never raises - an
    unreleased VM ends itself once its hold is stale, and the VM sweep deletes one whose job has ended."""
    release = getattr(_executor, "release_job", None)
    if release is None or not job_id:
        return
    try:
        release(str(job_id))
    except Exception as exc:  # noqa: BLE001 - a release never touches the job's outcome
        logger.warning("the machines held for job %s were not released (%s)", job_id, type(exc).__name__)


def _asked(what: str, *args: str) -> str:
    """One question to the executor about the machine made ready before Proceed (RUN-20). "" with no executor, one that
    has no such machine, or any failure: the run then goes where it always went."""
    fn = getattr(_executor, what, None)
    if fn is None or not all(args):
        return ""
    try:
        return str(fn(*args) or "")
    except Exception as exc:  # noqa: BLE001 - a machine made ready is never needed
        logger.warning("the machine made ready before Proceed: %s failed (%s)", what, type(exc).__name__)
        return ""


#: the conversations whose machine is being asked for now, by this process: one question at a time each
_WARMING: set[str] = set()


def warm_for_session(session_id: Any) -> None:
    """RUN-20: A MESH IS COMING IN THIS CONVERSATION. Its machine is started, or kept, on a thread of its own: the
    turn never waits for it. Called at every turn of the conversation, which is what keeps the machine."""
    import threading
    sid = str(session_id or "")
    if not sid or getattr(_executor, "warm_session", None) is None or sid in _WARMING:
        return
    _WARMING.add(sid)

    def go() -> None:
        try:
            _asked("warm_session", sid)
        finally:
            _WARMING.discard(sid)
    threading.Thread(target=go, name=f"vm-warm-{sid}", daemon=True).start()


#: how the app asks for a conversation's machine (runtime/composition: a task of the chat's worker, whose identity may
#: start one). None: nothing asks
_asker: Callable[[str], Any] | None = None


def set_machine_asker(asker: Callable[[str], Any] | None) -> None:
    global _asker
    _asker = asker


def user_at_work(session_id: Any) -> None:
    """RUN-20: THE USER UPLOADED A PART, OR CHANGED SOMETHING OF ITS PLAN (Areen, 22 Dec): its machine is started, or its
    ten minutes begin again. Called once the action is accepted; asked on a thread, so no request waits for it or
    fails by it."""
    import threading
    sid, asker = str(session_id or ""), _asker
    if not sid or asker is None:
        return

    def go() -> None:
        try:
            asker(sid)
        except Exception as exc:  # noqa: BLE001 - a machine made ready is never needed
            logger.warning("the machine of session %s was not asked for (%s)", sid, type(exc).__name__)
    threading.Thread(target=go, name=f"vm-ask-{sid}", daemon=True).start()


def has_machines() -> bool:
    """Whether a run of no job can be sent to a mesh machine from here (run_aside)."""
    fn = getattr(_executor, "has_machines", None)
    return fn is not None and bool(fn())


def run_aside(workspace: Any, *, engine: str, timeout: int, session_id: str = "", only_there: bool = False) -> dict:
    """A RUN OF NO JOB (the inside of a mesh that is delivered): on the machine of its conversation while that is up and no
    job has it, else, unless `only_there`, on one of its own, as the workspace's machine decision says. The conversation's
    next Proceed takes its machine back at once: the result then says `given_way`."""
    from meshpipeline.contracts import progress_clock
    assert _executor is not None
    with progress_clock.aside():
        return _executor.run_aside(workspace, engine=engine, timeout=timeout,  # type: ignore[attr-defined]
                                   session_id=session_id, only_there=only_there)


def adopt_for_job(job_id: Any, session_id: Any) -> str:
    """The job Proceed started takes the machine made ready for its conversation; its type, "" with none."""
    return _asked("adopt_session", str(job_id or ""), str(session_id or ""))


class _TakeOver:
    """THE JOB'S MACHINE, on a thread of its own from Proceed on: its conversation's is taken over (`taken` is set then), and
    where it has none one is asked for (RUN-20). `none`: asked for, and none can be had."""

    def __init__(self, job_id: Any, session_id: Any, *, ask: bool) -> None:
        import threading
        from contextvars import copy_context
        self.job, self.session, self.ask = job_id, session_id, ask
        self.taken, self.none, self.said = threading.Event(), False, False
        self._where: Any = None                 # (the build that began before the answer was there: told where it is told)
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=copy_context().run, args=(self._go,), name=f"vm-take-{job_id}", daemon=True)
        self.thread.start()

    def _go(self) -> None:
        got = ""
        try:
            got = adopt_for_job(self.job, self.session)
        finally:
            self.taken.set()
        if not got:
            self._ask()

    def _ask(self) -> None:
        if not self.ask or not self.session or not has_machines() or getattr(_executor, "ask_for_job", None) is None \
                or abandonment_reason() or job_given_up(fresh=True):
            return
        got = _asked("ask_for_job", str(self.job or ""), str(self.session or ""))
        with self._lock:
            self.none, where = not got, self._where
        if where is not None:
            where.run(self._say_gone if _asked("machine_replaced", str(self.job or "")) else self.say)

    def again(self) -> None:
        """A build goes without one, so the next is to find one: asked for again, beside it. The job may have had one that went
        before any build saw it up (then the user reads that, or that no other is to be had), or none was to be had then. One
        that still boots is the job's: no second one comes of it, and nothing is said."""
        import threading
        from contextvars import copy_context
        with self._lock:
            if not self.thread.is_alive():
                self._where = copy_context()
                self.thread = threading.Thread(target=copy_context().run, args=(self._ask,), name=f"vm-ask-{self.job}", daemon=True)
                self.thread.start()

    @staticmethod
    def _say_gone() -> None:
        from meshpipeline.contracts import mesh_progress
        if mesh_progress.listened_to():
            mesh_progress.report({"key": "machine_gone", "label": "machine_gone"})

    def say(self) -> None:
        """The user reads once that none can be had, from the first build that goes on without."""
        from contextvars import copy_context

        from meshpipeline.contracts import mesh_progress
        with self._lock:
            if self.thread.is_alive() and not self.none:
                self._where = copy_context()
            if not self.none or self.said or not mesh_progress.listened_to():
                return
            self.said = True
        mesh_progress.report({"key": "no_machine", "label": "no_machine"})


#: the job's machine on its way (taking_over)
_takeover: ContextVar[_TakeOver | None] = ContextVar("mesh_takeover", default=None)


@contextmanager
def taking_over(job_id: Any, session_id: Any, *, ask: bool = True) -> Iterator[None]:
    """RUN-22: THE TAKE-OVER BESIDE THE RUN'S FIRST STEPS (3 to 4 s of every Proceed, 22 Dec). Whatever asks for the job's
    machine waits for it (_taken_over), and so does the run's end: a job never releases a machine it is still taking.
    With none to take (the user pressed Proceed an hour after the last word, or changes a mesh days later) one is asked for
    in the same thread, unless not `ask` (a run that builds no mesh). A build does not wait for that: it begins where it always
    did, and the next one finds the machine."""
    over = _TakeOver(job_id, session_id, ask=ask)
    token = _takeover.set(over)
    try:
        yield
    finally:
        _takeover.reset(token)
        over.thread.join()


def _taken_over() -> None:
    over = _takeover.get()
    if over is not None:
        over.taken.wait()


def machine_settled(timeout: float | None = None) -> None:
    """The machine asked for at Proceed is there, or is known not to come."""
    over = _takeover.get()
    if over is not None:
        over.thread.join(timeout)


def goes_without() -> None:
    """A build begins with no mesh machine: told once a run when none could be had, and one is asked for again for the next."""
    over = _takeover.get()
    if over is not None:
        over.say()
        over.again()


def machine_up_now() -> str:
    """The machine the job of this run holds, when it is up with its image now; "" with none, and never waited for."""
    _taken_over()
    fn = getattr(_executor, "machine_up_now", None)
    if fn is None:
        return ""
    try:
        return str(fn() or "")
    except Exception as exc:  # noqa: BLE001 - then the build runs here
        logger.warning("the job's machine could not be asked for (%s)", type(exc).__name__)
        return ""


def machine_had() -> str:
    """The type of the machine the job of this run had up last, "" when it never had one: one that was lost is replaced by
    another like it, for whichever build comes next."""
    fn = getattr(_executor, "machine_had", None)
    try:
        return str(fn() or "") if fn is not None else ""
    except Exception as exc:  # noqa: BLE001 - then the build runs here
        logger.warning("the job's earlier machine could not be asked for (%s)", type(exc).__name__)
        return ""


#: THE BUILD CHILD WAITED FOR (RUN-20, engines/build_machine.MachineChild): what its machine says of it goes to `heard`,
#: and it is stopped there when `stopping` says so. None for every other run.
_build_child: ContextVar[Any] = ContextVar("mesh_build_child", default=None)


@contextmanager
def build_child(child: Any) -> Iterator[None]:
    token = _build_child.set(child)
    try:
        yield
    finally:
        _build_child.reset(token)


def waited_build() -> Any:
    return _build_child.get()


#: how long a flow run waits for the answer whether the machine asked for at Proceed is to be had (seconds, as a rule)
ASKED_WAIT_S = 30.0


def ready_machine(job_id: Any) -> str:
    """The machine of `job_id` that would start a run at once, "" with none. (One asked for at Proceed: once Compute Engine
    has answered, and then as long as one that boots is waited for.)"""
    machine_settled(ASKED_WAIT_S)
    return _asked("ready_machine", str(job_id or ""))


#: WHY A WAIT WAS GIVEN UP, as the watch says it (application/native_submission). The first stops the
#: remote run: a cancelled job's mesh is read by nobody. So does a build the user stopped by taking a
#: mesh that is ready (contracts/build_stop.STOPPED_BY_USER). The second - the job taken over,
#: or its lease lapsed - leaves the remote to finish, its result landing in the exchange for whoever
#: owns the job next (RUN-4, 28 Oct: the cyclone's 7 hours were deleted while being sent back).
CANCELLED_BY_OWNER = "the job was cancelled by its owner"
HANDED_ON = ("the job is no longer this worker's to run (taken over, or its lease lapsed); its "
             "remote run is left to finish for the job's next owner to collect")


def ends_the_remote_run(reason: object) -> bool:
    """Whether a wait given up for `reason` leaves nobody to collect the remote's mesh."""
    from meshpipeline.contracts.build_stop import STOPPED_BY_USER
    return CANCELLED_BY_OWNER in str(reason) or STOPPED_BY_USER in str(reason)


def watched() -> bool:
    """Whether a give-up watch is bound here: a job's own run has one, a chat answer has none."""
    return _abandon_watch.get() is not None


def job_given_up(*, fresh: bool = False) -> str | None:
    """Why the job's whole run should end now - its owner cancelled it, another worker has it, its worker is shutting
    down - None to keep going. Asked before every model call and every build. `fresh`: ask again now, not at most
    once per recheck period (before something new is started).

    Never raises. A watch that cannot answer reads as "keep waiting": a wrong "keep waiting" costs
    what it always did (the run waits out its deadline and the fence refuses the result), while a
    wrong "stop" kills a paid mesh its owner was about to collect."""
    check = _abandon_watch.get()
    if check is None:
        return None
    try:
        reason = getattr(check, "fresh", check)() if fresh else check()
    except Exception as exc:  # noqa: BLE001 - see the docstring: an unanswerable watch is a no
        logger.warning("the mesh abandonment watch failed (%s) - still waiting on the run",
                       type(exc).__name__)
        return None
    return str(reason) if reason else None


def abandonment_reason() -> str | None:
    """Why what runs for this build should stop now, here or on another machine - None to keep going: the user took a
    mesh that is ready (contracts/build_stop: this build alone ends, the run goes on), or the whole job is given up
    (job_given_up). Asked by the wait on a remote mesh and by every program run on the worker. Never raises."""
    from meshpipeline.contracts import build_stop
    return build_stop.STOPPED_BY_USER if build_stop.asked() else job_given_up()


#: EVERY NATIVE RUN'S LOGS, KEPT (every engine: snappy, cfMesh, gmsh, VMTK, the FEA driver): a retry
#: overwrites the mesher's logs in the workspace, so each run's are copied here as it comes back -
#: <workspace>/_native_logs/run_<n>/ - and the first run's failure can still be read after the last
#: (kart_roll_cage, 24 Oct: only the last pass's log survived). Never part of a submission: the
#: archive and the payload digest leave this folder out.
NATIVE_LOGS_DIR = "_native_logs"
#: The logs a run leaves, as the live stage line reads them (engines/mesher_stage) and OpenFOAM writes them.
_LOG_GLOBS = ("*.log", "log.*", "*/*.log", "*/log.*")
#: The most of any one log kept (its end, where a failure is).
_LOG_KEEP_BYTES = 8 * 1024 * 1024


def keep_native_logs(workspace: Any, run_no: int | None) -> None:
    """Copy the logs the native run just left into NATIVE_LOGS_DIR/run_<n>. Never raises."""
    from pathlib import Path
    try:
        root = Path(workspace)
        dest = root / NATIVE_LOGS_DIR / f"run_{int(run_no or 0)}"
        seen: set = set()
        for pattern in _LOG_GLOBS:
            for f in root.glob(pattern):
                if not f.is_file() or NATIVE_LOGS_DIR in f.parts or f in seen:
                    continue
                seen.add(f)
                out = dest / f.relative_to(root)
                out.parent.mkdir(parents=True, exist_ok=True)
                size = f.stat().st_size
                with f.open("rb") as src:
                    src.seek(max(0, size - _LOG_KEEP_BYTES))
                    out.write_bytes(src.read())
    except Exception:  # noqa: BLE001 - a log not kept is never the run's failure
        return


def run_mesh(workspace: Any, *, engine: str, timeout: int) -> dict:
    if _executor is None:
        raise MeshExecutionError(
            "no MeshExecutor configured - the runtime composition root must call "
            "set_mesh_executor() before meshing")
    from meshpipeline.contracts import build_stop
    if build_stop.asked():
        # the user took a mesh that is ready while this build was still getting to its mesher: nothing is started
        stopped: dict = {"rc": RC_INFRASTRUCTURE, "timed_out": False, "stopped": True,
                         "log_tail": f"[BUILD_STOPPED] not started: {build_stop.STOPPED_BY_USER}"}
        _note_native_run(workspace, stopped, refused=True)
        return stopped
    if _launch_check is not None:
        refusal = _launch_check(workspace, engine)
        if refusal is not None:
            _note_native_run(workspace, refusal, refused=True)
            return refusal
    # numbered before the executor composes the run's identity from the workspace
    note_native_run(workspace)
    from meshpipeline.contracts import run_log
    run_log.mesh_launched(engine=engine, timeout=timeout, run_no=read_native_run(workspace))
    import time as _time
    t0 = _time.monotonic()
    try:
        # NATIVE TIME, not model time: the builder loops' budgets stand still while this runs
        from meshpipeline.contracts import progress_clock
        with progress_clock.native_run(), _on_the_machine():
            _taken_over()
            result = _executor.run(workspace, engine=engine, timeout=timeout)
    except BaseException as exc:
        # the run did not come back with a verdict: told as the infrastructure it is, never a
        # mesher that crashed
        _note_native_run(workspace, {"rc": RC_INFRASTRUCTURE, "timed_out": False}, raised=True)
        run_log.mesh_ended(None, engine=engine, wall_s=_time.monotonic() - t0, error=exc)
        raise
    _note_native_run(workspace, result)
    run_log.mesh_ended(result, engine=engine, wall_s=_time.monotonic() - t0)
    keep_native_logs(workspace, read_native_run(workspace))
    try:
        # RUN-10 / RUN-13: a VM that could not be started fell back (the next fast VM, or the Cloud Run job) - the workspace
        # then says where the run really was, for RUN-5 / RUN-3 and the next pass (mesh_machine.adopt_ran_on)
        from meshpipeline.contracts import mesh_machine
        mesh_machine.adopt_ran_on(workspace, result)
    except Exception:  # noqa: BLE001 - a record of where it ran never fails the run
        pass
    return result


# #
# WHAT HAPPENED NATIVELY IN AN ATTEMPT - the record a failure is classified from
# #
# An attempt that ends with no mesh used to be told, whatever happened, as "the mesher stopped
# before it finished writing the mesh... usually on our side" (job d20ad762: a mesher that never
# started, refused by design). WHY there is no mesh is decided here, where every native run of
# every engine passes: no run at all, a run that ran out of time, a run whose infrastructure
# failed, or a mesher that really crashed. The builder opens the record when its attempt starts
# (open_native_record), so an empty record is POSITIVE evidence that no mesher was started in
# that attempt; a workspace this process never opened answers None - unknown - and nothing is
# claimed from it. In-process by design: the record must never enter the workspace, whose bytes
# are the submission's identity (submission_payload_files), and the builder and the executor
# that reads it run in the same process one after the other.

_NATIVE_RUNS: dict[str, list[dict]] = {}
#: how many attempt records a long-lived worker keeps (oldest dropped first)
_NATIVE_RUNS_KEPT = 512


def _key(workspace: Any) -> str:
    from pathlib import Path
    try:
        return str(Path(workspace).resolve())
    except (OSError, RuntimeError, TypeError):
        return str(workspace)


def open_native_record(workspace: Any) -> None:
    """The attempt in `workspace` starts: from now on, every native run in it is recorded."""
    key = _key(workspace)
    _NATIVE_RUNS.pop(key, None)
    _NATIVE_RUNS[key] = []
    while len(_NATIVE_RUNS) > _NATIVE_RUNS_KEPT:
        _NATIVE_RUNS.pop(next(iter(_NATIVE_RUNS)))


def _note_native_run(workspace: Any, result: Any, *, refused: bool = False,
                     raised: bool = False) -> None:
    runs = _NATIVE_RUNS.get(_key(workspace))
    if runs is None:
        return
    r = result if isinstance(result, dict) else {}
    tail = str(r.get("log_tail") or "").lstrip()
    infra = r.get("rc") == RC_INFRASTRUCTURE
    runs.append({"rc": r.get("rc"), "timed_out": bool(r.get("timed_out")),
                 "refused_before_launch": refused, "raised": raised,
                 # the outage, positively: never inferred from the exit code alone
                 "never_started": raised or (infra and tail.startswith(RUN_NOT_STARTED_TAG)),
                 # what our side said of it (never-heard, gone, out of memory...): the stop's words read it
                 **({"said": tail[:500]} if infra else {}),
                 # ran, but the result never came back
                 "uncollected": infra and tail.startswith(RUN_UNCOLLECTED_TAG)})


def native_runs(workspace: Any) -> list[dict] | None:
    """Every native run of the attempt in `workspace`, in order - [] when none was started -
    or None when this process never opened that attempt's record (then nothing is known)."""
    runs = _NATIVE_RUNS.get(_key(workspace))
    return None if runs is None else [dict(r) for r in runs]


def meshers_started(runs: list[dict] | None) -> int | None:
    """How many of those runs actually launched a mesher (a launch the last check refused did
    not), or None when unknown."""
    if runs is None:
        return None
    return sum(1 for r in runs if not r.get("refused_before_launch"))
