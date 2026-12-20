# Responsibility: Verify how Opus's replies and Proceed behave before a build (dev, 18 Dec), with the recorded words:
#   "Proceed" typed while Opus is on its first answer starts nothing and is queued for Opus at once, answered after that
#   answer in its own turn (518ad6c4; chat flow 20 Dec); the
#   reply to "why do u take so long to reply" is given only true facts about the app (f6682737); a file the FEA route
#   takes is never turned away before a route (12a82b63 and f6682737, one IGES); the file's unit is asked for when it is
#   what the part check waits for (f7da0adf, a BREP).
# Boundaries: the REAL chat route, message authority, card record and history; Opus's turn and the writer's model are
#   scripted (tests/unit/agents/intake/test_standard_questionnaire, test_unit_left_to_the_stage). No network, no model.
from __future__ import annotations

import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from tests.unit.agents.intake.test_standard_questionnaire import FEA_DECL, SID, _opus_world

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.agents.intake import message as msg
from meshpipeline.agents.intake import reply_writer as RW
from meshpipeline.agents.intake import unit_clarification as uc
from meshpipeline.api.v1 import chat
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import fea_check
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import surface_check as SC
from meshpipeline.contracts.geometry_units import LengthUnit
from meshpipeline.engineer.ws_tools import study_lead as T

FAMILY = "FEA. Give me a mesh family of this bracket: coarse, medium and fine."
WHY_SLOW = "why do u take so long to reply, what r u doing"


async def _thinking(monkeypatch, turn=None, reply="Here is the family card.", proceed=False):
    """The recorded chat up to the part check's confirm, Opus still on its answer to it: a real STEP upload the stage
    settled as a solid, Opus's from the upload on (its first words are Opus's turn, as every word after them)."""
    world = await _opus_world(monkeypatch, [("say", FAMILY)], reply="The family comes once the part is checked.",
                              plan=False)
    opus = world.opus
    opus.asked.clear()                  # (that first turn is answered; what follows is the turn at the confirm)
    opus.turn, opus.reply = turn, reply
    opus.at_once, opus.proceed = False, proceed
    out = await world.proceed_on_stage(FEA_DECL)
    assert EC.owns(world.session) and EC.owed(str(SID))["status"] in EC.GOING
    return world, opus, out


async def _history():
    return await chat.get_chat_history(SID, owner_id="alice", organization_id="")


def _said(world):
    return [(m["role"], m["content"]) for m in world.session.messages]


# --------------------------------------------------------------------------------- 1. Proceed before a card is up
async def test_no_proceed_is_shown_until_a_card_is_up(monkeypatch):
    world, opus, out = await _thinking(monkeypatch, reply="Plan: 2 mm tets.", proceed=True)
    assert out.reply_later and out.awaiting_confirmation is False and not (out.brief or {}).get("proceed_ask")
    h = await _history()
    assert h["awaiting_confirmation"] is False and not h["brief"].get("proceed_ask") and h["engineer_reply"] == opus.key
    opus.finish()
    got = await opus.poll()
    # (the card's own Proceed is the press; Opus's brief carries no Proceed line - the console reads only its flag)
    assert got["awaiting_confirmation"] is True and got["brief"] == chat.opus_brief()
    assert got["card"]["kind"] == "plan" and got["card"]["can_approve"] is True
    await world.say("Proceed")                                            # a typed word starts nothing
    assert world.dispatched is False
    opus.finish()
    await opus.poll()
    await world.press()                                                   # the card's button does
    assert world.dispatched is True


async def test_the_recorded_proceed_is_queued_for_opus_and_starts_nothing(monkeypatch):
    world, opus, _ = await _thinking(monkeypatch)
    first = opus.key
    out = await world.say("Proceed")
    assert world.dispatched is False and len(opus.asked) == 2             # (the old code started one plain mesh here)
    assert out.reply_later and out.engineer_reply not in ("", None, first) and not out.brief.get("proceed_ask")
    assert opus.asked[1]["text"] == "Proceed" and opus.asked[1]["key"] == out.engineer_reply      # asked at once
    assert (await opus.poll(out.engineer_reply)) == {"status": "queued"}

    def family(s, text):
        CR.put_up(str(SID), "family", "st_1", "Mesh family \u00b7 3 sizes")
    opus.turn = family
    opus.finish()                                                         # its first answer, with the family card
    opus.turn = None
    opus.reply = "The family card is ready. Press Proceed on it to build the three meshes."
    got = await opus.poll(first)
    assert got["reply"] == "Here is the family card." and "next_reply" not in got
    opus.finish()
    after = await opus.poll(out.engineer_reply)
    assert after["reply"].startswith("The family card is ready") and world.dispatched is False
    assert [w for r, w in _said(world) if r == "assistant"][-2:] == ["Here is the family card.", after["reply"]]
    # the same word now that the card has been seen starts nothing either: the card still waits for its button
    await world.say("Proceed")
    opus.finish()
    row = CR.front(str(SID))
    assert (row["kind"], row["state"], row["revision"]) == ("family", CR.WAITING, 1) and world.dispatched is False


async def test_whichever_message_the_page_polls_both_answers_come_in_order(monkeypatch):
    world, opus, _ = await _thinking(monkeypatch, reply="First.", proceed=True)
    first = opus.key
    second = (await world.say("go")).engineer_reply
    assert len(opus.asked) == 2                                           # both queued at once
    opus.finish()
    assert (await opus.poll(second))["status"] == "queued"
    opus.reply = "Second."
    opus.finish()
    assert (await opus.poll(second))["reply"] == "Second."
    assert (await opus.poll(first))["reply"] == "First."                  # the first answer is never dropped
    await _history()
    assert len(opus.asked) == 2 and {w for r, w in _said(world) if r == "assistant"} >= {"First.", "Second."}
    assert world.dispatched is False


async def test_a_reload_hands_back_the_turn_next_answered_and_keeps_an_answer_nobody_fetched(monkeypatch):
    world, opus, _ = await _thinking(monkeypatch, reply="First.", proceed=True)
    second = (await world.say("Proceed")).engineer_reply
    assert (await _history())["engineer_reply"] == opus.asked[0]["key"]   # still the first answer
    opus.finish()
    h = await _history()
    assert h["engineer_reply"] == second and h["messages"][-1]["content"] == "First."


async def test_two_quick_messages_are_two_turns_in_order(monkeypatch):
    world, opus, _ = await _thinking(monkeypatch, reply="First.", proceed=True)
    k1 = (await world.say("make the fine one 1 mm")).engineer_reply
    k2 = (await world.say("Proceed")).engineer_reply
    assert [a["text"] for a in opus.asked[-2:]] == ["make the fine one 1 mm", "Proceed"]
    assert [a["key"] for a in opus.asked[-2:]] == [k1, k2]


async def test_a_failed_first_answer_is_said_so_and_the_next_words_are_the_first_turn_again(monkeypatch):
    world, opus, _ = await _thinking(monkeypatch)
    EC._settle(str(SID), opus.key, {**EC.slot(str(SID), opus.key), "status": "failed", "reply": EC.NO_ANSWER})
    got = await opus.poll()
    assert got["reply"] == EC.NO_PLAN_YET and "press Proceed" not in got["reply"] and not got["brief"].get("proceed_ask")
    await world.say("Proceed")
    assert world.dispatched is False and len(opus.asked) == 2
    assert FAMILY in opus.asked[1]["text"] and opus.asked[1]["text"].endswith("Proceed")
    assert gh.CONTINUE_TEXT not in opus.asked[1]["text"]


async def test_an_answer_with_no_plan_leaves_nothing_to_start(monkeypatch):
    world, opus, _ = await _thinking(monkeypatch, reply="Which load matters most?", proceed=False)
    opus.finish()
    got = await opus.poll()
    assert got["awaiting_confirmation"] is False and not got["brief"].get("proceed_ask")
    await world.say("Proceed")
    assert world.dispatched is False and opus.asked[-1]["text"] == "Proceed"


async def test_a_turn_no_worker_took_is_asked_again_then_said_plainly(monkeypatch):
    # (19 Dec, no old-intake fallback: Opus is asked once more; then one plain line - 20 Dec: nothing is held for a
    # later read - never an older route's line)
    from meshpipeline.contracts import geometry_check as seam
    world, opus, _ = await _thinking(monkeypatch, reply="Plan.", proceed=True)
    opus.finish()
    await opus.poll()
    tries = []

    def gone(**kw):
        tries.append(kw["text"])
        raise RuntimeError("no queue")
    monkeypatch.setattr(seam, "_engineer_talk_enqueuer", gone)
    out = await world.say("why 2 mm?")
    assert out.reply == EC.NO_ANSWER and EC.owed(str(SID))["status"] == "failed" and tries == ["why 2 mm?"] * 2
    assert [w for r, w in _said(world) if r == "assistant"][-1] == EC.NO_ANSWER


# --------------------------------------------------------------------------------- 2. true facts about itself
def _writer(answers):
    sent: list = []

    async def ask(messages, **kw):
        sent.append(messages)
        return answers[min(len(sent), len(answers)) - 1]
    ask.sent = sent
    return ask


def _sent(seconds_ago) -> None:
    clock = getattr(RW, "MESSAGE_AT", None)          # (source from before 18 Dec has none: it fails on what it says)
    if clock is not None:
        clock.set(None if seconds_ago is None else time.time() - seconds_ago)


def _note(ask, n=0) -> dict:
    text = ask.sent[n][-1]["content"]
    return json.loads(text.split("\n", 1)[1]) if isinstance(text, str) else {}


def _check(monkeypatch, check):
    from meshpipeline.application import geometry_check, model_spec
    monkeypatch.setattr(geometry_check, "read_check", lambda sid: check)
    monkeypatch.setattr(model_spec, "_facts", lambda sid: {"bodies": []})
    monkeypatch.setattr(RW, "part_seen_of", lambda sid: None)


async def test_the_recorded_question_is_answered_from_true_facts(monkeypatch):
    _check(monkeypatch, {"status": "ready", "facts": {}, "proposal": {}})
    _sent(41)
    ask = _writer(["I don't know why that one took long."])
    await RW.before_route([{"role": "user", "content": WHY_SLOW}], WHY_SLOW, session_id=str(SID), ask_fn=ask)
    assert "about_this_app" in _note(ask)                                 # (the old note held no fact about the app)
    me = _note(ask)["about_this_app"]
    assert me["the_part"] == RW.PART_READ_ONCE and "does not read, measure or check the part again" in me["the_part"]
    assert me["seconds_this_message_has_waited"] in (41, 42) and me["why_an_earlier_reply_took_long"] == RW.NOT_KNOWN
    system = ask.sent[0][0]["content"]
    assert "answer from about_this_app" in system and "say plainly that you don't know" in system


async def test_while_the_part_is_read_the_step_is_the_fact_and_no_clock_is_made_up(monkeypatch):
    _check(monkeypatch, {"status": "scouted", "facts": {}, "progress": {"current": "Measuring the walls"}})
    _sent(None)
    me = RW.about_this_app(str(SID))
    assert me["the_part"] == RW.PART_BEING_READ and me["happening_now"] == "Measuring the walls"
    assert me["seconds_this_message_has_waited"] == RW.NOT_KNOWN


async def test_opus_is_given_the_same_facts(monkeypatch):
    from meshpipeline.engineer import ws_registry as WR
    WR.load_all()
    prompt = " ".join(WR.prompt_text("lead").split())
    assert "the part is read once in a chat" in prompt and "say plainly that you don't know" in prompt
    from meshpipeline.application import chat_extras as CX
    CX.begin_turn(str(SID), "k")                     # (the turn running now: its own reply slot says when it was sent)
    try:
        monkeypatch.setattr(EC, "slot", lambda sid, key: {"key": key, "status": "thinking", "since": time.time() - 12})
        s = SimpleNamespace(session_id=str(SID), role="lead", s={}, t={"words": WHY_SLOW, "context": {}})
        assert any("reached you 12 s after" in x for x in T.LEAD._this_message(str(SID), s))
        # one queued behind the answer before it was sent 90 s ago, before the user had seen that answer
        monkeypatch.setattr(EC, "slot", lambda sid, key: {"key": key, "status": "thinking", "since": time.time() - 90,
                                                          "behind": True})
        told = " ".join(T.LEAD._this_message(str(SID), s))
    finally:
        CX.end_turn(str(SID), "k")
    assert "reached you 90 s after" in told and "before they had seen it" in told


# ----------------------------------------------------------------- 3. one file, one answer before and after the route
#: A SOLIDWORKS IGES AS THE SCOUT READS IT: loose faces, no solid entity, the clean check's complaint not an open shell -
#: the FEA panel says "Not clean - we'll still try" and plans a solid mesh (session 12a82b63)
IGES = {"source_format": "iges", "solids": 0, "scale_to_m": 0.001, "size_mm": [120.0, 80.0, 40.0],
        "validity": {"clean": False, "kind": "brep", "summary": "x",
                     "reasons": [{"code": "bad_orientation", "severity": "error", "message": "a face is turned over"}]}}
OPEN = {**IGES, "validity": {"clean": False, "kind": "brep", "reasons": [
    {"code": "open_shell", "severity": "error", "message": "hole or open surface"}]}}
ASKED = "can you mesh this file?"


def test_the_file_the_fea_route_plans_is_never_said_to_have_no_solid():
    assert fea_check.blocker(IGES, [], live=False)[0] == ""              # what the route does with it
    assert SC.chat_fact(IGES, live=True) is None                         # (the old code: "can only be a shell mesh ...")
    fea = SC.routes_for_chat(IGES)["FEA"]
    assert fea["goes_ahead"] and fea["meshed_as"] == "solid" and "sewn into a solid" in fea["how"]
    assert fea["the_part_panel_will_say"] == "Not clean - we'll still try"


def test_a_file_the_route_does_stop_is_said_with_the_routes_own_words():
    gap = {**OPEN, "fea_measure": None}
    from meshpipeline.cad.fea_measure import FACT_KEY
    gap = {**OPEN, FACT_KEY: {"measured": True, SC.KEY: {"kind": "gap", "faces": 9, "sheets": 1}}}
    stop, _kind, way = fea_check.blocker(gap, [], live=False)
    fea = SC.routes_for_chat(gap, live=False)["FEA"]
    assert stop and fea == {"goes_ahead": False, "why": stop, "way_on": way}
    assert SC.routes_for_chat(gap, live=False)["CFD, flow around the part"]["goes_ahead"]
    sheet = {**OPEN, FACT_KEY: {"measured": True, SC.KEY: {"kind": "surface", "faces": 9, "sheets": 1}}}
    assert SC.routes_for_chat(sheet)["FEA"]["meshed_as"] == "shell" and SC.routes_for_chat({}) == {}


async def test_before_a_route_the_reply_never_sends_the_user_for_another_file(monkeypatch):
    _check(monkeypatch, {"status": "ready", "facts": IGES, "proposal": {}})
    ask = _writer(["The file isn't one closed solid, so please re-export it as a STEP for a solid mesh.",
                   "Yes. FEA sews its faces into a solid first, so there's no need to re-export it."])
    got = await RW.before_route([{"role": "user", "content": ASKED}], ASKED, session_id=str(SID), ask_fn=ask)
    note = _note(ask)
    assert "the_file" not in note.get("part", {}) and note["facts"][RW.ROUTES_KEY]["FEA"]["goes_ahead"] is True
    assert len(ask.sent) == 2 and "takes this one as it is" in ask.sent[1][-1]["content"]
    assert got.startswith("Yes. FEA sews")


def test_flow_through_a_broken_surface_is_said_as_the_stage_says_it():
    from meshpipeline.application import geometry_confirmation as GC
    assert SC.routes_for_chat(IGES)["CFD, flow through the part"]["goes_ahead"] is True
    inside, surface = {"mapped": True, "has_inside": False}, {"open_edges_not_openings": 3, "pieces": 1}
    through = SC.routes_for_chat({**IGES, "inside": inside, "surface": surface})["CFD, flow through the part"]
    assert through["goes_ahead"] is False and "3 open edges" in through["why"]
    assert through["why"] == GC.flow_question(inside, [], surface)                # the 409 the stage's confirm gives
    open_inside = SC.routes_for_chat({**IGES, "inside": {"mapped": True, "has_inside": True}, "surface": surface})
    assert open_inside["CFD, flow through the part"]["goes_ahead"] is True


@pytest.mark.parametrize("said, flagged", [
    ("The file isn't one closed solid, so a solid mesh needs a STEP re-export, or use shells.", True),
    ("Upload the part as one closed solid.", True),
    ("Please save it as a STEP and send it again.", True),
    ("There's no need to re-export it.", False),
    ("You don't have to upload it again as a STEP.", False),
    ("You don\u2019t need to re-export anything.", False),
    ("FEA sews the faces into a solid, then meshes that.", False),
])
def test_the_guard_reads_an_ask_for_another_file(said, flagged):
    b = {"facts": {RW.ROUTES_KEY: SC.routes_for_chat(IGES)}}
    assert bool(RW.check(said, b)) is flagged


async def test_a_file_fea_cannot_take_may_still_be_asked_for_again(monkeypatch):
    from meshpipeline.cad.fea_measure import FACT_KEY
    gap = {**OPEN, FACT_KEY: {"measured": True, SC.KEY: {"kind": "gap", "faces": 9, "sheets": 1}}}
    _check(monkeypatch, {"status": "ready", "facts": gap, "proposal": {}})
    said = "Close the gaps in your CAD and export it again as a STEP."
    ask = _writer([said])
    assert await RW.before_route([{"role": "user", "content": ASKED}], ASKED, session_id=str(SID), ask_fn=ask) == said


# --------------------------------------------------------------------------------- 4. the unit, asked for when it holds
MISSILE = [1200.0, 150.0, 150.0]


class _Settled:
    """The message authority over a part check that is ready, on a file that states no unit. By default on a kept route
    the intake still asks the unit on - an FEA shell (panel.brep, the stage settled shell) - so the unit question runs
    as it does in the product (reaudit R4: this row used to be an external-flow missile with no upload, a state the
    product never reaches - with its upload the missile is Opus's, see the Opus twin below). opus_part=True is that
    missile with its upload."""

    def __init__(self, monkeypatch, gate=None, ready=True, size=None, opus_part=False):
        self.gate, self.said, self.recorded = dict(gate or {}), [], []
        from meshpipeline.application import shell_check
        monkeypatch.setattr(shell_check, "confirmed_choice", lambda *a, **k: ("solid" if opus_part else "shell", ""))
        monkeypatch.setattr(shell_check, "stage_choice", lambda *a, **k: "solid" if opus_part else "shell")
        monkeypatch.setattr(gh, "measured_size_mm", lambda sid: MISSILE if size is None else size)
        monkeypatch.setattr(gh, "measured_unit_inference", lambda sid, words="": None)
        monkeypatch.setattr(gh, "check_ready", lambda sid: ready, raising=False)
        monkeypatch.setattr(gh, "stage_settles_unit", lambda sid: True)
        monkeypatch.setattr(gh, "hold_applies", lambda sid: None if ready else "wait")
        monkeypatch.setattr(gh, "stored_thermal", lambda sid: (False, ""))
        monkeypatch.setattr(gh, "upload_check_mode", AsyncMock(return_value=""))
        monkeypatch.setattr(gh, "ensure_fixed_unit", AsyncMock(return_value=None))

        async def record(db, *, owner_id, geometry_source_id, unit, organization_id=""):
            self.recorded.append(unit)
            return SimpleNamespace(interpretation_id=str(uuid.uuid4()))
        monkeypatch.setattr(uc, "record", record)

        async def set_gate(db, sid, gate):
            self.gate = dict(gate)

        async def append(db, sid, role, content, extra=None):
            self.said.append((role, content))
        name, said, purpose = (("ext_missile.brep", "CFD, air at 200 m/s around this missile", "external_cfd")
                               if opus_part else ("panel.brep", "FEA of this sheet panel, mesh it as a shell",
                                                  "structural"))
        self.messages = [{"role": "user", "content": said}]
        source_id = uuid.uuid4()
        self.locked = SimpleNamespace(id=SID, owner_id="alice", job_id=None, geometry_source_id=source_id,
                                      geometry_source=SimpleNamespace(id=source_id, owner_id="alice",
                                                                      original_filename=name, suffix_hint=""),
                                      purpose=purpose, dimensionality="3D", intake_patches=[], user_notes=[],
                                      geometry_interpretation_id=None, intake_gate=self.gate, messages=self.messages)
        self.repo = MagicMock(append_message=AsyncMock(side_effect=append), set_intake_gate=AsyncMock(side_effect=set_gate),
                              bind_geometry_interpretation=AsyncMock(), get_for_update=AsyncMock(return_value=self.locked))

    async def say(self, words):
        self.locked.intake_gate = self.gate
        messages = [*self.messages, {"role": "user", "content": words}]
        inbound = msg.InboundMessage(session_id=SID, owner_id="alice", content=words, organization_id="org-1")
        # (who reads the message, as msg.accept asks it before _settle)
        opus = await msg.opus_reads(inbound, self.locked, gate=dict(self.gate), messages=messages)
        return await msg._settle(inbound, AsyncMock(), gate=dict(self.gate), locked=self.locked, messages=messages,
                                 revision="r1", session_repo=self.repo, logger=MagicMock(), opus=opus)

    async def refused(self):
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def db():
            yield AsyncMock()
        self.locked.intake_gate = self.gate
        return await msg.ask_unit_that_holds(SID, "alice", session_repo=self.repo, db_factory=db, logger=MagicMock())


async def test_the_recorded_proceed_gets_the_unit_question(monkeypatch):
    part = _Settled(monkeypatch)
    got = await part.say("Proceed")
    assert got is not None and got.status is msg.MessageStatus.unit_question and got.answered
    assert "what unit the file is in" in got.reply and "1.2 m if millimetres" in got.reply
    assert "drawing" not in got.reply and part.said == [("assistant", got.reply)] and uc.holds_check(part.gate)
    again = await part.say("Proceed")                                     # never taken as a unit in silence
    assert again.reply == got.reply and part.recorded == []
    settled = await part.say("ok")
    assert part.recorded == [LengthUnit.millimetre] and settled.reply.startswith("The file is in millimetres.")
    assert not uc.holds_check(part.gate)


async def test_a_confirm_refused_for_the_unit_asks_in_the_chat_once(monkeypatch):
    part = _Settled(monkeypatch)
    question = await part.refused()
    assert await part.refused() == question and part.said == [("assistant", question)]
    settled = await part.say("it's in metres")
    assert part.recorded == [LengthUnit.metre] and "only thing I was waiting for" in settled.reply


async def test_other_words_are_answered_and_the_question_follows(monkeypatch):
    part = _Settled(monkeypatch)
    question = await part.refused()
    got = await part.say("why does that matter?")
    assert got.write_reply == msg.STAGE_UNIT and got.reply == question and part.recorded == []
    _check(monkeypatch, {"status": "ready", "facts": {}, "proposal": {}})
    ask = _writer(["The file only holds numbers, so 1200 could be 1.2 m or 1.2 km."])
    said = await RW.unit_holds([], "why does that matter?", question=question, session_id=str(SID), ask_fn=ask)
    assert said.startswith("The file only holds numbers") and said.endswith(question)
    assert "nothing is being drawn" in _note(ask)["stage"]


async def test_a_unit_question_asked_earlier_and_not_answered_is_asked_again(monkeypatch):
    part = _Settled(monkeypatch, gate=uc.asked({}, LengthUnit.metre))
    got = await part.say("Proceed")
    assert got.status is msg.MessageStatus.unit_question and "what unit the file is in" in got.reply
    assert part.recorded == []


async def test_while_the_part_is_still_being_checked_nothing_is_asked(monkeypatch):
    part = _Settled(monkeypatch, ready=False)
    got = await part.say("Proceed")
    assert got.status is msg.MessageStatus.geometry_hold and not uc.already_asked(part.gate)


async def test_no_size_is_the_plain_question(monkeypatch):
    part = _Settled(monkeypatch, size=[])
    got = await part.say("Proceed")
    assert got.reply.endswith("millimetres, centimetres, metres, or inches?") and "ok" not in got.reply.split()


@pytest.mark.parametrize("words", ["Proceed", "it's in metres", "ok", "why does that matter?"])
async def test_on_opus_flow_part_no_unit_question_is_asked_and_no_unit_is_read_from_words(monkeypatch, words):
    """The missile with its upload is Opus's (engineer_chat.early_route EARLY_CFD): Opus asks the unit and records it
    with its set_unit; the intake asks no fixed question, reads no unit from the words and refuses no confirm in chat."""
    part = _Settled(monkeypatch, opus_part=True)
    assert EC.owns(part.locked) and EC.early_route(part.locked) == EC.EARLY_CFD
    monkeypatch.setattr(uc, "classify", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unit read from words")),
                        raising=False)
    got = await part.say(words)
    assert got.status is msg.MessageStatus.opus_reads and got.reply == ""
    assert part.recorded == [] and part.said == [] and not uc.already_asked(part.gate)
    assert await part.refused() == ""
