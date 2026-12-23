# Responsibility: Verify the chat flows like any LLM chat on the server (DESIGN 20 Dec, "one turn per message, in
#   order"): every message on Opus's part is queued at once and answered in its own turn, in order, none dropped;
#   nothing is held and no "Finishing my answer" line exists; the worker's first act is the thinking push; a failed
#   model call is asked once more (retrying), then one plain line; Stop keeps what was written; the part's reading
#   basics start a turn only when the last answered turn began before them - exactly one, once; what is measured after
#   them is held against the card that waits, quietly, and never holds its Proceed - and the server never sends a
#   message nobody typed otherwise.
# Boundaries: the real engineer_chat queue, slots, worker step (run_talk), collect and wake_reading; the model turn
#   (_talk), the record, the database and the object store are stood in for (in memory). No network, no model.
from __future__ import annotations

import asyncio
import inspect
import json
import re
import uuid
from pathlib import Path

import pytest

SID = str(uuid.UUID("cafe0000-1111-4111-8111-000000000020"))


class _Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def get_bytes(self, *, object_key):
        from meshpipeline.contracts.object_storage import ObjectNotFound
        if object_key not in self.objects:
            raise ObjectNotFound(object_key)
        return self.objects[object_key]

    def exists(self, *, object_key):
        return object_key in self.objects

    def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
        self.objects[object_key] = Path(local_path).read_bytes()

    def create_object_if_absent(self, *, local_path, object_key, content_type=None):
        if object_key in self.objects:
            return False
        self.objects[object_key] = Path(local_path).read_bytes()
        return True

    def delete_object(self, *, object_key):
        self.objects.pop(object_key, None)


class World:
    """One Opus part: the queue (enqueue_engineer_talk) and the worker that drains it in order (talk_order), a scripted
    model turn, the part's reading state, the pushes and the conversation's kept replies."""

    def __init__(self, monkeypatch, tmp_path):
        import meshpipeline.settings.runtime as rtcfg
        from meshpipeline.application import card_press as CP
        from meshpipeline.application import card_rule as CR
        from meshpipeline.application import chat_extras as CX
        from meshpipeline.application import engineer_chat as EC
        from meshpipeline.application import geometry_check as GC
        from meshpipeline.contracts import chat_push
        from meshpipeline.engineer import record as REC
        self.EC, self.CX = EC, CX
        self.store = _Store()
        monkeypatch.setattr("meshpipeline.contracts.object_storage.get_object_store", lambda: self.store)
        monkeypatch.setattr(rtcfg, "JOBS_DIR", str(tmp_path / "jobs"))
        monkeypatch.setattr(REC, "restore", lambda sid, here: None)
        monkeypatch.setattr(REC, "save", lambda here, sid: None)
        monkeypatch.setattr(GC, "walls_missing", lambda sid: False)
        self.queue: list[dict] = []
        monkeypatch.setattr("meshpipeline.contracts.geometry_check.enqueue_engineer_talk",
                            lambda **k: self.queue.append(k) or True)
        for name, value in (("purpose_of", lambda s: "fea"), ("flow_of", lambda s: {}), ("_named_of", lambda s: []),
                            ("turn_route", lambda s: None)):
            monkeypatch.setattr(EC, name, value)
        # the part's upload, before the plan step, nothing set yet: the real engineer_chat.owns says Opus's part
        # (early_route EARLY_UNSAID - Opus reads the words and sets the route)
        from tests.unit.agents.intake import kept_part
        self.session = kept_part.opus_session(sid=SID)
        assert EC.owns(self.session) and EC.early_route(self.session) == EC.EARLY_UNSAID
        monkeypatch.setattr(EC, "_load_row", lambda sid: (self.session, False))
        #: the part's reading: "running" while it is read, "basics" once those are, then "done" (or "failed")
        self.reading, self.basics = "running", False
        monkeypatch.setattr(CP, "_reading_marker", lambda sid: {
            "state": {"running": "reading", "basics": "reading"}.get(self.reading, self.reading), "since": 1.0,
            **({"basics": True} if self.basics or self.reading == "basics" else {})})
        self.card_pushes: list[str] = []
        monkeypatch.setattr(CR, "push_changed", lambda sid: self.card_pushes.append(sid))
        self.pushed: list[dict] = []
        monkeypatch.setattr(chat_push, "_publish", lambda sid, body: self.pushed.append(json.loads(body)))
        #: the scripted model: text -> what the turn does (a callable(k) returning the 4-tuple)
        self.answers: dict[str, object] = {}
        self.ran: list[str] = []
        self.kept: list[tuple] = []

        async def talk(here, **k):
            # (the push the worker made before the turn, then the turn: it reads the part as it stands now)
            k["seen"].update(unread=self.reading == "running", waiting=self.reading == "basics")
            self.ran.append(k["text"])
            got = self.answers.get(k["text"])
            if callable(got):
                return got(k)
            return (got or f"Answer to: {k['text']}"), "", None, False
        monkeypatch.setattr(EC, "_talk", talk)

        async def keep(sid, reply, *, key, by, session_repo, db_factory, extra=None):
            if any(k == key for k, *_ in self.kept):
                return False
            self.kept.append((key, reply, dict(extra or {})))
            return True
        monkeypatch.setattr("meshpipeline.agents.intake.message.keep_reply_once", keep)

    def say(self, text: str) -> str:
        return self.EC.ask(self.session, owner_id="alice", text=text)

    def work(self, n: int | None = None) -> None:
        """The worker takes the queued turns, oldest first (n of them, or all - and any they queue)."""
        done = 0
        while self.queue and (n is None or done < n):
            kw = self.queue.pop(0)
            self.EC.run_talk(**kw)
            done += 1

    def collect(self, key: str) -> dict:
        return asyncio.run(self.EC.collect(SID, key, session_repo=None, db_factory=None))

    def unasked(self) -> list[dict]:
        return [k for k in self.queue if self.CX.unasked(SID, k["key"]) is not None]

    def first_push(self, key: str) -> dict:
        return next(p for p in self.pushed if p.get("key") == key)


@pytest.fixture
def world(monkeypatch, tmp_path):
    from meshpipeline.application import chat_extras
    w = World(monkeypatch, tmp_path)
    yield w
    chat_extras._turns.clear()


# --------------------------------------------------------------------------------- one turn per message, in order
def test_two_quick_messages_are_both_queued_at_once_and_answered_in_order(world):
    world.reading = "done"
    k1, k2 = world.say("FEA, static stress"), world.say("and figure out a good mesh")
    assert k1 and k2 and k1 != k2 and [q["key"] for q in world.queue] == [k1, k2]     # both asked at once
    assert world.collect(k1) == {"status": "queued"} and world.collect(k2) == {"status": "queued"}
    assert world.EC.owed(SID)["key"] == k2 and world.EC.busy(SID)
    world.work()
    assert world.ran == ["FEA, static stress", "and figure out a good mesh"]
    order = [(p["key"], p["status"]) for p in world.pushed if "doing" not in p]
    assert order == [(k1, "thinking"), (k1, "done"), (k2, "thinking"), (k2, "done")]
    a1, a2 = world.collect(k1), world.collect(k2)          # neither is dropped, whichever the page reads first
    assert (a1["status"], a1["reply"]) == ("done", "Answer to: FEA, static stress")
    assert (a2["status"], a2["reply"]) == ("done", "Answer to: and figure out a good mesh")
    assert [k for k, *_ in world.kept] == [k1, k2] and not world.EC.busy(SID)


def test_an_older_turns_plan_reaches_the_latest_view(world):
    world.reading = "done"
    world.answers["plan it"] = lambda k: ("Here is the plan.", "2 mm tets", None, True)
    k1, k2 = world.say("plan it"), world.say("thanks")
    world.work(1)
    now = world.EC.owed(SID)
    assert now["key"] == k2 and now["status"] == "queued" and now["plan"] == "2 mm tets"
    assert world.EC.card_state(SID) == world.EC.UP and world.EC.owed(SID)["plan"] == "2 mm tets"
    world.work()
    assert world.EC.owed(SID)["plan"] == "2 mm tets" and world.collect(k1)["reply"] == "Here is the plan."


def test_nothing_is_held_and_no_finishing_my_answer_line_exists(world):
    from meshpipeline.api.v1 import chat
    from meshpipeline.application import engineer_chat as EC
    for gone in ("hold", "waiting", "waiting_ready", "take_waiting", "waited_for_answer", "drop_waiting",
                 "WAITING_WORDS", "HANDED_S", "answering", "_went_on", "CONFIRM_WAIT_S", "OPUS_DOWN"):
        assert not hasattr(EC, gone), gone
    for gone in ("_send_waiting", "_next_reply", "_go_on_by_itself"):
        assert not hasattr(chat, gone), gone
    from meshpipeline.agents.intake import message as msg
    assert not hasattr(msg, "take_waiting_message")
    root = Path(__file__).resolve().parents[3]
    for folder, glob in ((root / "src" / "meshpipeline", "*.py"), (root / "apps" / "console" / "public", "*.js")):
        for f in folder.rglob(glob):
            text = f.read_text(encoding="utf-8", errors="ignore")
            assert "Finishing my answer" not in text and "Reading your message…" not in text, f
    assert "next_reply" not in inspect.getsource(chat.engineer_reply)


# ------------------------------------------------------------------------------------------------ the pushes
def test_the_workers_first_act_is_the_thinking_push(world, monkeypatch):
    world.reading = "done"
    key = world.say("hello")
    from meshpipeline.engineer import record as REC
    seen = []
    monkeypatch.setattr(REC, "restore", lambda sid, here: seen.append(list(world.pushed)))
    world.work()
    assert seen[0] == [{"key": key, "status": "thinking"}]          # before the record is even brought back
    assert world.pushed[0] == {"key": key, "status": "thinking"}


def test_a_turn_nobody_typed_says_so_on_its_first_push_and_the_socket_forwards_it(world):
    from meshpipeline.contracts import chat_push
    world.reading = "done"
    key = world.EC.ask(world.session, owner_id="alice", text=world.EC.PART_READ_TEXT, kind=world.EC.PART_READ_KIND)
    world.work()
    assert world.first_push(key) == {"key": key, "status": "thinking", "unasked": True}
    assert {"unasked", "doing", "key", "status"} <= chat_push.FIELDS
    assert chat_push.RETRYING == "retrying" and chat_push.STOPPED == "stopped"


# ---------------------------------------------------------------------------------------------- retry, then a line
def test_a_failed_model_call_is_asked_once_more_by_itself(world):
    world.reading = "done"
    calls = []

    def flaky(k):
        calls.append(1)
        if len(calls) == 1:
            k["seen"]["stopped_by"] = world.EC.MODEL_DOWN
            return "", "", None, False
        return "Here it is.", "", None, False
    world.answers["hi"] = flaky
    key = world.say("hi")
    world.work()
    assert len(calls) == 2
    retry = [p for p in world.pushed if p["status"] == "retrying"]
    assert retry == [{"key": key, "status": "retrying", "doing": "Opus couldn't answer, trying again…"}]
    assert world.collect(key)["reply"] == "Here it is."


def test_a_turn_that_fails_twice_is_one_plain_line(world):
    world.reading = "done"

    def down(k):
        raise RuntimeError("provider down")
    world.answers["hi"] = down
    key = world.say("hi")
    world.work()
    assert world.ran == ["hi", "hi"]                               # once more, and only once
    assert [p["status"] for p in world.pushed if p.get("key") == key and "doing" not in p][-1] == "failed"
    got = world.collect(key)
    assert got["status"] == "failed" and got["reply"] == world.EC.NO_PLAN_YET and "\n" not in got["reply"]


# ---------------------------------------------------------------------------------------------------- stop
def test_stop_keeps_what_was_written_and_the_next_message_runs(world):
    world.reading = "done"

    def stopped(k):
        assert world.CX.request_stop(SID) is True                  # (the page's Stop while it writes)
        assert world.CX.stop_asked(SID) is True                    # (the session's between_calls hook)
        k["seen"]["stopped_by"] = "stop"
        return "Static stress, got it. I'd start", "", None, False
    world.answers["long one"] = stopped
    k1, k2 = world.say("long one"), world.say("next")
    world.work()
    assert world.ran == ["long one", "next"]
    assert {"key": k1, "status": "stopped"} in world.pushed
    got = world.collect(k1)
    assert got["status"] == "stopped" and got["stopped"] is True and got["reply"] == "Static stress, got it. I'd start"
    assert world.kept[0] == (k1, "Static stress, got it. I'd start", {"stopped": True})
    assert world.collect(k2)["reply"] == "Answer to: next"
    assert world.CX.request_stop(SID) is False                     # nothing running now


def test_a_stopped_turns_reply_drops_the_sessions_stopped_word(tmp_path):
    from meshpipeline.application import engineer_chat as EC
    src = inspect.getsource(EC._talk)
    assert 'seen["stopped_by"] == "stop"' in src and "STOPPED_WORD" in src and "_live" in src
    # (what it reads off the watcher is something the watcher has: the reply as far as it was written)
    from meshpipeline.engineer.live import LiveReply
    live = LiveReply(lambda p: None, lambda: [])
    live.tool_input("reply", {"message": "Static stress, got it."})
    read = set(re.findall(r'getattr\(live, "(\w+)"', src)) | set(re.findall(r"\blive\.(\w+)", src))
    assert read and all(getattr(live, name, None) == "Static stress, got it." for name in read), read


# --------------------------------------------------------------------------------------------- the part's reading
def test_reading_end_with_nothing_answered_unread_starts_no_turn(world):
    world.reading = "done"
    k1 = world.say("hello")
    world.work()
    assert world.EC.wake_reading(SID, "done") is False
    assert world.queue == [] and world.card_pushes                 # the card is read again, silently
    assert json.loads(world.store.objects[next(k for k in world.store.objects if k.endswith("wake.json"))])["key"] \
        is None
    assert world.collect(k1)["status"] == "done"


def test_reading_end_with_no_message_at_all_starts_no_turn(world):
    assert world.EC.wake_reading(SID, "done") is False and world.queue == [] and world.card_pushes


def test_a_message_answered_while_unread_gets_exactly_one_continuation(world):
    k1 = world.say("FEA, static stress")
    world.work()                                                  # answered while the part is still read
    assert world.EC.slot(SID, k1)["answered_unread"] is True and world.queue == []
    world.reading = "done"
    assert world.EC.wake_reading(SID, "done") is True
    [cont] = world.unasked()
    assert cont["text"] == world.EC.PART_READ_TEXT and world.CX.unasked(SID, cont["key"])["kind"] == "part read"
    world.work()
    assert world.first_push(cont["key"]) == {"key": cont["key"], "status": "thinking", "unasked": True}
    assert world.EC.wake_reading(SID, "done") is False and world.queue == []        # once
    assert world.ran == ["FEA, static stress", world.EC.PART_READ_TEXT]


def test_reading_end_while_a_queued_turn_is_still_unread_waits_for_it_then_one_continuation(world):
    k1, k2 = world.say("FEA, static stress"), world.say("and a good mesh")
    world.work(1)                                                 # k1 answered unread; k2 queued
    assert world.queue and world.queue[0]["key"] == k2
    # k2 begins while the part is still unread; the reading ends while it runs
    k2_kw = world.queue.pop(0)

    def ends_during(k):
        world.reading = "done"
        assert world.EC.wake_reading(SID, "done") is False        # a turn is going: no turn now
        return "Got it, still reading.", "", None, False
    world.answers["and a good mesh"] = ends_during
    world.EC.run_talk(**k2_kw)
    conts = world.unasked()
    assert len(conts) == 1 and conts[0]["text"] == world.EC.PART_READ_TEXT          # at its end: exactly one
    world.work()
    assert world.EC.wake_reading(SID, "done") is False and world.queue == []
    assert world.ran.count(world.EC.PART_READ_TEXT) == 1


def test_a_queued_turn_that_starts_once_the_part_is_read_answers_it_and_no_continuation_follows(world):
    k1, k2 = world.say("FEA, static stress"), world.say("and a good mesh")

    def ends_during(k):
        world.reading = "done"
        assert world.EC.wake_reading(SID, "done") is False        # k1 is running, k2 queued: no turn
        return "Static stress, got it. Still reading the part.", "", None, False
    world.answers["FEA, static stress"] = ends_during
    world.work(1)
    assert [q["key"] for q in world.queue] == [k2]                # (k1's end: k2 queued - nothing started)
    world.work()                                                  # k2 reads the part: its answer has the plan
    assert world.queue == [] and world.ran == ["FEA, static stress", "and a good mesh"]
    assert not world.EC.slot(SID, k2).get("answered_unread")


def test_a_failed_reading_is_told_in_the_one_continuation(world):
    world.say("FEA please")
    world.work()
    world.reading = "failed"
    assert world.EC.wake_reading(SID, "failed") is True
    assert world.unasked()[0]["text"] == world.EC.PART_NOT_READ_TEXT


def _card_in_front(world, monkeypatch, state="waiting"):
    from meshpipeline.application import card_rule as CR
    monkeypatch.setattr(CR, "front", lambda sid: {"id": "c1", "kind": "plan", "state": state, "revision": 1, "at": 1.0})


def _wake_key(world) -> str | None:
    return json.loads(world.store.objects[next(k for k in world.store.objects if k.endswith("wake.json"))])["key"]


def _on_the_basics(world, monkeypatch) -> str:
    """A purpose said before anything was read, then the basics: Opus's plan is up. The key of that turn."""
    world.say("FEA, static stress")
    world.work()
    world.reading, world.basics = "basics", True
    assert world.EC.wake_reading(SID, "basics") is True
    assert world.EC.wake_reading(SID, "basics") is False                             # once
    (plan,) = world.unasked()
    assert plan["text"] == world.EC.PART_READ_TEXT and _wake_key(world) == plan["key"]    # (the page follows it)
    world.work()
    _card_in_front(world, monkeypatch)
    return plan["key"]


def test_the_basics_bring_the_plan_and_the_rest_is_held_against_its_card_quietly(world, monkeypatch):
    from meshpipeline.application import card_press as CP
    plan = _on_the_basics(world, monkeypatch)
    world.reading = "done"
    world.answers[world.EC.FACTS_TEXT] = lambda k: k["seen"].update(nothing_to_say=True) or ("", "", None, True)
    before = len(world.pushed)
    assert world.EC.wake_reading(SID, "done") is True
    (facts,) = world.unasked()
    assert facts["text"] == world.EC.FACTS_TEXT and world.CX.unasked(SID, facts["key"])["kind"] == world.EC.FACTS_KIND
    # the card stays open to its Proceed meanwhile, and the page is not told of a turn that may say nothing
    assert not world.EC.checking(SID) and CP._unread(SID, {"at": 1.0}) == "" and _wake_key(world) == plan
    world.work()
    assert world.ran[-1] == world.EC.FACTS_TEXT and world.pushed[before:] == [] and world.CX.unasked_done(SID) == [
        r for r in world.CX.unasked_done(SID) if r["key"] == plan]
    assert world.EC.wake_reading(SID, "done") is False and world.queue == []


def test_what_no_longer_holds_is_said(world, monkeypatch):
    _on_the_basics(world, monkeypatch)
    world.reading = "done"
    says = "The wall is 0.4 mm there, so I set 0.2 mm elements on it."
    world.answers[world.EC.FACTS_TEXT] = says
    world.EC.wake_reading(SID, "done")
    (facts,) = world.unasked()
    world.work()
    assert {"key": facts["key"], "status": "done"}.items() <= world.pushed[-1].items()
    assert says in [r["reply"] for r in world.CX.unasked_done(SID)]


def test_a_card_that_was_started_or_never_came_gets_no_such_turn(world, monkeypatch):
    _on_the_basics(world, monkeypatch)
    world.reading = "done"
    for state in ("starting", "approved", "withdrawn"):
        _card_in_front(world, monkeypatch, state)
        assert world.EC.wake_reading(SID, "done") is False and world.queue == [], state
    from meshpipeline.application import card_rule as CR
    monkeypatch.setattr(CR, "front", lambda sid: None)
    assert world.EC.wake_reading(SID, "done") is False and world.queue == []


def test_proceed_pressed_while_opus_holds_it_against_the_facts_leaves_nothing_said(world, monkeypatch):
    """The run has the card as it was pressed and the facts themselves: a change that was not carried out is not told."""
    plan = _on_the_basics(world, monkeypatch)
    world.reading = "done"
    world.answers[world.EC.FACTS_TEXT] = lambda k: k["seen"].update(run_began=True) or ("I set 0.2 mm.", "", None, True)
    world.EC.wake_reading(SID, "done")
    world.work()
    assert [r["key"] for r in world.CX.unasked_done(SID)] == [plan]


def test_the_rest_measured_during_a_turn_is_held_against_the_card_at_its_end(world, monkeypatch):
    _on_the_basics(world, monkeypatch)

    def ends_during(k):
        world.reading = "done"
        assert world.EC.wake_reading(SID, "done") is False
        return "2 mm it is.", "", None, True
    world.answers["make it 2 mm"] = ends_during
    world.say("make it 2 mm")
    world.work(1)
    assert [q["text"] for q in world.unasked()] == [world.EC.FACTS_TEXT]


def test_a_card_is_held_against_the_facts_after_a_reply_the_user_stopped_too(world, monkeypatch):
    _on_the_basics(world, monkeypatch)
    world.answers["hm"] = lambda k: k["seen"].update(stopped_by="stop") or ("I w", "", None, True)
    world.say("hm")
    world.work()
    world.reading = "done"
    assert world.EC.wake_reading(SID, "done") is True and world.unasked()[0]["text"] == world.EC.FACTS_TEXT


def test_a_reading_that_fails_after_its_basics_is_a_part_that_is_read(world):
    world.say("FEA please")
    world.work()
    world.reading, world.basics = "failed", True
    assert world.EC.wake_reading(SID, "failed") is True
    assert world.unasked()[0]["text"] == world.EC.PART_READ_TEXT


def test_the_continuation_words_never_speak_of_messages_the_user_cannot_see(world):
    from meshpipeline.application import engineer_chat as EC
    for text in (EC.PART_READ_TEXT, EC.PART_NOT_READ_TEXT, EC.FACTS_TEXT):
        assert "never mention this note" in text.lower() and "I'll read this" not in text
    assert "answers anything the user said meanwhile" in EC.PART_READ_TEXT and "ONE message" in EC.PART_READ_TEXT


# --------------------------------------------------------------------------------- no turn nobody typed otherwise
def test_no_auto_confirm_and_no_turn_nobody_typed_otherwise(world):
    from meshpipeline.api.v1 import chat
    from meshpipeline.application import engineer_chat as EC
    assert "confirm_if_free" not in inspect.getsource(EC) and "CONTINUE_TEXT" not in inspect.getsource(chat._chat_turn)
    world.reading = "done"
    k = world.say("hello")
    world.work()
    assert world.EC.wake_reading(SID, "done") is False
    assert world.queue == [] and world.unasked() == [] and world.ran == ["hello"]
    assert world.collect(k)["status"] == "done"
