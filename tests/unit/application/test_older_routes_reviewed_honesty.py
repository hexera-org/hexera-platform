# Responsibility: Verify wave 3 group A, "reviewed honesty" (lead decision 2, 20 Dec): nothing is said as reviewed
#   when it was not - the run box's line for a mesh the checks passed (pipeline R1), the result's verdict line on every
#   outcome (application R4), the storage-failure line (cfd owner note); the size note reads no user words by rule on
#   Opus's run (application R3); and no closing promises that typed "run it again" starts a run (api R3).
# Boundaries: pipeline/executor.passed_line, application/final_result (RunOutcome, render_message); no mesher, no model.
#   The stage before the plan step does not apply here: every line pinned is said at or after a run's end.
from __future__ import annotations

import json

from meshpipeline.application import final_result as fr
from meshpipeline.pipeline import executor as ex
from meshpipeline.pipeline import opus_run as OR


def _opus_ws(tmp_path, *, reviewed: bool):
    """A delivery Opus built (the CFD engineer's mark on its quality record), reviewed or a safety mesh it never
    looked at."""
    from meshpipeline.engines.cfd_engineer import MARK_KEY
    mark = {"made_by": "engineer"}
    if not reviewed:
        mark["floor"] = {"reviewed": False,
                         "unreviewed": {"said": "This is a plain mesh of the whole part and nobody reviewed it."}}
    (tmp_path / "mesh_quality.json").write_text(json.dumps({MARK_KEY: mark}))
    return str(tmp_path)


# ---- pipeline R1: the run box never says Opus reviewed a mesh it did not look at

def test_a_safety_mesh_opus_never_looked_at_is_not_said_as_reviewed_in_the_run_box(tmp_path):
    st = {"openfoam_workspace": _opus_ws(tmp_path, reviewed=False), OR.RUN_OWNER: OR.OWNER_OPUS}
    line = ex.passed_line(st, owned=True, engineer_kept=False)
    assert "already reviewed" not in line
    assert line.startswith("Every check passed") and "nobody reviewed it" in line


def test_a_mesh_opus_reviewed_is_said_as_reviewed(tmp_path):
    st = {"openfoam_workspace": _opus_ws(tmp_path, reviewed=True), OR.RUN_OWNER: OR.OWNER_OPUS}
    assert ex.passed_line(st, owned=True, engineer_kept=False) == \
        "Every check passed - Opus already reviewed this mesh as it built it"


def test_the_other_run_box_lines_are_unchanged(tmp_path):
    # Opus's run, a mesh Opus did not build (a typed gmsh CFD run): no review claimed
    assert ex.passed_line({"openfoam_workspace": str(tmp_path)}, owned=True, engineer_kept=False) == \
        "Every check passed"
    # a kept route: the older reviewer follows
    assert ex.passed_line({"openfoam_workspace": ""}, owned=False, engineer_kept=False) == \
        "Every check passed - sending the mesh for review"
    assert "check it missed" in ex.passed_line({}, owned=True, engineer_kept=True)


# ---- application R4: the not-reviewed line is said on every outcome

_LINE = "Snappy built this mesh, as you asked, and Opus did not review it."


def _delivered(*caveats) -> fr.FinalResult:
    return fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                          status=fr.TerminalStatus.succeeded, engine="snappy", purpose="internal_cfd",
                          executor_success=True, required_ready=True, requirement_caveats=list(caveats))


def test_a_check_concern_on_a_mesh_nobody_reviewed_still_says_it_was_not_reviewed():
    res = _delivered({"kind": fr.GATE_CONCERN, "gate": "quality_floor", "words": "The quality floor did not pass."},
                     {"kind": fr.MEASURED_VERDICT, "outcome": "pass", "missed": [], fr.NOT_REVIEWED: _LINE})
    assert fr.review_outcome_of(res.to_dict()) == "delivered_with_concerns"
    verdict = next(x for x in fr.render_message(res).splitlines() if x.startswith("Verdict: "))
    assert verdict.startswith("Verdict: delivered with concerns") and _LINE in verdict


def test_a_reviewed_concern_says_no_not_reviewed_line():
    res = _delivered({"kind": fr.GATE_CONCERN, "gate": "quality_floor", "words": "The quality floor did not pass."},
                     {"kind": fr.MEASURED_VERDICT, "outcome": "pass", "missed": []})
    assert "did not review" not in fr.render_message(res)


# ---- cfd owner note: the storage failure never claims a review

def test_the_storage_failure_line_never_says_reviewed():
    res = fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                         status=fr.TerminalStatus.failed, failure_category=fr.FailureCategory.delivery_failed.value)
    text = fr.render_message(res)
    assert "could not be stored" in text and "reviewed" not in text
    from pathlib import Path
    up = (Path(fr.__file__).parent / "artifact_uploader.py").read_text()
    assert "built and reviewed" not in up


# ---- application R3: the size note reads no user words on Opus's run

_WORDS = {"domain": "car", "request_txt": "external aero round a car at 40 m/s"}


def test_the_size_note_reads_no_words_on_opus_s_run():
    owned = fr.RunOutcome.from_graph_state({**_WORDS, OR.RUN_OWNER: OR.OWNER_OPUS, "executor_success": True})
    assert owned.words == ""


def test_the_size_note_keeps_the_words_on_a_kept_route():
    # a real kept run: a 2D section on cfMesh, its owner as the run's start records it (opus_run.owner_of)
    section = {"domain": "wing", "request_txt": "2D flow round a wing section at 40 m/s", "purpose": "conjugate_heat_transfer",
               "dimensionality": "3D", "engine": "cfmesh", "executor_success": True}
    assert OR.owner_of(section) == OR.OWNER_KEPT
    kept = fr.RunOutcome.from_graph_state({**section, OR.RUN_OWNER: OR.owner_of(section)})
    assert "wing" in kept.words


# ---- api R3: no closing says a typed "run it again" starts a run

def test_no_closing_promises_a_typed_run_it_again():
    cancelled = fr.build_cancelled_result(job_id="j", owner_id="o", engine="cfmesh")
    for res in (cancelled,
                fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                               status=fr.TerminalStatus.failed,
                               failure_category=fr.FailureCategory.attempts_exhausted.value, attempts=3,
                               attempts_max=3)):
        text = fr.render_message(res)
        assert "run it again" not in text and fr.GO_AGAIN in text
        assert "tell me" not in text.lower() and "I will" not in text
