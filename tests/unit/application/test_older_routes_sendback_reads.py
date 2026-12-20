# Responsibility: Verify that on OPUS'S RUNS nothing reads a change's words and marks before or after Opus (19 Dec,
#   older-routes clean-out): the run-start reading (application/change_spec.at_run_start - the MarkIntent model and its
#   mark_asks word-rule fallback) is skipped on a run Opus builds (change_spec.opus_reads = pipeline/opus_run.owns: an
#   FEA solid, every flow run) and kept on the kept routes (a shell, shell + solid, 2D, ECXML thermal), and
#   a mark's row on Opus's run is judged from Opus's structured rows only - never by reading our own result sentence
#   back with a regex (application/mark_results, reviewer_render 15). A kept route still reads its own lines.
# Boundaries: pure - no model, no mesher; the workspace files the engines write are stood in for.
from __future__ import annotations

import json
from pathlib import Path

from meshpipeline.application import change_spec as CS
from meshpipeline.application import mark_results as MRS
from meshpipeline.contracts import user_notes as UN
from meshpipeline.engines import mark_rework as MRW

SOLID = {"purpose": "structural", "dimensionality": "3D", "fea_mesh_as": "solid", "intake_patches": []}
LINE = "You asked for finer elements at Face 7: the last mesh had about 4 mm there; this one has about 2 mm."


# ------------------------------------------------------------------------------------- the run-start reading ----
def test_opus_s_runs_read_the_change_themselves():
    assert CS.opus_reads(SOLID)                                                         # an FEA solid: fea_engineer
    assert CS.opus_reads({"purpose": "external_cfd"})                                   # every flow run is Opus's
    assert CS.opus_reads({"purpose": "internal_cfd"})


def test_the_kept_routes_keep_their_own_reading():
    assert not CS.opus_reads({**SOLID, "fea_mesh_as": "shell"})                         # a shell
    assert not CS.opus_reads({**SOLID, "fea_mesh_as": "mixed"})                         # shell + solid
    assert not CS.opus_reads({**SOLID, "dimensionality": "2D"})                         # 2D plane stress
    assert not CS.opus_reads({"purpose": "thermal"}) and not CS.opus_reads(None)


def test_the_change_reading_is_the_run_s_one_ownership_check():
    # (decision 3: change_spec.opus_reads agrees with pipeline/opus_run.owns on every run, a typed engine's included)
    from meshpipeline.pipeline import opus_run
    for state in (SOLID, {**SOLID, "fea_mesh_as": "shell"}, {"purpose": "external_cfd", "mesh_engine": "vmtk"},
                  {"purpose": "internal_cfd", "mesh_engine": "netgen"}, {"purpose": "thermal"}, None):
        assert CS.opus_reads(state) is opus_run.owns(state)


def test_the_run_start_skips_the_mark_reader_on_opus_s_run():
    # application/pipeline_run's run-start hunk: at_run_start (MarkIntent + mark_asks) only when Opus does not read
    src = (Path(__file__).resolve().parents[3] / "src/meshpipeline/application/pipeline_run.py").read_text()
    guard = src.index("_CS.opus_reads(initial_state)")
    assert guard < src.index("_CS.at_run_start, str(session_id)")
    assert src.index("_CS.words_of(req.user_notes)[1] or _MI.items_of(req.user_notes)") > guard


# ---------------------------------------------------------------------------------------- the marks' rows ----
def _notes() -> list:
    return UN.clean([UN.make("finer here", source=UN.SOURCE_CONSOLE, change_of="first",
                             faces=[{"id": "Face_7", "label": "Face 7"}],
                             mark={"ordinal": 1, "center_m": [0, 0, 0], "radius_m": 0.01, "picked": True,
                                   "ask": {"kind": "finer"}})])


def _opus_ws(tmp_path: Path) -> Path:
    (tmp_path / "quality.json").write_text(json.dumps({"fea": {"made_by": "engineer"}}))
    return tmp_path


def test_a_kept_route_reads_its_own_measured_line():
    rows = MRS.rows({"user_notes": _notes()}, remarks=[LINE])
    assert rows[0]["status"] == "done" and rows[0]["measured"][0]["after"] == 2.0


def test_on_opus_s_run_our_own_sentence_is_never_read_back_for_a_status(tmp_path):
    # (whose run it is: pipeline/opus_run.owns, from the payload - an FEA solid; unconfirmed, never "not made")
    rows = MRS.rows({**SOLID, "user_notes": _notes(), "openfoam_workspace": str(_opus_ws(tmp_path))}, remarks=[LINE])
    assert rows[0]["status"] == MRS.UNCONFIRMED and rows[0]["why_not"] == MRS.OPUS_UNMEASURED
    assert "try" not in rows[0]                                        # no fixed tip on Opus's row
    assert rows[0]["measured"] == [] and rows[0]["said"] == ""


def test_on_opus_s_run_a_mark_is_judged_by_opus_s_own_rows(tmp_path):
    ws = _opus_ws(tmp_path)
    # (engines/fea_engineer.tell_change: the checker's verdict on the line locked for the mark, measured before/after)
    (ws / MRW.RESULTS).write_text(json.dumps([{
        "ordinal": 1, "status": "done", "said": "You asked for 2 mm at Face 7: 4 -> 2 mm.", "why": "",
        "measured": [{"what": "size_at", "before": 4.0, "after": 2.0, "unit": "mm"}]}]))
    rows = MRS.rows({"user_notes": _notes(), "openfoam_workspace": str(ws)}, remarks=[])
    assert rows[0]["status"] == "done" and rows[0]["measured"][0]["before"] == 4.0


def test_on_opus_s_run_words_with_no_row_of_opus_s_are_not_read_from_the_lines(tmp_path):
    notes = UN.clean([UN.make("make the mesh finer overall", source=UN.SOURCE_CONSOLE, change_of="first")])
    lines = ["You asked for finer elements on your part: its own size is halved."]
    kept = MRS.rows({"user_notes": notes}, remarks=lines)
    assert kept[0]["status"] == "done"                                 # a kept route: its own lines, as before
    opus = MRS.rows({**SOLID, "user_notes": notes, "openfoam_workspace": str(_opus_ws(tmp_path))}, remarks=lines)
    assert opus[0]["status"] == MRS.UNCONFIRMED and opus[0]["why_not"] == MRS.OPUS_UNMEASURED
