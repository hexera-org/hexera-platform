# Responsibility: Verify that a flow run's time limits never start a second copy of an attempt's own work, and that an
# attempt is stopped only when nothing moves in it, whatever mesh the run already holds (docs/RULES.md TIME-26, TIME-5).
# Boundaries: agents/builder/invoke (the rules plan after a timeout), agents/builder/executor's tool-work marker and the
# attempt's own wait; nothing native runs and no clock decides.
from __future__ import annotations

import asyncio
import threading
import time
import types

import pytest

import meshpipeline.agents.builder.agent as agent
import meshpipeline.agents.builder.attempt_capture as attempt_capture
import meshpipeline.agents.builder.executor as executor
import meshpipeline.agents.builder.invoke as invoke
import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.contracts import work_limits as W
from meshpipeline.engines import determinism as det

# #
# TIME-26: no second copy of the work beside an attempt whose own work outlived its guard
# #


@pytest.fixture
def _node(monkeypatch):
    from tests.execution_publisher_double import install
    install(monkeypatch, agent)
    monkeypatch.setattr(attempt_capture, "TrainingLogger",
                        lambda job_id, *a, **k: types.SimpleNamespace(log=lambda kind, **kw: None))

    def run(tmp_path, loop):
        import meshpipeline.agents.builder.loop as builder_loop
        monkeypatch.setattr(builder_loop, "_run_tool_loop", loop)
        monkeypatch.setattr(invoke, "get_spec", lambda *_a, **_k: types.SimpleNamespace(build_driver=None),
                            raising=False)
        state = {"job_id": "job-t26", "engine": "cfmesh", "retry_count": 0, "builder_mode": "initial",
                 "geometry": {}, "request_txt": "author a mesh", "review_brief_txt": "criteria",
                 "intake_patches": [{"name": "wall", "type": "wall"}], "openfoam_workspace": str(tmp_path),
                 "dimensionality": "3D", "purpose": "internal_flow", "engine_params": {}}
        return asyncio.run(agent.node_builder(state))
    return run


def test_an_attempt_whose_own_work_outlived_its_guard_is_the_guard_s_trip_not_a_rules_plan_copy(tmp_path, _node):
    calls: list[bool] = []
    release = threading.Event()
    workers: list[threading.Thread] = []

    async def _loop(messages, workspace, **kw):
        calls.append(kw.get("provider_call") is not None)
        if kw.get("provider_call") is not None:
            return "Submitted by the rules plan.", list(messages)
        # the attempt's staging is still working in its thread when the loop's guard runs out
        started = threading.Event()

        def _work():
            started.set()
            release.wait(30)
        t = threading.Thread(target=executor._working, args=(workspace, _work), daemon=True)
        t.start()
        workers.append(t)
        started.wait(5)
        raise TimeoutError()
    try:
        out = _node(tmp_path, _loop)
    finally:
        release.set()
        for t in workers:
            t.join(5)
    assert calls == [False], "the rules plan started a second copy beside the work still running"
    trips = det.guard_trips(out["openfoam_workspace"])
    assert trips and trips[-1]["where"] == "builder.attempt", trips
    assert not executor.tool_work_running(out["openfoam_workspace"]), "the marker outlived the work"


def test_an_ai_builder_that_ran_out_of_time_on_its_own_is_still_built_by_the_rules_plan(tmp_path, _node):
    # AIG-1 is unchanged when no tool work is still running: the model's own time ran out
    calls: list[bool] = []

    async def _loop(messages, workspace, **kw):
        calls.append(kw.get("provider_call") is not None)
        if kw.get("provider_call") is not None:
            return "Submitted by the rules plan.", list(messages)
        raise TimeoutError()
    _node(tmp_path, _loop)
    assert calls == [False, True]


def test_the_tool_work_marker_counts_each_call_until_its_thread_really_ends(tmp_path):
    go = threading.Event()
    t = threading.Thread(target=executor._working, args=(tmp_path, go.wait, 10), daemon=True)
    t.start()
    for _ in range(100):
        if executor.tool_work_running(tmp_path):
            break
        time.sleep(0.01)
    assert executor.tool_work_running(tmp_path)
    go.set()
    t.join(5)
    assert not executor.tool_work_running(tmp_path)
    # an error in the work still clears it
    with pytest.raises(ValueError):
        executor._working(tmp_path, int, "x")
    assert not executor.tool_work_running(tmp_path)


# #
# TIME-5: an attempt nothing moves in is stopped, and only that stops one
# #


def test_an_attempt_nothing_moves_in_is_stopped_and_says_for_how_long(tmp_path, monkeypatch):
    # a staging or a measure that hangs outside a mesher: the driver never comes back (contracts/job_silence)
    from tests.execution_publisher_double import install

    from meshpipeline.contracts import job_silence
    install(monkeypatch, agent)
    monkeypatch.setattr(attempt_capture, "TrainingLogger",
                        lambda job_id, *a, **k: types.SimpleNamespace(log=lambda kind, **kw: None))
    ran: list[str] = []

    async def _hangs(workspace, st, *, job_id, publish, source_path, run):
        ran.append("started")
        asyncio.get_running_loop().call_later(0.05, job_silence.end, 1020.0)
        await asyncio.Event().wait()
        ran.append("finished")
        return True, "authored", run.outcome(produced_deliverable=True)
    monkeypatch.setattr(invoke, "get_spec", lambda *_a, **_k: types.SimpleNamespace(build_driver=_hangs),
                        raising=False)
    state = {"job_id": "job-quiet", "engine": "snappy", "retry_count": 1, "builder_mode": "retry",
             "geometry": {}, "request_txt": "author a mesh", "review_brief_txt": "criteria",
             "intake_patches": [{"name": "wall", "type": "wall"}], "openfoam_workspace": str(tmp_path),
             "dimensionality": "3D", "purpose": "internal_flow", "engine_params": {}}
    out = asyncio.run(agent.node_builder(state))
    assert ran == ["started"]
    trip = det.guard_trips(out["openfoam_workspace"])[-1]
    assert (trip["where"], trip["rule"], trip["quiet_s"]) == ("builder.attempt", W.TIME_JOB_GUARD, 1020.0), trip
    assert "guard_s" not in trip and W.ends_attempt(trip)
    assert W.trip_words(trip) == "the attempt was ended because nothing moved in it for 17 minutes"


def test_an_attempt_that_goes_on_is_never_stopped_for_a_kept_mesh(tmp_path, _node, monkeypatch):
    # until 22 Dec an attempt after a kept mesh was cut at the run's deadline less half an hour
    from meshpipeline.engines import resolution_policy as rp
    monkeypatch.setattr(rp, "deliverable_sound", lambda state: {"attempt": 1})
    seen: list[int] = []

    async def _loop(messages, workspace, **kw):
        seen.append(int(kw.get("loop_timeout") or 0))
        return "done", list(messages)
    _node(tmp_path, _loop)
    assert seen == [min(bcfg.BUILDER_LOOP_TIMEOUT, bcfg.BUILDER_TOTAL_TIMEOUT_SECONDS)]
