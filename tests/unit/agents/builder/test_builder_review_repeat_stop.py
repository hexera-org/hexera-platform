# Responsibility: Verify the one builder stop left (Opus asked the user) ends the run, and that an ordinary build - a retry that authored the same case included - carries no stop (wave 5 B, reviewer D1: the review-repeat stop is gone since VER-5).
# Boundaries: node_builder's patch and the graph's route after it.
from __future__ import annotations

import asyncio
import types

import pytest

import meshpipeline.agents.builder.agent as agent
import meshpipeline.agents.builder.attempt_capture as attempt_capture
import meshpipeline.agents.builder.invoke as invoke
from meshpipeline.pipeline.graph import route_after_builder


@pytest.fixture(autouse=True)
def published(monkeypatch):
    from tests.execution_publisher_double import install
    return install(monkeypatch, agent)


def _notes(published) -> list[str]:
    return [c["text"] for p in published for c in p.calls if c["method"] == "anote"]


def _driver(called: list):
    async def _drive(workspace, state, *, job_id, publish, source_path, run):
        called.append(workspace)
        # an ordinary build leaves its mesh on disk (snappy's declared deliverable marker): only a
        # mesh on disk is announced as "Mesh built"
        (workspace / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
        (workspace / "constant" / "polyMesh" / "owner").write_text("")
        return True, "submit_mesh:success", run.outcome(produced_deliverable=True)
    return _drive


def _run(state: dict, driver, monkeypatch) -> dict:
    class _Spec:
        build_driver = staticmethod(driver)

    # raising=False: an earlier suite in this directory removes the module's get_spec seam
    monkeypatch.setattr(invoke, "get_spec", lambda *_a, **_k: _Spec(), raising=False)
    monkeypatch.setattr(attempt_capture, "TrainingLogger",
                        lambda *a, **k: types.SimpleNamespace(log=lambda *a, **k: None))
    monkeypatch.setattr("meshpipeline.agents.loop.diagnostics.emit", lambda rec: {})
    return asyncio.run(agent.node_builder(state))


@pytest.fixture(autouse=True)
def _workspace_base(monkeypatch, tmp_path):
    import meshpipeline.settings.runtime as rtcfg
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", tmp_path / "workspaces")


def _review_retry(tmp_path, **over) -> dict:
    reviewed = tmp_path / "reviewed_attempt"
    reviewed.mkdir()
    st = {"job_id": "j", "engine": "snappy", "retry_count": 2, "builder_mode": "retry",
          "geometry": {}, "request_txt": "r", "review_brief_txt": "b", "intake_patches": [],
          "openfoam_workspace": str(reviewed), "reviewer_verdict": "FAIL",
          "executor_success": True,
          "classifier_result": {"error_source": "reviewer_fail", "summary": "add a wake region"}}
    st.update(over)
    return st


def test_an_ordinary_build_carries_no_stop(tmp_path, monkeypatch, published):
    called: list = []
    st = _review_retry(tmp_path)
    out = _run(st, _driver(called), monkeypatch)
    assert "builder_stop" not in out
    assert out["retry_count"] == 3
    assert out["openfoam_workspace"] != st["openfoam_workspace"]
    assert route_after_builder({**st, **out}) == "node_executor"
    # a deterministic driver takes no tool steps: no more "Mesh built - 0 steps"
    assert _notes(published)[-1] == "Mesh built"


def test_only_a_declared_stop_marker_reaches_the_graph():
    # the AI mesh engineer's question to the user (it built nothing on purpose) is the one stop left
    assert invoke._DRIVER_STOPS == frozenset({invoke.STOP_ASKED_USER})
    assert invoke.TurnOutcome(driver_stop=invoke.STOP_ASKED_USER).asked_user
    assert not invoke.TurnOutcome(driver_stop="").asked_user
    assert not hasattr(invoke.TurnOutcome(), "repeats_reviewed_case")
    import meshpipeline.agents.builder.driver_run as DR
    assert not hasattr(DR, "STOP_REVIEWED_CASE_REPEATS") and not hasattr(DR, "review_caused_retry")


def test_the_route_ends_on_a_stop_before_anything_else():
    # even with a stale provider marker in state, a stop is a decision already made
    assert route_after_builder({"builder_stop": invoke.STOP_ASKED_USER}) == "__end__"
    assert route_after_builder({"builder_stop": ""}) == "node_executor"


def test_the_graph_wires_an_end_after_the_builder():
    from unittest.mock import patch

    import meshpipeline.pipeline.graph as g

    class _Rec:
        def __init__(self, *a, **k):
            self.conditional: dict = {}

        def add_node(self, *a, **k):
            pass

        def add_edge(self, *a, **k):
            pass

        def add_conditional_edges(self, source, _route, mapping=None):
            self.conditional[source] = dict(mapping or {})

        def compile(self, **k):
            return self

    rec = _Rec()
    with patch.object(g, "StateGraph", return_value=rec):
        g.build_graph(checkpointer=object())
    targets = rec.conditional["node_builder"]
    # every value the route can return has an edge - a missing END would fail at run time
    assert set(targets) >= {"node_executor", "node_failure_handler", "node_infra_retry",
                            g.END}


# A RETRY THAT AUTHORED THE SAME CASE AGAIN is no stop of its own: the no-op count says it (noop.assess), and no
# review sends a validated mesh back here since VER-5 but a user's dispute, which asks for a new mesh.

_CASE = {"system/blockMeshDict": "box 1 2 3\n", "system/snappyHexMeshDict": "layers 5\n"}


def _authoring_driver(files: dict, called: list):
    async def _drive(workspace, state, *, job_id, publish, source_path, run):
        called.append(workspace)
        for rel, text in files.items():
            p = workspace / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        return True, "submit_mesh:success", run.outcome(produced_deliverable=True)
    return _drive


def _reviewed_case(st: dict) -> None:
    from pathlib import Path
    for rel, text in _CASE.items():
        p = Path(st["openfoam_workspace"]) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def test_a_retry_that_authored_the_reviewed_case_again_is_no_stop(tmp_path, monkeypatch, published):
    st = _review_retry(tmp_path)
    _reviewed_case(st)
    out = _run(st, _authoring_driver(_CASE, []), monkeypatch)
    assert "builder_stop" not in out and out["retry_count"] == 3
    assert not any(n.startswith("Stopping:") for n in _notes(published))


def test_a_retry_that_changed_the_case_goes_on(tmp_path, monkeypatch, published):
    st = _review_retry(tmp_path)
    _reviewed_case(st)
    changed = {**_CASE, "system/snappyHexMeshDict": "layers 3\n"}
    out = _run(st, _authoring_driver(changed, []), monkeypatch)
    assert "builder_stop" not in out and out["retry_count"] == 3
