# Responsibility: Verify that the part check reads no user word by rule on a part Opus owns, BEFORE THE PLAN STEP (no
#   intake approval yet; clean-out wave 2, api.md ROUTE-1..6, application.md R4/R5/R7/R11/R20/R21): the stage opens on
#   the route the one ownership check stands on (what Opus set wins), the word "shell" starts no mid-surface and
#   settles no shell, the unit box judges the size without the words, a flow said in words and a missing inside
#   refuse nothing with a 409, the naming takes Opus's route, Opus's set-up stands when the picture model fails, and
#   no fixed line written by code is put on the stage. A part no Opus path owns keeps every one of them.
# Boundaries: the route with the session and the store stood in for (the FEA stage's own fixture); ownership is the real
#   check over Opus's set_route on the upload (_opus);
#   fea_check, geometry_check's proposal and naming and external_setup are the real ones. No model, no CAD, no worker.
from __future__ import annotations

import copy
import json

import pytest
from tests.unit.api.test_geometry_fea_confirm import SID, _cad, _named, stage  # noqa: F401 - the fixture
from tests.unit.application.test_older_routes_geometry_words import BAR, CAR, VISION

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import fea_check
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import purpose_map as pm

#: the stage each route Opus sets opens on (fea_check.opus_stage over engineer_chat.early_route)
_STAGE = {"fea": fea_check.STAGE_FEA, "internal_cfd": fea_check.STAGE_FLOW, "external_cfd": fea_check.STAGE_FLOW}


def _opus(session, analysis: str):
    """Opus's set_route (opus_meshes true) on the uploaded part's latest message: the real ownership check says the
    part is Opus's, and its stage is the route Opus set (never the words)."""
    session.messages = pm.with_route_set(session.messages, analysis)
    assert EC.owns(session), "the fixture is not a part Opus owns"
    assert fea_check.opus_stage(session) == _STAGE[analysis]


def _refuse(name):
    def _no(*a, **k):
        raise AssertionError(f"{name} read the user's words on a part Opus owns")
    return _no


# ------------------------------------------------------------------------------ which stage (ROUTE-2, R5) ----
def test_on_opus_s_part_the_stage_is_opus_s_route_never_the_words(monkeypatch):
    monkeypatch.setattr(pm, "reading_for", _refuse("reading_for"))
    said = [{"role": "user", "content": "stress analysis of this bracket"}]
    assert fea_check.stage_route({}, said, opus=fea_check.STAGE_FLOW) == fea_check.STAGE_FLOW
    assert fea_check.stage_route({}, said, opus="") == ""          # purpose still open: no stage yet, Opus asks
    assert fea_check.stage_route({"check_mode": "thermal"}, said, opus="fea") == fea_check.STAGE_THERMAL


def test_off_opus_s_part_the_words_still_pick_the_stage():
    said = [{"role": "user", "content": "stress analysis of this bracket"}]
    assert fea_check.stage_route({}, said) == fea_check.STAGE_FEA


def test_opus_stage_is_the_ownership_check_s_own_route(monkeypatch):
    monkeypatch.setattr(EC, "early_route", lambda s: EC.EARLY_CFD)
    assert fea_check.opus_stage(object()) == fea_check.STAGE_FLOW
    monkeypatch.setattr(EC, "early_route", lambda s: EC.EARLY_UNSAID)
    assert fea_check.opus_stage(object()) == ""
    monkeypatch.setattr(EC, "early_route", lambda s: (_ for _ in ()).throw(RuntimeError("store down")))
    assert fea_check.opus_stage(object()) == ""                   # unknown: no stage, never a word reading


@pytest.mark.asyncio
async def test_on_opus_s_part_the_poll_opens_the_stage_opus_set(stage, monkeypatch):  # noqa: F811
    session, _ = stage(["stress testing"], kept=None)          # the words say FEA; Opus set CFD
    _opus(session, "external_cfd")
    served = await route.get_check(SID, "alice", "org-1")
    assert served["route"] == "flow" and "fea" not in served
    assert not getattr(session, "intake_gate", None)            # before the plan step


# ---------------------------------------------------------------------------- shell by the word (ROUTE-3) ----
@pytest.mark.asyncio
async def test_on_opus_s_solid_the_word_shell_starts_no_mid_surface_and_settles_no_shell(stage, monkeypatch):  # noqa: F811
    from meshpipeline.application import shell_check
    from meshpipeline.contracts import geometry_check as seam

    session, store = stage(["FEA, shell meshing"], kept=None)
    _cad(store, None)
    _named(store)
    _opus(session, "fea")
    monkeypatch.setattr(shell_check, "start_if_asked", _refuse("start_if_asked"))
    monkeypatch.setattr(shell_check, "view_for", _refuse("view_for"))
    got = []
    seam.set_shell_check_enqueuer(lambda **kw: got.append(kw) or True)
    try:
        served = await route.get_check(SID, "alice", "org-1")
        assert served["route"] == "fea" and "shell" not in served["fea"]
        out = await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    finally:
        seam.set_shell_check_enqueuer(None)
    assert got == [] and "Meshed as: a shell" not in out["message"]
    record = json.loads(store.objects[f"sessions/{SID}/geometry_check/confirmed.json"])
    assert record["fea_mesh_as"] == "solid" and record["fea_mesh_as_picked"] == ""


# ----------------------------------------------------------------------------- the unit box (ROUTE-4) ----
@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [True, False])
async def test_the_unit_box_reads_the_words_only_off_opus_s_part(stage, monkeypatch, owned):  # noqa: F811
    # off Opus's part: a 2D flow Opus handed to the kept 2D route (the real owns is False)
    session, _ = stage(["CFD of this wind turbine blade"], kept=None if owned else "cfd", two_d=True)
    if owned:
        _opus(session, "external_cfd")
    else:
        assert not EC.owns(session)
    seen = []
    monkeypatch.setattr(gc, "unit_suggestion", lambda proposal, interpretation, words: seen.append(words))
    await route.get_check(SID, "alice", "org-1")
    if owned:
        assert seen == [""]
    else:                                                       # the words, with the route line Opus set
        assert len(seen) == 1 and seen[0].startswith("CFD of this wind turbine blade")


# ------------------------------------------------------------- the flow said / the missing inside (ROUTE-5/6) ----
@pytest.mark.asyncio
async def test_on_opus_s_flow_part_proceed_is_never_refused_by_a_word_rule_or_a_fixed_question(stage, monkeypatch):  # noqa: F811
    from meshpipeline.application import geometry_confirmation as GCF

    session, _ = stage(["water flows through it"], kept=None)
    _opus(session, "internal_cfd")
    monkeypatch.setattr(GCF, "said_flow_held", _refuse("said_flow_held"))
    monkeypatch.setattr(GCF, "flow_question", _refuse("flow_question"))
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm", input_kind="solid-body", flow="internal",
                                                         openings=[]), "alice", "org-1")
    assert "message" in out


@pytest.mark.asyncio
async def test_off_opus_s_part_the_flow_said_in_words_still_holds_proceed(stage, monkeypatch):  # noqa: F811
    from fastapi import HTTPException

    from meshpipeline.application import geometry_confirmation as GCF

    session, _ = stage(["water flows through it"], kept="internal_cfd", two_d=True)   # the kept 2D flow
    assert not EC.owns(session)
    monkeypatch.setattr(GCF, "said_flow_held", lambda *a, **k: "held by the words")
    with pytest.raises(HTTPException) as got:
        await route.confirm_check(SID, route.ConfirmIn(unit="mm", input_kind="solid-body", flow="external"),
                                  "alice", "org-1")
    assert got.value.status_code == 409 and got.value.detail == "held by the words"


# ----------------------------------------------------------------------------------- the naming (R4, kn 21) ----
def test_the_naming_on_opus_s_part_takes_opus_s_route_not_the_words(monkeypatch):
    monkeypatch.setattr(gc, "_is_fea", _refuse("_is_fea"))
    monkeypatch.setattr(gc, "_opus_route_said", lambda sid, text: "cfd")
    assert gc.naming_is_fea(SID, "stress analysis please", {}) is False
    monkeypatch.setattr(gc, "_opus_route_said", lambda sid, text: "fea")
    assert gc.naming_is_fea(SID, "air flowing around it", {}) is True


def test_the_line_opus_set_in_the_words_is_the_naming_s_route():
    line = pm.SET_ANALYSES["fea"][2]
    assert gc._opus_route_said(SID, f"air flows round it\n{line}") == "fea"


def test_the_naming_off_opus_s_part_still_reads_the_words():
    assert gc.naming_is_fea(SID, "stress analysis please", None) is True


# -------------------------------------------------------------------- the picture model failed (R7) ----
@pytest.mark.parametrize("vision", [None, {"error": "the picture model is down"}])
def test_opus_s_set_up_stands_when_the_picture_model_fails(vision):
    opus = {"flow_axis": "-x", "flow_axis_said": "the nose points +x", "grounded": True,
            "grounded_said": "it sits on the ground"}
    p = gc._proposal(copy.deepcopy(CAR), vision, words="", opus=opus)
    assert p["flow_axis"] == "-x" and p["flow_axis_by"] == "words" and p["grounded"] is True


# ---------------------------------------------------- fixed lines and rule directions on the stage (R20, R21) ----
def test_on_opus_s_part_no_fixed_roles_question_or_fitting_note_is_put_on_the_stage():
    facts = {**copy.deepcopy(BAR), "flow": "internal"}
    owned = gc._proposal(copy.deepcopy(facts), dict(VISION, flow="internal", input_kind="fluid-domain"), opus={})
    assert owned["roles_question"] == "" and owned["fitting_note"] == "" and owned["part_doubt"] == ""
    assert [o.get("role") for o in owned["openings"]]          # the measured roles stay, for the user to confirm


def test_on_opus_s_part_a_rule_direction_is_a_guess_and_asks_nothing():
    p = gc._proposal(copy.deepcopy(CAR), dict(VISION), words="", opus={})
    assert p["flow_axis_by"] != "words" and p["flow_axis_check"] is True and p["flow_axis_guessed"] is True
    assert "flow_axis_question" not in p and p["setup_question"] == ""
    assert "setup_lines" not in p
