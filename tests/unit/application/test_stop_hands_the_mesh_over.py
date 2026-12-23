# Responsibility: Verify the owner's Stop (Areen, 22 Dec: at every end the best valid mesh is delivered): a run with a mesh ready
#   hands it over and ends by itself; with none ready, pressed again, or at once, the job is cancelled as before.
# Boundaries: the authority's choice and the run's own trace; how the run hands the mesh over is tests/unit/engineer/test_run_ends.
# Collaborates with: application/job_cancel.py, application/run_state.py, engineer/ready_mesh.py.
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from meshpipeline.application import build_graph, job_cancel, run_state
from meshpipeline.engineer import ready_mesh
from meshpipeline.persistence.models import JobStatus

JOB = uuid.uuid4()
OWNER = "engineer@example.com"


class _Db:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Jobs:
    def __init__(self, status=JobStatus.running):
        self.status = status

    async def get_for_owner(self, _db, job_id, owner_id, *, organization_id=""):
        return SimpleNamespace(id=job_id, status=self.status) if owner_id == OWNER else None


@pytest.fixture
def run(monkeypatch):
    """A run as its trace and its events tell it, and what was cancelled."""
    seen = SimpleNamespace(trace={"ready": [{"build": "b1"}], "written_at": 2000.0}, events=[], marks=[], cancelled=[])

    async def events(_job):
        return seen.events

    async def cancel(job_id, **kw):
        seen.cancelled.append((job_id, kw["reason"]))
        return job_cancel.CancelOutcome(job_cancel.CancelResult.cancelled, JobStatus.cancelled, kw["reason"])

    def ask(job_id, *, words, why, **_kw):
        seen.marks.append({"words": words, "why": why})
        return {**seen.marks[0], "first": len(seen.marks) == 1}
    monkeypatch.setattr(build_graph, "read_trace", lambda _job: seen.trace)
    monkeypatch.setattr(build_graph, "aevents", events)
    monkeypatch.setattr(run_state.RR, "step_of", lambda ev: ev[0] if ev else {})
    monkeypatch.setattr(job_cancel, "cancel_job", cancel)
    monkeypatch.setattr(ready_mesh, "ask", ask)
    return seen


async def _stop(owner=OWNER, status=JobStatus.running, **kw):
    return await job_cancel.stop_job(JOB, owner_id=owner, session_factory=_Db, job_repo=_Jobs(status), **kw)


async def test_a_run_with_a_mesh_ready_hands_it_over(run):
    out = await _stop(reason="good enough")
    assert out.result is job_cancel.CancelResult.finishing and out.status is JobStatus.running
    assert run.cancelled == [] and run.marks[0]["why"] == ready_mesh.BY_STOP and "good enough" in run.marks[0]["words"]


async def test_pressed_again_or_at_once_it_ends_now(run):
    await _stop()
    assert (await _stop(reason="now")).result is job_cancel.CancelResult.cancelled and len(run.cancelled) == 1
    assert (await _stop(at_once=True)).result is job_cancel.CancelResult.cancelled and len(run.marks) == 2


@pytest.mark.parametrize("trace,events", [
    ({}, []), ({"ready": [], "written_at": 2000.0}, []),
    # made on a machine the run has left: the run began again after this trace was written
    ({"ready": [{"build": "b1"}], "written_at": 2000.0}, [{"begun_again_at": 3000.0}])])
async def test_with_nothing_to_give_it_is_cancelled(run, trace, events):
    run.trace, run.events = trace, events
    assert (await _stop()).result is job_cancel.CancelResult.cancelled and run.marks == []


async def test_a_mesh_of_the_run_as_it_runs_now_is_given(run):
    run.events = [{"begun_again_at": 1000.0}]
    assert (await _stop()).result is job_cancel.CancelResult.finishing


@pytest.mark.parametrize("owner,status", [("someone@else.com", JobStatus.running), (OWNER, JobStatus.pending),
                                          (OWNER, JobStatus.succeeded)])
async def test_only_the_owners_running_job_is_asked_for_its_mesh(run, owner, status):
    await _stop(owner=owner, status=status)
    assert run.marks == [] and len(run.cancelled) == 1      # (what may not be cancelled is refused there)
