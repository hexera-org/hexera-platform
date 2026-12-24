# Responsibility: Verify wave-6 A2 (reviewer_render): the older reviewer never speaks on Opus's run when no validated mesh reached it (R1), its non-verdict notes promise no "try again" (D1), a delivered mesh nobody reviewed leaves its plain line for the Mesh report and the report says it (R2), the report never says "Passed", "Delivered with notes" or "Checked" for an unreviewed mesh, a missed floor or ask, or a mesh nothing was measured on (decisions 1 and 2), and the rules plan adds no curvature number of its own (D2).
# Boundaries: node_reviewer is driven directly over a temp workspace; no model, no publisher (a stub records what would be said). The report is rendered from payloads shaped as the viewer payload writes them.
from __future__ import annotations

import asyncio
import json
import re
import types
from html import unescape

from tests.unit.agents.intake import kept_part as KP
from tests.unit.agents.intake.kept_part import KEPT_UPLOAD

import meshpipeline.agents.reviewer.visual as visual
from meshpipeline.pipeline import opus_run
from meshpipeline.render.mesh_report import NOT_REVIEWED_FILE, mesh_report_html

# the run's kind, named (never kept by an empty purpose): a 2D flow on cfMesh's native 2D workflow is a kept route's
# run; a typed 3D flow round a body and a 3D FEA solid are Opus's (engines/cfd_engineer.applies, fea_driver.applies)
KEPT_2D_FLOW = {"engine": "cfmesh", "purpose": "external_cfd", "dimensionality": "2D", **KEPT_UPLOAD}
OPUS_3D_FLOW = {"engine": "cfmesh", "purpose": "external_cfd", "dimensionality": "3D"}
OPUS_FEA_SOLID = {"engine": "gmsh", "purpose": "structural", "dimensionality": "3D"}


class _Said:
    def __init__(self):
        self.lines: list[str] = []

    def __call__(self, *_a, **_k):
        outer = self

        class _P:
            async def astage(self, *a, **k):
                outer.lines.append("<stage>")

            async def anote(self, text, **k):
                outer.lines.append(text)

            async def awarn(self, text, **k):
                outer.lines.append(text)
        return _P()


def _state(tmp_path, kind, owner, **over):
    """A run of `kind` on its upload, with the owner the run's start records (engine_select: owner_of), read by the
    real check and asserted - never written by hand."""
    s = {"job_id": "j", "openfoam_workspace": str(tmp_path), **kind,
         "mesh_manifest": {}, "engine_params": {}, "retry_count": 0,
         "geometry": {"ref": KP.upload_ref("duct.ecxml")},
         "request_txt": "r", "review_brief_txt": "b", "user_id": "u"}
    s.update(over)
    assert opus_run.owner_of(s) == owner
    s[opus_run.RUN_OWNER] = opus_run.owner_of(s)
    return s


def _run(monkeypatch, state):
    said = _Said()
    monkeypatch.setattr(visual, "execution_publisher", said)
    monkeypatch.setattr("meshpipeline.capture.logger.TrainingLogger",
                        lambda *a, **k: types.SimpleNamespace(log=lambda *a, **k: None))
    return asyncio.run(visual.node_reviewer(state)), said.lines


def _text(html: str) -> str:
    body = html.split("</style>", 1)[-1]
    return unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)))


# ------------------------------------------------------------------------------------------------ R1
def test_opus_run_with_no_validated_mesh_never_meets_the_older_reviewer(monkeypatch, tmp_path):
    # the vanished-mesh edge: node_deliver_sound returned {} and the failed attempt's executor_success stays False
    state = _state(tmp_path, OPUS_3D_FLOW, opus_run.OWNER_OPUS, executor_success=False)
    reached: list[int] = []
    monkeypatch.setattr(visual, "validate_plan", lambda *a, **k: reached.append(1))
    out, said = _run(monkeypatch, state)
    assert out == {} and said == [] and reached == []
    assert not (tmp_path / NOT_REVIEWED_FILE).exists()


def test_a_kept_run_with_no_validated_mesh_still_gets_its_plain_non_verdict(monkeypatch, tmp_path):
    state = _state(tmp_path, KEPT_2D_FLOW, opus_run.OWNER_KEPT, executor_success=False)
    out, said = _run(monkeypatch, state)
    assert out.get("api_failure") == "reviewer_evidence_missing"
    note = said[-1]
    # D1: what happened, and nothing about what to do next (the terminal message owns the way on)
    assert "problem on our side" in note and "try again" not in note.lower()


def test_no_reviewer_note_asks_the_user_to_try_again():
    src = open(visual.__file__, encoding="utf-8").read()
    assert "try again" not in src.lower()


# ------------------------------------------------------------------------------------------------ R2 (the mark)
def test_a_mesh_opus_did_not_build_leaves_its_not_reviewed_line(monkeypatch, tmp_path):
    # Opus's 3D flow, meshed on gmsh (an engine Opus did not build with)
    state = _state(tmp_path, {**OPUS_3D_FLOW, "engine": "gmsh"}, opus_run.OWNER_OPUS, executor_success=True)
    out, said = _run(monkeypatch, state)
    line = (tmp_path / NOT_REVIEWED_FILE).read_text(encoding="utf-8")
    assert out["review_not_done"] == line and "did not review it" in line and said == [line]


def test_an_engineer_safety_mesh_leaves_its_line_and_a_reviewed_one_clears_a_stale_mark(monkeypatch, tmp_path):
    q = tmp_path / "quality.json"
    q.write_text(json.dumps({"fea": {"made_by": "engineer", "floor": {
        "reviewed": False, "unreviewed": {"said": "A plain mesh of the whole part; it was not reviewed."}}}}))
    state = _state(tmp_path, OPUS_FEA_SOLID, opus_run.OWNER_OPUS, executor_success=True)
    out, _ = _run(monkeypatch, state)
    assert (tmp_path / NOT_REVIEWED_FILE).read_text(encoding="utf-8") == out["review_not_done"]
    # the same workspace, now reviewed by Opus: the review starts by clearing the old mark
    q.write_text(json.dumps({"fea": {"made_by": "engineer", "floor": {"reviewed": True, "met": True}}}))
    out, _ = _run(monkeypatch, state)
    assert out["reviewer_verdict"] == "PASS" and not (tmp_path / NOT_REVIEWED_FILE).exists()


def test_a_kept_review_that_did_not_conclude_leaves_its_line(tmp_path):
    class _Pub:
        async def awarn(self, text, op_id=""):
            pass
    inputs = types.SimpleNamespace(job_id="j", publish=_Pub(), review_save_dir=tmp_path / "review_1", manifest={},
                                   retry_count=1, rerun=0, workspace=tmp_path)
    note = visual._nonverdict_note("reviewer_exhausted")
    got = asyncio.run(visual._nonverdict(inputs, "reviewer_exhausted", note, "[X] out of time"))
    assert got["review_not_done"] == note == (tmp_path / NOT_REVIEWED_FILE).read_text(encoding="utf-8")


def test_the_viewer_payload_carries_the_mark(tmp_path):
    from meshpipeline.application.viewer_payload import _not_reviewed
    assert _not_reviewed(tmp_path) == ""
    (tmp_path / NOT_REVIEWED_FILE).write_text("gmsh built this mesh and Opus did not review it.\n")
    assert _not_reviewed(tmp_path) == "gmsh built this mesh and Opus did not review it."


def test_the_viewer_payload_reads_an_engineer_cfd_safety_mesh_without_a_mark(tmp_path):
    from meshpipeline.application.viewer_payload import _not_reviewed
    from meshpipeline.engines import cfd_engineer as CE
    (tmp_path / "mesh_quality.json").write_text(json.dumps({CE.MARK_KEY: {"made_by": "engineer", "floor": {
        "reviewed": False, "unreviewed": {"said": "A plain mesh of the duct; it was not reviewed."}}}}))
    assert _not_reviewed(tmp_path) == "A plain mesh of the duct; it was not reviewed."


# ------------------------------------------------------------------------------------------------ R2 (the report)
def _cfd(criteria, **extra):
    return {"engine": "snappy", "surface": {"kind": "polymesh", "is_mesh": True, "quality": {"cells": 1000}},
            "quality": {"cell_count": 1000, "mesh_units": "m", "criteria": criteria}, **extra}


_ROW = {"key": "max_non_ortho", "label": "Max non-orthogonality", "gating": True, "ok_when": "<= 70",
        "measured": 64.2, "passed": True}


def test_an_unreviewed_cfd_mesh_is_never_passed_in_the_report():
    line = "gmsh built this mesh, as you asked, and Opus did not review it."
    text = _text(mesh_report_html(_cfd([_ROW], not_reviewed=line)))
    assert "Delivered, not reviewed" in text and line in text
    assert not re.search(r"\bPassed\b", text)


def test_a_cfd_mesh_with_a_limit_or_an_ask_not_met_says_what_is_open():
    # its own non-deciding limit past its mark: notes (WORD-tmp1), and which one
    soft = {"key": "skew", "label": "Skewed faces", "gating": False, "ok_when": "<= 4", "measured": 9, "passed": False}
    text = _text(mesh_report_html(_cfd([_ROW, soft])))
    assert "Delivered with notes" in text and "Not met: Skewed faces." in text
    # an ask of the user's own not met is never a pass with notes (decision 1)
    asked = {"rows": [{"asked": "5 prism layers", "delivered": "3 layers", "met": False}]}
    text = _text(mesh_report_html(_cfd([_ROW], asked=asked)))
    assert "Delivered, but the one thing you asked for was not met" in text and "you asked 5 prism layers" in text
    assert "Passed" not in text


def test_a_mesh_nothing_was_measured_on_is_not_checked():
    text = _text(mesh_report_html(_cfd([])))
    assert "Not checked" in text and "No limit was measured on this mesh." in text
    assert "Checked" not in text.replace("Not checked", "")


def test_an_unreviewed_fea_mesh_says_so_with_its_words():
    words = "This is a plain mesh of the whole part and it was not reviewed."
    fea = {"summary": "1,000 linear tets, a solid mesh.", "reviewed": False,
           "check": {"outcome": "note", "rows": [], "words": words}}
    text = _text(mesh_report_html({"surface": {"fea": fea}}))
    assert "Delivered, not reviewed" in text and words in text and not re.search(r"\bPassed\b", text)


def test_a_reviewed_fea_mesh_that_missed_its_floor_is_delivered_with_concerns():
    fea = {"reviewed": True, "check": {"outcome": "note", "rows": [], "words": "The floor of 0.2 was not reached."}}
    text = _text(mesh_report_html({"surface": {"fea": fea}}))
    assert "Delivered with concerns" in text and "The floor of 0.2 was not reached." in text
    assert "Checked" not in text and "Passed" not in text


# ------------------------------------------------------------------------------------------------ D2
def test_the_rules_plan_leaves_curvature_to_the_engine():
    from meshpipeline.engines.rules_plan import GMSH_SPEC
    assert "curvature_nodes" not in GMSH_SPEC and "size" not in GMSH_SPEC
