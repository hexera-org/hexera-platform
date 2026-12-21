# ruff: noqa: F811 - the fixtures `live` and `route` are imported from the harness
# Responsibility: Verify Opus from the upload on (18 Dec): every message on a part Opus owns goes to Opus at once (the
#   authority's own line for the turn taken back; 19 Dec: at every step, whatever the authority settled); with nothing said of what the mesh is
#   for, Opus is told to ask and no card goes up; Proceed stays off while the part is being read; and a plan Opus made
#   before the intake's plan step gets its approval record at the press, one the approval authority accepts unchanged.
# Boundaries: the route and the press use test_study_lead_proceed_route's harness; the rest is unit-level with fakes.
from __future__ import annotations

import json
import logging
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests._geometry_support import source_ref, source_row

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.api.v1 import chat
from meshpipeline.application import card_press as CP
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.engineer.ws_tools import early_turn

from .test_live_card_rule import _up, live  # noqa: F401
from .test_study_lead_proceed_route import SID, route  # noqa: F401

STEP = source_ref(owner_id="alice", filename="bracket.step", source_id="22222222-2222-4222-8222-222222222222")


STL = SimpleNamespace(suffix_hint=".stl", original_filename="duct.stl")


def _session(**kw) -> SimpleNamespace:
    base = {"id": SID, "owner_id": "alice", "job_id": None, "purpose": "", "messages": [],
            "geometry_source": source_row(STEP), "intake_gate": {}, "intake_patches": [], "dimensionality": ""}
    return SimpleNamespace(**{**base, **kw})


class _Store:
    def __init__(self):
        self.kept: dict[str, bytes] = {}

    def upload_file(self, *, local_path, object_key, content_type=""):
        self.kept[object_key] = open(local_path, "rb").read()

    def get_bytes(self, *, object_key):
        return self.kept[object_key]

    def exists(self, *, object_key):
        return object_key in self.kept


# ------------------------------------------------------------------------------------------------ whose message it is
#: what Opus's set_route kept on the user's message ("" nothing set: no word pattern reads the words - decision 3)
@pytest.mark.parametrize(("words", "analysis", "kw", "want"), [
    ("what is this part?", "", {}, EC.EARLY_UNSAID),
    ("static stress analysis of this bracket", "", {}, EC.EARLY_UNSAID),      # (words alone set nothing)
    ("static stress analysis of this bracket", "fea", {}, EC.EARLY_FEA),
    ("CFD, air flowing around this car", "external_cfd", {}, EC.EARLY_CFD),
    ("a flow, I am not sure which", "cfd", {}, EC.EARLY_UNSAID),
    # 19 Dec: flow through a part, and CFD from a triangle file, are Opus's from the first message too
    ("the water flowing through this pipe", "internal_cfd", {}, EC.EARLY_CFD),
    ("the water flowing through this pipe", "internal_cfd", {"geometry_source": STL}, EC.EARLY_CFD),
    ("air around it", "external_cfd", {"geometry_source": STL}, EC.EARLY_CFD),
    ("a flow", "cfd", {"geometry_source": STL}, EC.EARLY_UNSAID),
    ("what is this part?", "", {"geometry_source": STL}, EC.EARLY_UNSAID),
    # cooling words on an uploaded part: Opus's with the purpose open until it sets it
    ("cooling of this enclosure", "", {}, EC.EARLY_UNSAID),
    # a shell or 2D plane-stress model: Opus's until Opus says it does not mesh it
    ("a shell model with CQUAD4 for Femap", "", {}, EC.EARLY_UNSAID),
    ("a shell model with CQUAD4 for Femap", "off", {}, None),
    ("2D plane stress model of this bracket", "off", {}, None),
    ("what is this part?", "", {"job_id": uuid.uuid4()}, None),
    ("what is this part?", "", {"geometry_source": None}, None),
    ("what is this part?", "", {"geometry_source": SimpleNamespace(suffix_hint=".ecxml", original_filename="b.ecxml")},
     None),
])
def test_the_early_route(monkeypatch, words, analysis, kw, want):
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    messages = [{"role": "user", "content": words}]
    if analysis:
        messages = pm.with_route_set(messages, "fea" if analysis == "off" else analysis, opus=analysis != "off")
    assert EC.early_route(_session(messages=messages, **kw)) == want


def test_the_plan_step_is_not_early(monkeypatch):
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    # an FEA solid Opus set and planned (its approval on the gate): the real plan-step check (applies) holds
    session = _session(purpose="structural", dimensionality="3D",
                       messages=pm.with_route_set([{"role": "user", "content": "static stress of this bracket"}], "fea"),
                       intake_gate={"approval": {"payload": {"mesh_engine": "gmsh"}}})
    assert EC.applies(session) and EC.owns(session)
    assert EC.early_route(session) is None


def test_the_unsaid_purpose_is_kept_for_the_turn_and_the_turn_is_told(monkeypatch):
    from meshpipeline.contracts import object_storage
    store = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
    sid = str(SID)
    EC.mark_early(sid, EC.EARLY_UNSAID)
    assert EC.purpose_unsaid(sid) is True
    assert "WHAT THE MESH IS FOR" in early_turn.purpose_not_said(SimpleNamespace(session_id=sid))
    EC.mark_early(sid, EC.EARLY_FEA)
    assert EC.purpose_unsaid(sid) is False and early_turn.purpose_not_said(SimpleNamespace(session_id=sid)) is None
    EC.mark_early(sid, None)
    assert json.loads(next(iter(store.kept.values())))["route"] == "plan" and EC.purpose_unsaid(sid) is False


# -------------------------------------------------------------------------------------------- the route sends it on
class _Repo:
    def __init__(self, row):
        self.row = row

    async def get_for_owner(self, db, sid, owner, organization_id=None):
        return self.row


@pytest.fixture
def early(monkeypatch):
    """The route on the REAL reading (engineer_chat.owns over purpose_map's own patterns, no stand-in): the session's
    words decide whose part it is; Opus's turn and the authority's take-back are recorded."""
    from contextlib import asynccontextmanager

    from meshpipeline.application import shell_check

    @asynccontextmanager
    async def db():
        yield None
    got = SimpleNamespace(taken=[], asked=[])
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")

    async def take_back(sid, texts, **kw):
        got.taken.extend(texts)
        return 1

    async def reply(*a, **kw):
        got.asked.append(kw)
        return chat.ChatResponse(session_id=SID, reply="", reply_later=True, engineer_reply="k1")
    monkeypatch.setattr(chat, "get_db", db)
    monkeypatch.setattr(msg, "take_back_turn_reply", take_back)
    monkeypatch.setattr(chat, "_engineer_reply", reply)
    return got


async def _send(status, reply: str = "", write_reply: str = "", row=None, **kw):
    outcome = SimpleNamespace(status=status, reply=reply, write_reply=write_reply, restage=False, stage_flow=None,
                              job_id=None, **kw)
    body = SimpleNamespace(content="what is this part?", attachments=(), context=None)
    row = row or _session(messages=[{"role": "user", "content": "what is this part?"}])
    return await chat._opus_turn(outcome, body, _Repo(row), "alice", SID, "", [])


@pytest.mark.parametrize("status", [msg.MessageStatus.geometry_hold, msg.MessageStatus.purpose_question,
                                    msg.MessageStatus.before_route_talk, msg.MessageStatus.proceed,
                                    msg.MessageStatus.unit_question, msg.MessageStatus.requirement,
                                    msg.MessageStatus.plan_question, msg.MessageStatus.approval_deferred,
                                    msg.MessageStatus.yes_nothing_pending])
async def test_every_message_on_opus_s_part_goes_to_opus_at_once(early, status):
    got = await _send(status, reply="I'm reading your part now.")
    assert got is not None and got.engineer_reply == "k1"
    assert early.asked[0]["text"] == "what is this part?" and early.asked[0]["told"] == ""
    assert early.taken == ["I'm reading your part now."]          # (the authority's own line is Opus's to say now)


async def test_a_line_the_route_writes_is_not_taken_back(early):
    await _send(msg.MessageStatus.geometry_hold, reply="fallback", write_reply=msg.STAGE_CHECKING)
    assert early.taken == [] and early.asked


async def test_a_message_while_opus_s_run_goes_is_opus_s_with_the_run(early):
    job = uuid.uuid4()
    outcome = SimpleNamespace(status=msg.MessageStatus.already_dispatched, reply=msg.STILL_RUNNING_REPLY,
                              write_reply="", restage=False, stage_flow=None, job_id=job)
    body = SimpleNamespace(content="how far along is it?", attachments=(), context=None)
    got = await chat._opus_turn(outcome, body, _Repo(_session()), "alice", SID, "", [])
    assert got.engineer_reply == "k1" and early.asked[0]["job_id"] == job and early.taken == []


@pytest.mark.parametrize("words", ["a shell model with CQUAD4 for Femap", "2D plane stress model of this bracket"])
async def test_a_part_with_no_opus_path_keeps_its_own_route(early, words):
    # (Opus read the words and said it does not mesh them: set_route with opus_meshes false)
    row = _session(messages=pm.with_route_set([{"role": "user", "content": words}], "fea", opus=False))
    assert await _send(msg.MessageStatus.geometry_hold, reply="x", row=row) is None
    assert await _send(msg.MessageStatus.geometry_hold, reply="x", row=_session(
        geometry_source=SimpleNamespace(suffix_hint=".ecxml", original_filename="b.ecxml"))) is None
    assert early.asked == [] and early.taken == []


@pytest.mark.parametrize("words", ["CFD, air flowing around this car", "Mesh the water flowing through this pipe for CFD",
                                   "coolant flow through this manifold"])
async def test_a_message_on_an_opus_cfd_part_before_the_plan_step_reaches_opus(early, words):
    # (no intake approval, no job: the stage before the plan step, where the card bug hid)
    analysis = "external_cfd" if "around" in words else "internal_cfd"        # (what Opus's set_route kept)
    row = _session(messages=pm.with_route_set([{"role": "user", "content": words}], analysis), geometry_source=STL)
    assert EC.early_route(row) == EC.EARLY_CFD and not EC.applies(row)
    got = await _send(msg.MessageStatus.geometry_hold, reply="checking your part.", row=row)
    assert got is not None and got.engineer_reply == "k1" and early.asked[0]["text"] == "what is this part?"
    assert early.taken == ["checking your part."]


# --------------------------------------------------------------------------------------- Proceed off while it is read
async def test_proceed_is_off_while_the_part_is_read(live, monkeypatch):
    monkeypatch.setattr(CP, "_reading_marker", lambda sid: {"state": "reading", "since": time.time(),
                                                            "beat": time.time()})
    await _up(live, "plan")
    card = await live.card()
    assert card["can_approve"] is False and card["missing"] == CP.READING_FIRST
    with pytest.raises(HTTPException) as ei:
        await live.press()
    assert ei.value.status_code == 409 and live.jobs == []
    monkeypatch.setattr(CP, "_reading_marker", lambda sid: {"state": "done", "since": 1.0, "seconds": 9})
    assert (await live.card())["can_approve"] is True


# --------------------------------------------------------------------- Opus's card stays up before the plan step
async def test_the_card_opus_put_up_before_the_plan_step_stays_up_on_every_read(live, monkeypatch):
    # 19 Dec, dev and dev-areen: before the intake's plan step the page's GET /chat/card ran the older routes' sync,
    # which found no plan waiting and withdrew Opus's card - so no card ever showed. Opus keeps the card from the upload on.
    # (the REAL owns / early_route on an uploaded STEP whose route Opus set from the words: no stand-in)
    live.repo.row.intake_gate = {}          # (no intake plan waiting: the plan step is not reached)
    live.repo.row.geometry_source = source_row(STEP)
    live.repo.row.messages = pm.with_route_set([{"role": "user", "content": "Mesh this for FEA."}], "fea")
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")
    assert EC.early_route(live.repo.row) == EC.EARLY_FEA and not EC.applies(live.repo.row)
    monkeypatch.setattr(CP, "_reading_marker", lambda sid: {"state": "done", "since": 1.0, "seconds": 9})
    await _up(live, "plan")
    for _ in range(3):
        card = await live.card()
        assert card is not None and card["kind"] == "plan" and card["can_approve"] is True, card


async def test_on_the_kept_shell_route_the_older_sync_still_takes_a_stale_plan_card_back(live, monkeypatch):
    # (card_press.sync_plan serves only the routes with no Opus path: a shell here)
    # (a real shell: Opus read a shell ask and said it does not mesh it - set_route with opus_meshes false)
    # (before the part check is confirmed: no purpose is written yet)
    live.repo.row.intake_gate, live.repo.row.purpose, live.repo.row.dimensionality = {}, "", ""
    live.repo.row.geometry_source = source_row(STEP)
    live.repo.row.messages = pm.with_route_set([{"role": "user", "content": "a shell model with CQUAD4"}], "fea",
                                               opus=False)
    assert EC.owns(live.repo.row) is False
    await _up(live, "plan")
    assert await live.card() is None


# ------------------------------------------------------------------------------- the approval record at the press
@pytest.mark.parametrize("route", [EC.EARLY_FEA, EC.EARLY_CFD])
def test_the_record_made_at_the_press_is_one_the_authority_accepts(route):
    payload = ap.engineer_payload(route, domain="bracket.step")
    snap, sel = ap.create_for_engineer(owner_id="alice", session_id=str(SID), payload=payload, source_ref=STEP,
                                       revision="r1", proposal_msg_count=4)
    assert payload["purpose"] == ("external_cfd" if route == EC.EARLY_CFD else "structural")
    ok, why = ap.verify(ap.rearm(snap, user_msg_count=4), owner_id="alice", session_id=str(SID), selection=sel)
    assert ok, why
    intent = snap["intent_canonical"]
    dispatched = {**payload, "intake_patches": payload["patches"],
                  **{k: intent.get(k, "") for k in ("requested_mesh_fidelity", "effective_mesh_fidelity",
                                                    "mesh_fidelity_source", "fidelity_policy_version")}}
    ap.assert_payload_matches_approval(dispatched, snap, STEP, logger=logging.getLogger(__name__))


async def test_the_press_makes_the_record_for_a_plan_made_before_the_plan_step(monkeypatch):
    from contextlib import asynccontextmanager

    from meshpipeline.application import geometry_materializer as GM
    row = _session(messages=[{"role": "user", "content": "FEA please"}], intake_gate={})
    calls = []

    class Repo(_Repo):
        async def get_for_update(self, db, sid):
            return self.row

        async def append_message(self, db, sid, role, text, extra=None):
            self.row.messages.append({"role": role, "content": text})

        async def set_intake_gate(self, db, sid, gate):
            self.row.intake_gate = gate

        async def set_purpose(self, db, sid, v):
            calls.append(("purpose", v))

        async def set_dimensionality(self, db, sid, v):
            calls.append(("dimensionality", v))

        async def set_input_kind(self, db, sid, v):
            calls.append(("input_kind", v))

    @asynccontextmanager
    async def db():
        class _D:
            async def commit(self):
                return None
        yield _D()

    async def no_run(db, **kw):
        return None

    async def nothing(*a, **k):
        return None

    async def ref(db, session, owner):
        return STEP
    monkeypatch.setattr(EC, "early_route", lambda s: EC.EARLY_FEA)
    monkeypatch.setattr(GM, "source_ref_for_session", ref)
    monkeypatch.setattr(msg, "_last_run", no_run)
    monkeypatch.setattr(msg, "keep_asks_since_run", nothing)
    why, held = await msg.arm_for_press(SID, "alice", session_repo=Repo(row), db_factory=db)
    assert why == "" and held is row
    gate = row.intake_gate
    assert gate["approval"]["status"] == ap.AWAITING and gate["approval"]["payload"]["purpose"] == "structural"
    assert gate["selection"]["id"] == gate["approval"]["selection_id"]
    assert ("purpose", "structural") in calls
    ok, why = ap.verify(gate["approval"], owner_id="alice", session_id=str(SID), selection=gate["selection"])
    assert ok, why


async def test_the_press_on_no_route_of_opus_still_says_there_is_no_plan(monkeypatch):
    from contextlib import asynccontextmanager
    row = _session(intake_gate={})

    class Repo(_Repo):
        async def get_for_update(self, db, sid):
            return self.row

    @asynccontextmanager
    async def db():
        yield None

    async def no_run(db, **kw):
        return None
    monkeypatch.setattr(EC, "early_route", lambda s: None)
    monkeypatch.setattr(msg, "_last_run", no_run)
    why, held = await msg.arm_for_press(SID, "alice", session_repo=Repo(row), db_factory=db)
    assert why == msg.NO_PLAN_AT_PRESS and held is None and row.intake_gate == {}


# ----------------------------------------------------------------------- flow through a part before the plan step
#: the words, with the route Opus's set_route kept on them (flow through the part)
THROUGH = pm.with_route_set([{"role": "user", "content": "Mesh the water flowing through this pipe for CFD"}],
                            "internal_cfd")
AROUND = pm.with_route_set([{"role": "user", "content": "Mesh the water flowing through this pipe for CFD"}],
                           "external_cfd")
OPENINGS = [{"name": "inlet", "type": "inlet", "area_mm2": 314.0}, {"name": "outlet", "type": "outlet",
                                                                    "area_mm2": 314.0}, {"name": "wall", "type": "wall"}]


def test_flow_through_a_part_is_opus_s_set_route_before_the_purpose_is_written():
    # (the words alone set nothing: no pattern reads through or around)
    words = [{"role": "user", "content": "Mesh the water flowing through this pipe for CFD"}]
    assert not EC.early_through(_session(messages=words, geometry_source=STL))
    row = _session(messages=THROUGH, geometry_source=STL)
    assert EC.early_route(row) == EC.EARLY_CFD and EC.purpose_of(row) == "cfd"
    assert EC.early_through(row) and EC.flow_of(row) == {"flow_topology": "internal", "intake_patches": []}
    assert not EC.through_confirmed(row)
    row = _session(messages=THROUGH, geometry_source=STL, intake_patches=OPENINGS)
    assert not EC.through_confirmed(row)                  # (what the file is not confirmed yet: nothing assumed)
    row = _session(messages=THROUGH, geometry_source=STL, intake_patches=OPENINGS, input_kind="solid-body")
    assert EC.through_confirmed(row) and EC.flow_of(row)["intake_patches"] == OPENINGS
    # a purpose written wins over the words: round a body stays round a body
    assert not EC.early_through(_session(messages=THROUGH, purpose="external_cfd"))


def test_the_record_made_at_the_press_through_a_part_carries_its_openings():
    payload = ap.engineer_payload(EC.EARLY_CFD, domain="duct.stl", patches=OPENINGS, through=True,
                                  input_kind="solid-body")
    assert payload["purpose"] == "internal_cfd" and payload["patches"] == OPENINGS
    assert payload["mesh_engine"] == "bodyfit" and payload["input_kind"] == "solid-body"
    with pytest.raises(ValueError):
        ap.engineer_payload(EC.EARLY_CFD, patches=OPENINGS, through=True)      # never an assumed input kind
    snap, sel = ap.create_for_engineer(owner_id="alice", session_id=str(SID), payload=payload, source_ref=STEP,
                                       revision="r1", proposal_msg_count=4)
    ok, why = ap.verify(ap.rearm(snap, user_msg_count=4), owner_id="alice", session_id=str(SID), selection=sel)
    assert ok, why


def test_proceed_waits_for_the_openings_through_a_part():
    assert CP._openings_due(_session(messages=THROUGH, geometry_source=STL)) is True
    assert CP._openings_due(_session(messages=THROUGH, geometry_source=STL, intake_patches=OPENINGS)) is True
    assert CP._openings_due(_session(messages=THROUGH, geometry_source=STL, intake_patches=OPENINGS,
                                     input_kind="solid-body")) is False
    assert CP._openings_due(_session(messages=AROUND, geometry_source=STL)) is False
