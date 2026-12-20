# Responsibility: Verify a finished run delivers its best VALID attempt by the fixed measured ranking, under the engine that built it, and that a review never moves a run to another engine.
# Boundaries: application/review_delivery (candidates, ranking, the swap), the uploader's engine check, terminal status, the ladder's closing record and routing - replayed on job 0d0fc370's recorded facts.
# KEPT-ROUTE STATES (clean-out wave 3, 20 Dec, lead decisions 7, 9 and 10): the best-attempt ranking runs here on a
# REAL kept run - a 2D external flow on cfMesh (the 'empty' front/back patch a 2D intake declares, the owner the run's
# start records, never a forged one). The replay of job 0d0fc370 (a 3D snappyHexMesh run the ladder moved to cfMesh,
# delivered under the engine that built its best attempt) went with decision 9: every 3D flow run is Opus's, and no
# kept run changes engine.
from __future__ import annotations

import json
import logging
from pathlib import Path

from meshpipeline.application import final_result as fr
from meshpipeline.application.review_delivery import candidates, rank_key, select
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline import opus_run

jlog = logging.getLogger(__name__)


#: the plan's wake refinement, as the manifest records it
WAKE = {"enabled": True, "reach_wake_lengths": 6.0,
        "tiers": [{"cell_m": 0.00602}, {"cell_m": 0.012}, {"cell_m": 0.0241}]}
EMPTY_2D = {"name": "frontAndBack", "type": "empty"}
PATCHES = [{"name": "car", "type": "wall"}, {"name": "farfield", "type": "farfield"}, EMPTY_2D]


def _kept(s: dict) -> dict:
    owner = opus_run.owner_of(s)
    assert owner == opus_run.OWNER_KEPT, "the fixture is Opus's run, not a kept one"
    return {**s, opus_run.RUN_OWNER: owner}


def _workspace(root: Path, n: int, *, engine: str, cells: int, quality: dict) -> str:
    ws = root / f"attempt_{n}"
    (ws / "constant" / "polyMesh").mkdir(parents=True)
    (ws / "constant" / "polyMesh" / "owner").write_text("owner")
    (ws / "mesh_manifest.json").write_text(json.dumps({
        "schema_version": "2.1", "mesh_mode": engine, "mesh_written": True,
        "engine_params": {}, "flow_topology": "external", "cell_count": cells,
        "mesh_units": "m", "patch_types": {"car": "wall", "farfield": "patch", "frontAndBack": "empty"},
        "patch_face_counts": {"car": 9000, "farfield": 600, "frontAndBack": 2 * cells},
        "quality": {"cells": cells, "fatal": [], **quality}}))
    return str(ws)


def _entry(n: int, ws: str, engine: str, findings: list) -> dict:
    return {"attempt": n, "workspace": ws, "evidence_key": f"k{n}", "verdict": "FAIL",
            "findings": [dict(f, attempt=n) for f in findings], "feedback": "",
            "requirement_caveats": [], "engine": engine, "engine_params": {}}


# #
# the fixed ranking, one rule at a time
# #

def _cand_state(root: Path, metas: list[dict], **over) -> dict:
    history = []
    for n, meta in enumerate(metas, start=1):
        engine = meta.pop("engine", "cfmesh")
        findings = meta.pop("findings", [])
        ws = _workspace(root, n, engine=engine, cells=1000 * n,
                        quality={"skew_fraction": 0.0, "wake_refinement": WAKE, **meta})
        history.append(_entry(n, ws, engine, findings))
    last = history[-1]
    s = {"job_id": "j", "engine": "cfmesh", "engine_source": lad.SOURCE_SUGGESTED,
         "engine_params": {}, "purpose": "external_cfd", "input_kind": "body-surface", "dimensionality": "2D",
         "intake_patches": PATCHES,
         "request_txt": "External aero.", "review_brief_txt": "", "api_failure": "",
         "retry_count": len(metas), "executor_success": True, "executor_failed_gate": "",
         "reviewer_verdict": "FAIL", "reviewer_axis_findings": last["findings"],
         "requirement_caveats": [], "user_dispute": {}, "openfoam_workspace": last["workspace"],
         "review_history": history, "engine_ladder": {"approved": "cfmesh"}}
    s.update(over)
    return _kept(s)


def _delivered(state: dict) -> int:
    picked = select(state)
    return next(h["attempt"] for h in state["review_history"]
                if h["workspace"] == picked["openfoam_workspace"])


OK = {"max_non_ortho": 50.0, "max_skewness": 2.0, "layer_coverage_pct": 80.0}


def test_rule_1_passing_every_limit_beats_a_better_shaped_mesh_that_misses_one(tmp_path):
    st = _cand_state(tmp_path, [dict(OK, max_non_ortho=70.0, max_skewness=0.5),
                                dict(OK, max_non_ortho=60.0)])
    assert _delivered(st) == 2


def test_rule_2_fewer_failed_checks_first(tmp_path):
    # (non-orthogonality fails past the verdict's own 70 since VER-new2; 70.0 itself passes; cfMesh's own criteria
    # also refuse a wall with no layers at all)
    two = dict(OK, max_non_ortho=72.0, layer_coverage_pct=0.0)
    one = dict(OK, max_non_ortho=80.0)
    assert _delivered(_cand_state(tmp_path, [two, one])) == 2


def test_rule_3_the_plan_requirements_met_come_before_cell_shape(tmp_path):
    no_wake = dict(OK, max_non_ortho=20.0, wake_refinement={"enabled": False, "tiers": []})
    assert _delivered(_cand_state(tmp_path, [no_wake, dict(OK)])) == 2
    bare = dict(OK, max_non_ortho=20.0, layer_coverage_pct=0.0)
    assert _delivered(_cand_state(tmp_path / "b", [bare, dict(OK)])) == 2


def test_rule_4_worst_non_orthogonality_then_skewness(tmp_path):
    assert _delivered(_cand_state(tmp_path, [dict(OK, max_non_ortho=55.0), dict(OK)])) == 2
    assert _delivered(_cand_state(tmp_path / "s", [dict(OK, max_skewness=3.0), dict(OK)])) == 2


def test_rule_5_layer_coverage(tmp_path):
    assert _delivered(_cand_state(tmp_path, [dict(OK, layer_coverage_pct=60.0), dict(OK)])) == 2


def test_rule_6_the_earlier_attempt_wins_a_tie(tmp_path):
    assert _delivered(_cand_state(tmp_path, [dict(OK), dict(OK)])) == 1


def test_the_reviews_points_are_noted_never_ranked(tmp_path):
    many = [{"axis_key": k, "passed": False, "blocking": "", "improve": True}
            for k in ("prism_layer_coverage", "wake_resolution", "surface_capture")]
    st = _cand_state(tmp_path, [dict(OK, findings=many), dict(OK, max_non_ortho=55.0)])
    picked = select(st)
    assert _delivered(st) == 1, "the mesh with fewer AI concerns won over the better-measured one"
    notes = fr.reviewer_notes_caveat(fr.RunOutcome.from_graph_state(picked))
    assert notes and len([*notes["items"], *notes.get("settled", [])]) == 3   # every point is still said


def test_a_broken_or_failed_attempt_is_never_a_candidate(tmp_path):
    st = _cand_state(tmp_path, [dict(OK, fatal=["negative-volume cells"]), dict(OK)])
    assert [c.attempt for c in candidates(st)] == [2]
    # the run's own last attempt that failed a gate is no candidate either
    failed = {**st, "executor_success": False, "executor_failed_gate": "quality_floor",
              "openfoam_workspace": str(tmp_path / "attempt_3"),
              "review_history": st["review_history"][:1]}
    assert candidates(failed) == []
    assert select(failed) == failed


def test_rank_key_is_measured_facts_and_order_only(tmp_path):
    st = _cand_state(tmp_path, [dict(OK)])
    (c,) = candidates(st)
    assert rank_key(c) == (False, False, 0, 0, 50, False, 50.0, 2.0, -80.0, 1)


def test_no_valid_mesh_fails_with_each_attempts_reason_and_the_users_options():
    st = _kept({"job_id": "j", "engine": "cfmesh", "engine_source": lad.SOURCE_SUGGESTED,
          "engine_params": {}, "purpose": "external_cfd", "input_kind": "body-surface",
          "dimensionality": "2D", "intake_patches": PATCHES, "request_txt": "External aero.",
          "review_brief_txt": "", "retry_count": 2, "api_failure": "",
          "executor_success": False, "executor_failed_gate": "quality_floor",
          "executor_failure_cause": "mesh_quality", "reviewer_verdict": "",
          "review_history": [], "requirement_caveats": [], "user_dispute": {},
          "engine_ladder": {"approved": "cfmesh", "source": lad.SOURCE_SUGGESTED,
                            "attempts": [{"attempt": 1, "engine": "cfmesh", "kind": lad.FIXABLE,
                                          "cause": "mesh_quality",
                                          "reason": "its cells came out too badly shaped to "
                                                    "use"}],
                            "switches": []}})
    assert select(st) == st
    outcome = fr.RunOutcome.from_graph_state(st)
    decision = fr.derive_terminal_status(outcome, job_id="j", jlog=jlog)
    assert not decision.succeeded
    rec = lad.final_record(st, succeeded=False, system_failure=False)
    result = fr.with_engine_ladder(fr.build_final_result(
        job_id="j", owner_id="o", status=fr.TerminalStatus.failed, engine="cfmesh",
        purpose="external_cfd", dimensionality="2D", approved_snapshot_id="",
        executor_success=False, reviewer_verdict="", failed_gate="quality_floor",
        api_failure="", attempts=2, attempts_max=3, required_ready=False, delivered_types=[],
        optional_warnings=[], requirement_caveats=[]), rec)
    msg = fr.render_message(result)
    assert "What each attempt did:" in msg
    assert msg.count("Attempt 1 (even-layer cube mesh)") == 1 and "Attempt 2 (even-layer cube mesh)" in msg
    assert rec["offer"] and rec["offer"]["text"] in msg            # the user's way on


def test_a_passed_review_breaks_no_tie(tmp_path):
    # job 35d86388: attempt 2 (55.79 deg) had a review concern, attempt 3 (55.80 deg) passed review.
    # A review ranks nothing (DEL-6 retired): measured the same to the whole degree, then exactly,
    # the better-shaped mesh wins whatever either review said
    st = _cand_state(tmp_path, [dict(OK, max_non_ortho=55.7914), dict(OK, max_non_ortho=55.8017)],
                     reviewer_verdict="PASS", reviewer_axis_findings=[])
    st["review_history"][-1]["verdict"] = "PASS"
    assert _delivered(st) == 1
    why = select(st)["engine_ladder"]["delivered_from"]["why"]
    assert "review" not in why
    # a whole degree apart is a measured difference: the better-shaped mesh wins, concerns or not
    st2 = _cand_state(tmp_path / "b", [dict(OK, max_non_ortho=54.5), dict(OK, max_non_ortho=55.8)],
                      reviewer_verdict="PASS", reviewer_axis_findings=[])
    st2["review_history"][-1]["verdict"] = "PASS"
    assert _delivered(st2) == 1
