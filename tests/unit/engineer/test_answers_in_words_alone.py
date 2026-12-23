# Responsibility: Verify what Opus's answers in words alone come to: in the chat its text goes out as the reply after the reply's own checks, in a long build turn an answer in words counts only in a row, never over the whole turn, and a long chat turn ends by itself only when it goes round.
# Boundaries: the engineer session's own loop with recorded model replies (tests/unit/engineer/recorded.py); no mesher, no store.
from __future__ import annotations

import asyncio
from dataclasses import replace

from tests.unit.engineer.recorded import reply

from meshpipeline.engineer import session as S


def _held(tmp_path, turns: list, call) -> tuple[S.EngineerSession, list[int]]:
    """A session whose loop is the real one, with `turns` as Opus's answers and `call` for its tools."""
    s = S.EngineerSession(tmp_path / "run", purpose="fea", routes={}, engineer=None, checker=None)
    asked: list[int] = []

    async def ask(_tools):
        asked.append(s.t["nudges"])
        return turns[len(asked) - 1]

    async def nothing(*_a, **_k):
        return ""
    for name, fn in {"_ask_engineer": ask, "_call": call, "_take_inbox": nothing, "_ready_taken": nothing, "_flush": nothing,
                     "_part_news": nothing}.items():
        setattr(s, name, fn)
    return s, asked


def test_in_the_chat_plain_text_goes_out_at_once_as_the_reply_after_the_replys_checks(tmp_path):
    words, sent = "A finer mesh at the holes makes the stresses there more exact.", []

    async def call(name, args, _out):
        sent.append((name, args["message"]))
        # (the reply's own checks send the first one back)
        return ({"refused": "the record holds no 12,000"}, [], False) if len(sent) == 1 else ({"said": True}, [], True)
    s, asked = _held(tmp_path, [reply(text="It has 12,000 elements."), reply(text=words)], call)
    s.t = {"phase": "working", "mode": "talk", "rounds": 0, "nudges": 0, "builds": [], "messages": []}
    asyncio.run(s._run(S.TurnOutcome()))
    assert sent == [("reply", "It has 12,000 elements."), ("reply", words)] and not s.t.get("stopped_by")
    assert len(asked) == 2 and "the record holds no 12,000" in s.live[-2]["content"]


def test_an_answer_cut_off_by_its_length_is_not_the_answer(tmp_path):
    sent = []

    async def call(name, args, _out):
        sent.append(args["message"])
        return {"said": True}, [], True
    cut = replace(reply(text="It has 12,0"), finish_reason="length")
    s, asked = _held(tmp_path, [cut, reply(text="It is not built yet.")], call)
    s.t = {"phase": "working", "mode": "talk", "rounds": 0, "nudges": 0, "builds": [], "messages": []}
    asyncio.run(s._run(S.TurnOutcome()))
    assert sent == ["It is not built yet."] and len(asked) == 2


def test_a_tool_call_starts_the_count_of_answers_in_words_again(tmp_path):
    async def call(name, _args, _out):
        return ({"ok": True}, [], name == "report")
    s, asked = _held(tmp_path, [reply(text="hm"), reply(text="hm"), reply(("no_such_tool", {}))] * 5
                     + [reply(("report", {"message": "x"}))], call)
    s.t = {"phase": "working", "mode": "build", "rounds": 0, "nudges": 0, "builds": []}
    asyncio.run(s._run(S.TurnOutcome()))
    assert len(asked) == 16 and max(asked) == 2 and not s.t.get("stopped_by")


def test_a_long_chat_turn_goes_on_while_it_asks_something_new_and_ends_when_it_goes_round(tmp_path):
    async def call(name, _args, _out):
        return ({"ok": True}, [], name == "reply")
    new = [reply(("look", {"face": i})) for i in range(90)]
    s, asked = _held(tmp_path, [*new, reply(("reply", {"message": "x"}))], call)
    s.t = {"phase": "working", "mode": "talk", "rounds": 0, "nudges": 0, "builds": [], "messages": []}
    asyncio.run(s._run(S.TurnOutcome()))
    assert len(asked) == 91 and not s.t.get("stopped_by")

    async def words(*_a, **_k):
        return "I could not answer that. Please send it again."
    s, asked = _held(tmp_path, [reply(("look", {"face": 1}))] * 90, call)
    s._ending_words = words
    s.t = {"phase": "working", "mode": "talk", "rounds": 0, "nudges": 0, "builds": [], "messages": []}
    out = S.TurnOutcome()
    asyncio.run(s._run(out))
    assert len(asked) == s.caps.rounds + 1 and s.t["stopped_by"] == "rounds" and out.messages == [asyncio.run(words())]
