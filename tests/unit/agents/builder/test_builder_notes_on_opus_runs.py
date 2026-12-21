# Responsibility: Verify the user's notes are written into an attempt's workspace only where a step reads them (wave 9
#   decision 4, re-audit 8 reviewer_render FIX 1): on Opus's run nothing reads user_notes.txt (Opus reads the user's
#   words in its chat; the rules plan reads none), so none is written and the design receipt never says "Your notes
#   were read as guidance"; a kept run still gets the file and the receipt.
# Boundaries: the attempt's context files and the design receipt's rows on a temporary workspace; no engine runs.
from __future__ import annotations

from meshpipeline.agents.builder import attempt
from meshpipeline.contracts import mesh_design as MD
from meshpipeline.contracts import user_notes as un
from meshpipeline.pipeline import opus_run

SPEC = "Refine around the four bolt holes."


def _state(owner: str) -> dict:
    return {"user_notes": un.clean([un.make(SPEC, source=un.SOURCE_CONSOLE)]), "request_txt": "r",
            "engine": "gmsh", opus_run.RUN_OWNER: owner}


def test_on_opus_s_run_no_notes_file_is_written_and_no_receipt_says_they_were_read(tmp_path):
    state = _state(opus_run.OWNER_OPUS)
    assert opus_run.owns(state)
    (tmp_path / un.NOTES_FILE).write_text("carried from an earlier attempt", encoding="utf-8")
    attempt._context_files(tmp_path, state, "")
    assert not (tmp_path / un.NOTES_FILE).exists()           # a carried file is removed too
    assert MD._notes_rows(tmp_path) == []


def test_on_a_kept_run_the_notes_file_is_written_and_said(tmp_path):
    state = _state(opus_run.OWNER_KEPT)
    assert not opus_run.owns(state)
    attempt._context_files(tmp_path, state, "")
    assert SPEC in (tmp_path / un.NOTES_FILE).read_text(encoding="utf-8")
    assert [r for r in MD._notes_rows(tmp_path) if "read as guidance" in str(r)]
