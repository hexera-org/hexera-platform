# Responsibility: Verify the run end on Opus's run and on the kept routes (wave 5, A2): a check's refusal kept on the
#   last attempt says its finding with no rule-ladder way on on Opus's run (pipeline R1); a delivered mesh with no verdict
#   reads "not reviewed", never empty (console R2, server half); the run records name Opus's own route on its run
#   (application R12); the closing lines promise no action from typed words and speak in no first person (R5, R9, R11).
# Boundaries: the result's own rules on hand-made records; no graph, no database.
from __future__ import annotations

import re

from meshpipeline.application import final_result as fr
from meshpipeline.contracts.failure_cause import GO_AGAIN

_FIRST_PERSON = re.compile(r"\b(I|I'll|I'm|me|my)\b")

KEPT_CONCERN = {"kind": fr.GATE_CONCERN, "gate": "wall_resolution", "words": "the cells at the walls are too coarse",
                "way_on": "ask for finer cells at the walls in your notes (a size in mm)"}


def _rendered(caveats: list) -> str:
    rec = fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                         status=fr.TerminalStatus.succeeded, engine="snappy", purpose="external_cfd",
                         executor_success=True, requirement_caveats=caveats)
    return fr.render_message(rec)


# ------------------------------------------------------------------------------------ pipeline R1, final_result half
def test_on_opus_run_a_kept_refusal_says_its_finding_and_no_fixed_way_on():
    plain = fr.without_fixed_way_on([dict(KEPT_CONCERN)], opus=True)
    assert plain == [{k: v for k, v in KEPT_CONCERN.items() if k != "way_on"}]
    text = _rendered(plain)
    assert "the cells at the walls are too coarse" in text
    assert "To get a better mesh" not in text and "in your notes" not in text
    assert GO_AGAIN in text                                  # the closing's own way on


def test_on_a_kept_route_the_refusal_keeps_its_way_on():
    kept = fr.without_fixed_way_on([dict(KEPT_CONCERN)], opus=False)
    assert kept == [KEPT_CONCERN]
    assert "To get a better mesh: ask for finer cells at the walls" in _rendered(kept)


def test_only_a_check_refusal_loses_its_way_on():
    other = {"kind": fr.CAD_FIDELITY, "items": ["the fillet is 0.4 mm off"], "way_on": "kept"}
    assert fr.without_fixed_way_on([other], opus=True) == [other]


# --------------------------------------------------------------------------------------- console R2, server half
def test_a_delivered_mesh_with_no_verdict_is_not_reviewed_never_empty():
    assert fr.review_outcome_of({"status": "succeeded"}) == "delivered_not_reviewed"
    assert fr.review_outcome_of({"status": "succeeded", "reviewer_verdict": "passed"}) == "passed"
    # a repaired CAD file with no mesh has no mesh review at all
    assert fr.review_outcome_of({"status": "succeeded", "repair": {"choice": "standalone"}}) is None


# ------------------------------------------------------------------------------------------------ R9 word actions
def test_the_size_and_fidelity_notes_promise_no_typed_action():
    scale = "\n".join(fr._physical_scale_lines({"words": "The mesh is 4.7 mm long, small for a car."}))
    fidelity = "\n".join(fr._cad_fidelity_lines({"items": ["the fillet is 0.4 mm off"]}))
    assert "say which one" not in scale and GO_AGAIN in scale
    assert "ask for a finer mesh" not in fidelity and "finer mesh there follows the CAD" in fidelity


# ---------------------------------------------------------------------------------------------- R5 / R11 voice
def test_the_out_of_credits_and_mesh_gone_lines_speak_in_no_first_person():
    import inspect

    from meshpipeline.application import spend_gate
    from meshpipeline.application.job_service import DISPUTE_MESH_GONE
    assert not _FIRST_PERSON.search(DISPUTE_MESH_GONE) and DISPUTE_MESH_GONE.endswith(GO_AGAIN)
    assert "finer here" not in DISPUTE_MESH_GONE
    said = " ".join(re.findall(r'"([^"]*)"', inspect.getsource(spend_gate.admit)))
    assert "out of credits, so this run was not started" in said and not _FIRST_PERSON.search(said)


# ------------------------------------------------------------------------------------------------------------ R12
def test_opus_run_records_name_opus_own_route_and_its_checker():
    from meshpipeline.agents.reviewer.settings import VISUAL_REVIEWER_ROUTE
    from meshpipeline.application import pipeline_run as pr
    from meshpipeline.application import run_reproducibility as rr
    from meshpipeline.engines.snappy.settings import PLANNER_ROUTE

    opus = rr.ai_provenance(opus=True)
    assert set(opus) == {"mesh_engineer", "mesh_checker"}
    assert opus["mesh_engineer"]["model"] == PLANNER_ROUTE.primary.model
    assert opus["mesh_checker"]["model"] == VISUAL_REVIEWER_ROUTE.primary.model
    assert set(rr.ai_provenance()) == {"intake", "builder", "planner", "reviewer"}

    started = {"builder": {"model": "x"}, "intake": {"model": "y"}}
    assert pr._model_configs_of({"run_owner": "kept", "agent_model_configs": started}) == started
    got = pr._model_configs_of({"run_owner": "opus", "agent_model_configs": started})
    assert set(got) == {"mesh_engineer", "mesh_checker"}
    rec = rr.build("j", {"run_owner": "opus"})
    assert set(rec["ai"]["routes"]) == {"mesh_engineer", "mesh_checker"}


# ------------------------------------------------------------------------------------- wave 6 F1 (application R3/R4/D9)
_TYPED_OR_WE = re.compile(r"\bask for\b|in your notes|\b(we|We|our|Our)\b|Say (what|in this chat)")


def test_the_narrow_gap_note_tells_facts_from_the_record_and_ends_on_the_one_way_on():
    c = {"kind": fr.NARROW_PASSAGES, "floor": 10.0, "cells_across": 7.1, "share": 0.065, "width_m": 0.021,
         "spots": 3, "aim": 15.0, "cells_needed": 20_000_000, "cell_limit": 8_000_000}
    text = "\n".join(fr._narrow_passage_lines(c))
    assert "The floor is 10." in text and "The rule is 15 cells across every gap" in text
    assert "common practice" not in text and "20 to 40" not in text     # wave 9: no fixed practice range
    assert "15 cells across all of them takes about 20 million cells" in text
    assert not _TYPED_OR_WE.search(text) and text.endswith(GO_AGAIN)


def test_a_narrow_gap_record_without_its_floor_or_aim_reads_them_from_the_rule_never_a_literal():
    from meshpipeline.engines.gap_sizing import GAP_CELLS_ACROSS, GAP_FLOOR_CELLS
    text = "\n".join(fr._narrow_passage_lines({"kind": fr.NARROW_PASSAGES, "cells_across": 7.1, "spots": 2}))
    assert f"The floor is {GAP_FLOOR_CELLS:g}." in text
    assert f"The rule is {GAP_CELLS_ACROSS:g} cells across every gap" in text
    assert "A finer mesh resolves these gaps." in text and text.endswith(GO_AGAIN)
    assert not _TYPED_OR_WE.search(text)


def test_a_check_refusal_with_no_words_and_the_limits_closing_speak_in_no_product_we():
    text = _rendered([{"kind": fr.GATE_CONCERN, "gate": "x"}])
    assert "a check refused this mesh" in text and "our checks" not in text
    rec = fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                         status=fr.TerminalStatus.succeeded, engine="snappy", purpose="external_cfd",
                         executor_success=True)
    closing = fr.measured_concerns_closing(rec)
    assert "past the mesh's limits" in closing and "we aim" not in closing and closing.endswith(GO_AGAIN)


def test_a_file_and_setup_both_refused_end_on_the_one_way_on():
    _cat, _cause, what, nxt = fr._admission_account(
        {"phases": ["measured", "declared"], "reason": "open shell", "declared_reason": "too fine"}, "snappy")
    assert "The setup also needs a change before this can run: too fine." in what
    assert what.endswith(GO_AGAIN) and "Say in this chat what to change" not in what and nxt == ""


def test_a_request_that_needs_a_change_ends_on_the_one_way_on():
    rec = fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                         status=fr.TerminalStatus.failed, engine="snappy", purpose="external_cfd",
                         failure_category=fr.FailureCategory.incompatible_requirements.value)
    text = fr.render_message(rec)
    assert f"A change to the request is needed before this can be meshed. {GO_AGAIN}" in text
    assert "Say what to change in this chat" not in text
