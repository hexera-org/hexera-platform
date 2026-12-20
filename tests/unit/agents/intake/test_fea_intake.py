# Responsibility: Hold the intake's side of the FEA path and the purpose map on the parts the older intake still serves:
# an FEA part is held in its own words, after the stage nothing is asked (the analysis is static unless said), and a
# reply that invents a load or a material goes back.
# Every part here has its upload and is a kept route's by the real ownership check (re-audit 3 tests ROUTE 2; wave 3
# decision 10): before the stage Opus's set_route said the part is not its to mesh (OPUS_OFF: a shell, 2D plane
# stress), after it the stage settled a shell. On a part Opus owns the same words are Opus's turn (the last test).
# Boundaries: the message authority with the store and the check stood in for; no model.
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.agents.intake import message as msg
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import purpose_map as pm
from meshpipeline.application.fea_wording import invented
from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK, FEA_LEAD

SID = uuid.UUID("aaaa1111-2222-4222-b222-aaaaaaaaaaaa")
FEA_DECLARATION = (f"{CONFIRMED_MARK} {FEA_LEAD}, input_kind solid-body: the part itself is meshed, "
                   "with no fluid around it. One body. Clean check: The geometry is clean.")


def _opus_off(messages):
    """Opus's set_route on the user's first message: an FEA part Opus does not mesh (opus_meshes false)."""
    return KP.opus_off(messages[:1], "fea") + list(messages[1:])


async def _settle(monkeypatch, messages, *, applies="queue", locked=None, kept=True):
    monkeypatch.setattr(gh, "hold_applies", lambda sid: applies)
    queued: list = []
    monkeypatch.setattr(gh, "queue_naming", lambda *a: queued.append(a[2]) or True)
    monkeypatch.setattr(gh, "stored_thermal", lambda sid: (False, ""))

    async def _mode(*a):
        return ""
    monkeypatch.setattr(gh, "upload_check_mode", _mode)

    async def _interp(*a):
        return {"unit": "mm", "basis": "file_declared"}
    monkeypatch.setattr(gh, "interpretation_payload", _interp)
    repo = MagicMock(); repo.append_message = AsyncMock(); repo.set_intake_gate = AsyncMock()
    locked = locked or KP.session(sid=SID, messages=messages)
    last = [m for m in messages if m["role"] == "user"][-1]["content"]
    inbound = msg.InboundMessage(session_id=SID, owner_id="alice", content=last, organization_id="o")
    # who reads the message: the real check (the authority's own call), never left out
    opus = await msg.opus_reads(inbound, locked, gate={}, messages=messages)
    assert (opus == "") is kept, opus
    out = await msg._settle(inbound, AsyncMock(), gate={}, locked=locked, messages=messages,
                            revision="r1", session_repo=repo, logger=MagicMock(), opus=opus)
    return out, queued


@pytest.mark.asyncio
async def test_an_fea_part_opus_does_not_mesh_is_held_in_fea_words_with_a_coming_soon_note_when_due(monkeypatch):
    # the plain hold ("checking your part.") when no shell is asked; a shell asked for keeps the stage's line
    out, _ = await _settle(monkeypatch, _opus_off([{"role": "user", "content": "2D plane stress of this bracket"}]))
    assert out.reply == f"{gh.DRAWING_MARK} {pm.FEA_SOLID_HOLD}"
    out, _ = await _settle(monkeypatch, _opus_off([{"role": "user", "content": "stress testing of a shell mesh"}]))
    assert out.reply == f"{gh.DRAWING_MARK} {pm.FEA_HOLD}"
    out, _ = await _settle(monkeypatch, _opus_off([{"role": "user", "content": "crash simulation of the shell"}]))
    assert "Impact or crash is coming soon" in out.reply and "static stress" in out.reply
    out, _ = await _settle(monkeypatch, _opus_off([{"role": "user", "content": "2D plane stress of this bracket"},
                                                   {"role": "assistant", "content": f"{gh.DRAWING_MARK} {pm.FEA_SOLID_HOLD}"},
                                                   {"role": "user", "content": "is it ready?"}]), applies="wait")
    assert out.reply == f"{gh.DRAWING_MARK} {pm.FEA_SOLID_HOLD}"


@pytest.mark.asyncio
async def test_on_a_part_opus_owns_the_same_words_are_its_turn_and_no_hold_line_is_said(monkeypatch):
    # a generic upload with nothing set (engineer_chat.early_route: EARLY_UNSAID): Opus reads "stress testing" or
    # "cooling of a chip with a fan" and sets the route itself; only the bookkeeping runs here, and nothing is said
    async def books(*a, **k):
        return False
    monkeypatch.setattr(msg, "_part_check_bookkeeping", books)
    for words in ("stress testing", "cooling of a chip with a fan"):
        out, queued = await _settle(monkeypatch, [{"role": "user", "content": words}], kept=False)
        assert out.status is msg.MessageStatus.opus_reads and not out.reply and queued == []


@pytest.mark.asyncio
async def test_after_the_fea_stage_nothing_is_asked_the_analysis_is_static_unless_said(monkeypatch):
    # RENDER FIRST (Areen, 10 Dec): the analysis question is gone - the plan follows the stage (the stage settled a
    # shell: the kept FEA shell route)
    KP.settle_a_shell(monkeypatch)
    said = [{"role": "user", "content": "FEA"}, {"role": "assistant", "content": FEA_DECLARATION},
            {"role": "user", "content": gh.CONTINUE_TEXT}]
    out, _ = await _settle(monkeypatch, said, applies=None,
                           locked=KP.session(sid=SID, messages=said, purpose="structural", dimensionality="3D"))
    assert out.status is msg.MessageStatus.proceed and out.reply != pm.ANALYSIS_QUESTION
    from meshpipeline.agents.intake import flow
    assert flow.analysis_said(said) == "static"
    # the old question's buttons still read back on an older conversation
    labels = [c["label"] for c in pm.choices_for(pm.ANALYSIS_QUESTION)]
    assert labels[:3] == ["Static stress", "Vibration (modal)", "Buckling"]


@pytest.mark.asyncio
async def test_the_analysis_is_not_asked_when_the_words_said_it_or_it_was_asked(monkeypatch):
    KP.settle_a_shell(monkeypatch)

    def shell(said):
        return KP.session(sid=SID, messages=said, purpose="structural", dimensionality="3D")
    said = [{"role": "user", "content": "modal analysis"}, {"role": "assistant", "content": FEA_DECLARATION},
            {"role": "user", "content": gh.CONTINUE_TEXT}]
    out, _ = await _settle(monkeypatch, said, applies=None, locked=shell(said))
    assert out.status is msg.MessageStatus.proceed
    asked = [{"role": "user", "content": "FEA"}, {"role": "assistant", "content": FEA_DECLARATION},
             {"role": "user", "content": gh.CONTINUE_TEXT},
             {"role": "assistant", "content": pm.ANALYSIS_QUESTION}, {"role": "user", "content": "not sure"}]
    out, _ = await _settle(monkeypatch, asked, applies=None, locked=shell(asked))
    assert out.status is msg.MessageStatus.proceed


def test_an_invented_load_support_or_material_is_caught_and_the_users_own_is_not():
    reply = ("I'd apply a 1 kN downward load on the opposite end face, with the near end fixed, "
             "in steel (E = 210 GPa).")
    assert set(invented(reply)) >= {"a force", "a material", "a load"}
    assert invented("Load it with 1 kN on the end face", ["load it with 1 kN on the end face"]) == []
    assert invented("Every face is named, so you set supports and loads in your own solver.") == []
    assert invented(pm.ANALYSIS_QUESTION) == []
