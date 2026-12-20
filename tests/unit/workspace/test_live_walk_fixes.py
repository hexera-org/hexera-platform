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
    assert "words = without_lead(text).strip() or FIRST_ASK" in talk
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
    assert 'if self.s.get("delivered"):\n                text += ONLY_WHAT_WAS_ASKED' in src
    # (no source check: "twice as coarse" is derived from the delivered size, as an extra of Opus's own would be)
    assert "_unasked_change" not in src


# ------------------------------------------- (6) a message sent while Opus answers is queued at once (chat flow, 20 Dec)
def test_opus_is_busy_while_the_newest_message_is_queued_or_answered(monkeypatch):
    from meshpipeline.application import engineer_chat as EC
    for status in ("queued", "thinking"):
        monkeypatch.setattr(EC, "owed", lambda sid, st=status: {"key": "k1", "status": st, "since": time.time()})
        assert EC.busy(str(SID)) is True
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k1", "status": "thinking", "since": 1.0})
    assert EC.busy(str(SID)) is False                    # (overdue)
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
    session = SimpleNamespace(id=SID, owner_id="alice", job_id="old-job")
    monkeypatch.setattr(msg, "arm_for_press", AsyncMock(return_value=("", session)))
    monkeypatch.setattr(CP, "_opus", lambda s: True)
    monkeypatch.setattr(ap, "confirm_pending_approval",
                        AsyncMock(return_value=SimpleNamespace(ok=True, job_id="new-job", message="Started.")))
    ask = CP._Ask(session_id=SID, owner_id="alice", organization_id="", plan="", session_repo=None,
                  db_factory=None, send_change=None)
    got = await CP._start_plan(ask, session, {"kind": "plan", "data": data})
    assert got["job_id"] == "new-job" and got.get("change_of") == want


def test_the_change_card_is_marked_as_a_change_of_the_delivered_mesh():
    from meshpipeline.application import engineer_chat as EC
    src = inspect.getsource(EC._plan_card)
    assert '{"data": {CR.OF_DELIVERED: True}} if s.get("delivered")' in src


# ---------------------------------------------------- (8) the expected count from the part's volume and the sizes
FACTS = {"diag_mm": 112.0, "parts": [{"id": "P1", "volume_mm3": 50000.0, "faces": ["F1", "F2", "F3"]}],
         "faces": [{"id": "F1", "kind": "Plane", "area_mm2": 5000.0, "parts": ["P1"], "thickness_mm": 10.0},
                   {"id": "F2", "kind": "Cylinder", "radius_mm": 4.0, "area_mm2": 251.0, "parts": ["P1"]},
                   {"id": "F3", "kind": "Cylinder", "radius_mm": 4.0, "area_mm2": 251.0, "parts": ["P1"]}],
         "edges": [{"id": "E1", "length_mm": 25.0, "parts": ["P1"], "faces": ["F2"]}]}
FIRST = [{"op": "size", "where": ["all"], "size_mm": 3.0},
         {"op": "group", "name": "hole_rings", "faces": ["F2", "F3"]},
         {"op": "size", "where": ["hole_rings"], "size_mm": 1.2}]
CHANGE = [*FIRST, {"op": "size", "where": ["hole_rings"], "size_mm": 0.8}]


def test_finer_sizes_ask_for_more_elements_and_a_bigger_base_for_fewer():
    from meshpipeline.engineer import count_estimate as CE
    first, change = CE.density(FACTS, FIRST), CE.density(FACTS, CHANGE)
    assert 0 < first < change
    coarse = CE.density(FACTS, [{"op": "size", "where": ["all"], "size_mm": 6.0}])
    assert coarse < first
    assert CE.density(FACTS, [*FIRST, {"op": "size", "where": ["E1"], "size_mm": 0.5}]) > first
    assert CE.density(FACTS, [*FIRST, {"op": "graded_size", "from": ["F1"], "near_mm": 1.0, "far_mm": 3.0,
                                       "over_mm": 10.0}]) > first


def test_a_built_mesh_of_the_part_sets_the_scale():
    from meshpipeline.engineer import count_estimate as CE
    # (the walk: mesh 1 measured 32,138; the change, finer at the rings, came out at 46,605)
    lo, hi = CE.expected(FACTS, CHANGE, [(32138, FIRST)])
    mid = 32138 * CE.density(FACTS, CHANGE) / CE.density(FACTS, FIRST)
    assert lo <= mid <= hi and hi / lo < CE.RANGE_CALIBRATED[1] / CE.RANGE_CALIBRATED[0] + 0.05
    assert lo > 32138                                 # (finer than mesh 1: never fewer than it had)
    same = CE.expected(FACTS, FIRST, [(32138, FIRST)])
    assert same[0] <= 32138 <= same[1]


def test_with_no_build_yet_the_part_and_the_sizes_say_it_and_without_facts_nothing():
    from meshpipeline.engineer import count_estimate as CE
    lo, hi = CE.expected(FACTS, FIRST)
    mid = CE.TETS_PER_CUBE * CE.density(FACTS, FIRST)
    assert lo <= mid <= hi
    assert CE.expected({"parts": []}, FIRST) is None
    assert CE.expected({"parts": [{"id": "P1", "volume_mm3": 0}]}, FIRST) is None
    assert CE.expected(None, FIRST) is None            # type: ignore[arg-type]
    # (a build of another kind - its scale far off a tetrahedral mesh's - sets nothing)
    assert CE.expected(FACTS, FIRST, [(10, FIRST)]) == [lo, hi]


def test_counts_are_said_as_a_person_says_them():
    from meshpipeline.engineer import count_estimate as CE
    assert CE._round(32138) == 32000 and CE._round(46605) == 47000 and CE._round(987) == 990 and CE._round(7) == 7


def _session(engine="gmsh", builds=None, controls=CHANGE):
    from meshpipeline.engineer.session import EngineerSession
    me = SimpleNamespace(s={"engine": engine, "builds": builds or {}, "controls": controls},
                         _ensure_scene=lambda: SimpleNamespace(facts=FACTS))
    return EngineerSession._measured_expect(me)


def test_the_session_s_estimate_uses_its_measured_builds_and_only_on_the_tetrahedral_route():
    from meshpipeline.engineer import count_estimate as CE
    built = {"b1": {"ok": True, "elements": 32138, "controls": FIRST, "engine": "gmsh"},
             "b0": {"ok": False, "elements": 999, "controls": FIRST}}
    assert _session(builds=built) == CE.expected(FACTS, CHANGE, [(32138, FIRST)])
    assert _session() == CE.expected(FACTS, CHANGE)
    assert _session(engine="shell") is None and _session(engine="snappy") is None


def test_opus_is_given_the_count_and_the_card_keeps_it():
    from meshpipeline.engineer import prompts, session, tools
    assert 'got["expect_elements_now"] = expect' in inspect.getsource(session.EngineerSession._add)
    for name in ("_t_reply", "_t_state_plan"):
        assert "self._measured_expect() or own" in inspect.getsource(getattr(session.EngineerSession, name))
    assert "expect_elements_now" in inspect.getsource(prompts)
    assert "your own estimate of the element count" not in inspect.getsource(tools)
