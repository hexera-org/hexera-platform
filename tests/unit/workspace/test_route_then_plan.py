# Responsibility: Verify THE PLAN CARD COMES IN THE SAME REPLY AS THE PURPOSE (dev-areen, 20 Dec, session 0ce4b579: Opus
#   set the route, said "I'll put that plan up next", no card came, and a message queued behind it was asked what the
#   mesh is for again). At the stage before the plan step, through the real chat API (its turn, its reply poll, the
#   route applied), the real engineer_chat queue and worker step (run_talk, _talk with its card gate, _route_now, the
#   part read's one continuation) and Opus's real set_route: (a) one message saying the purpose on a part already read
#   is one reply with the plan and its card (Proceed); (b) the part still being read is one reply that says so, then
#   exactly one continuation with the card; (c) a second message queued behind the first starts on the route the
#   first set - applied by the API in between or not yet - and is never asked what the mesh is for.
# Boundaries: the model is a scripted engineer that reads the real turn_context hooks (its "Opus" asks for the purpose
#   only when the UNSAID line is in its turn) and calls the real set_route; the message authority's accept, the record,
#   the pushes and the part's reading are stood in for; the unit tier's in-memory object store holds the records. No
#   network, no model.
from __future__ import annotations

import asyncio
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
from meshpipeline.application import plan_record as PR
from meshpipeline.application import shell_check
from meshpipeline.contracts import geometry_check as seam
from meshpipeline.engineer import ws_registry as WR
from meshpipeline.engineer.ws_tools import route_set as RS

STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="88888888-8888-4888-8888-888888888888")
HOLD = "checking your part."
PURPOSE = "I want to do FEA on this, static stress, but I don't know what a good mesh is. Figure that out for me."
SAID = "FEA on this, static stress"
ASKS_PURPOSE = "Before I can set up the job, I need you to confirm what it's for."
PLAN = "Second-order tets, 2 mm on the body, 0.5 mm at the fillets."
STILL_READING = "Static stress FEA, got it. I'm still reading your part - about 20 s - and the plan goes up then."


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


class _Engineer:
    """The scripted engineer: it reads the turn's real turn_context hooks and acts as Opus would on them - asks the
    purpose only when told it is not set, sets the route with the real set_route when the user's words say it, and
    plans when the route is in force and the part is read."""

    def __init__(self, world, here, *, purpose="fea", session_id="", **k):
        self.w, self.session_id, self.purpose = world, session_id, purpose
        self.role, self.brief = "lead", None
        self.t: dict = {}
        self.s: dict = {"scene_from": 1, "controls": []}
        self.part_reading = {"state": "done"}
        self.on_reply = None

    def on_flow(self, flow):
        self.s["flow"] = flow

    def adopt(self, *, purpose, flow, **k):
        self.purpose = purpose
        self.on_flow(flow)
        return {"job": purpose}

    async def talk(self, words, *, context=None, pressed="", **k):
        # (a turn nobody typed comes as `pressed`, never as the user's words - engineer/session.talk)
        assert not (words and pressed)
        words = words or pressed
        self.t = {"text": words, "context": context}
        told = [str(h) for h in await WR.run_hooks_async("turn_context", self) if h]
        unsaid = any("NOT SET YET" in h for h in told)
        self.w.turns.append({"words": words, "purpose": self.purpose, "unsaid": unsaid, "told": told})
        reading = self.part_reading.get("state") == "running"
        nobody = words.startswith(CR.NOBODY_TYPED)
        if unsaid and SAID in words:
            got = await RS.set_route(self, {"said": SAID, "why": "static stress FEA", "analysis": "fea"})
            self.w.tool.append(got)
            unsaid = "in force now" not in str(got.get("says"))
        if unsaid:
            reply = ASKS_PURPOSE
        elif reading:
            reply = STILL_READING
        else:
            self.s.update(plan_to_build=True, card_plan=PLAN)
            reply = ("Your part's read. " if nobody else "Static stress FEA, got it. ") + PLAN
        if self.on_reply is not None:
            self.on_reply(reply)
        return SimpleNamespace(messages=[reply])

    def save(self):
        pass


@pytest.fixture
def world(monkeypatch, tmp_path):
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.contracts import chat_push
    from meshpipeline.engineer import record as REC
    sid = uuid.uuid4()
    w = SimpleNamespace(sid=sid, queued=[], taken=[], turns=[], tool=[], reading="done")
    w.row = SimpleNamespace(id=sid, owner_id="alice", job_id=None, purpose="", geometry_source=source_row(STEP),
                            messages=[], intake_gate={}, intake_patches=[], dimensionality="", user_notes=[],
                            request_txt=None, input_kind="")
    w.repo = _Repo(w)

    @asynccontextmanager
    async def db():
        yield SimpleNamespace(commit=AsyncMock())

    async def accept(inbound, **kw):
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
    # the worker's side: the record, the pushes, the part's reading, the session's row as the worker reads it
    monkeypatch.setattr(rtcfg, "JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setattr(REC, "restore", lambda sid_, here: None)
    monkeypatch.setattr(REC, "save", lambda here, sid_: None)
    monkeypatch.setattr(GC, "walls_missing", lambda sid_: False)
    monkeypatch.setattr(chat_push, "_publish", lambda sid_, body: None)
    monkeypatch.setattr(CR, "push_changed", lambda sid_: None)
    monkeypatch.setattr(CP, "_reading_marker",
                        lambda sid_: {"state": {"running": "reading"}.get(w.reading, w.reading)})
    monkeypatch.setattr(EC, "_load_row", lambda sid_: (w.row, False))
    monkeypatch.setattr("meshpipeline.application.engineer_part.chat_part",
                        lambda *a, **k: SimpleNamespace(route=None, name="part", check=None, upload=None,
                                                        reading={"state": w.reading}))
    monkeypatch.setattr("meshpipeline.engineer.ports.router_engineer", lambda *a: None)
    monkeypatch.setattr("meshpipeline.engineer.ports.router_checker", lambda *a: None)
    monkeypatch.setattr("meshpipeline.engineer.session.EngineerSession",
                        lambda here, **k: _Engineer(w, here, **k))
    WR.load_all()
    yield w
    CX._turns.clear()


async def _say(world, text):
    return (await chat._chat_turn(chat.ChatMessageWithContext(session_id=world.sid, content=text),
                                  "alice", "", "")).engineer_reply


async def _work(world, n=None):
    """The worker takes the queued turns, oldest first (n of them, or all), on a thread of its own as it does."""
    done = 0
    while world.queued and (n is None or done < n):
        await asyncio.to_thread(lambda kw=world.queued.pop(0): EC.run_talk(**kw))
        done += 1


async def _poll(world, key):
    return await chat.engineer_reply(world.sid, key, owner_id="alice", organization_id="")


def _card(world):
    return CR.shown(CR.front(str(world.sid)))


def _opus_said(world):
    return [m["content"] for m in world.row.messages if m["role"] == "assistant"]


# ------------------------------------------------------------------------- (a) the part read: one reply, the card
async def test_the_purpose_on_a_part_already_read_is_one_reply_with_the_plan_and_its_card(world):
    key = await _say(world, PURPOSE)
    assert EC.early_route(world.row) == EC.EARLY_UNSAID            # (nothing set before Opus reads the words)
    await _work(world)
    (turn,) = world.turns
    assert turn["unsaid"] and "in force now" in world.tool[0]["says"] and "make no plan" not in world.tool[0]["says"]
    # the card is up as the reply is: the plan, its Proceed, in that same turn
    card = _card(world)
    assert card is not None and card["kind"] == "plan" and card["button"] == "Proceed" and card["can_approve"]
    assert any(PLAN in v for _k, v in card["rows"])
    got = await _poll(world, key)
    assert got["status"] == "done" and PLAN in got["reply"] and "next" not in got["reply"]
    assert EC.slot(str(world.sid), key)["proceed"] is True
    # the API applies the route to the user's message, and no turn nobody typed follows: one reply, one card
    assert EC.early_route(world.row) == EC.EARLY_FEA and RS.pending(str(world.sid)) is None
    assert PR.analysis(PR.read(str(world.sid))) == "fea"
    assert world.queued == [] and _opus_said(world) == [got["reply"]]


# ------------------------------------------------------------ (b) the part still being read: one reply, then one more
@pytest.mark.parametrize("polled_first", [True, False], ids=["polled-before-the-read-ends", "read-ends-first"])
async def test_the_purpose_on_a_part_still_read_says_so_then_exactly_one_continuation_brings_the_card(world,
                                                                                                     polled_first):
    world.reading = "running"
    key = await _say(world, PURPOSE)
    await _work(world)
    assert _card(world) is None                                   # (the plan needs the part's own faces)
    if polled_first:
        got = await _poll(world, key)
        assert got["status"] == "done" and got["reply"] == STILL_READING
        assert world.queued == []                                 # (no turn follows the route: the reading's does)
    # the reading ends: ONE continuation, nobody typed it, with the plan and the card
    world.reading = "done"
    assert EC.wake_reading(str(world.sid), "done") is True
    assert EC.wake_reading(str(world.sid), "done") is False       # (once)
    (cont,) = world.queued
    assert CX.unasked(str(world.sid), cont["key"])["kind"] == EC.PART_READ_KIND
    await _work(world)
    if not polled_first:
        got = await _poll(world, key)
        assert got["status"] == "done" and got["reply"] == STILL_READING
    last = world.turns[-1]
    assert not last["unsaid"] and last["purpose"] == "fea" and not any(ASKS_PURPOSE in t for t in _opus_said(world))
    card = _card(world)
    assert card is not None and card["kind"] == "plan" and card["can_approve"]
    await chat.get_chat_history(world.sid, owner_id="alice", organization_id="")
    said = _opus_said(world)
    assert said == [STILL_READING, "Your part's read. " + PLAN]   # (one reply, then exactly one continuation)
    assert world.queued == [] and len(world.turns) == 2


# ------------------------------------------------------- (c) a second message queued behind the one that set the route
@pytest.mark.parametrize("applied_between", [False, True], ids=["not-applied-yet", "applied-in-between"])
async def test_a_message_queued_behind_the_purpose_starts_on_its_route_and_is_never_asked_it(world, applied_between):
    first = await _say(world, PURPOSE)
    second = await _say(world, "It's aluminium, by the way.")
    assert [q["key"] for q in world.queued] == [first, second]
    assert EC.purpose_unsaid(str(world.sid))                      # (both were queued before any route was set)
    await _work(world, 1)
    if applied_between:
        await _poll(world, first)                                 # (the API applies the route before turn 2 starts)
        assert EC.early_route(world.row) == EC.EARLY_FEA and RS.pending(str(world.sid)) is None
    await _work(world)
    one, two = world.turns
    assert one["unsaid"] and not two["unsaid"]                    # (turn 2 is never told the purpose is not set)
    assert any("an FEA solid" in t for t in two["told"]) and two["purpose"] == "fea"
    got2 = await _poll(world, second)
    assert got2["status"] == "done" and ASKS_PURPOSE not in got2["reply"]
    got1 = await _poll(world, first)
    assert PLAN in got1["reply"]
    assert EC.early_route(world.row) == EC.EARLY_FEA and world.queued == []
    assert not any(ASKS_PURPOSE in t for t in _opus_said(world))
    assert _card(world)["kind"] == "plan"


# ------------------------------------------------- (d) Proceed pressed before any page collected the reply
async def test_proceed_pressed_before_the_reply_is_collected_keeps_the_route_opus_set(world, monkeypatch):
    from meshpipeline.application import card_press as CP
    await _say(world, PURPOSE)
    await _work(world)
    card = _card(world)
    assert card["can_approve"] and RS.pending(str(world.sid)) is not None      # (the card is up, nobody polled)
    seen = []

    async def start(ask, session, row):
        seen.append(EC.early_route(session))
        return {"job_id": "j1"}
    monkeypatch.setitem(CP._STARTS, "plan", start)
    monkeypatch.setattr(CP, "missing", AsyncMock(return_value=""))
    got = await CP.press(world.sid, "alice", card["id"], card["revision"], session_repo=world.repo,
                         db_factory=chat.get_db)
    assert got.ok and seen == [EC.EARLY_FEA]
