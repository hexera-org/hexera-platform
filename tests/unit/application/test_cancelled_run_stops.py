# Responsibility: Prove a cancelled job's run stops where it is: no model call, no build and no program starts after the cancel, what runs is stopped with every program it started, and the run leaves without a record of its own.
# Boundaries: real gmsh builds, real child processes and the real watch; the job row's answer, the model replies and the remote machine are doubles. The cancel's own record is test_job_cancel.py.
# Collaborates with: application/worker_handoff.py, application/native_submission.py, contracts/execution_guard.py, engineer/session.py, engineer/routes/base.py, engines/watched_step.py, sandbox/safe_exec.py, engines/gmsh/shell_adapter.py.
from __future__ import annotations

import ast
import asyncio
import contextlib
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from meshpipeline.application.native_submission import abandonment_watch_for
from meshpipeline.application.worker_handoff import WorkerDraining, run_unless_draining
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import worker_drain
from meshpipeline.contracts.execution_guard import JobGivenUp, StaleWorkerFenced, assert_not_given_up
from meshpipeline.persistence.repositories import native_submission_repository as claims

# THE DEFECT THIS PINS. dev-areen, 22 Dec: a FEA run cancelled at 8:25:29 AM went on until 8:51: its first build for ten
# minutes more, two more builds, and 16 more calls of Opus. Only the wait on a remote mesh asked whether the job was
# still the worker's, and FEA is built on the worker itself.

OWN = SimpleNamespace(job_id=uuid.uuid4(), execution_generation=3, worker_token="tok")
posix = pytest.mark.skipif(os.name == "nt", reason="process groups")


@pytest.fixture
def job(monkeypatch):
    """The job row: `owned` until its owner cancels it; `asked`: how often the database was read."""
    row = SimpleNamespace(owned=True, cancelled=True, asked=0, error=None)

    def still_owned(**_):
        row.asked += 1
        if row.error is not None:
            raise row.error
        return row.owned
    monkeypatch.setattr(claims, "still_owned", still_owned)
    monkeypatch.setattr(claims, "cancelled_by_owner", lambda *, job_id: row.cancelled)
    monkeypatch.setattr(worker_drain, "_probe", None)
    return row


async def as_a_run(work, *, recheck_s=0.1):
    """`work` as application/pipeline_run runs a job's graph."""
    with ME.abandonment_watch(abandonment_watch_for(OWN, recheck_seconds=recheck_s)):
        return await run_unless_draining(work(), poll_seconds=0.02, cancel_grace_seconds=5)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with contextlib.suppress(OSError):
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    return True


def gone(pid: int, within: float = 15.0) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


# ------------------------------------------------------------------------------------------------ the run as a whole
async def test_a_cancel_stops_what_the_graph_is_doing(job):
    stopped = asyncio.Event()

    async def thinking():
        try:
            job.owned = False
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            stopped.set()
            raise
    with pytest.raises(JobGivenUp, match="cancelled by its owner"):
        await as_a_run(thinking)
    assert stopped.is_set()


async def test_a_job_another_worker_has_stops_too_and_says_which(job):
    job.cancelled = False

    async def thinking():
        job.owned = False
        await asyncio.sleep(60)
    with pytest.raises(JobGivenUp, match="no longer this worker's"):
        await as_a_run(thinking)


async def test_a_step_that_was_refused_ends_the_run_the_same_way(job):
    async def refused():
        job.owned = False
        await assert_not_given_up("reviewer model call")
    with pytest.raises(JobGivenUp, match="cancelled by its owner"):
        await as_a_run(refused, recheck_s=60)


async def test_a_worker_going_away_still_hands_its_job_back(job):
    async def refused():
        worker_drain.set_drain_probe(lambda: True)
        await assert_not_given_up("builder model call")
    with pytest.raises(WorkerDraining):
        await as_a_run(refused)


async def test_a_database_that_does_not_answer_stops_nothing(job):
    job.error = ConnectionError("restarting")

    async def work():
        await assert_not_given_up("build b1")
        await asyncio.sleep(0.4)
        return "meshed"
    assert await as_a_run(work) == "meshed" and job.asked > 1


async def test_a_fence_that_could_not_be_checked_is_not_called_a_cancel(job):
    async def unsure():
        raise StaleWorkerFenced("checkpoint write")
    with pytest.raises(StaleWorkerFenced):
        await as_a_run(unsure)


async def test_no_step_that_carries_on_after_an_error_carries_on_after_a_cancel(job):
    tried = []

    async def ladder():
        job.owned = False
        for size in (1, 2, 4):
            try:
                tried.append(size)
                await assert_not_given_up(f"mesh at {size} mm")
            except Exception:  # noqa: BLE001 - what is tested: the ladder's own catch
                continue
        return "meshed"
    with pytest.raises(JobGivenUp):
        await as_a_run(ladder, recheck_s=3600)
    assert tried == [1]


async def test_outside_a_run_nothing_is_asked(job):
    # (a chat answer, a page: no job of its own to have lost)
    job.owned = False
    await assert_not_given_up("chat model call")
    assert job.asked == 0


def test_the_watch_asks_again_at_once_before_something_new_and_never_forgets(job):
    watch = abandonment_watch_for(OWN, recheck_seconds=3600)
    with ME.abandonment_watch(watch):
        assert ME.abandonment_reason() is None
        job.owned = False
        assert ME.abandonment_reason() is None                          # (within the period: not asked)
        assert ME.job_given_up(fresh=True) == ME.CANCELLED_BY_OWNER
        asked = job.asked
        assert ME.abandonment_reason() == ME.CANCELLED_BY_OWNER          # what was learned is told to every other asker
        assert job.asked == asked


async def test_no_model_of_any_role_is_called_for_a_cancelled_job(job, monkeypatch):
    from meshpipeline.adapters.model_inference import router
    dialled = []

    async def execute(*a, **k):
        dialled.append(a)
        raise AssertionError("dialled")
    monkeypatch.setattr(router, "execute", execute)
    job.owned = False
    with ME.abandonment_watch(abandonment_watch_for(OWN)), pytest.raises(JobGivenUp, match="reviewer model call"):
        await router._run(SimpleNamespace(role="reviewer"), None, job_id="j")
    assert dialled == []


# ------------------------------------------------------------------------------------- every way a program runs here
CHILD = ("import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(300)']);"
         "open('pids.txt','w').write(str(p.pid));time.sleep(300)")


def _fea(argv, d):                  # a FEA solid, a gmsh or hex core child of Opus's routes
    from meshpipeline.engineer.routes.base import run_watched
    return run_watched(argv, log=d / "log", cwd=d, poll_s=0.05)


def _sheet(argv, d):                # the shell mesher
    from meshpipeline.engines.gmsh.shell_adapter import run_following
    here = os.getcwd()
    os.chdir(d)
    try:
        return run_following(argv, base_s=600, cap_s=600, folder=d, poll_s=0.05)
    finally:
        os.chdir(here)


def _hexcore(argv, d):              # a step of hex core
    from meshpipeline.engines.watched_step import run_step
    return run_step(argv, "volume", cwd=d, log_path=d / "log", poll_s=0.05)


def _foam(argv, d):                 # a Snappy or OpenFOAM step
    from meshpipeline.sandbox.safe_exec import run_guarded
    with open(d / "log", "wb") as out:
        return run_guarded(argv, stall_s=600, poll_s=0.05, cwd=d, stdout=out)


@posix
@pytest.mark.parametrize("runner", [_fea, _sheet, _hexcore, _foam])
def test_a_running_program_is_stopped_with_all_it_started_and_no_other_starts(job, tmp_path, runner):
    argv = [sys.executable, "-c", CHILD]
    pid_file = tmp_path / "pids.txt"

    def cancel():
        while not (pid_file.exists() and pid_file.read_text()):
            time.sleep(0.02)
        job.owned = False
    th = threading.Thread(target=cancel)
    th.start()
    t0 = time.monotonic()
    with ME.abandonment_watch(abandonment_watch_for(OWN, recheck_seconds=0.1)):
        with pytest.raises(JobGivenUp):
            runner(argv, tmp_path)
        th.join()
        assert time.monotonic() - t0 < 30 and gone(int(pid_file.read_text()))
        # ... and the next program of the same work is not started
        pid_file.unlink()
        with pytest.raises(JobGivenUp):
            runner(argv, tmp_path)
        assert not pid_file.exists()


RANKS = ("import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(300)'],start_new_session=True);"
         "open('pids.txt','w').write(str(p.pid));time.sleep(300)")


@posix
@pytest.mark.parametrize("runner", [_fea, _sheet, _hexcore, _foam])
def test_taking_a_ready_mesh_ends_that_build_alone_with_every_rank_of_it(job, tmp_path, runner):
    """The user takes a mesh that is ready (contracts/build_stop): the running build ends as a failed one does, never as
    a cancelled job; a program that leads a group of its own (an MPI rank) goes too."""
    from meshpipeline.contracts import build_stop as BS
    argv, pid_file = [sys.executable, "-c", RANKS], tmp_path / "pids.txt"

    def run():
        got = runner(argv, tmp_path)
        assert got[0] == BS.STOPPED         # (Opus's own children answer with a code; the engines' steps raise)
        raise BS.BuildStopped("as the others do")
    with ME.abandonment_watch(abandonment_watch_for(OWN, recheck_seconds=0.1)), \
            BS.watching(lambda: pid_file.exists() and bool(pid_file.read_text())):
        with pytest.raises(BS.BuildStopped):
            run()
        assert gone(int(pid_file.read_text())) and ME.job_given_up() is None
        with pytest.raises(BS.BuildStopped):        # (and nothing more is started for that build)
            run()


# ------------------------------------------------------------------------------------------ Opus's own run, real builds
def _opus(tmp_path, monkeypatch, *, slow_from):
    """Opus's run on a part: real gmsh builds, the n-th and later ones held open by a program of their own."""
    pytest.importorskip("gmsh")
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import Recorded, checker_passes, decide, derived, reply, session

    from meshpipeline.engineer import ws_registry as R
    from meshpipeline.engineer.routes import base as B
    R.load_all()
    # (the step pictures ask a real model for their views: not what is tested here)
    monkeypatch.setattr(R, "_hooks", {p: [h for h in hs if not h[0].endswith("stage_views_hook")]
                                      for p, hs in R._hooks.items()})
    line = {"id": "A1", "says": "blocks about 6 mm", "kind": "asked",
            "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 60}

    def size(mm):
        return ("set_size", {"where": ["all"], "size_mm": mm, "sources": {"size_mm": derived(f"try {mm} mm")}})
    eng = Recorded([reply(size(6.0), ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [line]}), ("build", {})),
                    reply(("look_views", {"show": ["iso"]}), decide("rebuild", "finer everywhere")),
                    reply(size(5.0), ("build", {}))],
                   when_empty=reply(("report", {"message": "Here is the mesh you asked for."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes())
    route = s._route()
    real, started = route.build, []

    def build(run_dir, bid, controls, **kw):
        started.append(bid)
        if int(bid[1:]) >= slow_from:
            d = run_dir / "builds" / bid
            d.mkdir(parents=True, exist_ok=True)
            code, took, _ = B.run_watched([sys.executable, "-c", CHILD], log=d / "slow.log", cwd=d, poll_s=0.05)
            return B.BuildResult(build_id=bid, ok=False, engine="gmsh", seconds=took, error=B.exit_words(code))
        return real(run_dir, bid, controls, **kw)
    monkeypatch.setattr(route, "build", build)

    # every call of Opus as it goes through the model router: asked for the job first, then dialled
    dialled = []

    async def ask(messages, tools=None, **kw):
        await assert_not_given_up("builder model call")
        dialled.append(len(messages))
        got = await eng(messages, tools, **kw)
        if ask.then is not None:
            ask.then(len(dialled))
        return got
    ask.then = None
    s.engineer = ask
    return s, ask, dialled, started


@posix
@pytest.mark.parametrize("at", [1, 2])
def test_a_cancel_in_the_middle_of_a_build(job, tmp_path, monkeypatch, at):
    s, _ask, dialled, started = _opus(tmp_path, monkeypatch, slow_from=at)
    pids = tmp_path / "run" / "builds" / f"b{at}" / "pids.txt"
    seen = {}

    def cancel():
        while not (pids.exists() and pids.read_text()):
            time.sleep(0.02)
        seen["calls"], seen["at"] = len(dialled), time.monotonic()
        job.owned = False
    th = threading.Thread(target=cancel)
    th.start()
    with pytest.raises(JobGivenUp, match="cancelled by its owner"):
        asyncio.run(as_a_run(lambda: s.turn("blocks about 6 mm")))
    th.join()
    assert time.monotonic() - seen["at"] < 20 and gone(int(pids.read_text()))
    # Opus was not asked again, nothing else was built, and what was built is still there
    assert len(dialled) == seen["calls"] and started == [f"b{i}" for i in range(1, at + 1)]
    if at == 2:
        assert s.s["builds"]["b1"]["ok"] is True and Path(s.s["builds"]["b1"]["mesh_path"]).is_file()


@posix
def test_a_cancel_between_two_builds(job, tmp_path, monkeypatch):
    s, ask, dialled, started = _opus(tmp_path, monkeypatch, slow_from=99)

    def cancel(calls):
        if calls == 3:                  # Opus has just asked for its second build
            job.owned = False
    ask.then = cancel
    # (the database is read once an hour here: only the question asked before the build can stop it)
    with pytest.raises(JobGivenUp, match="cancelled by its owner"):
        asyncio.run(as_a_run(lambda: s.turn("blocks about 6 mm"), recheck_s=3600))
    assert started == ["b1"] and len(dialled) == 3


# ------------------------------------------------------------------------------------------------- the run's own exit
def test_the_run_leaves_without_a_record_or_a_retry_before_the_crash_handler():
    from meshpipeline.application import pipeline_run
    tree = ast.parse(Path(pipeline_run.__file__).read_text(encoding="utf-8"))
    run = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_run_async")
    outer = next(n for n in run.body if isinstance(n, ast.Try) and any(
        isinstance(h.type, ast.Name) and h.type.id == "WorkerDraining" for h in n.handlers))
    names = [h.type.id for h in outer.handlers]
    assert names.index("JobGivenUp") < names.index("Exception")
    body = outer.handlers[names.index("JobGivenUp")].body
    calls = [ast.unparse(n.func) for b in body for n in ast.walk(b) if isinstance(n, ast.Call)]
    assert calls == ["jlog.warning"] and isinstance(body[-1], ast.Return)
