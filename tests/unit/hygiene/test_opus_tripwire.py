# Responsibility: Verify the tripwire (pipeline/opus_run.never_on_opus, clean-out 20 Dec): an older path kept for the kept
#   routes is never reached on an Opus part - in the unit tier a tripped wire raises (and a swallowed raise still fails
#   the test: tests/unit/conftest._opus_tripwire_raises), in a deployed process it logs ERROR and carries on, and its own
#   lookup never raises. Each Opus route (FEA solid, CFD round a body and through a part, CAD and triangle files, typed
#   engines, family, study, change after delivery) runs end to end through the existing fakes with no wire tripped; a
#   kept route passes its wires without raising.
# Boundaries: the helper, the graph's routers and the ladder / reader sites called on real run states; the end-to-end
#   route tests are the existing ones, run again here in a child pytest (the conftest makes every wire raise there too).
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from meshpipeline.contracts.failure_cause import FailureCause
from meshpipeline.pipeline import opus_run as OR

ROOT = Path(__file__).resolve().parents[3]


def _run(**over) -> dict:
    st = {"job_id": "j-tw", "session_id": "s-tw", "purpose": "external_cfd", "flow_topology": "external",
          "engine": "bodyfit", "engine_source": "suggested_confirmed", "retry_count": 1, "executor_success": False,
          "executor_failed_gate": "finalize", "executor_failure_cause": FailureCause.NOT_BUILT.value,
          "executor_failure_facts": {}, "openfoam_workspace": "", "repair_handback": {}}
    st.update(over)
    return st


def _fea(**over) -> dict:
    return _run(**{"purpose": "structural", "flow_topology": "", "dimensionality": "3D", "engine": "gmsh", **over})


#: every Opus run kind, as its payload reaches the graph (no delivery mark, no recorded owner: the kind decides)
OPUS_RUNS = {
    "fea_solid": _fea(),
    "cfd_round_a_body": _run(),
    "cfd_through_a_part": _run(purpose="internal_cfd", flow_topology="internal"),
    "cad_file": _fea(geometry={"ref": {"original_filename": "part.step", "suffix_hint": ".step"}}),
    "triangle_file": _run(geometry={"ref": {"original_filename": "car.stl", "suffix_hint": ".stl"}}),
    "typed_engine_no_opus_route": _run(purpose="internal_cfd", flow_topology="internal", engine="gmsh",
                                       engine_source="user_direct"),
    "typed_engine_snappy": _run(engine="snappy", engine_source="user_direct"),
    "change_after_delivery": _fea(user_notes=[{"text": "finer at the hole", "job": "j-0"}],
                                  previous_run={"job_id": "j-0"}),
}

#: kept routes, as their payloads reach the graph
KEPT_RUNS = {
    "fea_shell": _fea(fea_mesh_as="shell"),
    "fea_shell_and_solid": _fea(fea_mesh_as="mixed"),
    "recorded_kept": _fea(**{OR.RUN_OWNER: OR.OWNER_KEPT}),
    "cfd_2d": _run(dimensionality="2D", engine="cfmesh"),
}


def _walk_the_graph(state: dict, monkeypatch) -> None:
    """Every router and run-state site a run passes on its way to its end, on this payload (a failed attempt, a
    delivered one, a dispute, a scoped repair that committed nothing, the ladder's records and the readers at the
    run's start)."""
    from meshpipeline.agents.builder import attempt as AT
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.application import part_matches as PM
    from meshpipeline.engines import resolution_policy as rp
    from meshpipeline.pipeline import engine_fallback as EF
    from meshpipeline.pipeline import graph as G
    monkeypatch.setattr(rp, "deliverable_sound", lambda s: None)
    G.route_after_engine_select({**state, "user_dispute": {"mode": "accept"}})
    G.route_after_executor(state)
    G.route_after_executor({**state, "retry_count": 9})
    G.route_after_executor({**state, "executor_success": True, "executor_failed_gate": ""})
    G.route_after_reviewer({**state, "executor_success": True, "executor_failed_gate": ""})
    G.route_after_handback({**state, "repair_handback": {"committed": False, "outcome": "nothing"}})
    EF.final_record(state, succeeded=False, system_failure=False)
    EF.final_record({**state, "executor_success": True}, succeeded=True, system_failure=False)
    EF.plan_requirements(state)
    AT.takes_model_loop(state, str(state.get("engine") or ""))
    SPEC.read_for_run("", state=state)
    PM.for_run("", [], "", state=state)


@pytest.mark.parametrize("kind", sorted(OPUS_RUNS))
def test_every_opus_run_passes_the_graph_with_no_wire_tripped(kind, monkeypatch):
    state = OPUS_RUNS[kind]
    assert OR.owns(state), f"the fixture {kind} is not an Opus run"
    _walk_the_graph(state, monkeypatch)
    assert OR.FIRED == []


@pytest.mark.parametrize("kind", sorted(KEPT_RUNS))
def test_a_kept_route_passes_its_wires_without_raising(kind, monkeypatch):
    state = KEPT_RUNS[kind]
    assert not OR.owns(state), f"the fixture {kind} is an Opus run"
    _walk_the_graph(state, monkeypatch)
    assert OR.never_on_opus("a kept route's site", state) is False
    assert OR.FIRED == []


def test_a_kept_part_session_passes_the_session_wires(monkeypatch):
    from tests.unit.agents.intake import kept_part as KP
    shell = KP.session(messages=KP.opus_off([{"role": "user", "content": "a shell model of this bracket"}]),
                       purpose="structural")
    KP.assert_kept(shell)
    assert OR.never_on_opus("the intake's word rules", shell) is False
    turn = KP.turn_state([{"role": "user", "content": "a 2D flow over this section"}])
    from meshpipeline.agents.intake import agent
    agent._tripwire_turn("the older intake", turn)
    assert OR.FIRED == []


def test_an_older_path_reached_on_an_opus_run_raises_in_tests():
    from meshpipeline.pipeline import engine_fallback as EF
    with pytest.raises(OR.OpusTripwire, match="opus tripwire: the engine ladder"):
        asyncio.run(EF.node_engine_fallback(OPUS_RUNS["fea_solid"]))
    assert OR.FIRED and OR.FIRED[0][1] == "s-tw"
    OR.FIRED.clear()


def test_in_a_deployed_process_it_logs_error_and_carries_on(monkeypatch, caplog):
    monkeypatch.setattr(OR, "TRIPWIRE_RAISES", False)
    with caplog.at_level(logging.ERROR, logger=OR.__name__):
        assert OR.never_on_opus("the classifier", OPUS_RUNS["cfd_round_a_body"]) is True
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        "opus tripwire: the classifier reached on an Opus part - session=s-tw"]
    OR.FIRED.clear()


def test_its_own_lookup_never_raises(monkeypatch):
    def _broken(_subject):
        raise RuntimeError("the store is down")
    monkeypatch.setattr(OR, "_tripwire_subject", _broken)
    assert OR.never_on_opus("the classifier", OPUS_RUNS["fea_solid"]) is False
    monkeypatch.undo()
    from meshpipeline.application import engineer_chat as EC

    def _no_row(_sid):
        raise ConnectionError("no database")
    monkeypatch.setattr(EC, "_load_row", _no_row)
    assert OR.never_on_opus("the classifier", "1b4e28ba-2fa1-11d2-883f-0016d3cca427") is False
    assert OR.FIRED == []


#: the existing end-to-end tests of each Opus route (fakes for the model and the meshers), run again here: the unit
#: tier's conftest makes every wire raise, and fails a test whose wire a call site swallowed
OPUS_ROUTE_TESTS = {
    "fea_solid": ["tests/unit/engines/test_older_routes_fea_solid_tail.py",
                  "tests/unit/pipeline/test_older_routes_opus_run_failures.py"],
    "cfd_round_a_body": ["tests/unit/engines/test_older_routes_cfd_typed_engine.py",
                         "tests/unit/pipeline/test_older_routes_pipeline_runtime.py"],
    "cfd_through_a_part": ["tests/unit/engineer/test_older_routes_typed_passage.py",
                           "tests/unit/engineer/test_engineer_cfd_internal.py"],
    "cad_and_triangle_files": [
        "tests/unit/engineer/test_engineer_cfd.py::test_a_triangle_file_is_the_engineers_body_in_metres",
        "tests/unit/engines/test_fea_from_triangles.py"],
    "family": ["tests/unit/workspace/test_family_count_probe.py",
               "tests/unit/workspace/test_live_card_rule.py::test_give_me_a_coarse_medium_and_fine_mesh_on_a_fresh_part"],
    "study": ["tests/unit/workspace/test_study_lead_proceed_route.py",
              "tests/unit/workspace/test_older_routes_cfd_worker_routes.py"],
    "change_after_delivery": ["tests/unit/api/test_older_routes_sendback_opus.py",
                              "tests/unit/workspace/test_proceed_after_delivery.py"],
}


@pytest.mark.parametrize("route", sorted(OPUS_ROUTE_TESTS))
def test_each_opus_route_end_to_end_trips_no_wire(route, tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    got = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp",
         str(tmp_path / "bt"), *OPUS_ROUTE_TESTS[route]],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=1500)
    out = got.stdout + got.stderr
    assert "opus tripwire" not in out, out[-4000:]
    assert got.returncode == 0, out[-4000:]


def test_the_plan_step_reply_writer_trips_on_an_opus_part():
    """plan_reply.say is the shared entry of every plan-step reply (requirement_said, _question_said, and
    api/v1/chat._after_the_check, which re-reads the row after a wait): an Opus part reaching it trips."""
    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.agents.intake import plan_reply as PR
    from meshpipeline.application import engineer_chat as EC
    opus = KP.session(messages=[{"role": "user", "content": "which mesher will you use?"}])
    assert EC.owns(opus)                     # an upload and nothing set: Opus's part
    with pytest.raises(OR.OpusTripwire, match=r"plan_reply\.say"):
        asyncio.run(PR.say(opus, words="which mesher will you use?", did=[], plain="-", owner_id="alice",
                           where="checking_moved_on"))
    OR.FIRED.clear()


def test_the_integration_tier_raises_on_a_wire_too():
    """Wave 10 decision 9: the integration tier drives kept paths against a real database (intake approval, message
    concurrency, dispute idempotency), so its conftest turns the tripwire on and fails a swallowed trip at teardown, as
    this tier's does. Read from the source: that conftest refuses to load in a process the unit stubs ran in."""
    import ast
    tree = ast.parse((ROOT / "tests" / "integration" / "conftest.py").read_text())
    fixture = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_opus_tripwire_raises"),
                   None)
    assert fixture is not None, "tests/integration/conftest.py has no tripwire fixture"
    assert any("autouse" in ast.unparse(d) for d in fixture.decorator_list)
    body = ast.unparse(fixture)
    assert "TRIPWIRE_RAISES = True" in body and "FIRED" in body and "fail(" in body
