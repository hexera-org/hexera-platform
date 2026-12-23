# Responsibility: A RUN'S STATE AS OPUS IS GIVEN IT comes from the job's row: "going" and "handed over" are the row's words for
#   every status the ledger has; a row that cannot be read is said as not known; the mesh being gone over is only the one Opus
#   chose since the run last began again; a run that waits on the user says so.
# Boundaries: pure (application/run_state.state_of) and the row's reader with a ledger in memory.
# Collaborates with: application/run_state.py, application/build_ledger_record.STATUS_WORDS, application/build_mesh.WITH_MESH.
from __future__ import annotations

import asyncio

import pytest

from meshpipeline.application import build_ledger as BL
from meshpipeline.application import build_ledger_record as R
from meshpipeline.application import run_state as RS
from meshpipeline.application.build_mesh import WITH_MESH

T0 = 1_800_000_000.0
TRACE = {"done": True, "delivered": "b2", "written_at": T0 + 50,
         "builds": [{"id": "b1", "elements": 5}, {"id": "b2", "elements": 9, "numbers": {"quality": {"min": 0.3}},
                                                  "checklist": [{"id": "A1", "says": "about 2 mm", "passed": False},
                                                                {"id": "A2", "says": "no slivers", "passed": True}]}]}


def _iso(t):
    from datetime import UTC, datetime
    return datetime.fromtimestamp(t, UTC).isoformat()


def _row(status, **more):
    return {"number": 4, "job_id": "j1", "status": status, "status_words": R.STATUS_WORDS[status], "started_at": _iso(T0), **more}


def _review(at=T0 + 60):
    return [{"type": "attempt", "stage": "builder", "n": 1, "of": 4, "ts": _iso(T0 + 1)},
            {"type": "stage", "stage": "reviewer", "ts": _iso(at)}]


@pytest.mark.parametrize("status", sorted(R.STATUS_WORDS))
def test_whether_it_goes_on_and_was_handed_over_is_the_rows_word(status):
    got = RS.state_of(_row(status, ended_at=None if status == "building" else _iso(T0 + 90)), events=_review(), trace=TRACE,
                      now=T0 + 120)
    assert got["going"] is (status == "building") and got["handed_over"] is (status in WITH_MESH)
    assert got["status"] == R.STATUS_WORDS[status] and got["their_build"] == "#4"
    if status == "building":
        assert got["running_for"] == {"seconds": 120, "minutes": 2.0}
        assert got["step"] == {"name": "Reviewing the mesh", "for": {"seconds": 60, "minutes": 1.0}}
        assert got["in_review"] == {"build": "b2", "elements": 9, "quality": {"min": 0.3}, "asked_and_not_met": ["about 2 mm"]}
    else:
        assert got["took"] == {"seconds": 90, "minutes": 1.5} and not {"step", "in_review", "running_for"} & set(got)


def test_a_row_nobody_could_read_is_never_an_end_nor_a_hand_over():
    got = RS.state_of(None, events=_review(), trace=TRACE, now=T0 + 120)
    assert got["going"] is None and "handed_over" not in got and "status" not in got


def test_a_mesh_chosen_before_the_run_began_again_is_not_the_one_gone_over():
    again = [*_review(), {"type": "attempt", "stage": "builder", "n": 2, "of": 4, "ts": _iso(T0 + 70)}]
    assert "in_review" not in RS.state_of(_row("building"), events=again, trace=TRACE, now=T0 + 80)
    assert "in_review" in RS.state_of(_row("building"), events=again, trace={**TRACE, "written_at": T0 + 75}, now=T0 + 80)
    # another machine took the run up with the mesh already chosen, and is in its checks again: that mesh is the one
    moved = [*_review(), {"type": "note", "stage": "", "text": "moved", "ts": _iso(T0 + 70)},
             {"type": "stage", "stage": "executor", "ts": _iso(T0 + 75)}]
    assert "in_review" not in RS.state_of(_row("building"), events=moved[:-1], trace=TRACE, now=T0 + 80)
    assert RS.state_of(_row("building"), events=moved, trace=TRACE, now=T0 + 80)["in_review"]["build"] == "b2"


@pytest.mark.parametrize("written, said", [(65, False), (72, False), (78, False), (85, True)])
def test_a_trace_the_machine_it_moved_from_wrote_is_never_the_runs(monkeypatch, written, said):
    """That machine may write it once more as it goes, after the move was said: until the next one is up it is no sign that
    anything runs, and after that only what was written since then is the run's."""
    from meshpipeline.application import build_graph as BG
    log = [*_review(), {"type": "note", "stage": "", "text": "moved", "ts": _iso(T0 + 70)}]
    if written != 72:
        log += [{"type": "stage", "stage": "geometry_admission", "ts": _iso(T0 + 80)}]

    async def events(_job):
        return log

    async def row(_sid, _job):
        return _row("building")

    async def status(_job):
        return ""
    monkeypatch.setattr(BG, "aevents", events)
    monkeypatch.setattr(BG, "read_trace", lambda _job: {**TRACE, "written_at": T0 + written})
    monkeypatch.setattr(RS, "row_of", row)
    monkeypatch.setattr(RS, "_job_status", status)
    got, trace, _log = asyncio.run(RS.read("s", "j1"))
    assert bool(trace) is said and ("in_review" in got) is said and ("waits" in got) is (written == 72)


def test_a_run_that_waits_on_the_user_says_so():
    got = RS.state_of(_row("building"), events=_review(), now=T0 + 80, job_status=RS.PARKED)
    assert got["going"] is True and got["waits_for_them"]


def test_the_parked_status_is_the_jobs_own_word():
    from meshpipeline.persistence.models import JobStatus
    assert RS.PARKED in {s.value for s in JobStatus} and R.status_of(RS.PARKED, None) == RS.GOING


def test_the_row_is_found_by_its_job_and_a_broken_ledger_gives_none():
    class Ledger:
        def list_builds(self, sid, *, study_id=None):
            if sid == "broken":
                raise RuntimeError("no database")
            return [_row("passed"), {**_row("building"), "job_id": "j2", "number": 5}]
    was = BL.use(Ledger())
    try:
        assert asyncio.run(RS.row_of("s1", "j2"))["number"] == 5
        assert asyncio.run(RS.row_of("s1", "j9")) is None and asyncio.run(RS.row_of("broken", "j2")) is None
    finally:
        BL.use(was)
