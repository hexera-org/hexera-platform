# Responsibility: Verify the plan step's model-written reply under a guard (NOTE-19): the prompt carries the message
# and the facts the checklist produced, the guard passes good replies and refuses each bad kind (the plain sentence is
# said instead), a slow or failing model gives the plain sentence, rows are this message's by their note id (not by
# their words), "wait" starts nothing, and a plan change with a size switches the plan and keeps the size.
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import plan_reply as PR
from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.application import part_matches as PM

FACE32 = {"id": "Face_32", "label": "Face 32 · round Ø6 mm"}
NOTE = {"text": "can you do a 1 mm mesh sizing in here?", "faces": [FACE32], "source": "chat", "turn": 3}
ROW = {"phrase": 0, "note": "n2", "quote": "can you do a 1 mm mesh sizing in here?", "words": "can you do a 1 mm…",
       "size": "1 mm", "faces": [FACE32], "picked": True, "parts": []}
GUESSED_NOTE = {"text": "in that crevice there I want a very refined mesh", "source": "chat", "turn": 4}
GUESSED = {"note": "n3", "quote": "in that crevice there I want a very refined mesh", "size": "finer",
           "parts": ["Feature_3"], "parts_text": "the fillet (radius 8 mm)"}


def _done(rows=(), unsure=()):
    return {"status": "done", "rows": list(rows), "unsure": list(unsure)}


def test_the_rule_id_is_cited():
    assert PR.RULE == "NOTE-19"


# the prompt

def test_the_facts_say_a_guess_a_place_not_found_and_a_number_only_in_a_picture():
    note = {**GUESSED_NOTE, "attachments": [{"id": "a1", "kind": "image", "mime": "image/png"}]}
    unsure = {"note": "n3", "quote": "1 mm on the lip", "words": "1 mm on the lip", "size": "1 mm"}
    f = PR.facts(note, _done([GUESSED], [unsure]), note_id="n3")
    assert "guess" in f["applied"][0]["place"] and "a click on the model moves it" in f["applied"][0]["place"]
    assert f["could_not_place"] == ["1 mm on the lip"]
    assert f["message"]["pictures"] == 1 and "pictures are not read" in f["picture"] and "number" not in f["picture"]
    assert PR.facts(GUESSED_NOTE, _done([GUESSED]), note_id="n3")["picture"] == ""      # no picture, no line


def test_the_prompt_bans_filler_openers():
    system = "".join(build() for _name, _purpose, build in PR.PLAN_REPLY_PROMPT_BLOCKS)
    assert "not with filler" in system and "'Noted'" in system and "'kept in mind'" in system


# rows are this message's by the note's own id

def test_a_row_is_matched_by_its_note_id_even_when_its_quote_is_reworded():
    note = {"text": "can you do a 1 mm mesh sizing in here?", "faces": [FACE32]}
    reworded = {**ROW, "quote": "1 mm mesh sizing here"}       # not word for word in the message
    other = {**ROW, "note": "n1", "quote": "can you do a 1 mm mesh sizing in here?"}   # another note's row
    assert PT.reply_for(note, _done([reworded, other]), note_id="n2") == "Done: set 1 mm elements on Face 32 (round Ø6 mm)."
    assert PT.mine(note, _done([other]), note_id="n2") == ([], [])


def test_the_reading_stamps_each_row_with_the_note_it_was_read_from():
    notes = [{"text": "2 mm on the frame rail", "source": "console"},
             {"text": "Please: 1 mm  on the bore, thanks", "source": "chat", "turn": 3}]
    got = PM.with_notes({"status": "done", "rows": [{"quote": "1 mm on the bore"}, {"quote": "2 mm on the frame rail"}],
                         "unsure": [{"quote": "something else"}]}, notes)
    assert [r.get("note") for r in got["rows"]] == ["n2", "n1"] and "note" not in got["unsure"][0]
    assert PM.note_id(notes, {"source": "chat", "turn": 3, "text": "x"}) == "n2"


# the reply owed, written once, through the poll as through the send

def _routed(messages):
    """The conversation on a kept route's part (re-audit 8 tests ROUTE 13): Opus read the user's first message on the
    upload and handed the part over (set_route, opus_meshes false), and the stage settled a shell - the kept FEA shell
    route, the only one whose plan step these word rules still serve (engineer_chat.owns, the real check, says not
    Opus's)."""
    msgs = list(messages)
    first = next(i for i, m in enumerate(msgs) if m.get("role") == "user")
    return [*KP.opus_off(msgs[:first + 1]), *msgs[first + 1:]]


def _session(monkeypatch, messages, notes, approval_live=True):
    from meshpipeline.agents.intake import approval as ap
    live = {"status": ap.AWAITING, "expires_at": 4e9, "id": "a1"} if approval_live else None
    KP.settle_a_shell(monkeypatch)
    row = KP.session(sid=uuid.UUID("bbbbcccc-2222-4222-b222-bbbbbbbbbbbb"), messages=messages, user_notes=notes,
                     intake_gate={"approval": live})
    row.messages = messages          # the conversation the repository appends to, as the session row's own
    KP.assert_kept(row)
    return row


def test_the_reply_owed_is_written_once_and_kept(monkeypatch):
    from meshpipeline.agents.intake import approval as ap
    monkeypatch.setattr(ap, "is_live", lambda a: bool(a))
    msgs = _routed([{"role": "assistant", "content": "Here's the plan."}, {"role": "user", "content": "1 mm here"}])
    notes = [{"text": "1 mm here", "source": "chat", "turn": 1, "faces": [FACE32]}]
    s = _session(monkeypatch, msgs, notes)
    repo = MagicMock()
    repo.get_for_owner = AsyncMock(return_value=s)
    repo.append_message = AsyncMock(side_effect=lambda db, sid, role, text: msgs.append({"role": role, "content": text}))

    @asynccontextmanager
    async def _db():
        yield AsyncMock()

    async def _w(session, note, view, **kw):
        assert kw["note_id"] == "n1" and kw["owner_id"] == "alice" and session is s
        return "Sounds good, 1 mm on Face 32 (round Ø6 mm).", PR.SOURCE_MODEL
    monkeypatch.setattr(PR, "requirement_said", _w)
    view = _done([{**ROW, "note": "n1"}])
    first = asyncio.run(PR.answer_owed(s, view, owner_id="alice", session_repo=repo, db_factory=_db))
    again = asyncio.run(PR.answer_owed(s, view, owner_id="alice", session_repo=repo, db_factory=_db))
    assert first == "Sounds good, 1 mm on Face 32 (round Ø6 mm)." and again == ""
    assert repo.append_message.await_count == 1


# "wait", and a plan change with a size (the chat route, the model stubbed)

def _kept(monkeypatch):
    from meshpipeline.agents.intake import message as M
    kept = []

    async def _keep(inbound, db, **_kw):
        kept.append(inbound.content)
        return {"text": inbound.content}
    monkeypatch.setattr(M, "_keep_requirement", _keep)
    return kept


def test_wait_starts_nothing_keeps_nothing_and_says_so(monkeypatch):
    from test_intake_approval_lifecycle import _approval, _route
    kept = _kept(monkeypatch)
    for said in ("wait", "don't proceed yet", "not yet, go later", "hold on"):
        rec, sel = _approval(msg_count=1)
        resp, calls, repo = _route(said, rec, sel)
        assert resp.reply == PT.HOLD_LINE, said
        assert calls == {"intake": 0}, said
    assert kept == []
    assert PT.reading("wait") == PT.HOLD and PT.reading("don't proceed yet") == PT.HOLD


@pytest.mark.parametrize("landed", [False, True])
def test_the_send_never_waits_long_for_the_reading_the_reply_then_comes_with_the_poll(monkeypatch, landed):
    from test_intake_approval_lifecycle import _approval, _route

    from meshpipeline.api.v1 import chat as chat_mod
    _kept(monkeypatch)
    assert chat_mod.REQUIREMENT_READ_WAIT_S + PR.TIMEOUT_S <= 20      # no send is held much past 20 s
    view = _done([ROW]) if landed else {"status": "reading"}
    monkeypatch.setattr(PM, "finalize", lambda s, owner_id="": view)
    monkeypatch.setattr(PM, "view", lambda s, owner_id="": view)
    monkeypatch.setattr(chat_mod, "REQUIREMENT_READ_WAIT_S", 0.05)
    monkeypatch.setattr(chat_mod, "REQUIREMENT_POLL_S", 0.01)

    async def _brief(*_a, **_k):
        return None
    monkeypatch.setattr(chat_mod, "_brief", _brief)
    said = []

    async def _owed(session, v, **_k):
        said.append(v)
        return "Sounds good, 1 mm on Face 32 (round Ø6 mm)."
    monkeypatch.setattr(PR, "answer_owed", _owed)
    rec, sel = _approval(msg_count=1)
    resp, calls, _ = _route("1 mm on the bore", rec, sel)
    if landed:
        assert resp.reply == "Sounds good, 1 mm on Face 32 (round Ø6 mm)." and not resp.reply_later and said == [view]
    else:
        assert resp.reply == "" and resp.reply_later is True and said == []   # the poll brings it


def test_a_plan_change_with_a_size_switches_the_plan_and_keeps_the_size(monkeypatch):
    from test_intake_approval_lifecycle import _approval, _route

    from meshpipeline.agents.intake import approval as ap
    kept = _kept(monkeypatch)
    rec, sel = _approval(msg_count=1)
    resp, calls, repo = _route("use cfMesh at 2 mm", rec, sel)
    assert calls["intake"] == 1                                     # the intake switches the plan
    assert repo.set_intake_gate.call_args_list[0][0][2]["approval"]["status"] == ap.INVALIDATED
    assert kept == ["use cfMesh at 2 mm"]                           # and the size is kept as a requirement
    assert PT.reading("use cfMesh at 2 mm", engine="gmsh") == PT.BOTH
    assert PT.reading("use cfMesh at 2 mm", engine="cfmesh") == PT.NOTE
