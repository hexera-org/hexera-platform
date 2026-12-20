# Responsibility: Verify a stop where the AI mesh engineer ASKED THE USER A QUESTION is no engine failure: the driver's
#       marker reaches the graph as a declared stop, and a run holding that stop ends waiting on the answer - no other
#       engine, no wrap rung. A REAL failure of the engineer (no mesh, no question) still reaches the fallback ladder
#       and the wrap rung: the rail that a valid mesh is always delivered.
# Boundaries: agents/builder/invoke (the driver's marker), pipeline/graph.route_after_builder, pipeline/cfd_wrap.why_not,
#       pipeline/engine_fallback.decide; the driver is a stub, no mesher runs.
from __future__ import annotations

import asyncio
import types

import pytest

import meshpipeline.agents.builder.invoke as invoke
from meshpipeline.engines import cfd_engineer as CE
from meshpipeline.pipeline import cfd_wrap as W
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline.graph import route_after_builder


def _driver(marker: str):
    async def _drive(workspace, state, *, job_id, publish, source_path, run):
        return False, marker, run.outcome(produced_deliverable=False, exhausted=True, failure_marker=marker)
    return _drive


def _stop_of(marker: str, monkeypatch, tmp_path) -> str:
    monkeypatch.setattr("meshpipeline.agents.loop.diagnostics.emit", lambda rec: {})
    attempt = types.SimpleNamespace(engine="bodyfit", mode="initial", workspace=tmp_path, source_path="")
    _authored, _text, stop = asyncio.run(invoke._run_engine_driver(
        _driver(marker), attempt, {"retry_count": 0}, job_id="j-asked", publish=None, timeout_s=60))
    return stop


def _opus_cfd(**over) -> dict:
    # the engineer's CFD run after its attempt: bodyfit, the system's pick confirmed, nothing on disk
    st = {"job_id": "j-asked", "engine": "bodyfit", "engine_source": lad.SOURCE_SUGGESTED, "purpose": "external_cfd",
          "input_kind": "body-surface", "dimensionality": "3D",
          "intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}],
          "engine_params": {}, "request_txt": "External flow around a body at 40 m/s.", "review_brief_txt": "",
          "retry_count": 1, "executor_success": False, "executor_failed_gate": "finalize",
          "executor_failure_cause": "not_built", "builder_deadline_epoch": 0.0, "pipeline_deadline_epoch": 0.0,
          "engine_ladder": {"approved": "bodyfit", "source": lad.SOURCE_SUGGESTED,
                            "order": ["bodyfit", "snappy", "cfmesh", "gmsh"],
                            "attempts": [{"attempt": 1, "engine": "bodyfit", "kind": "engine"}]}}
    st.update(over)
    return st


def test_the_question_stop_is_a_declared_stop_and_a_real_failure_is_not(monkeypatch, tmp_path):
    assert invoke.STOP_ASKED_USER in invoke._DRIVER_STOPS
    assert _stop_of(invoke.STOP_ASKED_USER, monkeypatch, tmp_path) == invoke.STOP_ASKED_USER
    assert invoke.TurnOutcome(driver_stop=invoke.STOP_ASKED_USER).asked_user
    assert not invoke.TurnOutcome(driver_stop=invoke.STOP_ASKED_USER).repeats_reviewed_case
    # the engineer's real failure is diagnostics only: the attempt is a failure the ladder reads
    assert _stop_of(CE.BUILD_FAILED, monkeypatch, tmp_path) == ""


def test_a_run_that_stopped_on_a_question_ends_waiting_on_the_answer():
    st = _opus_cfd(builder_stop=invoke.STOP_ASKED_USER)
    assert route_after_builder(st) == "__end__"            # no executor, so no failure for the ladder to read
    assert W.why_not(st) != ""                             # no wrap rung either


def test_a_real_failure_of_the_engineer_still_reaches_the_ladder_and_the_wrap_rung(monkeypatch):
    st = _opus_cfd()
    assert route_after_builder(st) == "node_executor"
    d = lad.decide(st, record=st["engine_ladder"])
    assert d.switch_to and d.switch_to != "bodyfit", d.why
    import meshpipeline.settings.policy as polcfg
    monkeypatch.setattr(polcfg, "CFD_WRAP_ENABLED", True)
    monkeypatch.setattr(lad, "able_engines", lambda *_a, **_k: ["bodyfit", "snappy", "cfmesh"])
    assert W.why_not(st) == ""


@pytest.mark.xfail(strict=True, reason="agents/builder/agent.py reads only repeats_reviewed_case and patches "
                                      "builder_stop=STOP_REVIEWED_CASE_REPEATS: it must carry outcome.driver_stop "
                                      "(lead to wire; not this agent's file)")
def test_node_builder_carries_the_question_stop_to_the_graph(monkeypatch, tmp_path):
    import meshpipeline.agents.builder.agent as agent
    import meshpipeline.agents.builder.attempt_capture as attempt_capture
    import meshpipeline.settings.runtime as rtcfg
    from tests.execution_publisher_double import install
    install(monkeypatch, agent)
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", tmp_path / "workspaces")

    class _Spec:
        build_driver = staticmethod(_driver(invoke.STOP_ASKED_USER))

    monkeypatch.setattr(invoke, "get_spec", lambda *_a, **_k: _Spec(), raising=False)
    monkeypatch.setattr(attempt_capture, "TrainingLogger",
                        lambda *a, **k: types.SimpleNamespace(log=lambda *a, **k: None))
    monkeypatch.setattr("meshpipeline.agents.loop.diagnostics.emit", lambda rec: {})
    prev = tmp_path / "prev_attempt"
    prev.mkdir()
    st = {"job_id": "j-asked", "engine": "snappy", "retry_count": 1, "builder_mode": "retry", "geometry": {},
          "request_txt": "r", "review_brief_txt": "b", "intake_patches": [], "openfoam_workspace": str(prev),
          "classifier_result": {}}
    out = asyncio.run(agent.node_builder(st))
    assert out.get("builder_stop") == invoke.STOP_ASKED_USER
    assert route_after_builder({**st, **out}) == "__end__"
