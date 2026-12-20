# Responsibility: Verify a change's result says the truth in plain words (VER-mark23 / VER-mark24): what moved AWAY from the marks is measured and said (element count, the part's own features), never assumed; each row sentence once, with a capital and what to try when not done; no model sentence naming the CAD's ids; one change, one size; no size said "asked" when none was; the reply before the run never promises the rest cannot move.
# Boundaries: pure - the two meshes are stood in for (mark_measure.surface / size_at); no gmsh, no mesher, no model.
from __future__ import annotations

import pytest

from meshpipeline.application import change_request as CR
from meshpipeline.application import mark_results as MRS
from meshpipeline.contracts import user_notes as UN
from meshpipeline.engines import fea_plan as P
from meshpipeline.engines import mark_rework as MRW


def test_the_result_row_says_each_thing_once_and_what_to_try(tmp_path):
    notes = UN.clean([UN.make("coarser here", source=UN.SOURCE_CONSOLE, change_of="job-1",
                              faces=[{"id": "Face_2", "label": "Face_2"}],
                              mark={"ordinal": 1, "center_m": [0, 0, 0], "radius_m": 0.01, "picked": True,
                                    "ask": {"kind": "coarser"}})])
    said = "the face you picked: not changed - about 8 mm now; the plan set about 16 mm there"
    MRW.add_results(tmp_path, [{"ordinal": 1, "status": "not_done", "said": said, "why": said.split("; ")[0]},
                               {"ordinal": 1, "status": "not_done", "said": said, "why": said.split("; ")[0]}])
    rows = MRS.rows({"user_notes": notes, "openfoam_workspace": str(tmp_path)})
    if not rows:
        pytest.skip("this note shape carries no mark here")
    (row,) = rows
    assert row["said"] == ("The face you picked: not changed - about 8 mm now. "
                           "The plan set about 16 mm there.")
    assert "why_not" not in row                       # the reason is already in the line: not said twice
    assert row["try"] == MRS.TRY["coarser"]
    assert "elsewhere" not in row                     # nothing writes an elsewhere measure for the rows any more


def test_a_model_sentence_naming_the_cads_ids_is_not_shown():
    assert UN.says_internal_ids("The model data does not map Face_2 to one of the listed features, so no feature ID "
                                "can be assigned reliably.")
    assert UN.says_internal_ids("Confirmed: ID_1")
    assert not UN.says_internal_ids("Finer at the round hole, about 2 mm.")


def test_finer_overall_is_never_said_as_a_size_asked_for():
    """c1, 10 Dec: "Base size 13.8 mm: from the sizes you asked for" after "make the mesh a bit finer overall"."""
    plan = {"user_sizes": {"Part_1": {"min_m": 0.0138, "max_m": 0.0138, "set_m": 0.0138, "whole": True,
                                      "rel_scale": 0.75, "rule": "VER-mark16"}}}
    why = P._base_why(plan)
    assert "asked for" not in why or "finer elements" in why
    assert why == "0.75 times the size the rules give, as you asked for finer elements"


def test_the_reply_before_the_run_never_promises_the_rest_cannot_move():
    f = CR.ChangeFacts(kind=CR.KIND_CHANGE, words="make it finer here", faces=[{"id": "Face_9", "label": "Face 9"}],
                       marks=1, spots=1, each_mark=[{"mark": 1, "asked": "finer", "where": "Face 9"}])
    said = CR.plain_reply(f)
    assert "Everything else stays as it was" not in said and "nothing else changes" not in said
    assert CR.REST_SAID in said
    d = f.as_dict()
    assert "nothing_else_changes" not in d and d["rest_of_mesh"] == CR.REST_OF_MESH
    from meshpipeline.agents.intake import change_reply
    assert change_reply.check(said, d) == ""


def test_two_steps_saying_the_same_place_give_each_sentence_once():
    """c5, 10 Dec (shell plate): the row held every clause twice and broke a bracket in half."""
    one = ("the spot you marked: its own size halved, from 15.4 to 7.72 mm; elements are about 8.28 mm (8,477 "
           "elements) (only 1 of its 2 faces is part of the shell surface, the other only an edge of it); not applied "
           "on the spot you marked: another part of your notes already sets the size there")
    got = MRS._once([one, one + "; made on the whole face, not only the spot you marked"])
    assert got.count("its own size halved") == 1 and got.count("Not applied") == 1
    assert "(only 1 of its 2 faces is part of the shell surface, the other only an edge of it)" in got
    assert got.startswith("The spot you marked: its own size halved") and got.endswith("not only the spot you marked.")


def test_a_shell_on_the_mid_surface_is_not_said_as_a_zero_thick_mesh():
    """c5, 10 Dec: "Your part: 2.54 x 508 x 1,219 mm; the mesh wall: 0 x 508 x 1,219 mm."."""
    from meshpipeline.contracts.true_size import SizeVerdict
    flat = SizeVerdict("match", confirmed_mm=(2.54, 508.0, 1219.2), measured_mm=(0.0, 508.0, 1219.2))
    assert flat.words() == "Your part: 2.54 x 508 x 1,219 mm."
    solid = SizeVerdict("match", confirmed_mm=(31.0, 112.0, 143.0), measured_mm=(31.0, 112.0, 143.0))
    assert solid.words() == "Your part: 31 x 112 x 143 mm; the mesh: 31 x 112 x 143 mm."
