# Responsibility: Verify rule SW-16: a system-picked engine that made no mesh, or a broken one, hands the run
# to the next ranked engine that differs only in the KIND of mesh (format, cell type) - announced, recorded,
# and never for an engine the user named or for a mesh that only missed a measured bar.
# Boundaries: pipeline/engine_fallback.py and contracts/decision_record.py over plain states; no mesher runs.
# KEPT-ROUTE STATES (clean-out wave 3, 20 Dec, lead decisions 7 and 9): the run is a REAL kept 2D internal flow on
# gmsh (tests/unit/pipeline/test_engine_fallback_ladder._fluid_domain: the declaration a 2D intake admits, the owner
# the run's start records). No kept 2D request has a second engine that takes it as declared
# (test_no_kept_2d_flow_run_has_another_rung), so SW-16's decision is driven here through a kind-only rung handed to
# decide (`_one_kind_rung`) - the rule's own logic, never a 3D run forged as a kept one. The VMTK -> snappyHexMesh
# switch these tests once pinned is a 3D flow run, always Opus's.
from __future__ import annotations

import pytest
from tests.unit.pipeline.test_engine_fallback_ladder import _fluid_domain

import meshpipeline.agents.builder.settings as bcfg
import meshpipeline.settings.policy as polcfg
from meshpipeline.contracts import decision_record as dr
from meshpipeline.pipeline import engine_fallback as lad

#: what a kind-only rung from gmsh to cfMesh says changes (engine_fallback._kind_changes, read below)
_TO_CFMESH = "cfmesh"


@pytest.fixture(autouse=True)
def _ladder_on(monkeypatch):
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", True)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 1)


@pytest.fixture
def _one_kind_rung(monkeypatch):
    """The kept run's ladder with one rung that differs only in the kind of mesh (its file format and cell type)."""
    from meshpipeline.engines.registry import get_spec
    kind = lad._kind_changes(get_spec("gmsh"), get_spec(_TO_CFMESH))
    assert kind, "gmsh and cfMesh no longer differ in the kind of mesh"

    def _ladder(state):
        return [lad.Rung(lad.approved_engine(state), True), lad.Rung(_TO_CFMESH, False, kind, kind_only=True)]

    monkeypatch.setattr(lad, "ladder", _ladder)
    return kind


def _gmsh_failed(cause: str, *, source: str = lad.SOURCE_SUGGESTED, facts: dict | None = None) -> dict:
    """gmsh on the kept 2D flow route, picked by the ranking and confirmed; its first attempt failed with `cause`."""
    return _fluid_domain(engine_source=source, executor_failed_gate="finalize", executor_failure_cause=cause,
                         executor_failure_facts=facts or {"meshers_started": 1},
                         engine_ladder={"approved": "gmsh", "source": source})


def _decide(st):
    failure = lad.classify(st)
    return lad.decide(st, record=lad.with_attempt(st, failure), now=0.0)


@pytest.mark.parametrize("cause,facts", [
    ("engine_timed_out", {"meshers_started": 1}),
    ("mesh_quality", {"meshers_started": 1, "fatal": ["negative-volume cells"]}),
    ("not_built", {"meshers_started": 0}),
])
def test_a_system_pick_that_made_no_usable_mesh_moves_on_across_kinds(_one_kind_rung, cause, facts):
    d = _decide(_gmsh_failed(cause, facts=facts))
    assert d.switch_to == _TO_CFMESH, d
    assert dr.switch_rule(d.why) == "SW-16"
    assert d.changes == _one_kind_rung


def test_never_for_an_engine_the_user_named(_one_kind_rung):
    d = _decide(_gmsh_failed("engine_timed_out", source=lad.SOURCE_USER))
    assert not d.switch and dr.switch_rule(d.why) == "SW-8"


def test_a_mesh_that_only_missed_a_measured_bar_stays_on_its_kind(_one_kind_rung):
    # an under-resolved mesh exists: its own levers answer it, never another kind of mesh
    st = {**_gmsh_failed("under_resolved"), "executor_failed_gate": "resolution_floor"}
    d = _decide(st)
    assert d.switch_to != _TO_CFMESH and dr.switch_rule(d.why) != "SW-16", d


def test_no_regular_attempt_left_no_switch(_one_kind_rung):
    st = {**_gmsh_failed("engine_timed_out"), "retry_count": 2}
    assert not _decide(st).switch


def test_without_such_a_rung_a_kept_run_stays_on_its_engine():
    # the real kept ladder (gmsh alone): nothing to move to, said under its rule
    d = _decide(_gmsh_failed("engine_timed_out"))
    assert not d.switch and dr.switch_rule(d.why) == "SW-10"


def test_the_switch_is_said_with_what_changes_and_recorded_under_its_rule(_one_kind_rung):
    d = _decide(_gmsh_failed("engine_timed_out"))
    note = lad.switch_note("gmsh", d.switch_to, d.failure, d.changes)
    assert note.startswith("The tetrahedral or shell mesh could not mesh this shape")
    assert ", but " in note and "hex-dominant cells instead of tetrahedral ones" in note
    rec = lad.with_switch({}, attempt=2, frm="gmsh", to=d.switch_to, failure=d.failure, why=d.why,
                          changes=d.changes)
    sw = rec["switches"][0]
    assert sw["changes"] == list(d.changes)
    to, rule = dr.switch({"why": sw["why"], "kind": sw["kind"], "from": "gmsh", "to": sw["to"]})
    assert (to, rule) == (_TO_CFMESH, "SW-16")
    rec = {**rec, "delivered_by": _TO_CFMESH}
    assert "you get an OpenFOAM mesh instead of an Abaqus (.inp) deck" in lad.delivered_note(rec)


def test_a_same_kind_switch_still_says_nothing_changes():
    from meshpipeline.pipeline.engine_fallback import Failure
    note = lad.switch_note("gmsh", "cfmesh", Failure(lad.ENGINE, "mesh_quality", "it broke"))
    assert ", but " not in note and " · trying " in note


def test_the_pick_record_names_the_rule_the_recommendation_used():
    base = {"engine_source": "suggested_confirmed", "approved": "gmsh", "recommended": "gmsh",
            "measured": True}
    assert dr.engine_pick({**base, "recommended_rule": "ENG-2"}) == ("gmsh", "ENG-2")
    assert dr.engine_pick({**base, "recommended_rule": "ENG-3"}) == ("gmsh", "ENG-3")
    assert dr.engine_pick(base) == ("gmsh", "ENG-4")
    assert dr.engine_pick({**base, "recommended_rule": "ENG-6"}) == ("gmsh", "ENG-4")


def test_the_best_of_several_meshes_still_says_it_is_another_kind():
    # review_delivery picked attempt 2 of a run that moved to another kind of mesh (SW-16): the
    # delivered note names the attempt AND the change of mesh kind
    record = {"delivered_by": "cfmesh",
              "delivered_from": {"attempt": 2, "why": "it measured best of this run's meshes"},
              "switches": [{"attempt": 1, "from": "gmsh", "to": "cfmesh", "reason": "it timed out",
                            "changes": ["you would get an OpenFOAM mesh instead of an Abaqus (.inp) deck"]}]}
    note = lad.delivered_note(record)
    assert "attempt 2" in note
    assert "another kind of mesh than the one approved: you get an OpenFOAM mesh" in note
