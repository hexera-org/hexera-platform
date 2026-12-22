# Responsibility: Verify OPUS'S 2D HAND-OFF end to end at THE STAGE BEFORE THE PLAN STEP (wave 4 decision 4): on a real
#   STEP upload, with no intake approval and no job, the user's first message is Opus's to read; Opus's real set_route
#   (two_d) hands a 2D flow (and a 2D plane-stress model) to the kept 2D route; the API applies it once the turn's reply
#   is collected - dimensionality 2D recorded on the part, no follow-up turn - and engineer_chat.owns stays False
#   before AND after the part check's confirmation: the confirmation does not write 3D over it, the intake's own model
#   (not the questionnaire's scripted 3D plan) sets the 2D case up, and Opus is never asked again.
# Boundaries: the real chat route, engineer_chat queue and records, route_set tool, message authority, intake turn,
#   executor and gates over the in-memory world of test_standard_questionnaire (World / OpusChat / _Model); ownership is
#   never patched. Opus's turn and the intake model are scripted stand-ins. No database, no network, no model.
from __future__ import annotations

from types import SimpleNamespace

import pytest
from test_standard_questionnaire import EXTERNAL_DECL, FEA_DECL, SID, OpusChat, World, _Model, _resp

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import flow
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check
from meshpipeline.engineer.ws_tools import route_set as RS

#: (the user's first words on the upload, what Opus's set_route reads in them, the stage's confirmation)
CASES = {
    "2d_flow": ("2D CFD of this airfoil section, air at 30 m/s", "2D CFD of this airfoil section", "external_cfd",
                EXTERNAL_DECL),
    "2d_plane_stress": ("a 2D plane stress model of this bracket", "2D plane stress model", "fea", FEA_DECL),
}


class _Model2D(_Model):
    """The older intake's model on a 2D case, as a good model sets it up (its own rules read the words): a 2D flow on
    cfMesh's 2D workflow with the one 'empty' front/back patch, a 2D plane-stress model on gmsh's planar domain."""

    def __init__(self):
        super().__init__()
        self.dim = "2D"

    async def __call__(self, **kw):
        got = await super().__call__(**kw)
        calls = list(getattr(got, "tool_calls", ()) or ())
        if calls and calls[0].name == "propose_engine_selection" and "Gmsh" in calls[0].arguments:
            from meshpipeline.agents.intake import flow as _flow
            convo = [m for m in kw["messages"] if m.get("role") in ("user", "assistant")]
            if _flow.route_of(convo) != _flow.ROUTE_FEA:
                return _resp("propose_engine_selection", {"engine": "cfMesh"})
        return got

    def _case(self, decl, fea):
        if fea:
            return {"purpose": "Structural / FEA", "input_kind": "planar-domain", "patches": []}
        return {"purpose": "external_cfd", "input_kind": "solid-body",
                "patches": [{"name": "airfoil", "type": "wall"}, {"name": "farfield", "type": "farfield"},
                            {"name": "frontAndBack", "type": "empty"}]}


def _sync(tool, *args):
    """The tool as the worker runs it: on a loop of its own, never the test's."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(copy_context().run, lambda: asyncio.run(tool(*args))).result()


def _set_route_2d(said: str, analysis: str, got: list):
    """Opus's turn: it reads the user's words and calls its real set_route - a 2D case it does not mesh."""
    def turn(lead, text):
        got.append(_sync(RS.set_route, lead, {"said": said, "why": "a 2D case", "analysis": analysis, "opus_meshes": False,
                                       "two_d": True}))
    return turn


async def _handed_over(monkeypatch, name):
    first, said, analysis, _decl = CASES[name]
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    world = World(monkeypatch, _Model2D())    # (the older intake's model reads the 2D case from the words, its rules)
    assert world.session.geometry_source.original_filename.endswith(".step") and not world.session.intake_gate
    # before any word: the upload is Opus's (no route set yet)
    assert EC.owns(world.session) and EC.early_route(world.session) == EC.EARLY_UNSAID
    tool: list = []
    world.opus = OpusChat(world, monkeypatch, _set_route_2d(said, analysis, tool),
                          reply="A 2D case is set up by the 2D route on the part check, not meshed by Opus.")
    out = await world.say(first)
    assert out is not None and out.engineer_reply and len(world.opus.asked) == 1      # (Opus read the first message)
    assert first in world.opus.asked[0]["text"]
    assert tool and tool[0].get("kept") is True and tool[0].get("dimensionality") == RS.TWO_D, tool
    got = await world.opus.poll()             # (the reply collected: the API applies the route Opus set)
    assert got["status"] == "done" and RS.pending(str(SID)) is None
    return world, analysis


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(CASES))
async def test_opus_hands_a_2d_case_to_the_kept_route_before_the_plan_step(monkeypatch, name):
    world, analysis = await _handed_over(monkeypatch, name)
    s = world.session
    # recorded on the part and on the user's own message; Opus is off it, with no follow-up turn of its own
    assert s.dimensionality == "2D"
    user = [m for m in s.messages if m.get("role") == "user"][-1]
    assert user[pm.ANALYSIS_SET] == analysis and user[pm.OPUS_OFF] is True and user[pm.DIMENSIONALITY_SET] == "2D"
    assert pm.opus_route(s.messages)[0] == pm.OPUS_NOT and pm.two_d_set(s.messages)
    assert not EC.owns(s) and EC.early_route(s) is None and len(world.opus.asked) == 1
    assert not world.dispatched and not ap.is_live((s.intake_gate or {}).get("approval"))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(CASES))
async def test_the_part_check_s_confirmation_keeps_the_2d_case_off_opus_and_the_2d_intake_runs(monkeypatch, name):
    world, analysis = await _handed_over(monkeypatch, name)
    decl = CASES[name][3]
    calls = world.model.calls
    # (the questionnaire's scripted plans are 3D: a 2D case is never one of its own)
    assert not flow.owned([*world.session.messages, {"role": "assistant", "content": decl}])
    await world.proceed_on_stage(decl)
    s = world.session
    assert world.errors == []
    # THE CONFIRMATION WRITES NO 3D OVER THE 2D: the part stays the kept route's, Opus is never asked again
    assert s.dimensionality == "2D", s.dimensionality
    assert not EC.owns(s) and not EC.cfd_path(s) and not EC.solid_path(s)
    assert len(world.opus.asked) == 1
    # THE 2D INTAKE RAN: the intake's own model (not the scripted 3D plan) set the case up, as 2D, on Opus's route
    assert world.model.calls > calls
    approval = (s.intake_gate or {}).get("approval") or {}
    payload = approval.get("payload") or {}
    assert payload.get("dimensionality") == "2D", payload
    assert s.purpose == ("structural" if analysis == "fea" else "external_cfd"), s.purpose
    assert not world.dispatched                                  # (only the card's Proceed starts it)


@pytest.mark.asyncio
async def test_a_2d_flag_with_opus_meshes_left_true_is_still_a_hand_off(monkeypatch):
    """Opus makes no 2D mesh: set_route two_d hands it over whatever opus_meshes says, and asks no follow-up turn."""
    from meshpipeline.application import chat_extras as CX
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    world = World(monkeypatch, _Model())
    got: list = []

    def turn(lead, text):
        got.append(_sync(RS.set_route, lead, {"said": "2D CFD", "why": "2D", "analysis": "external_cfd", "two_d": True}))
    world.opus = OpusChat(world, monkeypatch, turn, reply="Handed to the 2D route.")
    await world.say("2D CFD of this airfoil section")
    assert got[0]["kept"] is True and "not meshed by you" in got[0]["says"]
    await world.opus.poll()
    assert world.session.dimensionality == "2D" and not EC.owns(world.session) and len(world.opus.asked) == 1
    assert CX.unasked(str(SID), "any") is None


def test_a_route_set_over_the_2d_hand_off_clears_it():
    words = pm.with_route_set([{"role": "user", "content": "2D CFD of the section"}], "external_cfd", opus=False,
                              dimensionality="2D")
    assert pm.two_d_set(words)
    again = pm.with_route_set([*words, {"role": "user", "content": "no, the full 3D wing"}], "external_cfd")
    assert not pm.two_d_set(again) and pm.opus_route(again)[0] == pm.OPUS_CFD
    redone = pm.with_route_set(words, "external_cfd")       # (the same message, set again without 2D)
    assert pm.DIMENSIONALITY_SET not in redone[-1] and pm.OPUS_OFF not in redone[-1]


@pytest.mark.asyncio
async def test_the_api_clears_the_2d_it_recorded_when_opus_sets_another_route():
    from contextlib import asynccontextmanager

    from meshpipeline.agents.intake import message as msg
    words = pm.with_route_set([{"role": "user", "content": "2D CFD of the section"}], "external_cfd", opus=False,
                              dimensionality="2D")
    row = SimpleNamespace(messages=[*words, {"role": "user", "content": "no, the whole 3D wing around it"}],
                          dimensionality="2D", job_id="running")
    set_dims: list = []

    class Repo:
        async def get_for_update(self, db, sid):
            return row

        async def set_messages(self, db, sid, messages):
            row.messages = list(messages)

        async def set_dimensionality(self, db, sid, value):
            set_dims.append(value)
            row.dimensionality = value

    @asynccontextmanager
    async def db():
        async def commit():
            return None
        yield SimpleNamespace(commit=commit)
    got = await msg.keep_route_set(SID, {"analysis": "external_cfd", "opus": True}, session_repo=Repo(), db_factory=db)
    assert got is True and set_dims == [""] and row.dimensionality == ""
