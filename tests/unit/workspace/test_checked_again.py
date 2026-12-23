# Responsibility: after the user changes the card or an opening themselves, Opus looks at the plan against the part once
#   more: Proceed waits for it with one line, nothing is said when it all fits, and what they saved stays theirs.
# Boundaries: the turn's plumbing over a store in memory; no model, no worker, no part.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import chat_extras as CX
from meshpipeline.application import engineer_chat as EC
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engineer.ws_tools import plan_check as PC

SID = "00000000-0000-0000-0000-00000000c4ec"


@pytest.fixture
def kept(monkeypatch):
    """The conversation's little files, in memory, and the turns asked for."""
    held: dict[str, object] = {}
    asked: list[dict] = []
    monkeypatch.setattr(EC, "_read_json", lambda sid, name: held.get(name))
    monkeypatch.setattr(EC, "_write_json", lambda sid, name, row: held.__setitem__(name, row))
    monkeypatch.setattr(CX, "_read", lambda sid, name: held.get(name))
    monkeypatch.setattr(CX, "_write", lambda sid, name, row: held.__setitem__(name, row))
    monkeypatch.setattr(CR, "push_changed", lambda sid: None)

    def ask(session, *, owner_id, text, kind, **_k):
        key = f"k{len(asked) + 1}"
        CX.mark_unasked(str(session.id), key, kind)
        asked.append({"key": key, "text": text, "kind": kind})
        return key
    monkeypatch.setattr(EC, "ask", ask)
    return held, asked


ROW = SimpleNamespace(id=SID)


def test_proceed_waits_with_one_line_until_the_check_has_ended(kept):
    _held, asked = kept
    assert not EC.checking(SID)
    assert EC.check_again(ROW, "o", "First layer: 0.05 to 2 mm")
    assert asked[0]["kind"] == EC.CHECK_KIND and "First layer: 0.05 to 2 mm" in asked[0]["text"]
    assert EC.checking(SID) and CP._unread(SID, {"at": 0}) == CP.OPUS_CHECKING
    CX.unasked_said(SID, "k1", {"status": EC.DONE, "reply": ""})
    assert not EC.checking(SID) and CP._unread(SID, {"at": 0}) != CP.OPUS_CHECKING
    assert CX.unasked_done(SID) == []                                      # (nothing is said in the chat)


def test_proceed_waits_while_opus_looks_at_the_card_in_the_answer_to_a_message(kept):
    held, _asked = kept                                                    # (the user typed this one: it has a reply slot)
    held[EC.SLOT.format(key="m1")] = {"key": "m1", "status": EC.QUEUED, "since": 1.0}
    EC.hold_for_check(SID, "m1")
    assert EC.checking(SID) and CP._unread(SID, {"at": 0}) == CP.OPUS_CHECKING
    held[EC.SLOT.format(key="m1")]["status"] = EC.DONE
    assert not EC.checking(SID) and CP._unread(SID, {"at": 0}) != CP.OPUS_CHECKING


def test_a_check_that_has_not_begun_reads_the_next_save_too_and_one_that_has_does_not(kept):
    _held, asked = kept
    EC.check_again(ROW, "o", "a")
    EC.check_again(ROW, "o", "b")
    assert len(asked) == 1
    EC._turn_began(SID, "k1", EC.CHECK_KIND)
    EC.check_again(ROW, "o", "c")
    assert len(asked) == 2
    EC._checked(SID, "k1")
    assert EC.checking(SID)                                                # (the newer one still holds it)
    EC._checked(SID, "k2")
    assert not EC.checking(SID)


def test_a_check_that_cannot_be_asked_leaves_the_card_as_saved(kept, monkeypatch):
    monkeypatch.setattr(EC, "ask", lambda *a, **k: 1 / 0)
    assert EC.check_again(ROW, "o", "a") is False and not EC.checking(SID)


def test_only_a_save_that_can_change_the_plan_is_checked(kept):
    _held, asked = kept
    asyncio.run(CP._check_again(ROW, "o", {"said": ["unv on"], "ops": [{"op": "tick_output"}]}))
    assert not asked
    asyncio.run(CP._check_again(ROW, "o", {"said": ["Base size: 2 to 9 mm"], "ops": [{"op": "set", "key": "size.base"}]}))
    assert len(asked) == 1 and "it stays as they set it" in asked[0]["text"]


def _turn(**more):
    s = SimpleNamespace(t={"mode": "talk"}, s={}, may_say_nothing=False, **more)
    s._t_reply = EngineerSession._t_reply.__get__(s)
    return s


def test_an_empty_reply_ends_only_a_check():
    assert _turn()._t_reply({"message": ""}, None) == {"refused": "write the reply"}
    s = _turn()
    s.may_say_nothing = True
    assert s._t_reply({"message": " "}, None)[2] is True and s.t["nothing_to_say"] and s.t["phase"] == "done"
    assert s._t_reply({"message": "", "plan": "2 mm"}, None) == {"refused": "write the reply"}


def test_opus_is_asked_again_only_when_what_the_plan_comes_to_changed(monkeypatch):
    from meshpipeline.engineer.ws_tools import stage_inputs as SI

    async def none(_s):
        return []

    async def plan(_s):
        return [{"key": PC.PART, "text": "a new part text"}, {"key": PC.PLAN, "text": "first 2 mm"}]
    monkeypatch.setattr(SI, "stage_facts", none)
    monkeypatch.setattr(PC, "plan_against_part", plan)
    s = SimpleNamespace(s={}, _ensure_scene=lambda: None)
    s.fact_is_new = EngineerSession.fact_is_new.__get__(s)
    assert asyncio.run(PC.changed(s)) and asyncio.run(PC.changed(s))       # (asking does not count as telling)
    s.fact_is_new(PC.PLAN, "first 2 mm")
    assert not asyncio.run(PC.changed(s))


def test_a_plan_whose_reply_goes_back_to_opus_puts_its_card_up_first():
    seen = []
    s = SimpleNamespace(t={"mode": "talk"}, s={"controls": []}, on_plan=lambda: seen.append(1), may_say_nothing=False,
                        _claim_faults=lambda *a: ({}, {}), _number_faults=lambda *a: {}, _back_to_opus=lambda *a: None,
                        _send_reply=lambda *a: {"refused": "a number no command sets"})
    s._keep_plan = EngineerSession._keep_plan.__get__(s)
    s._plan_first = EngineerSession._plan_first.__get__(s)
    ask = {"message": "I'll mesh it at 2 mm.", "plan": "2 mm cells, y+ 30"}
    assert EngineerSession._t_reply(s, ask, None)["refused"]
    assert seen == [1] and s.s["card_plan"] == "" and s.s["plan_to_build"]       # (the rows alone: what is set)
    EngineerSession._t_reply(s, {"message": "Which side is the inlet?"}, None)
    s.t["running"] = True
    EngineerSession._t_reply(s, ask, None)
    assert seen == [1]                                                          # (no plan, or a run going: no card)
