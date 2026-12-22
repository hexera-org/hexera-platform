# Responsibility: Verify the application half of wave 4 group A: a build nobody reviewed (or whose review did not
#   finish) is never "Passed" / "Passed with notes" in the build ledger; the code-written lines of the study / family
#   press, the part panel and the run's closings are plain notices (no first person, no promised word action, the one
#   GO_AGAIN way on); and on a part Opus owns, BEFORE THE PLAN STEP, the picture models (naming and up axis) read the
#   geometry only - Opus reads the user's words.
# Boundaries: pure functions and the naming's flow branch with the store and the models stood in for. No model, no
#   CAD, no worker, no database.
from __future__ import annotations

import asyncio
import copy
import re
import uuid
from types import SimpleNamespace

import pytest
from tests.unit.application.test_older_routes_geometry_words import CAR, SID, VISION, store  # noqa: F401 - fixture

from meshpipeline.application import build_ledger_record as R
from meshpipeline.application import final_result as fr
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import geometry_progress as gp

#: first person, and the typed word actions the lead rule forbids in a code line
_FIRST_PERSON = re.compile(r"\b(I|I'll|I've|I will|me|my)\b|tell me|Tell me")


def _plain(line: str) -> bool:
    return not _FIRST_PERSON.search(line) and "run it again" not in line.lower()


# ------------------------------------------------------------------------ the build ledger (console R2) ----
def _measured(**kw) -> dict:
    return {"status": "succeeded", "requirement_caveats": [{"kind": fr.MEASURED_VERDICT, "outcome": "pass",
                                                             "missed": [], **kw}]}


def test_a_mesh_nobody_reviewed_is_never_a_passed_build():
    got = R.status_of("succeeded", _measured(**{fr.NOT_REVIEWED: "Built by gmsh; nobody reviewed it."}))
    assert got == "not_reviewed" and R.STATUS_WORDS[got] == "Delivered, not reviewed"


def test_a_review_that_did_not_finish_is_never_a_passed_build():
    rec = {"status": "succeeded", "requirement_caveats": [{"kind": fr.REVIEW_INCONCLUSIVE}]}
    assert fr.review_outcome_of(rec) == "review_inconclusive"
    assert R.status_of("succeeded", rec) == "not_reviewed"


def test_a_review_that_did_not_finish_is_never_passed_even_when_the_measured_limits_held():
    # wave 13 decision 5: the measured branch read REVIEW_INCONCLUSIVE never, so this record read "passed"
    rec = _measured()
    rec["requirement_caveats"].append({"kind": fr.REVIEW_INCONCLUSIVE, "marker": "reviewer_timeout"})
    assert fr.review_outcome_of(rec) == "review_inconclusive"
    assert R.status_of("succeeded", rec) == "not_reviewed"


def test_a_reviewed_build_keeps_passed_and_notes_and_the_others_their_own():
    assert R.status_of("succeeded", _measured()) == "passed"           # a plain measured pass is a pass (wave 7)
    assert R.status_of("succeeded", {"status": "succeeded", "reviewer_verdict": "passed"}) == "passed"
    # (console R2, server half: a delivered mesh with no verdict on record is "not reviewed", never "passed")
    assert R.status_of("succeeded", {"status": "succeeded"}) == "not_reviewed"
    assert R.status_of("failed", None) == "not_delivered" and R.status_of("running", None) == "building"


def test_the_not_reviewed_summary_says_delivered_and_not_reviewed():
    line = R.summary_of("not_reviewed", {"cells": 3_400_000, "worst_shape": 0.23})
    assert line.startswith("Delivered at ") and line.endswith("; not reviewed.") and "Passed" not in line


def test_the_status_is_one_list_in_the_contract_the_model_and_the_migration():
    from typing import get_args

    from meshpipeline.contracts.workspace import BuildStatus
    from meshpipeline.persistence.models import PART_BUILD_STATUSES
    assert "not_reviewed" in PART_BUILD_STATUSES == get_args(BuildStatus)
    assert set(R.STATUS_WORDS) == set(PART_BUILD_STATUSES)


def test_a_not_reviewed_build_still_serves_its_mesh():
    from meshpipeline.application import build_mesh, build_spreads
    assert "not_reviewed" in build_mesh.WITH_MESH and "not_reviewed" in build_spreads.WITH_MESH


# --------------------------------------------------------------------- the study / family press (R2) ----
@pytest.fixture
def press(monkeypatch):
    from meshpipeline.application import card_press as CP
    said: list = []

    async def _say(ask, line, **kw):
        said.append(line)
    monkeypatch.setattr(CP, "_say", _say)
    ask = SimpleNamespace(session_id=uuid.uuid4(), owner_id="alice")
    return CP, ask, said


@pytest.mark.parametrize("n", [1, 3])
def test_the_study_started_line_is_a_plain_notice(press, monkeypatch, n):
    from meshpipeline.application import study_lead as LEAD
    CP, ask, said = press
    monkeypatch.setattr(LEAD, "start_first_round", lambda sid, ref: {"builds": list(range(n))})
    out = asyncio.run(CP._start_study(ask, None, {"ref": "s1"}))
    assert said == [out["reply"]] and _plain(out["reply"]) and out["reply"].startswith("The study has started")


@pytest.mark.parametrize("status", ["running", "done", None])
def test_a_study_card_that_cannot_start_says_why_with_one_way_on(press, monkeypatch, status):
    # wave 6 F1 (application R6): the refusal said "...; ask for it again" inside "Press Proceed to try again" - two
    # ways on, one of them typed. Now the study's state, and the card's own Proceed.
    from meshpipeline.application import study_lead as LEAD
    CP, ask, said = press
    monkeypatch.setattr(LEAD, "get_study", lambda sid: {"id": sid, "status": status})
    monkeypatch.setattr(LEAD, "study_meta", lambda sid: {"session_id": str(ask.session_id)})
    with pytest.raises(CP.Refused) as got:
        asyncio.run(CP._start_study(ask, None, {"ref": "s1"}))
    words = str(got.value)
    want = (status or "gone").replace("_", " ")
    assert f"It did not start: the study is {want}. Nothing is running." in words
    assert "ask for" not in words and _plain(words) and said == []


@pytest.mark.parametrize("added", [False, True])
def test_the_family_started_line_is_a_plain_notice(press, monkeypatch, added):
    from meshpipeline.application import version_service as VS
    CP, ask, said = press

    async def _start(sid, ref):
        return {"started": [1, 2], "added": added}
    monkeypatch.setattr(VS, "start_family", _start)
    out = asyncio.run(CP._start_family(ask, None, {"ref": "f1"}))
    assert said == [out["reply"]] and _plain(out["reply"])


# ------------------------------------------------------------------------ the part panel's lines (R2) ----
def test_the_part_panel_s_lines_are_plain_notices():
    for line in (gp.KEPT_NOTE, gp.WAITING_PICTURE, gp.WAITING_THERMAL, gp.CHAT_ON, gp.PREVIEW_NOTE):
        assert _plain(line), line
    for step in (gp.READING, gp.MEASURING, gp.NAMING, gp.OPENINGS):
        for retry in (True, False):
            for fea in (True, False):
                assert _plain(gp._advice(step, ".step", False, retry, fea=fea))


def test_the_kept_preview_note_is_a_plain_notice():
    out = gc.kept_preview({"facts": {}, "proposal": {}}, "the worker stopped")
    assert all(_plain(n) for n in out["facts"]["notes"])


# --------------------------------------------------------------------------- the run's closings (R2) ----
def _fr(**kw):
    base = {"mesh_size": {}, "purpose": "external_cfd", "patch_contract_ok": True, "to_dict": lambda: {}}
    return SimpleNamespace(**{**base, **kw})


def test_every_closing_is_a_plain_notice_with_the_one_way_on():
    for line in (fr.measured_concerns_closing(_fr()), fr.review_concerns_closing(_fr()),
                 fr.gate_concern_closing(_fr()), fr.review_inconclusive_closing(_fr())):
        assert _plain(line) and line.endswith(fr.GO_AGAIN), line


def test_the_check_concern_closing_promises_nothing_about_another_try():
    # wave-3 A leftover: on Opus's run Opus changes its own settings, and a loose-surface concern is no retry's at all
    assert "another try" not in fr.gate_concern_closing(_fr())


def test_a_setup_refused_before_any_build_points_at_the_card():
    _cat, _cause, _what, nxt = fr._admission_account({"phases": ["declared"], "reason": "too fine"}, "snappy")
    assert nxt == fr.GO_AGAIN
    _cat, _cause, what, _nxt = fr._admission_account(
        {"phases": ["measured", "declared"], "reason": "open shell", "declared_reason": "too fine"}, "snappy")
    assert _plain(what)


def test_no_run_names_a_gap_any_more_but_a_stored_one_still_renders():
    assert not hasattr(fr, "fluid_gap_named_caveat") and fr.FLUID_GAP_NAMED == "fluid_gap_named"


# ------------------------------------------------- the picture models get no words on Opus's part (decision 3) ----
@pytest.mark.parametrize("owned", [True, False])
def test_on_opus_s_part_the_naming_and_up_axis_models_read_the_geometry_only(store, monkeypatch, owned):  # noqa: F811
    store({gc.OPUS_STAGE: {}} if owned else {})
    seen: dict = {}

    def vision(facts, shots, *, purpose_text, session_id, owner_id, rule_words=None):
        seen["naming"] = purpose_text
        return dict(VISION)

    def upright(stored, tmp, *, part, purpose_text, session_id, owner_id):
        seen["up"] = purpose_text
        return {}
    monkeypatch.setattr(gc, "_name_with_vision", vision)
    monkeypatch.setattr(gc, "_upright_by_pictures", upright)
    for name in ("_keep_flow_parts", "keep_face_map", "_keep_shape_traits"):
        monkeypatch.setattr(gc, name, lambda *a, **k: None)
    monkeypatch.setattr(gc, "_land_named", lambda sid, result, stored: {**result, "status": "ready"})
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "cancel_quietly", lambda sid: None)
    words = "external aero of this car at 30 m/s, the wheels on the ground"
    stored = {"status": "scouted", "facts": copy.deepcopy(CAR), "snapshots": []}
    gc._name_after_wait(session_id=SID, owner_id="alice", purpose_text=words, interpretation=None, started=0.0,
                        stored=stored, early=None)
    assert seen == ({"naming": "", "up": ""} if owned else {"naming": words, "up": words})
