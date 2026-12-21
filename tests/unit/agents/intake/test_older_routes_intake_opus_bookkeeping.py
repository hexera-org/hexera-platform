# Responsibility: Verify the intake authority's bookkeeping on a part Opus owns, at the stage before the plan step (no
#       intake approval yet), reads no word of the user's (wave 2, group E): a flow the user states goes on no stage
#       form by rule (D1 - Opus's set_stage_flow does that), "check again" reruns no failed part check by a word list
#       (R5/R10 - Opus's reopen_part_check does), the naming waits only for the route Opus's part is on, Opus's
#       reopen_part_check keeps no line of ours in its conversation (R6/R19), Opus's set_unit stands over a unit the file
#       states (application R12, intake R4), the press sorts no words into run notes (R3), a turn the app writes at the
#       plan step is Opus's (R7), and records kept before Opus owned the part never steer its run (application R17).
# Boundaries: the real intake authority (agents/intake/message) over the in-memory world of test_standard_questionnaire;
#       the part check's store stubbed; no database, no model.
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from test_standard_questionnaire import SID, World, _Model

from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_hold as gh

LOG = logging.getLogger("t")


def _world(monkeypatch, name: str = "car.step") -> World:
    world = World(monkeypatch, _Model())
    world.session.geometry_source = SimpleNamespace(id=world.session.geometry_source_id, owner_id="alice",
                                                    object_key=f"uploads/{name}", sha256="0" * 64, size_bytes=1000,
                                                    original_filename=name, suffix_hint="")
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "confirmed_choice", lambda sid, notes=None: ("solid", ""))
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    return world


async def _accept(world, words: str):
    return await msg.accept(msg.InboundMessage(session_id=SID, owner_id="alice", content=words),
                            session_repo=world.repo, db_factory=world.db, logger=LOG)


def _no_word_rule(monkeypatch):
    def _never(*a, **k):
        raise AssertionError("a word rule read the user's words on Opus's part")
    monkeypatch.setattr(msg, "_stated_flow", _never)
    monkeypatch.setattr(gh, "asks_check_again", _never)


# ------------------------------------------------------------------ D1: no flow on the stage's form by rule
@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["air flows through it", "through it", "the flow goes around the car"])
async def test_a_flow_said_before_the_plan_step_goes_on_no_form_by_rule(monkeypatch, words):
    world = _world(monkeypatch)
    _no_word_rule(monkeypatch)
    out = await _accept(world, "external aero over this car")
    from meshpipeline.application import purpose_map as pm
    world.session.messages = pm.with_route_set(world.session.messages, "external_cfd")   # Opus's set_route (no words route)
    assert EC.owns(world.session) and EC.early_route(world.session) == EC.EARLY_CFD
    out = await _accept(world, words)
    assert out.status is msg.MessageStatus.opus_reads and out.reply == ""
    assert out.stage_flow is None and not out.restage            # Opus's set_stage_flow sets the form, nothing here


# ------------------------------------------------------------- R5 / R10: a failed check reruns on Opus's call only
def _failed_check(monkeypatch) -> list:
    ran: list = []
    monkeypatch.setattr(gh, "hold_applies", lambda sid: "failed")
    monkeypatch.setattr(gh, "rerun_due_now", lambda sid: None)
    monkeypatch.setattr(gh, "retry_step_now", lambda sid: "scout")

    async def _run(db, session, sid, owner, org, step, *, auto):
        ran.append((step, auto))
        return True
    monkeypatch.setattr(gh, "run_check_again", _run)
    return ran


@pytest.mark.asyncio
async def test_check_again_in_words_reruns_nothing_by_rule_on_opus_part(monkeypatch):
    world = _world(monkeypatch, "bracket.step")
    await _accept(world, "stress analysis of this bracket")
    ran = _failed_check(monkeypatch)
    _no_word_rule(monkeypatch)
    n = len(world.session.messages)
    out = await _accept(world, "check again")
    assert out.status is msg.MessageStatus.opus_reads and out.reply == ""
    assert ran == [] and [m["role"] for m in world.session.messages[n:]] == ["user"]


@pytest.mark.asyncio
async def test_a_check_whose_worker_went_away_still_reruns_by_itself_once(monkeypatch):
    world = _world(monkeypatch, "bracket.step")
    await _accept(world, "stress analysis of this bracket")
    ran = _failed_check(monkeypatch)
    monkeypatch.setattr(gh, "rerun_due_now", lambda sid: "naming")
    await _accept(world, "hello?")
    assert ran == [("naming", True)]                               # no word read: the lost worker's one rerun


@pytest.mark.asyncio
async def test_opus_reopen_part_check_runs_a_failed_check_again_and_says_nothing_of_ours(monkeypatch):
    world = _world(monkeypatch, "bracket.step")
    await _accept(world, "stress analysis of this bracket")
    ran = _failed_check(monkeypatch)
    n = len(world.session.messages)
    state, line = await msg.reopen_part_check(SID, "alice", said="try it again", session_repo=world.repo,
                                              db_factory=world.db)
    assert (state, line) == (msg.PART_REOPENED, "") and ran == [("scout", False)]
    assert world.session.messages[n:] == []                       # Opus says it in its own reply

    async def _not_queued(*a, **k):
        return False
    monkeypatch.setattr(gh, "run_check_again", _not_queued)
    state, line = await msg.reopen_part_check(SID, "alice", said="try it again", session_repo=world.repo,
                                              db_factory=world.db)
    assert state == msg.PART_NOT_REOPENED and line == msg.CHECK_NOT_RERUN


def test_the_reopen_tool_takes_a_failed_check(monkeypatch):
    """Opus's reopen_part_check is not refused on a check that did not finish (it has no stage to reopen yet)."""
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.engineer.ws_tools import study_lead as T
    monkeypatch.setattr(gh, "stage_can_reopen", lambda sid: False)
    monkeypatch.setattr(gh, "retry_step_now", lambda sid: "scout")
    monkeypatch.setattr(CR, "quoted", lambda session, said: "")
    monkeypatch.setattr(CX, "current", lambda sid: SimpleNamespace(key="k1"))
    kept: list = []
    monkeypatch.setattr(CR, "ask_part_again", lambda sid, key, **kw: kept.append((key, kw)) or True)
    got = T.reopen_part_check(SimpleNamespace(session_id=SID, t={}), {"said": "check it again", "why": "the check"})
    assert got.get("opens") is True and kept and kept[0][1]["analysis"] == ""
    monkeypatch.setattr(gh, "retry_step_now", lambda sid: None)
    assert "refused" in T.reopen_part_check(SimpleNamespace(session_id=SID, t={}), {"said": "x", "why": "y"})


# ------------------------------------------------------------------- the naming waits for the route, nothing else
@pytest.mark.asyncio
async def test_the_naming_waits_for_the_route_opus_part_is_on(monkeypatch):
    world = _world(monkeypatch, "part.step")
    _no_word_rule(monkeypatch)
    out = await _accept(world, "hi, can you mesh this for me")
    assert EC.owns(world.session) and EC.early_route(world.session) == EC.EARLY_UNSAID
    assert not out.queued_naming and not world.queued                # Opus asks what the mesh is for meanwhile
    from meshpipeline.application import purpose_map as pm
    world.session.messages = pm.with_route_set(world.session.messages, "fea")   # Opus's set_route
    out = await _accept(world, "ok")
    assert out.queued_naming and world.queued


# ------------------------------------------------------------------- R6 / R19: Opus's reopen keeps no line of ours
@pytest.mark.asyncio
async def test_opus_reopen_after_the_stage_keeps_no_hold_line(monkeypatch):
    from test_standard_questionnaire import FEA_DECL, with_declaration
    world = _world(monkeypatch, "bracket.step")
    await _accept(world, "stress analysis of this bracket")
    world.session.messages = with_declaration(world.session.messages, FEA_DECL)   # the stage's Proceed
    world.confirmed = True
    n = len(world.session.messages)
    state, line = await msg.reopen_part_check(SID, "alice", said="actually it's CFD through it",
                                              analysis="internal_cfd", session_repo=world.repo, db_factory=world.db)
    assert state == msg.PART_REOPENED and line == "" and world.restaged == 1
    assert [m for m in world.session.messages[n:] if m.get("role") == "assistant"] == []


# ---------------------------------------------------------------- R12 / R4: Opus's set_unit over a stated unit
def test_a_unit_opus_recorded_is_never_kept_back_by_the_word_rule():
    from meshpipeline.application import unit_change as UC
    from meshpipeline.contracts.geometry_units import LengthUnit, ResolutionBasis
    stated = {"unit": "mm", "basis": ResolutionBasis.file_declared.value}
    assert UC.typed_unit_kept(stated, LengthUnit.inch, "", "chat") is LengthUnit.millimetre    # the kept route's rule
    assert UC.typed_unit_kept(stated, LengthUnit.inch, "", UC.WHERE_OPUS) is None              # Opus's judgement


@pytest.mark.asyncio
async def test_opus_set_unit_reaches_the_change_as_opus_reading(monkeypatch):
    from meshpipeline.application import unit_change as UC
    world = _world(monkeypatch, "bracket.step")
    await _accept(world, "stress analysis of this bracket")
    seen: dict = {}

    async def _change(db, session, *, owner_id, organization_id, unit, session_repo, where="chat", message=""):
        seen.update(where=where, unit=unit)
        return UC.UnitChange(old_unit="mm", new_unit="in", reread=True, file_unit_overridden="mm")
    monkeypatch.setattr(UC, "change_unit", _change)
    from meshpipeline.contracts.geometry_units import LengthUnit
    got = await msg.engineer_unit_change(SID, LengthUnit.inch, session_repo=world.repo, db_factory=world.db)
    assert seen == {"where": UC.WHERE_OPUS, "unit": LengthUnit.inch} and "refused" not in got
    assert got["change"].file_unit_overridden == "mm"


# ------------------------------------------------------------------- R7: a turn the app writes at the plan step
@pytest.mark.asyncio
async def test_a_turn_the_app_writes_at_the_plan_step_is_opus_to_read(monkeypatch):
    from tests.unit.agents.intake import kept_part

    from meshpipeline.application import purpose_map as pm
    # an external flow round the uploaded part at the plan step (Opus's set_route, its plan on the card): the real
    # checks say Opus's part, at the plan step (engineer_chat.applies)
    session = kept_part.session(sid=SID, purpose="external_cfd", dimensionality="3D",
                                messages=pm.with_route_set([{"role": "user", "content": "air round this car"}],
                                                           "external_cfd"),
                                intake_gate={"approval": {"payload": {"mesh_engine": "gmsh",
                                                                      "request_txt": ap.ENGINEER_REQUEST}}})
    assert EC.owns(session) and msg._engineer_session(session)
    for words in (gh.CONTINUE_TEXT, "OK"):
        said = await msg.opus_reads(msg.InboundMessage(session_id=SID, owner_id="alice", content=words),
                                    session, gate=session.intake_gate,
                                    messages=[{"role": "user", "content": words}])
        assert said and said != msg.OPUS_EARLY, words


# ------------------------------------------------------------------- R3: the press sorts no words into run notes
@pytest.mark.asyncio
async def test_the_press_on_opus_part_keeps_no_asks_by_rule(monkeypatch):
    world = _world(monkeypatch, "bracket.step")
    await _accept(world, "stress analysis of this bracket")
    snap = ap.create(owner_id="alice", session_id=str(SID), selection_id="sel", token_id="engineer", canonical={},
                     fingerprint="fp", payload={"mesh_engine": "gmsh", "request_txt": ap.ENGINEER_REQUEST}, summary="s",
                     proposal_revision="r",
                     proposal_msg_count=1)
    world.session.intake_gate = {"approval": snap}

    async def _never(*a, **k):
        raise AssertionError("the press read the user's words on Opus's part")
    monkeypatch.setattr(msg, "keep_asks_since_run", _never)
    why, held = await msg.arm_for_press(SID, "alice", session_repo=world.repo, db_factory=world.db)
    assert why == "" and held is not None
    assert world.session.intake_gate["approval"]["status"] == ap.AWAITING


# -------------------------------------------------- application R17: records from an older route never steer Opus
def test_records_kept_before_opus_owned_the_part_never_reach_its_run(monkeypatch):
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.application import part_matches as PM

    def _never(*a, **k):
        raise AssertionError("a record of the older route was read for Opus's run")
    monkeypatch.setattr(PM, "_read", _never)
    monkeypatch.setattr(SPEC, "load", _never)
    solid = {"purpose": "structural", "dimensionality": "3D", "fea_mesh_as": "solid",
             "model_spec": {"bodies": {"b1": {"treatment": "shell"}}}}           # (a stale spec says shell)
    flow = {"purpose": "external_cfd", "dimensionality": "3D"}
    for state in (solid, flow):
        assert PM.opus_run(state)
        assert PM.for_run(str(SID), [], "", state=state) is None
        assert SPEC.for_run(str(SID), state=state) is None and SPEC.read_for_run(str(SID), state=state) == ""
    shell = {"purpose": "structural", "dimensionality": "3D", "fea_mesh_as": "shell"}
    assert not PM.opus_run(shell) and not PM.opus_run(None)


# ------------------------------------------------------------------- the press is the only consent
def test_the_plan_verifies_whatever_was_typed_since_and_carries_no_engine_choice():
    from meshpipeline.agents.intake import engine_selection as es
    sel = es.select_from_structured_input("gmsh", session_id=str(SID), owner_id="alice", revision="r")
    snap = ap.create(owner_id="alice", session_id=str(SID), selection_id=sel["id"], token_id="engineer",
                     canonical={}, fingerprint="fp", payload={"mesh_engine": "gmsh"}, summary="s",
                     proposal_revision="r", proposal_msg_count=1)
    assert ap.verify(snap, owner_id="alice", session_id=str(SID), selection=sel) == (True, "")   # (no message count)
    assert ap.engineer_payload("fea")["engine_params"] == {}
