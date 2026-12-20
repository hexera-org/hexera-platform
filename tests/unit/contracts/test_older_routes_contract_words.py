# Responsibility: Verify the contract and CAD words of wave 6 H1 (decision 3): no product "we / our", no line that tells
# the user to say or type something, and every reader of a reworded lead still takes the old words on stored records.
from __future__ import annotations

import re

from meshpipeline.application import final_result as FR
from meshpipeline.cad import flow_reading as fr
from meshpipeline.contracts import flow_conditions as FC
from meshpipeline.contracts import solver_limits as SL
from meshpipeline.contracts import user_notes as UN
from meshpipeline.engines import control_appliers as CA
from meshpipeline.engines import mesh_requirements as MR
from meshpipeline.engines import meshing_standard as MS
from meshpipeline.engines import model_route as MRT
from meshpipeline.engines import resolution_policy as RP
from meshpipeline.engines import shell_ai_fix as SAF

_WE = re.compile(r"\b(?:we|our|ours|us|I)\b")
_SAY = re.compile(r"\b(?:say|tell)\b|\btype (?:it|in)\b|for you to", re.I)


def _plain(text: str) -> None:
    assert not _WE.search(text), text
    assert not _SAY.search(text), text


# BEFORE THE PLAN STEP: the ECXML thermal intake's one notes question, asked before any approval
def test_the_notes_question_has_no_we_and_no_say_no_line():
    _plain(UN.QUESTION)


def test_a_conversation_stored_with_the_old_question_still_counts_as_asked_and_answered():
    old = UN._OLD_QUESTIONS[0]
    assert "Say 'no'" in old
    for q in (UN.QUESTION, old):
        convo = [{"role": "assistant", "content": q}, {"role": "user", "content": "a finer mesh at the fins"}]
        assert UN.asked(convo)
        assert UN.answers_now(convo)
        assert UN.answer(convo) == (1, "a finer mesh at the fins")
    assert not UN.asked([{"role": "assistant", "content": "Anything specific about the mesh?"}])


# BEFORE THE PLAN STEP: the upload's read of a vehicle on its wheels (geometry_fields.flow_axis_from shows the reason)
def test_a_vehicle_with_ends_alike_states_the_fact_and_asks_nothing():
    said = fr.vehicle_said({"supports": 4, "axis": "x", "nose": None})
    assert "two ends look alike" in said["reason"]
    _plain(said["reason"])


def test_kept_notes_reader_words_are_plain_facts():
    _plain(MR.NOT_PLACED_WHY)
    _plain(MR.UNREAD_WORDS)
    assert "Opus" not in MR.UNREAD_WORDS        # this reader runs only off Opus's runs: never named as the reader
    for _pattern, why in MR._NOT_MESH_HINTS:
        assert not _WE.search(why), why


def test_a_default_row_is_led_default_and_every_reader_takes_the_old_lead_too():
    rows = [{"id": "d1", "asked": "inlet velocity 2 m/s", "proposed": True}]
    assert MR.defaults_said(rows) == "Default, not typed by you: inlet velocity 2 m/s."
    assert MR.asked_rows({"requirements": {"rows": rows}}, told=True)[0]["label"] == "Default: inlet velocity 2 m/s"
    sec = {"status": "used", "requirements": {"rows": rows}}
    assert MR.words(sec)[0] == "Default: inlet velocity 2 m/s."
    for lead in ("Default, not typed by you: x.", "Our default, not typed by you: x."):
        assert UN.result_lines([lead]) == [lead]
        assert MS.remark({"standard": {"from": {"a": "settings"}}}, lead) == lead
    for label in ("Default: 5 wall layers", "Our default: 5 wall layers"):
        fr_rec = {"requirement_caveats": [{"kind": FR.MEASURED_VERDICT,
                                           "missed": [{"key": "asked_layers", "label": label}]}]}
        assert FR.asks_of(fr_rec) is None


def test_flow_conditions_say_what_is_missing_without_we():
    assert not _WE.search(FC.speed_ms("mach 0.5", "water")[1])
    assert not _WE.search(FC.speed_ms("fast", "air")[1])
    assert FC.conditions("oil", "1 m/s", "functions")["why"] == "no viscosity is known for oil"
    assert FC.DEFAULT_WORDS == "the default"


def test_a_plan_row_nobody_chose_reads_as_planned_in_the_new_words_and_the_old():
    for words in (FC.DEFAULT_WORDS, FC.OLD_DEFAULT_WORDS):
        row = f"Y+ of about 50 at the walls (wall functions, y+ 30-300, {words}), for water at 1 m/s, as asked"
        assert FR._plan_said(row).endswith("as planned")


def test_control_appliers_and_resolution_notes_have_no_product_voice():
    for fn in (CA.snappy_cells_across, CA.cfmesh_cells_across):
        status, built = fn({"internal": False}, 10)
        assert status == "not_applied" and not _WE.search(built) and "yours" not in built
    for c in ({"kind": RP.RESOLUTION_SHORT, "cells_across": 7.1, "floor": 12},
              {"kind": RP.RESOLUTION_SHORT, "floor": 12}):
        assert not any(_WE.search(line) for line in RP.note_lines(c))


def test_shell_lines_have_no_we_and_old_logs_still_count_an_area_that_needs_a_tool():
    for outcome in (SAF.NEEDS_TOOL, "needs a tool we lack"):
        lines = SAF.result_lines({"events": [{"signature": "a", "outcome": outcome}]}, 10, 10)
        said = " ".join(lines)
        assert "1 area needs a kind of fix not built yet" in said and not _WE.search(said)
    assert not _WE.search(MRT.NO_SWEEP)


def test_solver_limit_sources_have_no_our():
    assert not _WE.search(SL.NASTRAN_PYR_OURS)
    assert not any(_WE.search(v) for v in SL.NOT_JUDGED.values())
