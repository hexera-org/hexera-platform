# Responsibility: Verify NO MESSAGE OF THE USER'S IS LOST (Areen, 22 Dec): while Opus can't be reached a chat turn waits, the page
#   says so in one line and the answer comes when Opus is back; a turn that broke off keeps its words, the next turn takes them
#   in, and Proceed stays shut until Opus has answered them; a turn ends on silence or Stop, never on a clock; and nothing Opus
#   set is shown before the record that holds it is stored.
# Boundaries: the real queue, slots and worker step (engineer_chat.run_talk). The first half runs the real turn and Opus's real
#   session with recorded model replies on a real part (test_plan_is_the_card's harness); the second plays the turn itself
#   (test_chatflow_turns' World). No network, no model.
# ruff: noqa: F811 - the fixtures are imported from the two harnesses
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.engineer.recorded import reply

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application import card_press as CP
from meshpipeline.application import card_rule as CR
from meshpipeline.application import chat_extras as CX
from meshpipeline.application import engineer_chat as EC
from meshpipeline.contracts import chat_push
from meshpipeline.contracts.model_inference import ModelRoundResult
from meshpipeline.engineer import reach as RC
from meshpipeline.engineer import record as REC

from .test_chatflow_turns import SID as CHAT
from .test_chatflow_turns import world  # noqa: F401
from .test_live_card_rule import live  # noqa: F401
from .test_plan_is_the_card import STRESS, _facts, chat, stress, tube  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

DOWN = ModelRoundResult(failure_marker="the service is down")
#: the queue's side as it is (the card's harness stands in for it)
REAL = {name: getattr(EC, name) for name in ("ask", "owed", "card_state")}


@pytest.fixture
def talk(chat, monkeypatch, tmp_path):
    """The conversation on the real worker step: send(words) queues a message, work() is the worker taking the next one."""
    monkeypatch.setattr(rtcfg, "JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.setattr(RC, "AGAIN_S", (0.0, 0.0, 0.0))
    monkeypatch.setattr("meshpipeline.application.geometry_check.walls_missing", lambda sid: False)
    for name, real in REAL.items():
        monkeypatch.setattr(EC, name, real)
    queue, pushed = [], []
    monkeypatch.setattr("meshpipeline.contracts.geometry_check.enqueue_engineer_talk", lambda **k: queue.append(k) or True)
    monkeypatch.setattr(chat_push, "_publish", lambda sid, body: pushed.append(json.loads(body)))
    chat.check(_facts("external"))

    def send(words):
        chat.row.messages.append({"role": "user", "content": words})
        return EC.ask(chat.row, owner_id="alice", text=words)

    async def work(*rounds):
        chat.model.rounds = list(rounds)
        return await asyncio.to_thread(lambda: EC.run_talk(**queue.pop(0)))
    return SimpleNamespace(send=send, work=work, queue=queue, pushed=pushed, card=chat.card, chat=chat)


def _says(text):
    return reply(("reply", {"message": text}))


def _record(tmp_path):
    here = tmp_path / f"read-{time.time_ns()}"
    here.mkdir()
    assert REC.restore(str(SID), here)
    return json.loads((here / "session.json").read_text(encoding="utf-8"))


async def test_a_message_sent_while_opus_is_away_waits_is_said_so_once_and_is_answered(talk, tmp_path):
    first = talk.send(STRESS)
    await talk.work(*stress())
    assert EC.slot(str(SID), first)["status"] == EC.DONE and (await talk.card())["can_approve"]
    finer, thanks = talk.send("make the holes finer"), talk.send("ok thanks")
    seen = []

    def away(_messages):
        seen.append((EC.slot(str(SID), finer)["status"], EC.doing_now(str(SID), finer), CP._unread(str(SID), {})))
        return DOWN
    await talk.work(*[away] * 6, _says("Which holes do you mean?"))
    # it waited in its place, with one line said once, and Proceed was shut all the while
    assert {s for s, *_ in seen} == {EC.RUNNING} and {m for *_, m in seen} == {CP.OPUS_ANSWERING}
    assert [d for _, d, _ in seen][-1] == EC.OPUS_AWAY
    said = [p["doing"] for p in talk.pushed if p.get("key") == finer and p.get("status") == "retrying"]
    assert said == [EC.OPUS_AWAY, EC.OPUS_BACK]
    assert EC.slot(str(SID), finer)["reply"] == "Which holes do you mean?"
    assert not (await talk.card())["can_approve"]                    # ("ok thanks" is still waiting for its turn)
    await talk.work(_says("You're welcome."))
    assert EC.slot(str(SID), thanks)["status"] == EC.DONE and (await talk.card())["can_approve"]
    assert _record(tmp_path)["said"] == [STRESS, "make the holes finer", "ok thanks"]


async def test_stop_ends_the_wait_for_opus(talk, monkeypatch):
    monkeypatch.setattr(RC, "LOOK_S", 0.05)
    monkeypatch.setattr(RC, "AGAIN_S", (0.0, 30.0))
    key = talk.send(STRESS)
    calls = []

    def away(_messages):
        calls.append(1)
        if len(calls) == 2:
            assert CX.request_stop(str(SID))
        return DOWN
    began = time.time()
    await talk.work(*[away] * 9)
    assert EC.slot(str(SID), key)["status"] == EC.STOPPED and len(calls) == 2 and time.time() - began < 20


async def test_a_request_the_service_refuses_keeps_the_message_for_the_next_turn(talk, tmp_path):
    from meshpipeline.engineer import session as S
    assert EC.REFUSED == S.NOT_TAKEN and EC.OUR_REQUEST == S.OUR_REQUEST
    first = talk.send(STRESS)
    await talk.work(*stress())
    refused = talk.send("make the holes finer")
    await talk.work()                                                # (nothing recorded: refused each time)
    got = EC.slot(str(SID), refused)
    assert got["status"] == "failed" and got["reply"] == EC.NO_ANSWER and "again" not in got["reply"]
    assert _record(tmp_path)["said"] == [STRESS]
    card = await talk.card()
    assert not card["can_approve"] and card["missing"] == CP.OPUS_MISSED
    talk.send("ok thanks")
    await talk.work(_says("Which holes do you mean?"))
    sent = talk.chat.model.last.sent[0]
    assert "make the holes finer\\n\\nok thanks" in sent and "had no answer yet" in sent
    assert _record(tmp_path)["said"] == [STRESS, "make the holes finer\n\nok thanks"]
    assert (await talk.card())["can_approve"] and EC.slot(str(SID), first)["status"] == EC.DONE


async def test_a_run_started_while_opus_still_answers_keeps_its_own_record(talk, tmp_path):
    """Two wrote the record for some seconds: the answer that came late went over what the run had taken up."""
    talk.send(STRESS)
    await talk.work(*stress())
    talk.send("make the holes finer")

    def pressed(_messages):
        row = CR.front(str(SID))
        assert CR.claim(str(SID), row["id"], row["revision"])[0] == CR.OK
        CR.started(str(SID), row["id"], {"job_id": "job-1"})
        return _says("Finer at the holes.")
    await talk.work(pressed)
    assert _record(tmp_path)["said"] == [STRESS]


async def test_the_record_is_stored_before_the_card_and_the_reply_are_shown(talk, monkeypatch):
    """The reply and the card went up first, and a save that failed was dropped: the next turn then knew neither."""
    order, kept = [], REC.save
    fails = [False, False, False]
    key = talk.send(STRESS)

    def save(here, sid):
        if fails:
            order.append("not stored")
            assert CR.front(str(SID)) is None and EC.slot(str(SID), key)["status"] == EC.RUNNING
            return fails.pop()
        order.append("stored")
        return kept(here, sid)
    monkeypatch.setattr(REC, "save", save)
    monkeypatch.setattr(EC.time, "sleep", lambda s: None)
    monkeypatch.setattr(EC.itertools, "repeat", lambda s: iter([0.0] * 5))
    put_up = CR.put_up
    monkeypatch.setattr(CR, "put_up", lambda *a, **k: order.append("card") or put_up(*a, **k))
    settle = EC._settle
    monkeypatch.setattr(EC, "_settle", lambda *a: order.append("reply") or settle(*a))
    await talk.work(*stress())
    assert order[:6] == ["not stored"] * 3 + ["stored", "card", "reply"]
    assert [p["doing"] for p in talk.pushed if p.get("status") == "retrying"] == [EC.SAVING]
    assert (await talk.card())["can_approve"]


async def test_a_record_that_cannot_be_read_is_never_written_over_with_an_empty_one(talk, monkeypatch, tmp_path):
    talk.send(STRESS)
    await talk.work(*stress())
    key = talk.send("make the holes finer")
    read = REC.restore

    def away(sid, here):
        raise REC.RecordUnread("the store did not answer")
    monkeypatch.setattr(REC, "restore", away)
    await talk.work(_says("Which holes do you mean?"))
    monkeypatch.setattr(REC, "restore", read)
    assert EC.slot(str(SID), key)["status"] == "failed" and _record(tmp_path)["said"] == [STRESS]


# ------------------------------------------------------------------------------------------------ the turn played
def test_a_turn_that_broke_off_goes_with_the_next_message_and_is_answered_there(world):
    world.reading = "done"
    given = []

    def breaks(k):
        raise RuntimeError("ours")

    def answers(k):
        given.append(k)
        return "Both done.", "", None, False
    world.answers.update({"make the holes finer": breaks, "ok thanks": answers})
    k1, k2 = world.say("make the holes finer"), world.say("ok thanks")
    world.work(1)
    assert world.EC.missed(CHAT) and [r["key"] for r in world.EC.unanswered(CHAT)] == [k1]
    world.work()
    assert given[0]["before"] == "make the holes finer" and 'had no answer yet: "make the holes finer"' in given[0]["told"]
    assert not world.EC.missed(CHAT) and world.EC.slot(CHAT, k1)["with"] == k2


def test_a_picture_the_turn_breaks_on_never_holds_up_the_messages_after_it(world, monkeypatch):
    world.reading = "done"
    monkeypatch.setattr(EC, "_pictures", lambda sid, rows: list(rows))
    pic = {"id": "a1", "kind": "image", "mime": "image/png", "name": "x.png"}
    seen = []

    def breaks_on_it(k):
        seen.append((k["text"], k["before"], len(k["images"])))
        if k["images"]:
            raise RuntimeError("this picture can't be read")
        return "Answered.", "", None, False
    world.answers.update({"look": breaks_on_it, "and now?": breaks_on_it})
    k1 = EC.ask(world.session, owner_id="alice", text="look", images=[pic])
    world.work()
    world.say("and now?")
    world.work()
    assert seen == [("look", "", 1), ("look", "", 1), ("and now?", "look", 1), ("and now?", "look", 0)]
    assert not world.EC.missed(CHAT) and world.EC.slot(CHAT, k1)["status"] == "failed"


def test_a_turn_opus_ended_without_an_answer_keeps_proceed_shut_and_is_not_said_twice(world, monkeypatch):
    world.reading = "done"
    monkeypatch.setattr(REC, "save", lambda here, sid: True)
    given = []

    def goes_round(k):
        k["seen"]["stopped_by"] = "the engineer stopped using its tools"
        (next((Path(rtcfg.JOBS_DIR) / CHAT).glob("engineer-talk-*")) / "session.json").write_text("{}")
        assert k["stored"]()
        return "I did not get to the holes.", "", None, False

    def answers(k):
        given.append((k["before"], k["told"]))
        return "Done.", "", None, False
    world.answers.update({"finer holes": goes_round, "and?": answers})
    k1 = world.say("finer holes")
    world.work()
    got = world.collect(k1)
    assert got["status"] == "failed" and got["reply"] == "I did not get to the holes." and world.EC.missed(CHAT)
    world.say("and?")
    world.work()
    assert given[0][0] == "" and 'had no answer yet: "finer holes"' in given[0][1] and not world.EC.missed(CHAT)


def test_a_message_a_run_has_is_said_to_be_there(world, monkeypatch, tmp_path):
    world.reading = "done"
    kept = []
    monkeypatch.setattr(REC, "add_midrun", lambda here, sid, note, why: kept.append(note["words"]) or True)
    monkeypatch.setattr(REC, "run_over", lambda sid, job: False)
    monkeypatch.setattr(REC, "building", lambda sid, job: False)

    def breaks(k):
        raise RuntimeError("ours")
    world.answers["finer please"] = breaks
    key = EC.ask(world.session, owner_id="alice", text="finer please", running=True, job_id="j1")
    world.work()
    got = world.EC.slot(CHAT, key)
    assert got["reply"] == EC.RUN_HAS_IT and "again" not in got["reply"] and kept == ["finer please"]
    assert not world.EC.missed(CHAT)


def test_a_turn_has_no_clock_and_ends_only_when_nothing_moves(world, monkeypatch):
    world.reading = "done"
    monkeypatch.setattr(EC, "QUIET_S", 0.4)
    monkeypatch.setattr(EC, "LOOK_S", 0.05)
    ran = []

    async def turn(here, **k):
        ran.append(k["text"])
        if k["text"] == "works":
            for n in range(12):
                await asyncio.sleep(0.1)
                k["on_tool"](f"step {n}")
        elif k["text"] == "waits":
            await k["on_wait"]("", True)
            await asyncio.sleep(1.2)
            await k["on_wait"]("", False)
        elif len(ran) < 4:
            await asyncio.sleep(60)
        return "Answered.", "", None, False
    monkeypatch.setattr(EC, "_talk", turn)
    keys = [world.say(w) for w in ("works", "waits", "hangs")]
    world.work()
    assert ran == ["works", "waits", "hangs", "hangs"]               # (stopped for its silence, then asked again)
    assert [world.EC.slot(CHAT, k)["status"] for k in keys] == [EC.DONE] * 3
    from meshpipeline.engineer.routes.base import STALL_S
    monkeypatch.undo()
    assert EC.QUIET_S == STALL_S


def test_a_queued_message_is_never_late_and_a_begun_one_only_when_its_process_is_gone(world, monkeypatch):
    old = time.time() - 9 * EC.OVERDUE_S
    key = world.say("hi")
    EC._write_slot(CHAT, key, {**EC.slot(CHAT, key), "since": old})
    assert EC.busy(CHAT) and not EC.missed(CHAT)
    EC._write_slot(CHAT, key, {**EC.slot(CHAT, key), "status": EC.RUNNING, "began": old})
    EC._write_doing(CHAT, key, "Looking at the part")
    assert EC.busy(CHAT) and not EC.missed(CHAT)                     # (its process gave a sign of life just now)
    EC._write_json(CHAT, EC.DOING, {"key": key, "doing": "x", "at": old})
    assert not EC.busy(CHAT) and EC.missed(CHAT)
    got = world.collect(key)
    assert got["status"] == "failed" and got["reply"] in (EC.NO_ANSWER, EC.NO_PLAN_YET)


def test_a_message_already_answered_is_not_answered_again(world):
    world.reading = "done"
    key = world.say("hi")
    again = dict(world.queue[0])
    world.work()
    assert EC.run_talk(**again) == {"status": EC.DONE} and world.ran == ["hi"]
    assert EC.slot(CHAT, key)["reply"] == "Answer to: hi"
