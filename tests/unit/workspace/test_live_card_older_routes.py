# Responsibility: Verify Areen's rule of 18 Dec on the OLDER ROUTES - the routes with no Opus path (FEA shell and shell +
#   solid, ECXML thermal, drawings, electronics cooling), where the intake's own plan is the card and no Opus session
#   answers: the plan's submission puts its card up; ten ways of saying go, each read as a go, start nothing and are
#   answered with one line (press Proceed on the card); a new submission is the same card's next revision, the old one
#   refused; a plan withdrawn takes its card back; the press starts its run. Every test runs on a real older-route
#   session: an FEA part uploaded as CAD whose part check settled it a shell (engineer_chat.owns is False on it).
# Boundaries: the harness is test_study_lead_proceed_route's, with the real engineer_chat.applies put back; the stage's
#   settled choice (shell_check.stage_choice) and the intake model's one-word reading of a go are scripted.
from __future__ import annotations

import copy

import pytest
from fastapi import HTTPException
from tests._geometry_support import source_ref, source_row

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.agents.intake import plan_go as PG
from meshpipeline.application import card_press as CP
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import shell_check

from .test_live_card_rule import GO
from .test_study_lead_proceed_route import JOB, SID, route  # noqa: F401

STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="22222222-2222-4222-8222-222222222222")


@pytest.fixture
def older(route, monkeypatch):  # noqa: F811
    """A structural part from CAD that the part check settled as a shell: the FEA shell route, Opus's in no way."""
    async def says_go(messages, *, job_id, user_id):
        return "go"
    route.mesh_as = "shell"
    row = route.repo.row
    row.purpose, row.dimensionality, row.geometry_source, row.user_notes = "structural", "3D", source_row(STEP), []
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: route.mesh_as)
    monkeypatch.setattr(PG, "_ask", says_go)
    monkeypatch.setattr(msg.uc, "needs_confirmation", lambda locked: False)
    monkeypatch.setattr(ap, "approved_card", lambda s: {
        "mesh_as": "shell", "purpose": "structural", "engine": "gmsh",
        "mesh_fidelity": (s.intake_gate.get("approval") or {}).get("payload", {}).get("mesh_fidelity", "standard")})
    assert not EC.owns(row), "the shell part was read as Opus's"
    return route


async def test_the_intakes_plan_is_the_card(older):
    card = await older.card()
    assert card["kind"] == "plan" and card["title"] == "Single mesh" and card["can_approve"] is True
    assert ["Mesh", "shell"] in card["rows"] and ["For", "structural"] in card["rows"] and older.jobs == []
    assert "gmsh" not in str(card["rows"]).lower()                          # (no tool names)
    # (the same part settled a solid is Opus's: the older card is a shell's because of the part, not a switch)
    older.mesh_as = "solid"
    assert EC.owns(older.repo.row)


@pytest.mark.parametrize("words", GO)
async def test_no_wording_of_go_starts_the_run(older, words):
    before = await older.card()
    got = await older.send(words)
    assert older.jobs == [] and got.job_id is None and not got.done
    assert got.reply.endswith(msg.PRESS_PROCEED), got.reply
    assert got.awaiting_confirmation is True and await older.card() == before
    # and the press still does
    pressed = await older.press(before["id"], before["revision"])
    assert older.jobs == [SID] and pressed.job_id == JOB


async def test_a_new_submission_is_the_next_revision_and_the_old_one_is_refused(older):
    old = await older.card()
    gate = copy.deepcopy(older.repo.row.intake_gate)
    gate["approval"]["payload"]["mesh_fidelity"] = "fine"
    older.repo.row.intake_gate = gate
    new = await older.card()
    assert new["id"] == old["id"] and new["revision"] == old["revision"] + 1 and new["rows"] != old["rows"]
    with pytest.raises(HTTPException) as no:
        await older.press(old["id"], old["revision"])
    assert no.value.detail["message"] == CP.OLD_CARD and older.jobs == []
    await older.press()
    assert older.jobs == [SID]


async def test_a_plan_taken_back_takes_its_card_back(older):
    card = await older.card()
    older.repo.row.intake_gate = {"approval": {**older.repo.row.intake_gate["approval"], "status": ap.INVALIDATED}}
    assert await older.card() is None
    with pytest.raises(HTTPException) as no:
        await older.press(card["id"], card["revision"])
    assert older.jobs == [] and no.value.status_code == 409


async def test_the_unit_is_the_one_thing_missing(older, monkeypatch):
    monkeypatch.setattr(msg.uc, "needs_confirmation", lambda locked: True)
    card = await older.card()
    assert card["can_approve"] is False and card["missing"] == CP.UNIT_FIRST
    with pytest.raises(HTTPException):
        await older.press(card["id"], card["revision"])
    assert older.jobs == []


async def test_a_start_that_breaks_says_so_plainly_with_no_class_name(older, monkeypatch):
    """application R7: a start that raises is said in plain words - nothing runs, press again - and the Python class of
    the exception stays in the log, never in the user's words."""
    async def breaks(ask, session, row):
        raise KeyError("internal")
    monkeypatch.setitem(CP._STARTS, "plan", breaks)
    card = await older.card()
    with pytest.raises(HTTPException) as no:
        await older.press(card["id"], card["revision"])
    said = str(no.value.detail.get("message") if isinstance(no.value.detail, dict) else no.value.detail)
    assert said == CP.NOT_STARTED.format(why="something went wrong on our side") and "KeyError" not in said
    assert older.jobs == []


def test_the_card_s_missing_lines_promise_nothing_from_typed_words():
    """application R8: what the card lacks and why a press was refused are plain notices, never "say X"."""
    for line in (CP.UNIT_FIRST, CP.NO_CARD):
        assert "Say " not in line and "say " not in line and "Opus will" not in line
