# Responsibility: Verify NOTE-25 / CHAT-new2: a statement at the plan step the checklist takes nothing from is kept in
#       the user's notes and answered as what is true - it sets nothing, so nothing on the plan changes - model-written
#       under the guard, never "I'll keep that in mind", never filler, never said as set; a change to the CAD itself is
#       told that meshing cannot make it, and questions are unchanged.
from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from tests.unit.agents.intake import kept_part

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as M
from meshpipeline.agents.intake import plan_reply as PR
from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.agents.intake import reply_writer as RW
from meshpipeline.contracts import user_notes as UN

STATEMENTS = ["make it look nice", "it's for a stress analysis of the bracket", "the part is cast aluminium"]


def _done(rows=(), unsure=()):
    return {"status": "done", "rows": list(rows), "unsure": list(unsure)}


def test_a_statement_kept_at_the_plan_step_is_in_the_users_notes_and_in_the_runs_notes_file(tmp_path):
    # NOTE-18 keeps it before it is read; NOTE-2 hands every route's planning step the notes file
    kept = {}

    async def set_user_notes(_db, _sid, notes):
        kept["notes"] = UN.merge(kept.get("notes"), notes)
    repo = SimpleNamespace(set_user_notes=set_user_notes)
    inbound = SimpleNamespace(content="make it look nice", session_id=uuid.uuid4())
    asyncio.run(M._keep_requirement(inbound, None, locked=None, messages=[{"role": "user", "content": "make it look nice"}],
                                    session_repo=repo))
    assert [n["text"] for n in UN.own_notes(kept["notes"])] == ["make it look nice"]
    assert UN.write_file(tmp_path, kept["notes"]) and "make it look nice" in (tmp_path / UN.NOTES_FILE).read_text()
    assert "make it look nice" in UN.prompt_block(kept["notes"], consumer="fea_ai")


@pytest.mark.parametrize("text", STATEMENTS)
def test_words_that_set_nothing_are_said_to_set_nothing_never_kept_in_mind(text):
    note = {"text": text}
    plain = PT.reply_for(note, _done())
    # CHAT-new2: said as it is - it sets nothing on the mesh - never "I'll keep that in mind" (an empty promise the
    # run box then contradicted), no menu, no "checklist", no result promised
    assert plain == PT.NOT_READ == "That doesn't set anything on the mesh, so nothing on the plan changes."
    for word in ("checklist", "lock in", "in mind", "couldn't find", "element count", "result", "Noted"):
        assert word not in plain
    f = PR.facts(note, _done())
    assert "nothing on the plan changes" in f["sets_nothing"]["what_happens"]
    assert f["sets_nothing"]["they_asked_something_of_the_mesh"] is False
    assert "applied" not in f or not f["applied"]


def test_words_that_ask_something_of_the_mesh_are_told_no_setting_matches():
    note = {"text": "make it a good quality mesh please"}
    plain = PT.reply_for(note, _done())
    assert plain == PT.NOT_READ_MESH and "No mesh setting matches" in plain and "result" not in plain
    f = PR.facts(note, _done())
    assert f["sets_nothing"]["they_asked_something_of_the_mesh"] is True


def test_a_change_to_the_cad_itself_is_told_meshing_cannot_make_it():
    note = {"text": "remove the small holes"}
    plain = PT.reply_for(note, _done())
    assert plain == PT.NOT_BY_MESHING and "can't" in plain and "in mind" not in plain
    assert "not_by_meshing" in PR.facts(note, _done()) and "sets_nothing" not in PR.facts(note, _done())


def test_a_question_that_takes_nothing_is_still_answered_as_a_question():
    note = {"text": "is that going to be fine for a stress run"}
    assert PT.took_nothing(note, _done()) and PR.asked_not_set(note, _done())
    assert not PR.asked_not_set({"text": "make it look nice"}, _done())


def test_the_one_place_asks_keep_their_exact_lines():
    u = {"note": "n1", "quote": "make it finer in this hole", "words": "make it finer in this hole", "size": "finer",
         "which_one": 11, "noun": "hole"}
    got = PT.reply_for({"text": "make it finer in this hole"}, _done(unsure=[u]), note_id="n1")
    assert got == PT.which_one_line(u) and "kept_for_planning" not in PR.facts(
        {"text": "make it finer in this hole"}, _done(unsure=[u]), note_id="n1")


# the route: a statement at the plan step is kept and answered with the plain line, never turned away

def test_the_route_keeps_a_statement_and_answers_it_as_kept(monkeypatch):
    sid = uuid.uuid4()
    note = UN.make("make it look nice", source=UN.SOURCE_CHAT, turn=2)
    # a real upload on a kept route (Opus's set_route said a shell): the plan step's reply reads words only off Opus's
    # parts (re-audit 5 tests R10)
    session = kept_part.session(sid=sid, intake_gate={"approval": {"state": "live"}}, user_notes=[note],
                                messages=kept_part.opus_off([{"role": "user", "content": "x"},
                                                             {"role": "assistant", "content": "plan"},
                                                             {"role": "user", "content": "make it look nice"}]))
    kept_part.assert_kept(session)
    monkeypatch.setattr(ap, "is_live", lambda _a: True)
    repo = MagicMock()
    repo.get_for_owner = AsyncMock(return_value=session)
    repo.append_message = AsyncMock()

    @asynccontextmanager
    async def db_factory():
        yield MagicMock(commit=AsyncMock())

    async def model(messages, *, job_id, user_id):
        raise TimeoutError
    monkeypatch.setattr(RW, "_ask", model)                                  # the model down: the plain line
    said = asyncio.run(PR.answer_owed(session, _done(), owner_id="u", session_repo=repo, db_factory=db_factory))
    assert said == PT.NOT_READ and "couldn't find a mesh setting" not in said
    assert repo.append_message.await_args.args[-1] == PT.NOT_READ
