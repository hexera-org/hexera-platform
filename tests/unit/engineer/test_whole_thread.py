# Responsibility: EVERY WAY A CONVERSATION WITH OPUS IS TAKEN UP SENDS IT WHOLE (dev box, 22 Dec: Proceed pressed while a call of
#   Opus's was still out, and the service refused the run four times): Proceed, a message sent during a run, a run another
#   worker goes on with, a change, a study's worker, a message after a stopped turn. And a request that is refused because of
#   what we wrote is never sent again as it was, nor told as the service's refusal.
# Boundaries: recorded replies, a real gmsh reading of a synthetic part, an object store in memory. The check is the service's
#   own rule, read off the request the real protocol builds. No model, no network.
# Collaborates with: engineer/whole_thread.py, engineer/session.py, engineer/reach.py, adapters/model_inference/protocols.
from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("gmsh")

from tests.unit.engineer import recorded as R  # noqa: E402
from tests.unit.engineer.test_engineer_review_3 import _note  # noqa: E402
from tests.unit.engineer.test_opus_has_everything import ASKED, SID, Part, _size, _worker  # noqa: E402
from tests.unit.engineer.test_run_ends import FIRST, FOR_EVER, Away, failed, world  # noqa: E402, F401

from meshpipeline.adapters.model_inference.protocols.anthropic_request import build_messages  # noqa: E402
from meshpipeline.contracts import user_notes as UN  # noqa: E402
from meshpipeline.contracts.model_inference import is_effort_mark  # noqa: E402
from meshpipeline.contracts.model_routing import FailureCategory  # noqa: E402
from meshpipeline.engineer import record as REC  # noqa: E402
from meshpipeline.engineer import session as S  # noqa: E402
from meshpipeline.engineer import whole_thread as WT  # noqa: E402
from meshpipeline.engines import fea_engineer as FE  # noqa: E402


def refusal(messages) -> str:
    """Why the service refuses this conversation ("" when it takes it): every tool_use of a reply has its tool_result at the
    front of the very next message, and no tool_result stands anywhere else."""
    _system, sent = build_messages(messages, per_message_effort=True)
    owed: list[str] = []
    for i, m in enumerate(sent):
        blocks = m["content"]
        first = [b["tool_use_id"] for b in blocks[:len(owed)] if b.get("type") == "tool_result"]
        if sorted(first) != sorted(owed):
            return f"messages.{i}: tool_use ids without tool_result blocks immediately after: {owed}"
        if any(b.get("type") == "tool_result" for b in blocks[len(owed):]):
            return f"messages.{i}: a tool_result with no tool_use before it"
        owed = [b["id"] for b in blocks if b.get("type") == "tool_use"]
    return f"the last tool_use ids have no tool_result: {owed}" if owed else ""


def _read(part) -> dict:
    here = part.tmp / "as_stored"
    assert REC.restore(SID, here)
    return json.loads((here / "session.json").read_text(encoding="utf-8"))


def _cut(part) -> list[dict]:
    """The stored conversation as it stands while Opus's last call is still out."""
    s = _read(part)
    last = max(i for i, m in enumerate(s["messages"]) if m.get("role") == "assistant")
    s["messages"] = s["messages"][:last + 1]
    here = part.tmp / "as_stored"
    (here / "session.json").write_text(json.dumps(s), encoding="utf-8")
    assert REC.save(here, SID)
    assert refusal(s["messages"])
    return [m for m in s["messages"] if not is_effort_mark(m)]


def _talked(tmp_path, monkeypatch) -> tuple[Part, list[dict]]:
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()
    return part, _cut(part)


def _told(sent, before) -> str:
    """What the open call was told, with every earlier message as it was."""
    assert refusal(sent) == ""
    assert sent[1:len(before)] == before[1:]            # (the first is the instructions, the same text every turn)
    assert sent[len(before)]["role"] == "tool"
    return json.loads(sent[len(before)]["content"])["not_finished"]


def _change(words: str) -> dict:
    first = {"text": ASKED, "source": "chat", "turn": 1}
    return {"user_notes": [first, UN.make(words, source=UN.SOURCE_CONSOLE, change_of="jobA")]}


# --------------------------------------------------------------------------------------------------------- the ways in
def test_proceed(tmp_path, monkeypatch):
    part, before = _talked(tmp_path, monkeypatch)
    sent, text = part.build()
    assert "the run began" in _told(sent, before) and "The user pressed Proceed" in text
    assert refusal(json.loads((part.ws / FE.ENGINEER_DIR / "session.json").read_text(encoding="utf-8"))["messages"]) == ""


def test_a_message_sent_during_the_run_before(tmp_path, monkeypatch):
    part, before = _talked(tmp_path, monkeypatch)
    assert REC.add_midrun(tmp_path / "as_stored", SID, _note("finer at the hole", "m1"), store=part.store)
    assert REC.claim_midrun(SID, "m1", "jobA", delivered=False, store=part.store)
    sent, text = part.build(state=_change("finer at the hole"))
    assert _told(sent, before) and "finer at the hole" in text


def test_a_change(tmp_path, monkeypatch):
    part, before = _talked(tmp_path, monkeypatch)
    sent, text = part.build(state=_change("finer at the hole"))
    assert _told(sent, before) and "finer at the hole" in text


def test_a_run_another_worker_goes_on_with(tmp_path, monkeypatch):
    part, before = _talked(tmp_path, monkeypatch)

    def left(ws):
        assert REC.restore(SID, ws / FE.ENGINEER_DIR)
    sent, _text = part.build(before=left)
    assert "or began again" in _told(sent, before)


def test_a_study_s_worker(tmp_path, monkeypatch):
    part, _before = _talked(tmp_path, monkeypatch)
    sent, text = _worker(part, monkeypatch, tmp_path, {}, {"intent": "3 mm everywhere"})
    assert refusal(sent) == "" and ASKED in text


def test_the_next_message_after_a_turn_that_was_stopped_in_a_call(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    real = S.EngineerSession._call

    async def stopped(self, name, args, out):
        raise asyncio.CancelledError
    monkeypatch.setattr(S.EngineerSession, "_call", stopped)
    with pytest.raises(asyncio.CancelledError):
        part.talk("Finer at the hole.")
    monkeypatch.setattr(S.EngineerSession, "_call", real)
    left = part.tmp / f"talk{part.n}"
    assert refusal(json.loads((left / "session.json").read_text(encoding="utf-8"))["messages"])
    assert REC.save(left, SID)
    eng = part.talk("Are you there?")
    sent = eng.requests[0][0]
    assert refusal(sent) == "" and "this turn began" in json.dumps(sent) and "Finer at the hole." in json.dumps(sent)


# ------------------------------------------------------------------------------------------------- putting it in order
def _asks(*ids):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": i, "type": "function", "function": {
        "name": "look", "arguments": "{}"}} for i in ids]}


def _answer(i, text="{}"):
    return {"role": "tool", "tool_call_id": i, "name": "look", "content": text}


def test_a_whole_conversation_is_the_very_same_list():
    thread = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}, _asks("a", "b"), _answer("b"), _answer("a"),
              {"role": "user", "content": "v"}, _asks("a"), _answer("a")]
    got, made = WT.whole(thread, "x")
    assert got is thread and made == 0


def test_a_late_answer_goes_to_its_call_and_one_with_no_call_is_left_out():
    u, v = {"role": "user", "content": "u"}, {"role": "user", "content": "v"}
    thread = [u, _asks("a", "b"), _answer("a", "1"), v, _answer("b", "late"), _answer("z"), _asks("a"), u, _asks("a"), _answer("a", "2")]
    got, made = WT.whole(thread, "cut")
    assert made == 1 and refusal(got) == ""
    assert got == [u, _asks("a", "b"), _answer("a", "1"), _answer("b", "late"), v, _asks("a"), _answer("a", "cut"), u, _asks("a"),
                   _answer("a", "2")]
    assert WT.whole(got, "cut")[0] is got


# -------------------------------------------------------------------------------------- a request that was wrong, refused
def test_a_wrong_request_is_not_sent_again_as_it_was_and_is_told_as_our_fault(world):  # noqa: F811
    sent = []

    class Refused(Away):
        async def __call__(self, messages, tools, effort=""):
            got = await super().__call__(messages, tools, effort)
            if not got.ok:
                sent.append(json.dumps(messages, default=str))
            return got
    s = world(Refused(R.Recorded([R.reply(*FIRST)]), world.clock, after=1, seconds=FOR_EVER, why=FailureCategory.INVALID_REQUEST))
    out = asyncio.run(s.turn("blocks about 6 mm"))
    assert sent and len(sent) == len(set(sent))
    assert out.delivered == "b1" and s.t["stopped_by"] == S.OUR_REQUEST
    said = " ".join(out.messages)
    assert "a fault in our own code" in said and "the service did not" not in said


def test_a_conversation_the_service_refuses_goes_on_with_the_chat_as_text(tmp_path, monkeypatch):
    """Whatever is wrong in the turns before, the run goes on: they are told as the chat's words in place of the thread."""
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()
    s = _read(part)
    s["messages"].append({"role": "user", "content": "ODD"})
    (tmp_path / "as_stored" / "session.json").write_text(json.dumps(s), encoding="utf-8")
    assert REC.save(tmp_path / "as_stored", SID)
    monkeypatch.setattr("meshpipeline.engineer.reach.AGAIN_S", (0.0, 0.0, 0.0))
    tried = []

    class Refuses(R.Recorded):
        async def __call__(self, messages, tools, effort=""):
            if "ODD" in json.dumps(messages, default=str):
                tried.append(json.dumps(messages, default=str))
                return failed(FailureCategory.INVALID_REQUEST)
            return await super().__call__(messages, tools, effort)
    monkeypatch.setattr(R, "Recorded", Refuses)
    sent, text = part.build()
    assert tried and len(tried) == len(set(tried))
    assert refusal(sent) == "" and ASKED in json.dumps(sent) and "The user pressed Proceed" in text
    assert [m["role"] for m in sent] == ["system", "user", "user"]
