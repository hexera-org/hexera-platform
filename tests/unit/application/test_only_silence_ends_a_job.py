# Responsibility: Verify that only silence ends a job (docs/RULES.md TIME-5): a run goes on for as long as anything moves
#   in it - a mesher, a call of Opus in flight, a machine starting, the worker's own work - however long it has run and
#   whatever machine it moved to; and a silent one is told once per holder, gives back the mesh it has with the true
#   reason, and ends.
# Boundaries: a fake clock and one in-memory job row; the claim, the beat, the wait and the engineer's drive are the real
#   ones, Opus's turn and the mesh files are stood in for.
from __future__ import annotations

import asyncio
import importlib.util
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application import pipeline_budget as pb
from meshpipeline.contracts import job_silence, progress_clock
from meshpipeline.errors import FailureClass
from meshpipeline.persistence import lease as lease_mod
from meshpipeline.persistence.lease import ClaimResult, LeaseRepository
from meshpipeline.persistence.models import JobStatus

START = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
MIN, HOUR = 60.0, 3600.0
WHOLE = float(rtcfg.PIPELINE_TOTAL_TIMEOUT_SECONDS)
ENDED = "This run was ended because nothing moved in it for 17 minutes."


class _Clock:
    def __init__(self) -> None:
        self.t = START.timestamp()

    def time(self) -> float:
        return self.t

    def monotonic(self) -> float:
        return self.t - START.timestamp() + 5000.0

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.t, tz=UTC)

    @property
    def ran(self) -> float:
        return self.t - START.timestamp()


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    fake = SimpleNamespace(time=c.time, monotonic=c.monotonic)
    monkeypatch.setattr(progress_clock, "time", fake)
    monkeypatch.setattr(pb, "time", fake)
    monkeypatch.setattr(job_silence, "_WAITING", [])
    progress_clock.reset()
    pb._EXTENDED.clear()
    yield c
    progress_clock.reset()
    pb._EXTENDED.clear()


class _Life:
    """The worker's own work: a sign at each look while `works`."""

    works = False

    def poll(self):
        return "cpu" if self.works else None


class _Job:
    """One job row, claimed and kept alive by the real lease code, one beat a minute."""

    def __init__(self, clock, monkeypatch) -> None:
        fence = SimpleNamespace(fingerprint=lambda *a: ":".join(map(str, a)), revoke=lambda *a: True,
                                refresh=lambda *a: True, heal=lambda *a: True)
        monkeypatch.setattr(lease_mod, "_fence_ops", lambda: fence)
        self.clock, self.life, self.repo, self.last_beat = clock, _Life(), LeaseRepository(), True
        self.row = SimpleNamespace(
            id=uuid.uuid4(), status=JobStatus.pending, execution_generation=0, active_worker_token=None,
            execution_claim_epoch=0, owning_backend=None, pipeline_execution_id=None, lease_acquired_at=None,
            lease_heartbeat_at=None, lease_expires_at=None, started_at=None, pipeline_deadline_at=None, updated_at=None)

    async def execute(self, stmt):
        changed = getattr(stmt, "_values", None)
        if changed:                                            # the hand-back's update of the row
            for col, bind in changed.items():
                setattr(self.row, col.name, getattr(bind, "value", bind))
            return SimpleNamespace(rowcount=1)
        return SimpleNamespace(scalar_one_or_none=lambda: self.row)

    async def flush(self) -> None:
        pass

    async def taken(self) -> None:
        """A worker takes the job, as pipeline_run does: the claim, a new run's clock, the watch."""
        result, self.own = await self.repo.claim_execution(self, self.row.id, worker_token=uuid.uuid4(),
                                                           backend="celery", now=self.clock.now())
        assert result is ClaimResult.acquired_new_generation
        progress_clock.reset()
        pb._EXTENDED.clear()
        self.deadline = self.row.pipeline_deadline_at.timestamp()
        self.watch = pb.SilenceWatch(self.deadline, life=self.life)

    async def beat(self) -> bool:
        to = self.watch.look()
        self.last_beat = await self.repo.heartbeat(
            self, self.own, now=self.clock.now(),
            extend_deadline_to=None if to is None else datetime.fromtimestamp(to, tz=UTC))
        if self.last_beat and to is not None:
            pb.extend(self.deadline, to)
        return self.last_beat

    async def goes_on(self, seconds: float) -> None:
        """`seconds` pass, a beat each minute, and every beat keeps the lease."""
        for _ in range(round(seconds / MIN)):
            self.clock.t += MIN
            assert await self.beat(), f"the lease was refused {self.clock.ran / HOUR:.2f} h in"
            await asyncio.sleep(0)

    async def opus_answers(self, seconds: float, *, limit: float = 30 * MIN) -> None:
        with progress_clock.waiting(limit):
            await self.goes_on(seconds)

    async def mesher_runs(self, seconds: float) -> None:
        for _ in range(round(seconds / MIN)):
            progress_clock.touch()
            await self.goes_on(MIN)

    async def kept_for(self, *, at_most: float) -> float:
        """How long the beats go on keeping the lease, in seconds."""
        since = self.clock.t
        while self.clock.t - since < at_most:
            self.clock.t += MIN
            if not await self.beat():
                break
        return self.clock.t - since


@pytest.fixture
def job(clock, monkeypatch):
    return _Job(clock, monkeypatch)


# ------------------------------------------------------------------------------------------------ the whole run
gmsh_needed = pytest.mark.skipif(importlib.util.find_spec("gmsh") is None, reason="needs gmsh")


@contextmanager
def _engineer(tmp_path, monkeypatch, turn):
    """The engineer's real drive on a staged part, with Opus's turn stood in for: what it says and what it writes."""
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import Recorded, checker_passes
    from tests.unit.engineer.test_engineer_live import _Run, _stage

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import ports
    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines import fea_engineer as FE
    said: list[str] = []
    written: list[dict] = []

    async def asay(publish, text, *, op_id="", quoted=()):
        said.append(text)
        return True
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": Recorded([]))
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    monkeypatch.setattr(EngineerSession, "turn", turn)
    monkeypatch.setattr(FE.EngineerJob, "deliver", lambda self, ws, mesh, **kw: written.append({"mesh": mesh, **kw}))
    ws = tmp_path / "ws"
    _stage(SP.bracket_with_holes(tmp_path), ws)
    state = {"purpose": "structural", "user_notes": [{"text": "Mesh it.", "source": "chat", "turn": 1}]}

    def drive():
        return FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run())
    yield drive, said, written


def _built(session, tmp_path, bid: str) -> str:
    mesh = tmp_path / f"{bid}.msh"
    mesh.write_text("$MeshFormat")
    session.s["builds"][bid] = {"ok": True, "mesh_path": str(mesh), "controls": []}
    session.t["best"] = bid
    session.t.setdefault("builds", []).append(bid)
    return str(mesh)


@gmsh_needed
async def test_nine_hours_of_long_answers_and_one_lost_machine_end_with_the_mesh(clock, job, tmp_path, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome

    # the first machine: two and a half hours, then it goes away and the job waits forty minutes for the next one
    await job.taken()
    for _ in range(5):
        await job.opus_answers(29 * MIN)
        await job.goes_on(MIN)
    assert await job.repo.hand_back(job, job.own, now=clock.now()) is True
    assert job.row.status == JobStatus.pending
    clock.t += 40 * MIN
    await job.taken()
    assert job.deadline == pytest.approx(clock.t + WHOLE), "the run on the new machine did not get its whole time"
    second = clock.t
    last: list[str] = []

    async def turn(self, words, **kw):
        self.t = {"best": None}
        while clock.t - second < 6.6 * HOUR:
            last[:] = [f"b{len(self.t.get('builds') or ()) + 1}"]
            await job.opus_answers(29 * MIN)          # one long answer
            await job.mesher_runs(20 * MIN)           # one build
            mesh = _built(self, tmp_path, last[0])
            await job.goes_on(15 * MIN)               # a quiet step inside the window
        return TurnOutcome(messages=["Done."], delivered=last[0], mesh_path=mesh)

    with _engineer(tmp_path, monkeypatch, turn) as (drive, said, written):
        ok, _marker, _outcome = await drive()
    assert clock.ran > 9 * HOUR and clock.t - second > WHOLE
    assert ok is True and [w["delivered"] for w in written] == last
    assert written[0]["report"] == "Done." and ENDED not in " ".join(said)
    # (past its six hours a run that goes on is never out of time)
    assert not pb.is_exhausted(job.deadline)


@gmsh_needed
async def test_a_silent_run_ends_after_its_quiet_time_and_gives_back_the_mesh_it_has(clock, job, tmp_path, monkeypatch):
    await job.taken()
    quiet_since: list[float] = []

    async def turn(self, words, **kw):
        self.t = {"best": None}
        await job.mesher_runs(WHOLE + 30 * MIN)
        _built(self, tmp_path, "b1")
        progress_clock.touch()
        quiet_since.append(clock.t)
        await asyncio.Event().wait()                  # nothing ever moves again

    with _engineer(tmp_path, monkeypatch, turn) as (drive, _said, written):
        run = asyncio.ensure_future(drive())
        while not quiet_since:
            await asyncio.sleep(0.01)
            assert not run.done(), run.result()
        while job_silence._WAITING and clock.t - quiet_since[0] < 3 * HOUR:
            assert not run.done() and not written, "ended inside its quiet time"
            clock.t += MIN
            assert await job.beat(), "the lease was refused before the run could give back its mesh"
        ended = clock.t - quiet_since[0]
        ok, _marker, _outcome = await run
    assert pb.PROGRESS_GRACE_S < ended <= pb.PROGRESS_GRACE_S + 2 * MIN
    assert ok is True and [w["delivered"] for w in written] == ["b1"]
    told = written[0]["report"]
    assert re.search(r"This run was ended because nothing moved in it for 1[78] minutes\.", told), told
    assert "delivered as it stands" in told and "not reviewed" in told
    assert "out of time" not in told and written[0]["floor"]["reviewed"] is False
    # ...and there is time to write that mesh: giving back is the run going on again
    assert await job.beat() and not pb.is_exhausted(job.deadline)


@gmsh_needed
async def test_a_silent_run_with_no_mesh_says_so_and_why(clock, job, tmp_path, monkeypatch):
    from meshpipeline.engines import fea_engineer as FE
    await job.taken()

    async def turn(self, words, **kw):
        self.t = {"best": None}
        clock.t += WHOLE + HOUR
        assert await job.beat()
        await asyncio.Event().wait()

    with _engineer(tmp_path, monkeypatch, turn) as (drive, said, written):
        ok, _marker, _outcome = await drive()
    assert not ok and not written
    assert FE.QUIET_BEFORE_BUILD.format(why=ENDED) in said


# ------------------------------------------------------------------------------------------ what counts as going on
async def test_a_call_of_opus_counts_only_within_its_own_limit(clock, job):
    await job.taken()
    clock.t += WHOLE - MIN
    with progress_clock.waiting(30 * MIN):
        await job.goes_on(30 * MIN)
        # past its own limit it is silence, and the quiet time runs from there
        assert await job.kept_for(at_most=5 * HOUR) == pytest.approx(pb.PROGRESS_GRACE_S, abs=2 * MIN)
    assert job.last_beat is False


async def test_a_run_waiting_ten_hours_for_opus_meets_its_own_second_delivery_and_goes_on_once(clock, job):
    # the broker gives an unfinished task out again after its visibility window: the copy steps aside, the run goes on
    from meshpipeline.adapters.pipeline_execution.celery_app import BROKER_VISIBILITY_TIMEOUT_SECONDS as AGAIN
    from meshpipeline.contracts.model_inference import ModelRoundResult, ProviderAttemptInfo
    from meshpipeline.contracts.model_routing import FailureCategory
    from meshpipeline.engineer.reach import Reach
    await job.taken()
    since, copies, chat, beats = clock.t, [], [], [clock.t]

    async def sleep(seconds: float) -> None:
        clock.t += seconds
        while clock.t - beats[0] >= MIN:                # the worker's own beat, one a minute
            beats[0] += MIN
            assert await job.beat(), f"the lease was refused {job.clock.ran / HOUR:.2f} h in"
        if not copies and clock.t - since > AGAIN:
            copies.append(await job.repo.claim_execution(job, job.row.id, worker_token=uuid.uuid4(), backend="celery",
                                                         now=clock.now()))

    async def once() -> ModelRoundResult:
        if clock.t - since < 10 * HOUR:
            return ModelRoundResult(failure_marker="down", provider=ProviderAttemptInfo(
                category=FailureCategory.SERVICE_UNAVAILABLE.value))
        return ModelRoundResult(assistant_text="Here I am.")

    async def nothing(_words: str) -> None: ...

    async def said(words: str, waiting: bool) -> None:
        chat.append(waiting)
    way = Reach(left=lambda: False, line=nothing, said=said, keep=lambda: None, ready=lambda: False, job=lambda: "",
                clock=clock.monotonic, sleep=sleep)
    answer = await way.ask(once)
    assert answer is not None and answer.ok and clock.t - since > AGAIN
    assert copies == [(ClaimResult.active_lease_conflict, None)]
    assert job.row.status == JobStatus.running and job.row.execution_generation == 1
    assert chat == [True, False], "the chat hears once that the run waits and once that it goes on"


async def test_the_pause_after_a_call_that_ran_out_is_not_the_end_of_the_run(clock, job):
    await job.taken()
    clock.t += WHOLE - MIN
    with progress_clock.waiting(30 * MIN):
        await job.goes_on(30 * MIN)
    await job.goes_on(2 * MIN)                        # the wait before the next try


async def test_the_router_counts_a_call_in_flight(clock):
    from meshpipeline.adapters.model_inference import routing as RT
    seen: list[float | None] = []

    async def invoke(target):
        clock.t += 25 * MIN
        seen.append(progress_clock.seconds_since())
        return "answer", RT.Usage()
    route = SimpleNamespace(retry=SimpleNamespace(max_attempts=1), timeout_s=1800.0, total_deadline_s=None, role="t")
    budget = SimpleNamespace(cap=lambda s: s, expired=lambda: False)
    out = await RT._attempt_target(route, SimpleNamespace(label="t"), invoke, None, budget)
    assert out[0] == "answer" and seen == [0.0]


async def test_the_workers_own_work_keeps_its_job(clock, job):
    # hours of reading, checking or writing in the worker itself: no mesher, no call, only its CPU
    await job.taken()
    job.life.works = True
    clock.t += WHOLE - MIN
    await job.goes_on(3 * HOUR)
    job.life.works = False
    assert await job.kept_for(at_most=2 * HOUR) == pytest.approx(pb.PROGRESS_GRACE_S, abs=2 * MIN)


async def test_nothing_ends_a_job_inside_its_first_six_hours(clock, job):
    await job.taken()
    await job.goes_on(WHOLE - MIN)


# ------------------------------------------------------------------------------------------------ who is told
async def test_the_innermost_holder_is_told_first_and_each_only_once(clock):
    said: list[str] = []

    async def inner():
        try:
            await job_silence.unless_silent(asyncio.Event().wait())
        except job_silence.JobSilent:
            said.append("the turn")
            await asyncio.Event().wait()              # giving back hangs too
    outer = asyncio.ensure_future(job_silence.unless_silent(inner(), unwind_s=0.5))
    await asyncio.sleep(0.05)
    assert job_silence.end(1020.0) is True
    while not said:
        await asyncio.sleep(0.01)
    assert not outer.done() and job_silence.end(1020.0) is True
    with pytest.raises(job_silence.JobSilent):
        await outer
    assert job_silence.end(1020.0) is False           # nobody is left: the lease is refused, as before


async def test_a_run_that_ends_by_itself_is_never_told(clock):
    async def work():
        return "mesh"
    assert await job_silence.unless_silent(work()) == "mesh"
    assert job_silence.end(1020.0) is False


async def test_a_cancel_from_outside_stops_the_work_before_it_goes_on(clock):
    order: list[str] = []

    async def work():
        try:
            await asyncio.Event().wait()
        finally:
            order.append("the work unwound")
    task = asyncio.ensure_future(job_silence.unless_silent(work()))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert order == ["the work unwound"] and job_silence.end(1.0) is False


# --------------------------------------------------------------------------- outside Opus's turn: the run's own ends
def _log():
    return SimpleNamespace(error=lambda *a, **k: None, warning=lambda *a, **k: None)


class _Hangs:
    def __init__(self, saved):
        self.saved = saved

    async def ainvoke(self, graph_input, config=None, **_):
        await asyncio.Event().wait()

    async def aget_state(self, config):
        return SimpleNamespace(values=self.saved)


async def _goes_quiet(work):
    task = asyncio.ensure_future(work)
    while not job_silence._WAITING:
        await asyncio.sleep(0.01)
    assert job_silence.end(1020.0)
    return await task


async def test_a_mesh_the_checks_passed_is_delivered_when_the_run_goes_quiet_after_them(clock, monkeypatch):
    from tests.unit.agents.intake import kept_part

    from meshpipeline.application import execution_publisher as EP
    from meshpipeline.application import post_gate_rescue as R
    from meshpipeline.application.terminal_finalize import classify_crash
    lines: list[str] = []

    async def anote(text, *, op_id=""):
        lines.append(text)
    monkeypatch.setattr(EP, "execution_publisher", lambda job_id, agent="": SimpleNamespace(anote=anote))
    passed = kept_part.older_run({"job_id": "j", "executor_success": True, "executor_failed_gate": "",
                                  "reviewer_verdict": "PASS", "engine": "cfmesh", "purpose": "internal_flow"})
    out = await _goes_quiet(R.run_to_end(_Hangs(passed), {}, {}, jlog=_log()))
    assert out["executor_success"] is True
    assert lines == [f"{ENDED} The mesh it had finished is delivered."]
    # nothing had passed yet: the job ends, told as what happened
    with pytest.raises(job_silence.JobSilent) as got:
        await _goes_quiet(R.run_to_end(_Hangs({"executor_success": False}), {}, {}, jlog=_log()))
    crash = classify_crash(got.value)
    assert crash.failure_class is FailureClass.WENT_QUIET and "stopped moving" in crash.user_message
    assert "out of time" not in crash.user_message


def test_a_job_that_lost_its_worker_late_is_run_again_with_its_whole_time():
    # until 22 Dec a job lost in its last half hour was failed instead
    from meshpipeline.application.maintenance.cleanup import rerun_eligible
    row = SimpleNamespace(status=JobStatus.running, lease_expires_at=START, pipeline_dispatch_state="submitted",
                          dispatch_payload={"schema_version": 1}, pipeline_deadline_at=START - timedelta(minutes=5))
    assert rerun_eligible(row, START) is True
