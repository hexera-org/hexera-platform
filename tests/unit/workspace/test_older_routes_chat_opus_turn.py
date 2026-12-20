# Responsibility: Verify OPUS GOVERNS EVERY STEP ON ITS PART (19 Dec, older-routes clean-out, chat): on a part Opus owns
#   (engineer_chat.owns) every chat turn goes to Opus - before the plan step (geometry_source set, no intake approval,
#   no job) where the older stage lines leaked, the plan step's and a run's too - with the authority's line taken back,
#   Opus told what the authority's bookkeeping did (the part check opened again, the stage's flow set) and the console's
#   restage / stage_flow kept; Opus not answering is said plainly and the message kept for it, never an older line;
#   Opus's brief is the engineer flag alone; every turn marks the route it is asked on; the check goes on by itself on
#   an early CFD part. The routes with no Opus path (a shell here) keep their own replies.
# Boundaries: the real chat turn (api/v1/chat._chat_turn) with the message authority, the intake turn and Opus's queue
#   faked; the real engineer_chat.owns over test_opus_owns's `solid` reading.
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("meshpipeline.application.study_service")

from tests._geometry_support import source_ref, source_row  # noqa: E402

from meshpipeline.agents.intake import message as msg  # noqa: E402
from meshpipeline.api.v1 import chat  # noqa: E402
from meshpipeline.application import chat_attachments as CA  # noqa: E402
from meshpipeline.application import engineer_chat as EC  # noqa: E402
from meshpipeline.application import purpose_map as pm  # noqa: E402
from meshpipeline.application import shell_check  # noqa: E402

SID = uuid.UUID("44444444-4444-4444-8444-444444444444")
STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="55555555-5555-4555-8555-555555555555")
HOLD_LINE = "I'll show the part on the check beside the chat - confirm it there."


def _session(**kw) -> SimpleNamespace:
    """Before the plan step: an upload, no intake approval, no job."""
    base = {"id": SID, "owner_id": "alice", "job_id": None, "purpose": "", "geometry_source": source_row(STEP),
            "messages": [{"role": "user", "content": "Structural FEA of this bracket"}], "intake_gate": {},
            "intake_patches": [], "dimensionality": "", "user_notes": [], "request_txt": None, "review_brief_txt": "",
            "domain": "", "mesh_engine": "", "engine_params": {}, "input_kind": "", "requested_mesh_fidelity": None}
    return SimpleNamespace(**{**base, **kw})


@pytest.fixture
def part(monkeypatch):
    """The words say an FEA solid; the stage leaves the part a solid (Opus's) or a shell (no Opus path)."""
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FEA))
    monkeypatch.setattr(pm, "solid_fea", lambda r, m: r.route == pm.ROUTE_FEA)
    got = SimpleNamespace(mesh_as="solid", row=_session(), taken=[], asked=[], held=[], said=[], keys=["k1"],
                          outcome=None, intake=None)
    monkeypatch.setattr(shell_check, "confirmed_choice", lambda sid, notes=None: (got.mesh_as, ""))

    class Repo:
        async def get_for_owner(self, db, sid, owner, organization_id=None):
            return got.row

        async def append_message(self, db, sid, role, content, extra=None):
            got.said.append(content)

    @asynccontextmanager
    async def db():
        yield SimpleNamespace(commit=AsyncMock())

    async def accept(inbound, **kw):
        return got.outcome

    async def take_back(sid, texts, **kw):
        got.taken.extend(t for t in texts if t)
        return 1

    def ask(session, **kw):
        got.asked.append(kw)
        return got.keys.pop(0) if got.keys else ""

    from meshpipeline.persistence.repositories import session_repository as SR
    monkeypatch.setattr(SR, "SessionRepository", Repo)
    monkeypatch.setattr(chat, "get_db", db)
    monkeypatch.setattr(msg, "accept", accept)
    monkeypatch.setattr(msg, "take_back_turn_reply", take_back)
    monkeypatch.setattr(chat, "_keep_unasked_before", AsyncMock())
    monkeypatch.setattr(chat, "_go_on_by_itself", AsyncMock(return_value=False))
    monkeypatch.setattr(chat, "_send_waiting", AsyncMock())
    monkeypatch.setattr(chat, "_no_card_yet", AsyncMock(return_value=False))
    monkeypatch.setattr(chat, "_live_card", AsyncMock(return_value=None))
    monkeypatch.setattr(CA, "resolve", lambda s, a: [])
    monkeypatch.setattr(EC, "answering", lambda sid: False)
    monkeypatch.setattr(EC, "ask", ask)
    monkeypatch.setattr(EC, "hold", lambda sid, **kw: got.held.append(kw) or "k-held")
    return got


def _outcome(status=msg.MessageStatus.geometry_hold, **kw):
    base = {"status": status, "reply": HOLD_LINE, "write_reply": "", "restage": False, "stage_flow": None,
            "job_id": None, "session": None, "answered": status in (msg.MessageStatus.geometry_hold,
                                                                    msg.MessageStatus.purpose_question,
                                                                    msg.MessageStatus.unit_question),
            "awaiting_confirmation": False, "previous_run": None, "chat": False}
    return SimpleNamespace(**{**base, **kw})


async def _turn(part, text="actually it is CFD, air flowing through it"):
    body = chat.ChatMessageWithContext(session_id=SID, content=text)
    return await chat._chat_turn(body, "alice", "", "")


# ------------------------------------------------------------------------- 1. the stage opened again, before the plan
async def test_a_restage_before_the_plan_step_is_opus_s_turn_and_the_stage_still_opens(part):
    part.outcome = _outcome(restage=True)
    got = await _turn(part)
    assert EC.owns(part.row) and not EC.applies(part.row)              # (before the plan step, Opus's part)
    assert got.engineer_reply == "k1" and got.reply == "" and got.restage is True
    assert part.taken == [HOLD_LINE]                                    # (the older stage line never shows)
    assert part.asked[0]["text"] == "actually it is CFD, air flowing through it"
    assert part.asked[0]["told"] == chat.REOPENED_NOTE                  # (Opus knows the check is open again)


async def test_the_stage_s_flow_set_before_the_plan_step_is_opus_s_turn_and_the_form_is_still_set(part):
    flow = {"flow": "internal", "input_kind": "solid"}
    part.outcome = _outcome(stage_flow=flow)
    got = await _turn(part, "through it")
    assert got.engineer_reply == "k1" and got.stage_flow == flow and part.taken == [HOLD_LINE]
    assert "flows through the part" in part.asked[0]["told"] and "solid" in part.asked[0]["told"]


async def test_on_a_kept_route_the_restage_keeps_its_own_line(part):
    part.mesh_as = "shell"
    part.outcome = _outcome(restage=True)
    got = await _turn(part)
    assert not EC.owns(part.row)
    assert got.reply == HOLD_LINE and got.restage is True and part.asked == [] and part.taken == []


# --------------------------------------------------------------- 2. every status on Opus's part, no older reply at all
@pytest.mark.parametrize("status", list(set(msg.MessageStatus) - {msg.MessageStatus.not_found}))
async def test_every_turn_on_opus_s_part_before_the_plan_step_goes_to_opus(part, monkeypatch, status):
    async def never(*a, **k):
        raise AssertionError("an older route's reply ran on Opus's part")
    for name in ("_requirement_reply", "_question_reply", "_while_running_reply", "_while_checking_reply",
                 "_before_route_reply", "_send_back", "_read_kept_notes"):
        monkeypatch.setattr(chat, name, never)
    import meshpipeline.agents.intake.agent as intake_agent
    monkeypatch.setattr(intake_agent, "node_intake", never)
    running = status is msg.MessageStatus.already_dispatched
    part.outcome = _outcome(status, job_id=uuid.uuid4() if running else None, session=part.row)
    got = await _turn(part, "what is this part?")
    assert got.engineer_reply == "k1" and part.asked[0]["text"] == "what is this part?"
    assert part.taken == ([] if running else [HOLD_LINE])
    assert part.asked[0].get("running", False) is running


async def test_opus_already_spoke_and_the_intake_s_plan_reply_never_shows(part, monkeypatch):
    # (the node_intake turn: before 19 Dec a part whose Opus had spoken got the intake's plan reply)
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k0", "status": "done", "reply": "Here is what I see."})
    import meshpipeline.agents.intake.agent as intake_agent
    monkeypatch.setattr(intake_agent, "node_intake", AsyncMock(side_effect=AssertionError("the intake answered")))
    part.outcome = _outcome(msg.MessageStatus.proceed, reply="", answered=False, session=part.row)
    got = await _turn(part, "static stress, 2 mm elements")
    assert got.engineer_reply == "k1" and part.asked[0]["text"] == "static stress, 2 mm elements"


async def _intake_turn(part, monkeypatch, *, becomes: str):
    import meshpipeline.agents.intake.agent as intake_agent

    async def node_intake(state):
        part.mesh_as = becomes                       # (the turn settles the route)
        return {"messages": [{"role": "assistant", "content": "Here's the plan. Press Proceed."}],
                "then_ask": "Air at 20 m/s - OK?"}
    monkeypatch.setattr(intake_agent, "node_intake", node_intake)
    monkeypatch.setattr(msg, "persist_turn", AsyncMock())
    monkeypatch.setattr(chat, "_brief", AsyncMock(return_value=None))
    part.mesh_as = "shell"
    part.outcome = _outcome(msg.MessageStatus.proceed, reply="", answered=False, session=part.row)
    return await _turn(part, "mesh it")


async def test_a_part_that_becomes_opus_s_in_the_plan_turn_gets_opus_s_plan_and_never_the_intake_s(part, monkeypatch):
    monkeypatch.setattr(EC, "owed", lambda sid: {"key": "k0", "status": "done"})      # (Opus has spoken before)
    got = await _intake_turn(part, monkeypatch, becomes="solid")
    assert got.engineer_reply == "k1" and got.reply == "" and part.asked[0]["first"] is True
    assert part.taken == ["Here's the plan. Press Proceed.", "Air at 20 m/s - OK?"]


async def test_on_a_kept_route_the_intake_s_plan_reply_stays(part, monkeypatch):
    got = await _intake_turn(part, monkeypatch, becomes="shell")
    assert got.reply == "Here's the plan. Press Proceed." and got.engineer_reply is None
    assert part.asked == [] and part.taken == []


# ---------------------------------------------------------------------------------------- 3. Opus not answering
async def test_opus_not_answering_is_said_plainly_and_the_message_kept_for_it(part):
    part.keys = ["", ""]
    part.outcome = _outcome(restage=True)
    got = await _turn(part)
    assert len(part.asked) == 2                                          # (asked once more)
    assert part.held and part.held[0]["text"].startswith("actually it is CFD") \
        and chat.REOPENED_NOTE in part.held[0]["text"]                  # (kept for Opus, with what the app did)
    assert got.reply == EC.OPUS_DOWN and part.said == [EC.OPUS_DOWN] and part.taken == [HOLD_LINE]


async def test_with_nowhere_to_keep_it_the_user_is_asked_to_send_it_again(part, monkeypatch):
    part.keys = ["", ""]
    monkeypatch.setattr(EC, "hold", lambda sid, **kw: "")
    part.outcome = _outcome()
    got = await _turn(part, "hello")
    assert got.reply in (EC.NO_ANSWER, EC.NO_PLAN_YET) and part.said == [got.reply]


# -------------------------------------------------------------------------------------------- 4. Opus's brief
async def test_opus_s_brief_before_the_plan_step_is_the_engineer_flag_alone(part, monkeypatch):
    waits = {"kind": "plan", "state": "waiting", "can_approve": True}
    monkeypatch.setattr(chat, "build_brief", lambda *a, **k: (_ for _ in ()).throw(AssertionError("older card built")))
    got = await chat._brief(part.row, "alice", waits)
    assert got == {"mesh_plan": {"engineer": True}, "title": "Single mesh"}
    assert await chat._history_brief(part.row, "alice", waits) == got


async def test_a_kept_route_s_brief_keeps_its_proceed_line(part, monkeypatch):
    from meshpipeline.agents.intake import approval as ap
    from meshpipeline.application import part_matches as PM
    part.mesh_as = "shell"
    monkeypatch.setattr(PM, "view", lambda s, owner_id="": None)
    monkeypatch.setattr(chat, "build_brief", lambda s, **k: {"purpose": "structural"})
    got = await chat._brief(_session(request_txt="mesh it"), "alice",
                            {"kind": "plan", "state": "waiting", "can_approve": True})
    assert got["proceed_ask"] == ap.PROCEED_ASK and "mesh_plan" not in got


# ------------------------------------------------------------------------- 5. every turn marks the route it is on
def test_every_turn_asked_marks_its_route_and_carries_what_the_app_did(monkeypatch):
    # (a held message, a turn nobody typed and a typed one all go through ask: none reads an earlier turn's route)
    from meshpipeline.contracts import geometry_check as seam
    marked, sent = [], []
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FEA))
    monkeypatch.setattr(pm, "solid_fea", lambda r, m: True)
    monkeypatch.setattr(shell_check, "confirmed_choice", lambda sid, notes=None: ("solid", ""))
    monkeypatch.setattr(EC, "mark_early", lambda sid, route: marked.append(route))
    monkeypatch.setattr(EC, "owed", lambda sid: None)
    monkeypatch.setattr(EC, "_write_owed", lambda sid, row: None)
    monkeypatch.setattr(seam, "enqueue_engineer_talk", lambda **kw: sent.append(kw) or True)
    assert EC.ask(_session(), owner_id="alice", text="what is this?", told=chat.REOPENED_NOTE, key="k7") == "k7"
    assert marked == [EC.EARLY_FEA] and sent[0]["text"] == "what is this?\n\n" + chat.REOPENED_NOTE
    # (at the plan step, or a run going: the plan route)
    EC.ask(_session(job_id=uuid.uuid4()), owner_id="alice", text="finer", key="k8")
    assert marked[-1] is None and sent[-1]["text"] == "finer"


async def test_a_held_message_goes_on_to_opus_told_the_check_is_open_again(part, monkeypatch):
    # (before 19 Dec a message held while Opus answered was dropped when that answer opened the part check again)
    async def collect(*a, **kw):
        return {"status": "done"}

    async def take(*a, **kw):
        return {"key": "k2", "rows": [{"text": "and make the fillets finer"}]}
    dropped = []
    monkeypatch.setattr(chat, "_send_waiting", _REAL_SEND_WAITING)
    monkeypatch.setattr(EC, "waiting_ready", lambda sid: {"after": "k1"})
    monkeypatch.setattr(EC, "collect", collect)
    monkeypatch.setattr(chat, "_after_reply", AsyncMock(return_value={"restage": True}))
    monkeypatch.setattr(msg, "take_waiting_message", take)
    monkeypatch.setattr(EC, "drop_waiting", lambda sid: dropped.append(sid))
    await chat._send_waiting(SID, _repo(part), "alice")
    assert not dropped and part.asked[0]["text"] == "and make the fillets finer"
    assert part.asked[0]["told"] == chat.REOPENED_NOTE and part.asked[0]["key"] == "k2"


def _repo(part):
    class Repo:
        async def get_for_owner(self, db, sid, owner, organization_id=None):
            return part.row
    return Repo()


_REAL_SEND_WAITING = chat._send_waiting


# ------------------------------------------------------------------------- 6. the check goes on by itself, CFD too
async def test_the_check_goes_on_by_itself_on_an_early_cfd_part_and_not_on_a_kept_route(part, monkeypatch):
    from meshpipeline.agents.intake import reply_writer as RW
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import check_by_itself as CB
    monkeypatch.setattr(chat, "_go_on_by_itself", _REAL_GO_ON)
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FLOW,
                                                                              topology="external"))
    monkeypatch.setattr(RW, "check_confirmed", lambda sid, *a: False)
    monkeypatch.setattr(CP, "part_reading", lambda sid: {"state": "done"})
    went = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(CB, "confirm_if_free", went)
    part.row = _session(messages=[{"role": "user", "content": "CFD, air around this car"}])
    assert EC.early_route(part.row) == EC.EARLY_CFD and not EC.solid_path(part.row)
    assert await chat._go_on_by_itself(SID, "alice", "", _repo(part)) is True and went.await_count == 1
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_ELECTRONICS))
    assert await chat._go_on_by_itself(SID, "alice", "", _repo(part)) is False and went.await_count == 1


_REAL_GO_ON = chat._go_on_by_itself
