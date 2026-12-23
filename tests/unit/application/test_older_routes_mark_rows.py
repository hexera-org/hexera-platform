# Responsibility: Verify the result's mark rows say nothing false and add no fixed tip on Opus's run (clean-out wave 2,
#   application.md R14/R15): a change Opus's run has no structured row for is "unconfirmed" - neither claimed done nor
#   counted as "not made" in the closing line - and whose run it is comes from the one run check (pipeline/opus_run
#   .owns, from the payload), so a failed or refused Opus run never falls to the older route's sentence reading. A run
#   no Opus path owns keeps its rows and tips.
# Boundaries: mark_results and final_result's closing words are the real ones; no workspace (nothing measured).
from __future__ import annotations

from tests.unit.agents.intake import kept_part
from tests.unit.agents.intake.kept_part import KEPT_UPLOAD

from meshpipeline.application import final_result as FR
from meshpipeline.application import mark_results as MRS
from meshpipeline.pipeline import opus_run

_NOTES = [{"text": "make the mesh a bit finer overall", "change_of": "job-1", "source": "chat"}]


def _opus() -> dict:
    """Opus's run: a 3D external flow round the part's STEP upload (re-audit 8 tests ROUTE 25/27: the real check)."""
    state = {"purpose": "external_cfd", "dimensionality": "3D", "user_notes": list(_NOTES),
             "geometry": {"ref": kept_part.upload_ref()}}
    assert opus_run.owner_of(state) == opus_run.OWNER_OPUS
    return state


def _kept() -> dict:
    """A kept route's run: 2D plane stress of a section of the part's upload (Opus makes no 2D mesh)."""
    state = {"purpose": "structural", "dimensionality": "2D", **KEPT_UPLOAD, "user_notes": list(_NOTES),
             "geometry": {"ref": kept_part.upload_ref("section.ecxml")}}
    assert opus_run.owner_of(state) == opus_run.OWNER_KEPT
    return state


def test_on_opus_s_cfd_change_run_an_unmeasured_change_is_unconfirmed_never_not_made():
    rows = MRS.rows(_opus(), remarks=[])
    assert [r["status"] for r in rows] == [MRS.UNCONFIRMED]
    assert "try" not in rows[0] and rows[0]["why_not"] == MRS.OPUS_UNMEASURED
    assert FR.marks_not_made_words(rows) == ""


def test_opus_s_run_is_read_from_the_payload_even_with_no_workspace():
    # no workspace, so nothing Opus built is there to mark it: the payload alone says whose run it is
    state = {**_opus(), "openfoam_workspace": ""}
    assert opus_run.owns(state) and not opus_run.builds(state)
    rows = MRS.rows(state, remarks=["You asked for finer elements on your part: done."])
    assert rows[0]["status"] == MRS.UNCONFIRMED      # our own sentence is never read back for a status


def test_a_run_no_opus_path_owns_keeps_its_rows_and_tips():
    rows = MRS.rows(_kept(), remarks=[])
    assert rows[0]["status"] == "not_done" and rows[0]["try"]
    assert FR.marks_not_made_words(rows)
