# Responsibility: Verify the chat at THE STAGE BEFORE THE PLAN STEP (an upload, no intake approval, no job - where the
#   card bug hid) on a part Opus owns, through the real chat turn, the real engineer_chat queue and wait records and
#   Opus's real set_route record: a message on an Opus CFD part reaches Opus; a second message sent while Opus is still
#   answering is queued at once and answered after it, both kept; Opus's set_route overrides the word patterns (the misreads
#   of HANDOVER: another language, "wind loads on this sign", "stress in the pipe wall from the water flowing through
#   it", a purpose said in a later message, cooling words on CAD) and is applied once its turn's reply is collected -
#   also when a newer message has been answered since (on it), dropped once the part check was confirmed; a 2D
#   plane-stress model stays off Opus; a turn
#   nobody typed never quotes the user; and no rule question's buttons are drawn under Opus's replies.
# Boundaries: the message authority's accept and the worker queue are faked (the queue records what it was handed);
#   the unit tier's in-memory object store holds the engineer's records. No network, no model.
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests._geometry_support import source_ref, source_row

from meshpipeline.agents.intake import message as msg
from meshpipeline.api.v1 import chat
from meshpipeline.application import card_rule as CR
from meshpipeline.application import chat_attachments as CA
from meshpipeline.application import chat_extras as CX
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check
from meshpipeline.contracts import geometry_check as seam
from meshpipeline.engineer.ws_tools import route_set as RS

STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="66666666-6666-4666-8666-666666666666")
STL = source_row(source_ref(owner_id="alice", filename="pipe.stl", source_id="77777777-7777-4777-8777-777777777777"))
HOLD = "checking your part."


def _session(sid, words, **kw) -> SimpleNamespace:
    """Before the plan step: an upload, no intake approval, no job."""
    base = {"id": sid, "owner_id": "alice", "job_id": None, "purpose": "", "geometry_source": source_row(STEP),
            "messages": [{"role": "user", "content": w} for w in words], "intake_gate": {}, "intake_patches": [],
            "dimensionality": "", "user_notes": [], "request_txt": None, "input_kind": ""}
    return SimpleNamespace(**{**base, **kw})


class _Repo:
    def __init__(self, world):
        self.w = world

    async def get_for_owner(self, db, sid, owner, organization_id=None):
        return self.w.row

    async def get_for_update(self, db, sid):
        return self.w.row

    async def append_message(self, db, sid, role, content, extra=None):
        self.w.row.messages.append({"role": role, "content": content, **(extra or {})})

    async def set_messages(self, db, sid, messages):
        self.w.row.messages = list(messages)


@pytest.fixture
def world(monkeypatch):
    sid = uuid.uuid4()
    w = SimpleNamespace(sid=sid, row=None, queued=[], taken=[])
    w.repo = _Repo(w)

    @asynccontextmanager
    async def db():
        yield SimpleNamespace(commit=AsyncMock())

    async def accept(inbound, **kw):
        # (the authority keeps the user's words and says its stage line; on Opus's part the chat takes that line back)
        w.row.messages.append({"role": "user", "content": inbound.content})
        return SimpleNamespace(status=msg.MessageStatus.geometry_hold, reply=HOLD, write_reply="", restage=False,
                               stage_flow=None, job_id=None, session=w.row, answered=True,
                               awaiting_confirmation=False, previous_run=None, chat=False)

    async def take_back(sid_, texts, **kw):
        w.taken.extend(t for t in texts if t)
        return 1

    def queue(**kw):
        w.queued.append(kw)
        return True
    from meshpipeline.persistence.repositories import session_repository as SR
    monkeypatch.setattr(SR, "SessionRepository", lambda: w.repo)
    monkeypatch.setattr(chat, "get_db", db)
    monkeypatch.setattr(msg, "accept", accept)
    monkeypatch.setattr(msg, "take_back_turn_reply", take_back)
    monkeypatch.setattr(seam, "enqueue_engineer_talk", queue)
    monkeypatch.setattr(chat, "_keep_unasked_before", AsyncMock())
    monkeypatch.setattr(chat, "_live_card", AsyncMock(return_value=None))
    monkeypatch.setattr(CA, "resolve", lambda s, a: [])
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid_: "solid")
    return w


async def _say(world, text):
    return await chat._chat_turn(chat.ChatMessageWithContext(session_id=world.sid, content=text), "alice", "", "")


def _answered(world, key, reply):
    """Opus's turn `key` ended on the worker with `reply` (what run_talk writes in the reply slot)."""
    EC._settle(str(world.sid), key, {**(EC.slot(str(world.sid), key) or {}), "status": "done", "reply": reply})


# ---------------------------------------------------------------- 1. a CFD part's messages, before the plan step
async def test_a_message_on_an_opus_cfd_part_before_the_plan_step_reaches_opus(world):
    world.row = _session(world.sid, [], geometry_source=STL)
    out = await _say(world, "Mesh the water flowing through this pipe for CFD")
    # (no word pattern reads the route: the part is Opus's with the route open until Opus sets it - decision 3)
    assert EC.owns(world.row) and not EC.applies(world.row) and EC.early_route(world.row) == EC.EARLY_UNSAID
    assert out.engineer_reply and out.reply_later and out.reply == "" and world.taken == [HOLD]
    (turn,) = world.queued
    assert turn["key"] == out.engineer_reply and "water flowing through this pipe" in turn["text"]
    assert "flow" not in turn
    assert out.brief == chat.opus_brief() and out.choices == []
    # Opus reads the words and sets the route: the plan comes next on the flow through the part
    world.queued.clear()
    _opus_sets(world, out.engineer_reply, "the water flowing through this pipe", "internal_cfd")
    _answered(world, out.engineer_reply, "Flow through the pipe.")
    await chat.engineer_reply(world.sid, out.engineer_reply, owner_id="alice", organization_id="")
    assert EC.early_route(world.row) == EC.EARLY_CFD
    (follow,) = world.queued
    assert follow["purpose"] == "cfd" and follow["flow"]["flow_topology"] == "internal"


async def test_a_second_message_while_opus_answers_is_queued_at_once_and_answered_after_it(world):
    world.row = _session(world.sid, [], geometry_source=STL)
    first = (await _say(world, "CFD, air flowing around this car")).engineer_reply
    second = (await _say(world, "and the mirrors matter most")).engineer_reply
    assert second not in (None, "", first) and [q["key"] for q in world.queued] == [first, second]   # both asked
    assert world.queued[1]["text"] == "and the mirrors matter most"
    poll = await chat.engineer_reply(world.sid, second, owner_id="alice", organization_id="")
    assert poll == {"status": "queued"}
    _answered(world, first, "Here is my plan for the car.")
    _answered(world, second, "The mirrors get the finest cells.")
    got = await chat.engineer_reply(world.sid, second, owner_id="alice", organization_id="")
    assert got["status"] == "done" and got["reply"] == "The mirrors get the finest cells." and "next_reply" not in got
    assert (await chat.engineer_reply(world.sid, first, owner_id="alice", organization_id=""))["reply"] == \
        "Here is my plan for the car."                                                  # never dropped
    assert [m["content"] for m in world.row.messages if m["role"] == "assistant"] == \
        ["The mirrors get the finest cells.", "Here is my plan for the car."]
    assert len(world.queued) == 2                                                       # (nothing sent on twice)


# ---------------------------------------------------------------------------- 2. Opus's set_route, applied
def _opus_sets(world, key, said, analysis, *, opus=True):
    """Opus's turn `key` on the worker calls set_route with the user's words of that turn."""
    sid = str(world.sid)
    CX.begin_turn(sid, key, None)
    try:
        got = RS.set_route(SimpleNamespace(session_id=sid, t={"text": world.row.messages[-1]["content"]}),
                           {"said": said, "why": "read it", "analysis": analysis, "opus_meshes": opus})
    finally:
        CX.end_turn(sid, key)
    assert got.get("kept") is True, got


@pytest.mark.parametrize(("words", "said", "analysis", "want"), [
    (["análisis estructural de esta pieza"], "análisis estructural", "fea", EC.EARLY_FEA),
    (["wind loads on this sign"], "wind loads", "fea", EC.EARLY_FEA),
    (["stress in the pipe wall from the water flowing through it"], "stress in the pipe wall", "fea", EC.EARLY_FEA),
    (["mesh this please", "it has to carry the 3 t hoist hook"], "carry the 3 t hoist hook", "fea", EC.EARLY_FEA),
    (["cooling of this PCB enclosure with 3 fans, 40 W"], "cooling of this PCB enclosure", "internal_cfd",
     EC.EARLY_CFD),
])
async def test_opus_s_route_overrides_the_word_patterns_before_the_plan_step(world, words, said, analysis, want):
    world.row = _session(world.sid, words)
    assert EC.owns(world.row) and EC.early_route(world.row) != want          # (the patterns alone miss it)
    key = (await _say(world, words[-1])).engineer_reply
    world.queued.clear()
    _opus_sets(world, key, said, analysis)
    _answered(world, key, "Got it.")
    got = await chat.engineer_reply(world.sid, key, owner_id="alice", organization_id="")
    assert got["status"] == "done" and not got.get("restage")
    assert EC.early_route(world.row) == want and RS.pending(str(world.sid)) is None
    assert world.row.messages[-2][pm.ANALYSIS_SET] == analysis               # (kept on the user's own message)
    # Opus meshes it: one turn nobody typed follows, so the plan comes on the new route at once
    (follow,) = world.queued
    assert follow["text"] == RS.follow_text({"analysis": analysis}) and CX.unasked(str(world.sid), follow["key"])
    if want == EC.EARLY_CFD:
        assert EC.early_through(world.row) and follow["flow"]["flow_topology"] == "internal"


async def test_a_stage_open_on_another_route_opens_again(world):
    # (wave 4, api R1: the stage before is Opus's - opus_stage -, never the flow a word rule reads from the message)
    world.row = _session(world.sid, ["air flowing around this road sign at 40 m/s"])
    assert EC.early_route(world.row) == EC.EARLY_UNSAID       # no stage stands yet: the route is open
    key = (await _say(world, "air flowing around this road sign at 40 m/s")).engineer_reply
    _opus_sets(world, key, "air flowing around this road sign", "external_cfd")
    _answered(world, key, "That is the flow round the sign.")
    got = await chat.engineer_reply(world.sid, key, owner_id="alice", organization_id="")
    assert "restage" not in got and EC.early_route(world.row) == EC.EARLY_CFD   # nothing stood to open again
    world.queued.clear()
    key = (await _say(world, "no - it is the wind load on the sign I care about")).engineer_reply
    _opus_sets(world, key, "the wind load on the sign", "fea")
    _answered(world, key, "That is a wind load on the sign: FEA.")
    got = await chat.engineer_reply(world.sid, key, owner_id="alice", organization_id="")
    assert got["restage"] is True and got["awaiting_confirmation"] is False   # the flow stage opens again as FEA
    assert EC.early_route(world.row) == EC.EARLY_FEA


async def test_the_route_set_is_applied_when_a_newer_message_has_been_answered_on_it(world):
    # (20 Dec, dev-areen 0ce4b579: the newer message's turn starts on the route set before it - engineer_chat._route_now
    # - so its answer was on that route: the route is kept, never dropped)
    world.row = _session(world.sid, ["wind loads on this sign"])
    key = (await _say(world, "wind loads on this sign")).engineer_reply
    _opus_sets(world, key, "wind loads", "fea")
    EC._write_owed(str(world.sid), {"key": "newer", "status": "done", "since": time.time()})
    assert await chat._route_set(world.sid, key, world.repo, "alice") == {}
    assert world.row.messages[-1][pm.ANALYSIS_SET] == "fea" and RS.pending(str(world.sid)) is None
    assert EC.early_route(world.row) == EC.EARLY_FEA


async def test_the_route_set_is_dropped_once_the_part_check_is_confirmed(world, monkeypatch):
    from meshpipeline.agents.intake import flow
    world.row = _session(world.sid, ["wind loads on this sign"])
    key = (await _say(world, "wind loads on this sign")).engineer_reply
    _opus_sets(world, key, "wind loads", "fea")
    monkeypatch.setattr(flow, "latest_declaration", lambda messages: "I confirmed the geometry check.")
    assert await chat._route_set(world.sid, key, world.repo, "alice") is None
    assert pm.ANALYSIS_SET not in world.row.messages[-2] and RS.pending(str(world.sid)) is None


async def test_a_2d_plane_stress_model_stays_off_opus(world):
    # (fea_driver keeps 2D on the builder loop. No word pattern hands it off: the words are Opus's to read...)
    world.row = _session(world.sid, ["2D plane stress model of this bracket"])
    assert EC.owns(world.row) and EC.early_route(world.row) == EC.EARLY_UNSAID
    # (...and Opus hands it off: its set_route with opus_meshes false, and no follow-up turn)
    world.row = _session(world.sid, ["ein ebener Spannungszustand, bitte"])
    key = (await _say(world, "ein ebener Spannungszustand, bitte")).engineer_reply
    world.queued.clear()
    _opus_sets(world, key, "ebener Spannungszustand", "fea", opus=False)
    _answered(world, key, "That is a 2D plane-stress model: it is set up on the part check.")
    await chat.engineer_reply(world.sid, key, owner_id="alice", organization_id="")
    assert not EC.owns(world.row) and world.queued == []


# ------------------------------------------------------------------------- 3. a turn nobody typed quotes no user
@pytest.mark.parametrize("text", [EC.PART_READ_TEXT, EC.PART_NOT_READ_TEXT,
                                  RS.FOLLOW_TEXT.format(what="an FEA solid (structural)")])
def test_a_turn_nobody_typed_never_has_the_user_s_words(text):
    assert text.startswith(CR.NOBODY_TYPED)
    said = text[1:40]                                       # (words that ARE in the turn's text - ours, not theirs)
    assert CR.quoted(SimpleNamespace(session_id=str(uuid.uuid4()), t={"text": text}), said) != ""


def test_a_turn_marked_nobody_s_never_has_the_user_s_words_whatever_its_text():
    sid, key = str(uuid.uuid4()), uuid.uuid4().hex
    CX.mark_unasked(sid, key, EC.PART_READ_KIND)
    CX.begin_turn(sid, key, None)
    try:
        assert CR.quoted(SimpleNamespace(session_id=sid, t={"text": "stress in the wall"}), "stress in the wall")
    finally:
        CX.end_turn(sid, key)
    sid2, key2 = str(uuid.uuid4()), uuid.uuid4().hex
    CX.begin_turn(sid2, key2, None)
    try:
        assert CR.quoted(SimpleNamespace(session_id=sid2, t={"text": "stress in the wall"}), "stress in the wall") == ""
    finally:
        CX.end_turn(sid2, key2)


# --------------------------------------------------------------------------- 4. no rule buttons on Opus's part
async def test_no_rule_question_s_buttons_under_opus_s_replies(world):
    from meshpipeline.application.geometry_hold import CHECK_FAILED_LINE
    world.row = _session(world.sid, ["mesh this please"])
    world.row.messages.append({"role": "assistant", "content": CHECK_FAILED_LINE})
    assert pm.choices_for(CHECK_FAILED_LINE)                    # (the rule's buttons exist...)
    assert await chat._last_choices(world.row) == []            # (...and are never sent on Opus's part)
    shell = _session(world.sid, [], messages=pm.with_route_set(
        [{"role": "user", "content": "a shell model with CQUAD4 for Femap"}], "fea", opus=False))
    shell.messages.append({"role": "assistant", "content": CHECK_FAILED_LINE})
    assert await chat._last_choices(shell) == pm.choices_for(CHECK_FAILED_LINE)     # (a kept route keeps them)
