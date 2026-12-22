# Responsibility: Pin the caveated route: a quality-passing mesh with requirement caveats
# retries for FULL conformance while attempts remain (delivery-with-caveats is the ladder's
# floor, never its shortcut), proceeds to review when the ladder is spent, and a clean pass
# routes exactly as it always has.
# KEPT AND OPUS'S RUNS (re-audit 8 tests ROUTE 23): the rule ladder below runs only on a kept route's run, so its
# state is a real kept one - a 2D external flow round a section on cfMesh, with its upload, the owner read by
# opus_run.owner_of (never forged). A far-field near-miss on a 3D external flow is Opus's run: it never reaches the
# ladder (graph.route_after_executor sends it to Opus's own review, or back to Opus on a failure).
from __future__ import annotations

from tests.unit.agents.intake import kept_part as KP

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.pipeline import opus_run
from meshpipeline.pipeline.graph import route_after_executor

_EMPTY_2D = {"name": "frontAndBack", "type": "empty"}


def st(**over):
    """A kept 2D external flow on cfMesh (a far field exists, so the extent check runs) - the owner its start records."""
    base = {"executor_success": True, "retry_count": 0, "solvability_failed": False,
            "requirement_caveats": [], "job_id": "j", "engine": "cfmesh", "purpose": "conjugate_heat_transfer",
            "dimensionality": "3D", "input_kind": "body-surface", "flow_topology": "external",
            "intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}, _EMPTY_2D],
            "geometry": {"ref": KP.upload_ref("section.ecxml")}}
    base.update(over)
    assert opus_run.owner_of(base) == opus_run.OWNER_KEPT
    return {**base, opus_run.RUN_OWNER: opus_run.OWNER_KEPT}


def opus_st(**over):
    """The same request on a 3D hull with its upload: Opus's run (cfd_engineer.applies)."""
    s = {**st(**over), "purpose": "external_cfd", "geometry": {"ref": KP.upload_ref("hull.step")},
         "intake_patches": [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}]}
    s.pop(opus_run.RUN_OWNER)
    assert opus_run.owner_of(s) == opus_run.OWNER_OPUS
    return {**s, opus_run.RUN_OWNER: opus_run.OWNER_OPUS}


CAVEAT = [{"kind": "domain_extent", "direction": "downstream", "requested": 8.0, "measured": 6.67,
           "units": "reference_lengths", "ruler_m": 0.06, "ruler_source": "user_stated"}]
SPENT = bcfg.MAX_BUILDER_RETRIES + 1


class TestCaveatedRouting:
    def test_a_clean_pass_goes_straight_to_review(self):
        assert route_after_executor(st()) == "node_reviewer"

    def test_a_caveated_pass_with_retries_remaining_retries_for_conformance(self):
        assert route_after_executor(st(requirement_caveats=CAVEAT)) == "node_classifier"

    def test_a_caveated_pass_with_the_ladder_spent_proceeds_to_review(self):
        assert route_after_executor(st(requirement_caveats=CAVEAT, retry_count=SPENT)) == "node_reviewer"

    def test_a_failing_executor_still_routes_exactly_as_before(self):
        assert route_after_executor(st(executor_success=False)) == "node_classifier"
        assert route_after_executor(st(executor_success=False, retry_count=SPENT)) == "__end__"


class TestOnOpusRun:
    def test_a_far_field_near_miss_on_opus_s_run_never_climbs_the_ladder(self):
        # Opus delivered (and so looked at) the mesh: its own review stands, attempts left or not - no rule retries it
        for attempt in (0, SPENT):
            assert route_after_executor(opus_st(requirement_caveats=CAVEAT, retry_count=attempt)) == "node_reviewer"

    def test_a_failure_on_opus_s_run_goes_back_to_opus_never_to_the_classifier(self):
        # nothing Opus built is in this attempt's workspace: the run ends on Opus's own result, never the ladder's
        for attempt in (0, SPENT):
            assert route_after_executor(opus_st(executor_success=False, retry_count=attempt)) == "__end__"
