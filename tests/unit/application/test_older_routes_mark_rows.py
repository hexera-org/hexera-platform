# Responsibility: Verify the result's mark rows say nothing false and add no fixed tip on Opus's run (clean-out wave 2,
#   application.md R14/R15): a change Opus's run has no structured row for is "unconfirmed" - neither claimed done nor
#   counted as "not made" in the closing line - and whose run it is comes from the one run check (pipeline/opus_run
#   .owns, from the payload), so a failed or refused Opus run never falls to the older route's sentence reading. A run
#   no Opus path owns keeps its rows and tips.
# Boundaries: mark_results and final_result's closing words are the real ones; no workspace (nothing measured).
from __future__ import annotations

from meshpipeline.application import final_result as FR
from meshpipeline.application import mark_results as MRS


def _state(purpose: str) -> dict:
    return {"purpose": purpose, "dimensionality": "3D",
            "user_notes": [{"text": "make the mesh a bit finer overall", "change_of": "job-1", "source": "chat"}]}


def test_on_opus_s_cfd_change_run_an_unmeasured_change_is_unconfirmed_never_not_made():
    rows = MRS.rows(_state("external_cfd"), remarks=[])
    assert [r["status"] for r in rows] == [MRS.UNCONFIRMED]
    assert "try" not in rows[0] and rows[0]["why_not"] == MRS.OPUS_UNMEASURED
    assert FR.marks_not_made_words(rows) == ""


def test_opus_s_run_is_read_from_the_payload_even_with_no_workspace(monkeypatch):
    from meshpipeline.pipeline import opus_run
    asked = []
    monkeypatch.setattr(opus_run, "owns", lambda s: asked.append(s) or True)
    rows = MRS.rows({**_state(""), "openfoam_workspace": ""},
                    remarks=["You asked for finer elements on your part: done."])
    assert asked and rows[0]["status"] == MRS.UNCONFIRMED      # our own sentence is never read back for a status


def test_a_run_no_opus_path_owns_keeps_its_rows_and_tips():
    rows = MRS.rows(_state(""), remarks=[])
    assert rows[0]["status"] == "not_done" and rows[0]["try"]
    assert FR.marks_not_made_words(rows)
