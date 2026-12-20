# Responsibility: Verify a kept run is never moved to another KIND of mesh on its own (SW-16 retired, clean-out wave 4 C: no kept route's real request has a rung that differs only in the kind of mesh), the switch line says only why, and the pick record names the rule the recommendation used.
# Boundaries: pipeline/engine_fallback.py and contracts/decision_record.py over plain states; no mesher runs.
# KEPT-ROUTE STATES: a REAL kept 2D internal flow on gmsh (tests/unit/pipeline/test_engine_fallback_ladder._fluid_domain:
# the declaration a 2D intake admits, the owner the run's start records).
from __future__ import annotations

import pytest
from tests.unit.pipeline.test_engine_fallback_ladder import _fluid_domain

import meshpipeline.agents.builder.settings as bcfg
import meshpipeline.settings.policy as polcfg
from meshpipeline.contracts import decision_record as dr
from meshpipeline.pipeline import engine_fallback as lad


@pytest.fixture(autouse=True)
def _ladder_on(monkeypatch):
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", True)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 1)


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
def test_without_such_a_rung_a_kept_run_stays_on_its_engine(cause, facts):
    # the real kept ladder (gmsh alone): nothing to move to - no mesh, a broken one or a stop before meshing alike -
    # said under its rule, and never another kind of mesh (SW-16 is retired)
    d = _decide(_gmsh_failed(cause, facts=facts))
    assert not d.switch and dr.switch_rule(d.why) == "SW-10", d


def test_a_switch_line_says_why_and_what_is_tried_next():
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
