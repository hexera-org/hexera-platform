# Responsibility: Verify the run-end words are plain notices on every route (wave 4 B, lead decision 2): no cause's next
#   step, no lost / never-started run, no size stop and no wrap sentence tells the user to type "run it again" (a typed
#   go starts nothing) or speaks in the first person; where a line points at another run it is the one real step,
#   GO_AGAIN (the chat, then the card's Proceed), the same object final_result says.
# Boundaries: contracts/failure_cause, errors, pipeline/true_size_gate, cad/alpha_wrap/words; pure words, no mesher.
from __future__ import annotations

import re

import pytest

from meshpipeline.contracts.failure_cause import GO_AGAIN, FailureCause, describe

#: what a plain notice never says: a phrase the user is told to type, and the first person
_TYPED = re.compile(r"run (it )?again\b(?! once)|say \"|reply \"|the file is in ", re.I)
_FIRST_PERSON = re.compile(r"\bI\b|\bI'll\b|\bme\b|\btell me\b", re.I)

#: facts that reach each branch of describe() that names a next step
_CASES = [
    (FailureCause.CONTRACT_MISMATCH, {"renamed": {"car wall": "car_wall"}}),
    (FailureCause.CONTRACT_MISMATCH, {"missing": ["inlet"]}),
    (FailureCause.PATCH_NOT_CAPTURED, {"patches": ["inlet"]}),
    (FailureCause.BOUNDARY_TYPE, {"mistyped": [{"name": "s", "got": "patch", "declared": "symmetry",
                                                "want": "symmetry"}]}),
    (FailureCause.MESH_QUALITY, {"checks": [{"key": "max_non_ortho", "measured": 80, "op": "<=", "threshold": 70}]}),
    (FailureCause.MESH_QUALITY, {"unmeasured": ["skewness"]}),
    (FailureCause.MESH_QUALITY, {"fea": True, "under_floor": 3, "passes": 2}),
    (FailureCause.MESH_QUALITY, {"fea": True, "out_of_memory": True, "estimate": 9_000_000}),
    (FailureCause.MESH_QUALITY, {"fea": True, "built_none": True, "passes": 2}),
    (FailureCause.MESH_QUALITY, {"fea": True, "cad_defect": {"faces": ["Face_3"], "suspects": [{"kind": "fold"}]}}),
    (FailureCause.UNDER_RESOLVED, {"cells_across": 2, "needed": 4}),
    (FailureCause.UNDER_RESOLVED, {"cells_across": 2, "needed": 4, "rebuild_cells": 9e7, "cell_limit": 5e7}),
    (FailureCause.CELL_BUDGET, {"cells": 9e7, "limit": 5e7}),
    (FailureCause.DOMAIN_EXTENT, {"misses": [{"direction": "upstream", "requested": 5, "measured": 2}]}),
    (FailureCause.DOMAIN_EXTENT, {"misses": [{"direction": "-y", "measured": 0, "symmetry_patch": "sym",
                                              "symmetry_face": "ymax", "face": "ymin"}]}),
    (FailureCause.NOT_SOLVABLE, {}),
    (FailureCause.REGION_SPLIT, {}),
    (FailureCause.ENGINE_CRASHED, {"engine": "snappy"}),
    (FailureCause.NOT_BUILT, {"reason": "no faces", "setup": True}),
    (FailureCause.NOT_BUILT, {"reason": "no faces", "deterministic": True}),
    (FailureCause.NOT_BUILT, {"reason": "no faces"}),
    (FailureCause.ENGINE_TIMED_OUT, {"engine": "snappy"}),
    (FailureCause.ENGINE_TIMED_OUT, {"guard": {"where": "the mesher"}}),
    (FailureCause.RUN_INFRASTRUCTURE, {}),
    (FailureCause.RUN_INFRASTRUCTURE, {"launch_failed": "no image"}),
    (FailureCause.RUN_INFRASTRUCTURE, {"too_big_for_worker": {"need_bytes": 9e10, "free_bytes": 1e10}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"guard_trip": {"stalled": True, "stall_window_s": 600}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"guard_trip": {"ceiling_s": 3600}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"not_run": {"error": "[CLOUD_RUN_RESULT_UNCOLLECTED]"}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"not_run": {"error": "gone: out of memory"}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"not_run": {"error": "gone: lost"}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"not_run": {"error": "403 Forbidden"}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"not_run": {"error": "QUOTA"}}),
    (FailureCause.RUN_INFRASTRUCTURE, {"result_uncollected": True}),
    (FailureCause.RUN_INFRASTRUCTURE, {"run_record_unknown": True}),
    (FailureCause.RUN_INFRASTRUCTURE, {"time_spent_before_meshing": True}),
    (FailureCause.RUN_INFRASTRUCTURE, {"stage": "staging", "reason": "disk full"}),
    (FailureCause.REVIEW_INCOMPLETE, {"marker": "reviewer_stalled", "validated": True}),
    (FailureCause.TRUE_SIZE, {"reason": "Your part was confirmed at 10 mm, but the mesh came out 254 mm"}),
]


@pytest.mark.parametrize(("cause", "facts"), _CASES)
def test_no_cause_tells_the_user_to_type_run_it_again_or_speaks_as_i(cause, facts):
    what, nxt = describe(cause, facts)
    assert what and nxt, cause
    for said in (what, nxt):
        assert not _TYPED.search(said), said
        assert not _FIRST_PERSON.search(said), said


@pytest.mark.parametrize(("cause", "facts"), [c for c in _CASES if "out_of_memory" not in c[1]
                                              and "built_none" not in c[1] and "cad_defect" not in c[1]
                                              and not (c[1].get("fea") and "under_floor" in c[1])])
def test_a_next_step_toward_another_run_is_the_real_one(cause, facts):
    """Every next step that leads to another run on this part names GO_AGAIN (the chat, then the card's Proceed); the
    FEA CAD-fix ones end on uploading the part again, which starts its own flow."""
    assert GO_AGAIN in describe(cause, facts)[1]


def test_an_under_resolved_mesh_no_rebuild_fits_is_the_fact_and_go_again():
    # wave 11 (contracts R2 / lead decision 8): no "try another mesher" or "mesh a smaller part" advice; the fact, then
    # the one way on (on Opus's run Opus picks the engine)
    what, nxt = describe(FailureCause.UNDER_RESOLVED,
                         {"cells_across": 2, "needed": 4, "rebuild_cells": 9e7, "cell_limit": 5e7})
    assert "about 90 million cells, more than the 50 million one job may build" in what
    assert nxt == GO_AGAIN


def test_final_result_says_the_same_go_again():
    from meshpipeline.application import final_result
    assert final_result.GO_AGAIN is GO_AGAIN


@pytest.mark.parametrize("cls", ["WORKER_LOST", "NEVER_STARTED"])
def test_a_lost_or_never_started_run_points_at_the_card_not_a_typed_phrase(cls):
    from meshpipeline.errors import FailureClass, user_message_for
    said = user_message_for(FailureClass[cls])
    assert said.endswith(GO_AGAIN)
    assert not _TYPED.search(said) and not _FIRST_PERSON.search(said)


def test_the_size_stop_on_a_kept_route_is_a_plain_notice():
    from meshpipeline.contracts.true_size import SizeVerdict
    from meshpipeline.pipeline import true_size_gate as g
    state = {"geometry": {"interpretation": {"unit": "mm", "scale_to_metres": 0.001}}}
    for v in (SizeVerdict("unit_factor", confirmed_mm=(443.0, 443.0, 23.0), measured_mm=(17.4, 17.4, 0.9),
                          ratio=1 / 25.4, factor=1 / 25.4),
              SizeVerdict("unit_factor", confirmed_mm=(443.0, 443.0, 23.0), measured_mm=(5316.0, 5316.0, 276.0),
                          ratio=12.0, factor=12.0),
              SizeVerdict("mismatch", confirmed_mm=(443.0, 443.0, 60.0), measured_mm=(90.0, 90.0, 12.0), ratio=0.2)):
        said = g.reason(v, state)
        assert "not delivered" in said
        assert not _TYPED.search(said) and not _FIRST_PERSON.search(said), said


def test_the_wrap_sentences_never_ask_for_a_typed_run():
    from meshpipeline.cad.alpha_wrap import words as W
    said = [W.refused_words("it has open edges"),
            W.delivered_words({"distances": {}, "reason": "open_edges"}),
            W.inside_delivered_words({"distances": {}, "small_gap_closed": {"width_mm": 2.0}, "sealed_gap_mm": 3.0})]
    said += [W.inside_refused_words(code, lid="inlet", inlet="inlet", others=["outlet"], seam=seam, names=["outlet"],
                                    apart=[])
             for code in ("leak", "no_way_through", "not_reached", "touching_spaces") for seam in (True, False)]
    said += [W.inside_refused_words("leak", width_mm=2.0)]
    for s in said:
        assert not re.search(r"run (it )?again", s, re.I), s
        assert not _FIRST_PERSON.search(s), s


def test_a_refused_wrap_promises_no_other_mesher():
    # wave 11 (contracts R2 / lead decision 8): the hex core is Opus's engine and no ladder follows a refused wrap on
    # Opus's part; what runs next is Opus's choice, so the sentence says only what happened
    from meshpipeline.cad.alpha_wrap import words as W
    for said in (W.refused_words("it has open edges"), W.refused_words("too slow", by_clock=True)):
        assert "other meshers" not in said and "meanwhile" not in said and "as drawn" not in said, said
