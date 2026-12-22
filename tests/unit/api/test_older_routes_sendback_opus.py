# Responsibility: Verify THE SEND-BACK ON OPUS'S PART IS A TURN OF OPUS'S (19 Dec, older-routes clean-out): on a part Opus
#   owns (engineer_chat.owns), words and marks sent on a finished mesh - a change or the "good enough" box - go into
#   Opus's conversation through the one Opus path (api/v1/chat._engineer_reply), with each mark's faces; no word rule
#   reads them (mark_asks, asks_change, size_step), no fixed "the rest stays as it is" is said and no old reviewer run
#   starts. The "good enough" box (mode accept) is Opus's turn too: no older-reviewer second look, so no `user_dispute`
#   run is ever made on an Opus part. Every step of an Opus part goes there: before the plan step (no approval, no job),
#   after the part check opened again, and a change card the older path put up before (its Proceed). A shell part keeps
#   the older path.
# Boundaries: unit-level with fakes; Opus's own turn (engineer_chat.ask) and the older path's replies have their own tests.
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests._geometry_support import source_ref, source_row
from tests.unit.application.test_change_request import _mark, _plate

import meshpipeline.api.v1.simulation as SIM
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import change_reply
from meshpipeline.api.schemas.job import DisputeIn, DisputeOut
from meshpipeline.api.v1 import chat
from meshpipeline.application import change_request as CR
from meshpipeline.application import dispute_operation, face_pick, shell_check
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import mark_asks as MA
from meshpipeline.application import purpose_map as pm
from meshpipeline.persistence.models import JobStatus
from meshpipeline.persistence.repositories.session_repository import SessionRepository

OWNER = "alice"
SID = uuid.UUID("33333333-3333-4333-8333-333333333333")
PARENT = uuid.UUID("aaaabbbb-1111-4111-b111-aaaaaaaaaaaa")
STEP = source_ref(owner_id=OWNER, filename="bracket.step", source_id="22222222-2222-4222-8222-222222222222")
#: the words, with the route Opus's set_route kept on them (no word pattern reads them: decision 3)
FEA_WORDS = pm.with_route_set([{"role": "user", "content": "Structural FEA of this bracket, a solid mesh"}], "fea")
WORDS = "this hole looks too coarse to me, sort it out"


def _session(**kw) -> SimpleNamespace:
    """A finished FEA solid run's conversation: the plan step reached and its run dispatched."""
    gate = {"approval": {"payload": {"job_id": str(PARENT)}, "status": ap.DISPATCHED}}
    base = {"id": SID, "owner_id": OWNER, "job_id": PARENT, "purpose": "structural", "dimensionality": "3D",
            "messages": FEA_WORDS, "geometry_source": source_row(STEP), "intake_gate": gate, "intake_patches": [],
            "user_notes": [], "request_txt": None, "review_brief_txt": ""}
    return SimpleNamespace(**{**base, **kw})


def _parent() -> SimpleNamespace:
    t = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    return SimpleNamespace(id=PARENT, status=JobStatus.succeeded, workspace_purged=False, artifacts=[],
                           dispatch_payload={"job_id": str(PARENT), "owner_id": OWNER, "session_id": str(SID),
                                             "purpose": "structural"},
                           created_at=t, started_at=t, ended_at=t + timedelta(minutes=12), geometry_source=None,
                           geometry_source_id=None, geometry_interpretation_id=None)


@asynccontextmanager
async def _fake_db():
    yield AsyncMock()


def _refuse(name):
    def _no(*a, **k):
        raise AssertionError(f"{name} read the request on Opus's part")
    return _no


@pytest.fixture
def opus(monkeypatch):
    """An FEA solid whose run finished, Opus's from the upload on; the older path's word rules and reviewer run
    refused, and the one Opus path recorded."""
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FEA))
    monkeypatch.setattr(pm, "solid_fea", lambda r, m: r.route == pm.ROUTE_FEA)
    shape = SimpleNamespace(mesh_as="solid")
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: shape.mesh_as)
    got = SimpleNamespace(session=_session(), shape=shape, kept=[],
                          asked=AsyncMock(return_value=SimpleNamespace(reply="", engineer_reply="k1")))
    monkeypatch.setattr(SIM, "get_db", _fake_db)
    monkeypatch.setattr(SIM.svc, "get_job", AsyncMock(return_value=_parent()))
    monkeypatch.setattr(SessionRepository, "get_by_job_id", AsyncMock(side_effect=lambda db, j: got.session))

    async def _append(self, db, session_id, role, content, **kw):
        got.kept.append((str(session_id), role, content))
    monkeypatch.setattr(SessionRepository, "append_message", _append)
    monkeypatch.setattr(face_pick, "current", lambda sid: (_plate(), 1.0))
    monkeypatch.setattr(chat, "_engineer_reply", got.asked)
    monkeypatch.setattr(SIM, "_card_of", AsyncMock(return_value=None))
    for mod, name in ((MA, "for_flags"), (CR, "asks_change"), (CR, "size_step"), (CR, "one_place_words"),
                      (CR, "card_rows"), (change_reply, "written"), (dispute_operation, "dispatch_or_record_failure"),
                      (dispute_operation, "claim"), (CR, "review_payload"), (SIM, "_second_look"),
                      (SIM, "_change_request"), (SIM, "_on_the_card")):
        monkeypatch.setattr(mod, name, _refuse(name))
    return got


async def _send(body: dict, **kw) -> DisputeOut:
    return await SIM.send_change(PARENT, DisputeIn.model_validate(body), owner_id=OWNER, plan="", organization_id="",
                                 **kw)


async def test_words_and_marks_on_opus_part_go_to_opus_with_the_marked_faces(opus):
    out = await _send({"comment": WORDS, "mode": "rebuild",
                       "flags": [_mark(0.048, 0.045, 0.0, 0.005, note="and here", ask="finer")]})
    opus.asked.assert_awaited_once()
    kw = opus.asked.await_args.kwargs
    assert kw["session"] is opus.session and "early" not in kw
    # THE COMMENT AS TYPED IS THE TURN'S TEXT; the head and the mark lines are the turn's facts (lead decision 1, wave 13)
    assert kw["text"] == WORDS and "pressed" not in kw
    assert 'their words there: "and here"' in kw["told"] and "button: finer" in kw["told"]
    assert f"run {PARENT}" in kw["told"] and WORDS not in kw["told"]
    assert [f["id"] for f in kw["faces"]] == ["Face_1", "Face_2"] and all("sig" in f for f in kw["faces"])
    # the person's side is kept before Opus answers; Opus's answer comes as the chat's engineer reply
    assert [(r, c.splitlines()[0]) for _s, r, c in opus.kept] == [("user", WORDS)]
    assert out.kind == SIM.KIND_OPUS and out.job_id is None and out.session_id == str(SID)
    assert [f.id for f in out.faces] == ["Face_1", "Face_2"]
    # nothing promised before Opus has read it - no fixed "the rest stays as it is"
    assert out.reply == "" and "stays as it is" not in kw["text"]
    # ...and the console waits for Opus's answer by its key, as after a chat send
    assert out.engineer_reply == "k1"


async def test_the_good_enough_box_on_opus_part_is_opus_s_second_look(opus):
    # (the older reviewer's second look - _second_look -> review_payload -> a `user_dispute` run - is refused by the
    # fixture: on Opus's part it is never reached)
    out = await _send({"comment": "only the surface pressure matters to me", "mode": "accept"})
    kw = opus.asked.await_args.kwargs
    assert kw["text"] == "only the surface pressure matters to me" and "good enough for your study" in kw["told"]
    assert kw["faces"] == [] and out.kind == SIM.KIND_OPUS and out.job_id is None
    assert out.engineer_reply == "k1"


async def test_a_change_card_the_older_path_put_up_goes_to_opus_on_its_proceed(opus):
    # a change card put up before the part was Opus's, pressed now: what it held is said to Opus; nothing is dispatched
    out = await _send({"comment": WORDS, "flags": [_mark(0.048, 0.045, 0.0, 0.005)]}, pressed=True)
    kw = opus.asked.await_args.kwargs
    assert kw["text"].startswith("[They pressed Proceed on a change card") and WORDS in kw["text"]
    # the press is no words of theirs (Areen's item, lead decision 1, wave 8): Opus is told of it in its turn, and
    # nothing is written into the conversation as the user's message
    assert opus.kept == [] and kw["pressed"] is True          # (Opus's turn tells it as a fact: engineer_chat.ask)
    assert out.kind == SIM.KIND_OPUS and out.job_id is None


async def test_marks_sent_back_with_no_words_are_a_turn_nobody_typed_with_no_user_row(opus):
    # lead decision 1, wave 13: no comment = a turn nobody typed; the marks are told, and nothing is written into the
    # conversation in the user's name (no "N spots marked" line)
    await _send({"comment": "", "mode": "rebuild", "flags": [_mark(0.048, 0.045, 0.0, 0.005, ask="finer")]})
    kw = opus.asked.await_args.kwargs
    assert kw["pressed"] is True and "told" not in kw
    assert "(no words, only the marks)" in kw["text"] and "button: finer" in kw["text"]
    assert opus.kept == []


async def test_the_users_row_of_a_send_back_holds_only_the_typed_comment(opus):
    await _send({"comment": WORDS, "mode": "rebuild", "flags": [_mark(0.048, 0.045, 0.0, 0.005, ask="finer")]})
    assert opus.kept == [(str(SID), "user", WORDS)], opus.kept


async def test_a_message_opus_could_not_take_is_said_plainly(opus):
    opus.asked.return_value = SimpleNamespace(reply=EC.NO_ANSWER, engineer_reply=None)
    out = await _send({"comment": WORDS})
    assert out.reply == EC.NO_ANSWER and out.job_id is None


async def test_before_the_plan_step_the_send_back_and_its_marks_go_to_opus(opus):
    # THE STAGE BEFORE THE PLAN STEP (no intake approval, no job on the session - the card bug's stage): Opus owns the
    # part from the upload on, so its marks and words are Opus's there too - no word rule, no code-written row
    opus.session = _session(job_id=None, intake_gate={}, purpose="", dimensionality="")
    assert not EC.applies(opus.session) and EC.early_route(opus.session) == EC.EARLY_FEA and EC.owns(opus.session)
    out = await _send({"comment": WORDS, "flags": [_mark(0.048, 0.045, 0.0, 0.005, ask="finer")]})
    kw = opus.asked.await_args.kwargs
    assert kw["session"] is opus.session and kw["text"] == WORDS and "button: finer" in kw["told"]
    assert out.kind == SIM.KIND_OPUS and out.card is None


async def test_after_the_part_check_opened_again_the_send_back_is_still_opus_s(opus):
    # an FEA solid whose part check was opened again after its run: neither the plan step's (applies) nor the early
    # route's, and still Opus's part (owns) - its send-back never falls to the older path
    gate = {"approval": {"payload": {"job_id": str(PARENT)}, "status": ap.DISPATCHED, "part_reopened": True}}
    opus.session = _session(intake_gate=gate)
    assert not EC.applies(opus.session) and EC.early_route(opus.session) is None and EC.owns(opus.session)
    out = await _send({"comment": WORDS, "mode": "accept"})
    opus.asked.assert_awaited_once()
    assert out.kind == SIM.KIND_OPUS


def _shell_parent() -> SimpleNamespace:
    """The shell run the older path started: its payload carries the kept kind (fea_mesh_as shell)."""
    p = _parent()
    p.dispatch_payload = {**p.dispatch_payload, "dimensionality": "3D", "fea_mesh_as": "shell"}
    return p


async def test_a_shell_part_keeps_the_older_path(opus, monkeypatch):
    opus.shape.mesh_as = "shell"
    monkeypatch.setattr(SIM.svc, "get_job", AsyncMock(return_value=_shell_parent()))
    assert not EC.owns(opus.session) and not SIM._run_is_opus(_shell_parent().dispatch_payload)
    monkeypatch.setattr(CR, "asks_change", lambda flags, comment: True)
    monkeypatch.setattr(MA, "for_flags", lambda flags, comment: [None for _ in flags])
    older = AsyncMock(return_value=(DisputeOut(job_id=None, dispute_of=PARENT, flags=0, kind=CR.KIND_CHANGE,
                                               reply="on the card"), WORDS))
    monkeypatch.setattr(SIM, "_change_request", older)
    monkeypatch.setattr(SIM, "_keep_in_chat", AsyncMock())
    out = await _send({"comment": WORDS})
    opus.asked.assert_not_awaited()
    older.assert_awaited_once()
    assert out.kind == CR.KIND_CHANGE and out.reply == "on the card"


async def test_a_kept_session_whose_run_was_opus_s_sends_back_to_opus(opus, monkeypatch):
    """The session reads kept now (a shell chosen after), but the run sent back was Opus's FEA solid: the send-back is
    about that run, so Opus takes it - never the older reviewer on Opus's run (the dispute seed's tripwire)."""
    opus.shape.mesh_as = "shell"
    assert not EC.owns(opus.session) and SIM._run_is_opus(_parent().dispatch_payload)
    out = await _send({"comment": WORDS})
    opus.asked.assert_awaited()
    assert out.kind == SIM.KIND_OPUS
