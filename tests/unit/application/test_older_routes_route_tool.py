# Responsibility: Verify Opus's set_route (engineer/ws_tools/route_set): it keeps what Opus read for the API only when
#   the words are the user's own and the part check is not confirmed yet, refuses anything else in plain words, and
#   its turn_context line tells Opus what the word patterns guessed. The kept request, applied to the conversation, is
#   the route every reader then reads.
# Boundaries: the unit tier's in-memory object store; the turn is begun and ended as the worker does (chat_extras).
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from meshpipeline.application import chat_extras as CX
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.engineer import ws_registry as WR
from meshpipeline.engineer.ws_tools import route_set as RS

WORDS = "análisis estructural de esta pieza"


@pytest.fixture
def turn():
    """A typed turn running on the worker, before the plan step (no purpose read by the patterns)."""
    sid, key = str(uuid.uuid4()), uuid.uuid4().hex
    EC.mark_early(sid, EC.EARLY_UNSAID)
    CX.begin_turn(sid, key, None)
    yield SimpleNamespace(session=SimpleNamespace(session_id=sid, t={"text": WORDS}), sid=sid, key=key)
    CX.end_turn(sid, key)


def test_the_tool_and_its_hook_are_registered():
    WR.load_all()
    assert WR.registered("set_route") is not None


def test_opus_s_route_is_kept_for_the_turn_and_applied_to_the_user_s_message(turn):
    got = RS.set_route(turn.session, {"said": "análisis estructural", "why": "structural, in Spanish",
                                      "analysis": "fea"})
    assert got.get("kept") is True and "make no plan" in got["says"]
    row = RS.pending(turn.sid, turn.key)
    assert row is not None and row["analysis"] == "fea" and row["opus"] is True
    assert RS.pending(turn.sid, "another-turn") is None
    kept = pm.with_route_set([{"role": "user", "content": WORDS}], row["analysis"], opus=row["opus"])
    assert pm.opus_route(kept)[0] == pm.OPUS_FEA
    assert "an FEA solid" in RS.follow_text(row)
    RS.settled(turn.sid, row, RS.DONE)
    assert RS.pending(turn.sid) is None


def test_a_route_opus_does_not_mesh_is_kept_with_no_follow_up_turn(turn):
    got = RS.set_route(turn.session, {"said": WORDS, "why": "a shell", "analysis": "fea", "opus_meshes": False})
    assert got.get("kept") is True
    row = RS.pending(turn.sid, turn.key)
    assert row["opus"] is False and RS.follow_text(row) == ""
    kept = pm.with_route_set([{"role": "user", "content": WORDS}], row["analysis"], opus=row["opus"])
    assert pm.opus_route(kept)[0] == pm.OPUS_NOT


@pytest.mark.parametrize(("args", "why"), [
    ({"said": WORDS, "why": "x", "analysis": "electronics"}, "not a route"),
    ({"said": "a structural analysis", "why": "x", "analysis": "fea"}, "user's own words"),
])
def test_what_is_not_a_route_or_not_the_user_s_words_is_refused(turn, args, why):
    got = RS.set_route(turn.session, args)
    assert why in got.get("refused", "") and RS.pending(turn.sid) is None


def test_after_the_part_check_is_confirmed_the_change_is_reopen_part_check_s(turn):
    EC.mark_early(turn.sid, None)                      # (the plan step: the API keeps "plan" for the turn)
    got = RS.set_route(turn.session, {"said": WORDS, "why": "x", "analysis": "fea"})
    assert "reopen_part_check" in got.get("refused", "") and RS.pending(turn.sid) is None


def test_not_during_a_run(turn):
    turn.session.t["running"] = True
    assert "run" in RS.set_route(turn.session, {"said": WORDS, "why": "x", "analysis": "fea"}).get("refused", "")


def test_a_turn_nobody_typed_cannot_set_the_route(turn):
    CX.mark_unasked(turn.sid, turn.key, EC.PART_READ_KIND)            # (the part read: its words are ours)
    turn.session.t["text"] = EC.PART_READ_TEXT
    got = RS.set_route(turn.session, {"said": "Nobody typed this", "why": "x", "analysis": "fea"})
    assert "not typed" in got.get("refused", "") and RS.pending(turn.sid) is None


def test_the_hook_tells_opus_the_patterns_guess_only_before_the_plan_step(turn):
    assert "nothing" in RS.route_guessed(turn.session) and "set_route" in RS.route_guessed(turn.session)
    EC.mark_early(turn.sid, EC.EARLY_CFD)
    assert "CFD" in RS.route_guessed(turn.session)
    EC.mark_early(turn.sid, None)
    assert RS.route_guessed(turn.session) is None
    assert RS.route_guessed(SimpleNamespace(session_id=str(uuid.uuid4()))) is None
