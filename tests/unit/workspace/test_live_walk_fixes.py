# Responsibility: Verify the server fixes from integration's live walk of 19 Dec (fea_bracket.step): no OK to press is
#   ever told, the app's marks never reach
#   Opus or a person, the Proceed reply in plain words, a change carries only what the user asked, a message sent while
#   Opus answers is queued at once, a change's press names the mesh it changes, and the expected count comes from
#   the part and the sizes.
# Boundaries: the real modules; the object store, the database and the route's neighbours stood in for.
from __future__ import annotations

import inspect
import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.unit.said_route import said_route

SID = uuid.UUID("ddddeeee-4444-4444-b444-dddddddddddd")


# ------------------------------------------------------------------------------------------- (1) no OK to press
def test_the_check_facts_never_tell_of_an_ok_to_press():
    from meshpipeline.agents.intake import reply_writer as RW
    from meshpipeline.application import plan_sizes as PS
    assert "OK" not in RW.CHECK_DONE and "waiting for the user" not in RW.CHECK_DONE
    assert "nothing for the user to press" in RW.CHECK_DONE
    src = inspect.getsource(RW.while_checking)
    assert "until they confirm" not in src and "nothing for the user to press or confirm" in src
    typed = inspect.getsource(PS)
    assert "once the part check is confirmed" not in typed and "once the part check is done" in typed


# ---------------------------------------- (2) the server confirmed the check by itself: gone (chat flow, 20 Dec)
# Code never sends for the user: application/check_by_itself, chat._go_on_by_itself and engineer_chat._went_on are
# deleted, and on a part Opus owns the confirm is silent bookkeeping (tests/unit/api/test_chatflow_upload_check.py).


# ------------------------------------------------------------------------------------ (3) the app's marks stripped
def test_the_app_s_leads_come_off_and_other_words_stay():
    from meshpipeline.contracts.user_notes import SYSTEM_LEADS, for_browser, without_lead
    drawing, confirmed = SYSTEM_LEADS[1], SYSTEM_LEADS[0]
    assert without_lead(f"{drawing} the part is still being drawn.") == "The part is still being drawn."
    assert without_lead(f"  {confirmed} {drawing} ok") == "Ok"
    assert without_lead("Finer at the holes, about 0.8 mm.") == "Finer at the holes, about 0.8 mm."
    assert without_lead("") == "" and without_lead(None) == ""
    shown = for_browser({"role": "assistant", "content": f"{drawing} it is being drawn."})
    assert shown["content"] == "It is being drawn."
    mine = {"role": "user", "content": f"{confirmed} a solid"}
    assert for_browser(mine) is mine         # (a user turn the app wrote is left out of the history elsewhere)


def test_opus_reads_and_says_no_mark_and_the_chat_answer_carries_none():
    from meshpipeline.api.v1 import chat
    from meshpipeline.application import engineer_chat as EC
    talk = inspect.getsource(EC._talk)
    assert "words = without_lead(text).strip()" in talk and 'ctx["pressed"], words = words or unworded(' in talk
    assert "reply = without_lead(" in talk and "on_reply(without_lead(text)" in talk
    assert "out.reply = without_lead(out.reply)" in inspect.getsource(chat.chat_message)


# --------------------------------------------------------------------------------- (4) the Proceed reply, plainly
def test_the_proceed_reply_is_plain_words_with_no_job_id():
    from meshpipeline.agents.intake import approval as ap
    said = ap.accepted_line("fea_bracket.step", "0aa9fea5-129e-4654-8fe4-bbfc2cd28d68", None)
    assert said == "Started the mesh of fea_bracket.step."
    assert "Job ID" not in said and "queued" not in said and "0aa9" not in said


# ------------------------------------------------------------------- (5) a change carries only what the user asked
def test_after_a_delivery_every_talk_turn_says_to_set_only_what_was_asked():
    from meshpipeline.engineer import session as S
    assert "sets only what the user's words ask for" in S.ONLY_WHAT_WAS_ASKED
    assert "you suggest in your reply, in words, and do not set" in S.ONLY_WHAT_WAS_ASKED
    assert "Set it once they agree" in S.ONLY_WHAT_WAS_ASKED
    src = inspect.getsource(S.EngineerSession)
    # (the mesh the user has, never one a run only chose: engineer/handover)
    assert 'if HO.had(self.s):\n                text += ONLY_WHAT_WAS_ASKED' in src
    # (no source check: "twice as coarse" is derived from the delivered size, as an extra of Opus's own would be)
    assert "_unasked_change" not in src


# ------------------------------------------- (6) a message sent while Opus answers is queued at once (chat flow, 20 Dec)
def test_opus_is_busy_while_the_newest_message_is_queued_or_answered(monkeypatch):
    from meshpipeline.application import engineer_chat as EC
    for status in ("queued", "thinking"):
        monkeypatch.setattr(EC, "owed", lambda sid, st=status: {"key": "k1", "status": st, "since": time.time()})
        assert EC.busy(str(SID)) is True
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k1", "status": "thinking", "since": 1.0})
    assert EC.busy(str(SID)) is False                    # (its process is gone)
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k1", "status": "queued", "since": 1.0})
    assert EC.busy(str(SID)) is True                     # (it waits for its turn, however long)
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k1", "status": "done"})
    assert EC.busy(str(SID)) is False
    monkeypatch.setattr(EC, "owed", lambda sid: (_ for _ in ()).throw(RuntimeError("store")))
    assert EC.busy(str(SID)) is False


@pytest.mark.parametrize("busy", [True, False])
async def test_the_second_message_on_a_delivered_mesh_is_asked_at_once(monkeypatch, busy):
    from meshpipeline.api.v1 import chat
    from meshpipeline.application import chat_attachments as ca
    from meshpipeline.application import engineer_chat as EC
    row = SimpleNamespace(id=SID, owner_id="alice", job_id=None, messages=[])
    repo = SimpleNamespace(get_for_owner=AsyncMock(return_value=row), append_message=AsyncMock())

    @asynccontextmanager
    async def db():
        yield AsyncMock()
    monkeypatch.setattr(chat, "get_db", db)
    monkeypatch.setattr(chat, "_no_card_yet", AsyncMock(return_value=False))
    monkeypatch.setattr(chat, "_brief", AsyncMock(return_value=None))
    monkeypatch.setattr(ca, "resolve", lambda s, a: [])
    monkeypatch.setattr(EC, "busy", lambda sid: busy)
    monkeypatch.setattr(EC, "ask", lambda s, **k: "k-asked")
    got = await chat._engineer_reply(repo, "alice", SID, "", text="make the ring finer still, about 0.8 mm")
    assert got.reply_later is True and got.engineer_reply == "k-asked"


# -------------------------------------------------------------------- (7) a change's press names the mesh it changes
@pytest.mark.parametrize(("data", "want"), [({"of_delivered": True}, "old-job"), ({}, None)])
async def test_the_press_on_a_change_card_carries_the_run_it_changes(monkeypatch, data, want):
    from meshpipeline.agents.intake import approval as ap
    from meshpipeline.agents.intake import message as msg
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import card_rule as CR
    assert CR.OF_DELIVERED == "of_delivered"
    from tests.engine_workspaces import with_flow_set
    from tests.unit.agents.intake import kept_part

    from meshpipeline.application import card_form as CF

    # the delivered run's session: its upload, the external flow Opus set and planned, the old job on it - the real
    # check (card_press._opus: engineer_chat.owns) says Opus's part, so the press reads no notes
    session = kept_part.opus_session(sid=SID, job_id="old-job", purpose="external_cfd", dimensionality="3D",
                                messages=said_route([{"role": "user", "content": "air round this car"}], "external_cfd"),
                                intake_gate={"approval": {"payload": {"mesh_engine": "gmsh"}}})
    assert CP._opus(session)
    monkeypatch.setattr(msg, "arm_for_press", AsyncMock(return_value=("", session)))
    monkeypatch.setattr(ap, "confirm_pending_approval",
                        AsyncMock(return_value=SimpleNamespace(ok=True, job_id="new-job", message="Started.")))
    ask = CP._Ask(session_id=SID, owner_id="alice", organization_id="", plan="", session_repo=None,
                  db_factory=None, send_change=None)
    form = CF.plan_form({"engine": "bodyfit", "controls": with_flow_set([]), "card_plan": "Hexahedra."}, purpose="cfd", flow="external")
    got = await CP._start_plan(ask, session, {"kind": "plan", "data": data, "form": form, "part": {
        "analysis": "external_cfd", "unit": "mm", "scale_to_m": 0.001, "stage": {"flow": "external",
                                                                                "size_mm": [10, 20, 30]}}})
    assert got["job_id"] == "new-job" and got.get("change_of") == want


def test_the_change_card_is_marked_as_a_change_of_the_delivered_mesh():
    from meshpipeline.application import engineer_chat as EC
    src = inspect.getsource(EC._plan_card)
    assert '{"data": {CR.OF_DELIVERED: True}} if s.get("delivered")' in src


# ---------------------------------------------------- (8) the expected count: none before the build
# (Areen, 21 Dec: no estimate of elements at all - tests/unit/engineer/test_no_estimate.py)
