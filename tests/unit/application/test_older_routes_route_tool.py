# Responsibility: Verify Opus's set_route (engineer/ws_tools/route_set): what the part is meshed for is on the plan's record at
#   once, from the user's own words, before a plan, on one and after a run; it is refused in plain words for anything
#   else; a part Opus does not mesh leaves the record empty and a note for the API; and its turn_context line tells Opus
#   what is set, every turn.
# Boundaries: the unit tier's in-memory object store; the turn is begun and ended as the worker does (chat_extras).
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from meshpipeline.application import chat_extras as CX
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import plan_record as PLAN
from meshpipeline.application import study_lead as LEAD
from meshpipeline.engineer import ws_registry as WR
from meshpipeline.engineer.ws_tools import route_set as RS

WORDS = "análisis estructural de esta pieza"


@pytest.fixture
def turn():
    """A typed turn running on the worker, before the plan step (nothing set)."""
    sid, key = str(uuid.uuid4()), uuid.uuid4().hex
    EC.mark_early(sid, EC.EARLY_UNSAID)
    CX.begin_turn(sid, key, None)
    yield SimpleNamespace(session=SimpleNamespace(session_id=sid, t={"text": WORDS}), sid=sid, key=key)
    CX.end_turn(sid, key)


def _set(turn, **args):
    return asyncio.run(RS.set_route(turn.session, {"said": WORDS, "why": "x", "analysis": "fea", **args}))


def test_the_tool_and_its_hook_are_registered():
    WR.load_all()
    assert WR.registered("set_route") is not None


@pytest.mark.parametrize("step", [EC.EARLY_UNSAID, EC.EARLY_CFD, None], ids=["nothing set", "a flow set", "after a run"])
@pytest.mark.parametrize("analysis", ["fea", "external_cfd", "internal_cfd"])
def test_the_route_is_in_force_at_once_and_the_turn_goes_on_as_that_job(turn, analysis, step):
    EC.mark_early(turn.sid, step)
    bound = []

    async def on_route(to):
        bound.append(to)
        EC.mark_early(turn.sid, PLAN.ANALYSES[to][0])        # (as engineer_chat._talk binds the turn)
        return {"job": "the new job"}
    turn.session.on_route = on_route
    got = _set(turn, analysis=analysis)
    assert got["kept"] is True and got["job"] == "the new job" and bound == [analysis]
    assert "in force now" in got["says"] and "same reply" in got["says"] and "card" in got["says"]
    assert PLAN.analysis(PLAN.read(turn.sid)) == analysis and not EC.purpose_unsaid(turn.sid)
    row = RS.pending(turn.sid, turn.key)
    assert row["analysis"] == analysis and row["opus"] is True and RS.pending(turn.sid, "another-turn") is None
    RS.settled(turn.sid, row, RS.DONE)
    assert RS.pending(turn.sid) is None


def test_a_flow_with_through_or_around_not_said_is_asked_and_plans_nothing(turn):
    got = _set(turn, analysis="cfd")
    assert got["kept"] and "through the part or around it" in got["says"] and "make no plan" in got["says"]
    assert not RS.follow_due(RS.pending(turn.sid, turn.key), {"status": "done"}, asked=False)


def test_a_turn_follows_only_when_the_one_that_set_the_route_left_no_card_and_asked_nothing():
    row = {"analysis": "external_cfd", "opus": True}
    assert RS.follow_due(row, {"status": "done", "reply": "Here is the plan.", "plan": "Tets, 2 mm"}, asked=False) \
        is False
    assert RS.follow_due(row, {"status": "done", "reply": "Which way does it blow?"}, asked=True) is False
    # never "the plan comes next" and nothing: no card and no question - the one turn nobody typed follows
    assert RS.follow_due(row, {"status": "done", "reply": "I'll put that plan up next."}, asked=False) is True
    # begun while the part was being read: the chat flow's one continuation brings the plan instead
    assert RS.follow_due(row, {"status": "done", "reply": "Still reading.", "answered_unread": True},
                         asked=False) is False
    assert RS.follow_due({**row, "opus": False}, {"status": "done"}, asked=False) is False


def test_a_route_opus_does_not_mesh_is_off_the_record_with_no_follow_up_turn(turn):
    _set(turn)
    got = _set(turn, opus_meshes=False)
    assert got["kept"] and "make no plan" in got["says"] and PLAN.analysis(PLAN.read(turn.sid)) == ""
    row = RS.pending(turn.sid, turn.key)
    assert row["opus"] is False and RS.follow_text(row) == ""


@pytest.mark.parametrize(("args", "why"), [
    ({"analysis": "electronics"}, "not a route"),
    ({"said": "a structural analysis"}, "user's own words"),
])
def test_what_is_not_a_route_or_not_the_user_s_words_is_refused(turn, args, why):
    assert why in _set(turn, **args)["refused"] and RS.pending(turn.sid) is None and PLAN.read(turn.sid) == {}


@pytest.mark.parametrize("t", [{"running": True}, {"mode": "build"}])
def test_not_during_a_run(turn, t):
    turn.session.t.update(t)
    assert "press Stop" in _set(turn)["refused"] and PLAN.read(turn.sid) == {}


def test_not_while_a_study_builds_on_the_part_as_it_is(turn, monkeypatch):
    monkeypatch.setattr(LEAD, "running_study", lambda sid: "Bracket sizes")
    assert "'Bracket sizes' is still building" in _set(turn)["refused"] and PLAN.read(turn.sid) == {}


def test_a_turn_nobody_typed_cannot_set_the_route(turn):
    CX.mark_unasked(turn.sid, turn.key, EC.PART_READ_KIND)            # (the part read: its words are ours)
    turn.session.t["text"] = EC.PART_READ_TEXT
    assert "not typed" in _set(turn, said="Nobody typed this")["refused"] and PLAN.read(turn.sid) == {}


def test_every_turn_is_told_what_is_set(turn):
    assert "nothing set yet" in RS.route_in_force(turn.session) and "set_route" in RS.route_in_force(turn.session)
    for step in (EC.EARLY_CFD, None):                 # (before the plan step, and at it and after a run)
        for to in ("internal_cfd", "external_cfd", "fea"):
            PLAN.set_analysis(turn.sid, to)
            EC.mark_early(turn.sid, step)
            assert PLAN.WHAT[to] in RS.route_in_force(turn.session)
    assert RS.route_in_force(SimpleNamespace(session_id=str(uuid.uuid4()))) is None
