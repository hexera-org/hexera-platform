# Responsibility: Pin the 4 Dec standing rule for the flow chain - a run ends without a mesh only when no engine wrote a
#   valid one: the shared checks are notes on a delivered mesh, a refusal never stands over a valid mesh, the run's clock
#   hands over instead of replaying, and an engine we chose ourselves hands over when admission refuses it.
from __future__ import annotations

import asyncio
import json
import types

import pytest

import meshpipeline.agents.builder.settings as bcfg
import meshpipeline.settings.policy as polcfg
from meshpipeline.pipeline import engine_fallback as lad


@pytest.fixture(autouse=True)
def _ladder_on(monkeypatch):
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 2)
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", True)


def _sound_ws(tmp_path, name="attempt_1"):
    ws = tmp_path / name
    ws.mkdir()
    (ws / "mesh_manifest.json").write_text(json.dumps(
        {"mesh_mode": "snappy", "cell_count": 3_000_000, "quality": {"fatal": []}}))
    return str(ws)


# the four shared checks: each refusal of a valid mesh is a concern it is delivered with, on every engine

@pytest.mark.parametrize("engine", ["snappy", "cfmesh", "bodyfit", "gmsh"])
@pytest.mark.parametrize("gate, quality, facts", [
    ("wall_function_layer", {}, {"under_jump_pct": 40.0}),
    ("layer_stack", {}, {"coverage_pct": 12.0, "layers": 5}),
    ("cad_fidelity", {"cad_fidelity": {"surface": {"cad_to_mesh": {"cad_missed_share": 0.2}}}}, {}),
    ("cad_fidelity", {"cad_fidelity": {"surface": {"cad_to_mesh": {"cad_missed_share": 0.8}}}}, {}),
])
def test_every_shared_check_is_a_note_on_a_valid_mesh(engine, gate, quality, facts):
    # the concern is engine-blind (deliverable_refusal reads only the gate and its measurement), so the same refusal
    # keeps the mesh on every engine; broken cells are the only thing that throws it away
    c = lad.deliverable_refusal(gate, {"fatal": [], **quality}, facts)
    assert c is not None and c["kind"] == lad.GATE_CONCERN and c["words"] and c["way_on"]
    assert lad.deliverable_refusal(gate, {"fatal": ["wrong orientation"], **quality}, facts) is None


def test_a_cad_check_after_another_refusal_reads_its_own_record():
    """fb6, 4 Dec (vehicle in water): the layer check refused a valid 5.1 M-cell mesh first, then the CAD check
    refused it too - read against a quality taken before the CAD check ran, its numbers were missing, so the mesh was
    called not deliverable and the run ended with nothing. The refusal carries its record; it is read from there."""
    from meshpipeline.contracts.failure_cause import FailureCause
    from meshpipeline.engines.gates import facts_of, refuse
    rec = {"verdicts": {"cad_to_mesh": "rebuild", "mesh_to_cad": "pass"},
           "surface": {"cad_to_mesh": {"cad_missed_share": 0.4936, "cad_hidden_share": 0.53},
                       "mesh_to_cad": {"wall_off_share": 0.0}},
           "volume": {"what": "body"}}
    why = refuse("[FIDELITY] the mesh does not follow your CAD", FailureCause.PATCH_NOT_CAPTURED,
                 detail="x", fidelity=rec)
    c = lad.deliverable_refusal("cad_fidelity", {"fatal": [], "cells": 5_102_870}, facts_of(why))
    assert c is not None and "49.4%" in c["words"] and not c.get("last_resort")
    assert lad.gate_distance("cad_fidelity", {}, facts_of(why)) == pytest.approx(0.4936)


# (the resolution floor: tests/unit/engines/test_resolution_policy.py::TestTheNote::
#  test_every_flow_engine_declares_the_note_gates_non_blocking)


def test_a_cfmesh_mesh_beyond_rescue_is_judged_when_it_is_valid():
    from meshpipeline.agents.builder.tools.meshing import _fatal_as_built
    assert _fatal_as_built({"quality": {"cells": 4_000_000, "fatal": []}}) is False
    assert _fatal_as_built({"quality": {"cells": 4_000_000, "fatal": ["open cells"]}}) is True
    assert _fatal_as_built({}) is True          # unmeasured: the TIME-15 refusal stands as before


# the run's clock and the guard clock

def test_a_share_stop_wins_over_the_guard_trip_of_the_same_moment(tmp_path):
    from meshpipeline.engines.clock_stop import write_step_aside
    from meshpipeline.pipeline.executor import _past_run_share
    ws = tmp_path / "attempt_2"
    ws.mkdir()
    assert _past_run_share(ws) is False
    write_step_aside(ws)
    assert _past_run_share(ws) is True


def test_an_attempt_stopped_at_its_share_never_says_mesh_built(tmp_path):
    from meshpipeline.agents.builder.agent import _closing_note
    from meshpipeline.engines.clock_stop import write_step_aside
    from meshpipeline.engines.registry import get_spec
    ws = tmp_path / "attempt_2"
    marker = ws / get_spec("snappy").deliverable.marker
    marker.parent.mkdir(parents=True)
    marker.write_text("")                      # the background cells the stopped mesher left
    attempt = types.SimpleNamespace(engine="snappy", workspace=ws)
    assert _closing_note(attempt, 0, 1).startswith("Mesh built")
    write_step_aside(ws)
    assert _closing_note(attempt, 0, 1) == "No mesh came out of this attempt"


def test_the_share_stop_is_said_to_the_minute_it_ran():
    from meshpipeline.engines.snappy.drivers import _shortfall
    said = _shortfall("", "", timed_out=True, minutes=37, repeat=False, by_clock=True)
    assert "37 min" in said and "next engine" not in said


# the routes

def test_an_engine_we_chose_hands_over_when_admission_refuses_it(monkeypatch):
    from meshpipeline.pipeline import geometry_admission as GA
    said = []

    async def _pub(job_id, level, text):
        said.append((level, text))
    monkeypatch.setattr(GA, "_publish", _pub)
    monkeypatch.setattr(lad, "able_engines", lambda state, exclude=(), **_kw: ["snappy"])
    refusal = types.SimpleNamespace(code=GA.FORM_REFUSED, phase="declared", message="This engine cannot take it.")

    def _refuse(source, **over):
        state = {"job_id": "j", "engine": "gmsh", "engine_source": source, "purpose": "external_cfd",
                 "retry_count": 1, "input_kind": "body-surface", **over}
        return asyncio.run(GA._refuse(state, "j", "gmsh", [refusal], analysis=None))
    # a kept route's run (the 2D flow route, lead decision 2): the ladder moves on by itself; its switch note says so
    out = _refuse(lad.SOURCE_SUGGESTED, run_owner="kept")
    assert out["retry_count"] == 1 and not said
    # on Opus's run no ladder moves it, so the refusal is never silent (a typed gmsh has no Opus route: said plainly)
    out = _refuse(lad.SOURCE_SUGGESTED)
    assert out["retry_count"] == bcfg.MAX_BUILDER_RETRIES + 1 and said
    said.clear()
    out = _refuse(lad.SOURCE_USER, run_owner="kept")
    assert out["retry_count"] == bcfg.MAX_BUILDER_RETRIES + 1 and said   # ENG-6: the user's own engine is asked


# the review

def test_the_review_never_fails_a_valid_mesh_on_what_the_shared_checks_measured():
    from meshpipeline.agents.reviewer.review_policy import measured_veto
    for verdict in ("concern", "rebuild"):
        for claim in ("shape_changed", "missing_geometry"):
            assert measured_veto(claim, "surface_capture", {"cad_follows_body": verdict})
    assert measured_veto("requirement_absent", "prism_layer_coverage", {"layer_coverage_pct": 0.0})
    # a claim no measurement speaks to still stands on its evidence
    assert measured_veto("missing_geometry", "surface_capture", {}) == ""
    assert measured_veto("requirement_absent", "prism_layer_coverage", {}) == ""
