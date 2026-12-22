# Responsibility: Verify the wave-5 intake / ownership changes at the stage before the plan step (no intake approval
#       yet): an ownership check that cannot be read takes Opus's side once there is an upload, so no word rule reads
#       the user's words (decision 2, re-audit 4 end_to_end R2) - and before any upload the older intake still answers;
#       Opus's reopen_part_check says its failures as plain notices in no one's voice, with no word the user must type
#       (re-audit 4 intake R1, decision 1); a kept part held for its check asks no purpose question (PROGRESS L).
# Boundaries: the real intake authority (agents/intake/message) over the in-memory world of test_standard_questionnaire;
#       the part check's store stubbed; no database, no model.
from __future__ import annotations

import logging
import re
from types import SimpleNamespace

import pytest
from test_standard_questionnaire import SID, World, _Model

from meshpipeline.agents.intake import message as msg
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_hold as gh
from meshpipeline.engines.fea_engineer import NEXT_STEP

LOG = logging.getLogger("t")
#: the code's own voice, or a way on that waits for typed words (wave 5 decision 1)
FIRST_PERSON = re.compile(r"\b(?:I|me|my|I'm|I've|I'll)\b")
TYPED_WAY_ON = re.compile(r"\b(?:say|tell me|tell us|reply|type)\b", re.I)


def _world(monkeypatch) -> World:
    world = World(monkeypatch, _Model())
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "confirmed_choice", lambda sid, notes=None: ("solid", ""))
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    return world


async def _accept(world, words: str):
    return await msg.accept(msg.InboundMessage(session_id=SID, owner_id="alice", content=words),
                            session_repo=world.repo, db_factory=world.db, logger=LOG)


def _unreadable(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("the stage's store is down")
    monkeypatch.setattr(EC, "applies", _boom)


# ------------------------------------------------------------------ R2 / decision 2: unknown owner is Opus's part
def test_an_unreadable_owner_after_an_upload_is_opus_s(monkeypatch):
    _unreadable(monkeypatch)
    row = SimpleNamespace(id=SID, job_id=None, geometry_source_id="g1",
                          geometry_source=SimpleNamespace(suffix_hint=".step", original_filename="bracket.step"))
    assert EC.owns(row) is True
    # (the upload row not loaded yet, its id there: still Opus's)
    assert EC.owns(SimpleNamespace(id=SID, job_id=None, geometry_source_id="g1", geometry_source=None)) is True


def test_before_any_upload_an_unreadable_owner_is_still_the_older_intake_s(monkeypatch):
    _unreadable(monkeypatch)
    assert EC.owns(SimpleNamespace(id=SID, job_id=None, geometry_source_id=None, geometry_source=None)) is False


def test_an_unreadable_owner_on_a_whole_thermal_model_stays_its_kept_route(monkeypatch):
    _unreadable(monkeypatch)
    row = SimpleNamespace(id=SID, job_id=None, geometry_source_id="g1",
                          geometry_source=SimpleNamespace(suffix_hint=".ecxml", original_filename="box.ecxml"))
    assert EC.owns(row) is False


@pytest.mark.asyncio
async def test_a_message_before_the_plan_step_with_an_unreadable_owner_reads_no_word_by_rule(monkeypatch):
    world = _world(monkeypatch)
    await _accept(world, "stress analysis of this bracket")

    def _boom(*_a, **_k):
        raise RuntimeError("the upload row is not readable")
    # (read only inside the ownership check: engineer_owner's, which early_route and the unknown owner read)
    from meshpipeline.application import engineer_owner as EO
    monkeypatch.setattr(EO, "generic_upload", _boom)

    def _never(*a, **k):
        raise AssertionError("a word rule read the user's words on a part whose owner was not read")
    monkeypatch.setattr(msg, "_stated_flow", _never)
    monkeypatch.setattr(gh, "asks_check_again", _never)
    from meshpipeline.agents.intake import unit_clarification as uc
    monkeypatch.setattr(uc, "stated_unit", _never)
    n = len(world.session.messages)
    out = await _accept(world, "the file is in inches, check it again")
    assert out.status is msg.MessageStatus.opus_reads and out.reply == ""
    assert [m["role"] for m in world.session.messages[n:]] == ["user"]      # nothing of the code's said


# --------------------------------------------------------------- intake R1: reopen_part_check's failures, said plainly
@pytest.mark.parametrize("line", [msg.REOPEN_FAILED, msg.CHECK_NOT_RERUN, msg.REMARK_NO_STAGE,
                                  msg._while_running_line()])
def test_the_reopen_lines_speak_in_no_one_s_voice_and_wait_for_no_typed_words(line):
    assert not FIRST_PERSON.search(line), line
    assert not TYPED_WAY_ON.search(line.replace(NEXT_STEP, "")), line


@pytest.mark.asyncio
async def test_opening_the_check_again_during_a_run_says_the_fact_and_opus_s_way_on(monkeypatch):
    world = _world(monkeypatch)
    await _accept(world, "stress analysis of this bracket")
    world.session.job_id = "job-1"
    n = len(world.session.messages)
    state, line = await msg.reopen_part_check(SID, "alice", said="make it CFD", analysis="external_cfd",
                                              session_repo=world.repo, db_factory=world.db)
    assert state == msg.PART_NOT_REOPENED and line == msg._while_running_line()
    assert line.endswith(NEXT_STEP) and "tell me" not in line
    assert world.session.messages[n:] == []                       # the route says it (api/v1/chat._part_again)


@pytest.mark.asyncio
async def test_opening_the_check_again_on_another_owner_s_session_is_the_plain_notice(monkeypatch):
    world = _world(monkeypatch)
    await _accept(world, "stress analysis of this bracket")
    state, line = await msg.reopen_part_check(SID, "mallory", said="make it CFD", analysis="external_cfd",
                                              session_repo=world.repo, db_factory=world.db)
    assert (state, line) == (msg.PART_NOT_REOPENED, msg.REOPEN_FAILED)
    assert "upload box is below the chat" in line and "say what it is for" not in line


# ------------------------------------------------------------- PROGRESS L: no purpose question while the check holds
@pytest.mark.asyncio
async def test_a_kept_part_held_for_its_check_asks_no_purpose_question(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from tests.unit.agents.intake import kept_part as KP

    from meshpipeline.application import purpose_map as pm
    queued: list = []
    monkeypatch.setattr(gh, "hold_applies", lambda sid: "queue")
    monkeypatch.setattr(gh, "stored_thermal", lambda sid: (False, ""))
    monkeypatch.setattr(gh, "upload_check_mode", AsyncMock(return_value="solid"))
    monkeypatch.setattr(gh, "interpretation_payload", AsyncMock(return_value={"unit": "mm"}))
    monkeypatch.setattr(gh, "queue_naming", lambda *a: queued.append(a) or True)
    messages = KP.opus_off([{"role": "user", "content": "a shell mesh of this panel"}])
    messages += [{"role": "assistant", "content": "Checking your part."}, {"role": "user", "content": "lol ok"}]
    locked = KP.session(sid=SID, messages=messages)
    KP.assert_kept(locked)
    repo = MagicMock()
    repo.append_message = AsyncMock()
    out = await msg._settle_geometry_hold(
        msg.InboundMessage(session_id=SID, owner_id="alice", content="lol ok"), AsyncMock(), locked=locked,
        messages=messages, session_repo=repo, logger=MagicMock())
    assert out is not None and out.status is msg.MessageStatus.geometry_hold and len(queued) == 1
    said = [c.args[-1] for c in repo.append_message.await_args_list]
    assert not any(q in s for s in said for q in pm.QUESTIONS.values())
    assert not hasattr(pm, "question_for") and not hasattr(msg, "go_without_route")
