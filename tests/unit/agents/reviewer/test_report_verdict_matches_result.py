# Responsibility: Verify wave 11 F (reviewer_render R1, R2, lead decision 7): the Mesh report's verdict matches the
# result screen. Opus's open lines (its own checker's unmet) ride on the viewer payload and read "Delivered with
# concerns", as final_result's OPUS_UNMET does; a kept review that crashed before it concluded is "not reviewed" on the
# result (final_result NOT_REVIEWED) and in the report (the workspace's not-reviewed mark), never "Passed".
# Boundaries: the rescue runs on a stood-in graph over a REAL kept run (a 2D external flow on cfMesh, its owner read by
# the real check); the terminal rules and the report renderer are the real ones. Nothing meshes.
from __future__ import annotations

import asyncio
import json
import re
from html import unescape
from types import SimpleNamespace

from tests.unit.application.test_verdict_by_limits import _final, _status
from tests.unit.application.test_verdict_by_limits import _state as kept_flow

from meshpipeline.application import final_result as fr
from meshpipeline.application import post_gate_rescue as R
from meshpipeline.application.viewer_payload import _not_reviewed, _opus_unmet
from meshpipeline.engines import cfd_engineer as CE
from meshpipeline.pipeline import opus_run
from meshpipeline.render.mesh_report import NOT_REVIEWED_FILE, mesh_report_html

_ROW = {"key": "max_non_ortho", "label": "Max non-orthogonality", "gating": True, "ok_when": "<= 70",
        "measured": 64.2, "passed": True}


def _cfd(**extra) -> dict:
    return {"engine": "cfmesh", "surface": {"kind": "polymesh", "is_mesh": True, "quality": {"cells": 1000}},
            "quality": {"cell_count": 1000, "mesh_units": "m", "criteria": [_ROW]}, **extra}


def _text(html: str) -> str:
    body = html.split("</style>", 1)[-1]
    return unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)))


# ------------------------------------------------------------------------------------------------ R1
def test_opus_open_lines_ride_on_the_payload_and_the_report_says_concerns(tmp_path):
    lines = ["The first cell height at the wing is 0.4 mm, over the 0.1 mm the plan set."]
    (tmp_path / "mesh_quality.json").write_text(json.dumps({CE.MARK_KEY: {"made_by": "engineer", "floor": {
        "reviewed": True, "unmet": {"asks": {"total": 0, "missed": 0}, "lines": lines}}}}))
    assert _opus_unmet(tmp_path) == lines
    text = _text(mesh_report_html(_cfd(opus_unmet=_opus_unmet(tmp_path))))
    assert "Delivered with concerns" in text and lines[0] in text
    assert not re.search(r"\bPassed\b", text)
    # ... the same words the result screen reads from the record (final_result OPUS_UNMET)
    record = {"status": "succeeded", "requirement_caveats": [
        {"kind": fr.MEASURED_VERDICT, "outcome": "pass", fr.OPUS_UNMET: lines}]}
    assert fr.review_outcome_of(record) == "delivered_with_concerns"


def test_a_run_that_is_not_opus_has_no_open_lines(tmp_path):
    assert _opus_unmet(tmp_path) == []
    text = _text(mesh_report_html(_cfd()))
    assert "Passed" in text and "Delivered with concerns" not in text


# ------------------------------------------------------------------------------------------------ R2
class _Graph:
    def __init__(self, exc: BaseException, saved: dict):
        self.exc, self.saved = exc, saved

    async def ainvoke(self, graph_input, config=None, **_):
        raise self.exc

    async def aget_state(self, config):
        return SimpleNamespace(values=self.saved)


_LOG = SimpleNamespace(error=lambda *a, **k: None, warning=lambda *a, **k: None)


def test_a_kept_review_that_crashed_is_not_reviewed_on_the_result_and_in_the_report(tmp_path):
    state = kept_flow(reviewer_verdict="", reviewer_axis_findings=[], openfoam_workspace=str(tmp_path))
    assert state[opus_run.RUN_OWNER] == opus_run.OWNER_KEPT
    out = asyncio.run(R.run_to_end(_Graph(TypeError("unsupported format string"), state), {}, {}, jlog=_LOG))
    assert out["api_failure"] == R.REVIEWER_CRASHED and out["review_not_done"] == R.crashed_words()
    # the result: delivered, and "not reviewed" - never "passed"
    assert _status(out).status.value == "succeeded"
    assert fr.review_outcome_of(_final(out).to_dict()) == "delivered_not_reviewed"
    # the report: the mark the payload reads says the same
    said = _not_reviewed(tmp_path)
    assert said == R.crashed_words() == (tmp_path / NOT_REVIEWED_FILE).read_text(encoding="utf-8")
    text = _text(mesh_report_html(_cfd(not_reviewed=said)))
    assert "Delivered, not reviewed" in text and not re.search(r"\bPassed\b", text)


def test_a_not_reviewed_line_already_recorded_on_a_kept_run_stays():
    state = kept_flow(reviewer_verdict="", review_not_done="The review ran out of time.")
    out = R.rescue(state, RuntimeError("checkpoint write"))
    assert out["review_not_done"] == "The review ran out of time."


def test_a_kept_review_that_concluded_is_not_marked(tmp_path):
    # a crash after a concluded review: the verdict stands and nothing is marked not reviewed
    state = kept_flow(reviewer_verdict="PASS", reviewer_axis_findings=[], openfoam_workspace=str(tmp_path))
    out = asyncio.run(R.run_to_end(_Graph(RuntimeError("checkpoint write"), state), {}, {}, jlog=_LOG))
    assert not out.get("review_not_done") and not (tmp_path / NOT_REVIEWED_FILE).exists()


# ------------------------------------------------------------------------------------------------ re-audit 12 R1
def test_a_default_nobody_typed_is_never_you_asked_nor_an_ask_not_met(tmp_path, monkeypatch):
    # reviewer_render R1 (re-audit 12): the flow conditions' proposed row (engines/cfd_requirements.with_conditions)
    # read "You asked: ... (from your flow conditions)" and, missed, "Delivered, but 1 of 1 asks not met"
    from meshpipeline.application import viewer_payload as VP
    proposed = {"asked": "first cell under y+ 1 at the wall", "delivered": "y+ about 3", "met": False,
                "from": "flow conditions", "proposed": True}
    typed = {"asked": "cells under 2 million", "delivered": "about 1,000 cells", "met": True, "from": "notes"}
    (tmp_path / "mesh_manifest.json").write_text(json.dumps(
        {"mesh_mode": "cfmesh", "mesh_units": "m", "quality": {"cell_count": 1000, "mesh_units": "m", "criteria": [_ROW],
                                            "requirements": {"rows": [proposed, typed]}}}))
    monkeypatch.setattr(VP, "_build_surface_payload", lambda ws: _cfd()["surface"])
    payload = VP.build_viewer_payload(tmp_path)
    assert [r.get("proposed") for r in payload["asked"]["rows"]] == [True, None]
    text = _text(mesh_report_html({**_cfd(), "asked": payload["asked"]}))
    assert "You asked: First cell" not in text and "from your flow conditions" not in text
    assert "Default: first cell under y+ 1 at the wall" in text and "You asked: Cells under 2 million" in text
    assert "not met" not in text and "Passed" in text
