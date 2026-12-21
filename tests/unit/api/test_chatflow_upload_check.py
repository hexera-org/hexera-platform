# Responsibility: Verify that on a part Opus owns the upload and the part check stay out of the chat (chat flow, 20 Dec):
#   the upload says exactly "Got your part.", and a check confirmed afterwards (the server no longer confirms it by
#   itself: application/check_by_itself is gone) is silent bookkeeping: no "✓ Confirmed" declaration, no "I confirmed the geometry check. Go on." turn, nothing
#   queued for Opus; Proceed does not wait on it. A route no Opus path owns keeps its declaration in the chat.
# Boundaries: the routes with the session, the store and the database stood in for; no worker, no model.
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.unit.agents.intake import kept_part

from meshpipeline.api.v1 import geometry as route
from meshpipeline.api.v1 import upload as upload_mod
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import purpose_map as pm
from meshpipeline.contracts import object_storage

SID = uuid.UUID("c4c4c4c4-1111-4222-b333-444455556666")
PART = "Got your part."
SAID = "FEA, static stress, figure out a good mesh"


def test_the_upload_line_on_an_opus_part_is_exactly_got_your_part():
    assert upload_mod.PART_RECEIVED == PART
    for name in ("bracket.step", "car.stl", "pipe.igs"):
        assert upload_mod.upload_greeting(SID, suffix=name[name.rindex("."):], filename=name) == PART, name
    # an ECXML thermal model is no Opus path's: its older intake keeps its own sentence
    assert upload_mod.upload_greeting(SID, suffix=".ecxml", filename="box.ecxml") == upload_mod.UPLOAD_ACKNOWLEDGEMENT


class _Store:
    def __init__(self, objects: dict):
        self.objects = {f"sessions/{SID}/geometry_check/{k}": json.dumps(v).encode() for k, v in objects.items()}

    def exists(self, *, object_key):
        return object_key in self.objects

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = local_path.read_bytes()

    def put_bytes(self, *, object_key, data, **_):
        self.objects[object_key] = data

    def delete_object(self, *, object_key):
        self.objects.pop(object_key, None)

    def create_download_url(self, *, object_key, expires_in):
        return "https://example/" + object_key


@pytest.fixture
def part(monkeypatch):
    """A STEP part (Opus's from the upload on, or an ECXML model's route when `suffix` says so) whose chat holds the
    upload line and the user's one message, its check read and ready on the FEA stage. Records every chat turn and
    every turn queued for Opus."""
    from meshpipeline.api.v1 import chat as chatmod
    from meshpipeline.contracts import geometry_check as GC
    from meshpipeline.persistence import session as dbmod
    from meshpipeline.persistence.repositories import session_repository as srmod

    turns: list = []
    queued: list = []

    def _with(suffix=".step"):
        session = SimpleNamespace(
            id=SID, job_id=None, owner_id="alice", organization_id=None, purpose="", dimensionality="",
            input_kind=None, intake_patches=[], user_notes=[], intake_gate={},
            geometry_source_id=uuid.uuid4(), geometry_interpretation_id=uuid.uuid4(),
            geometry_source=SimpleNamespace(suffix_hint=suffix, original_filename=f"bracket{suffix}"),
            # (the route is Opus's set_route on the user's message: no code reads "FEA" from the words - clean-out)
            messages=pm.with_route_set([{"role": "assistant", "content": PART}, {"role": "user", "content": SAID}],
                                       "fea"))

        async def _owned(session_id, owner_id, organization_id):
            return session
        monkeypatch.setattr(route, "_owned_session", _owned)

        async def _interp(db, sess, owner_id, organization_id):
            return {"interpretation_id": "i1", "geometry_source_id": "s1", "unit": "mm",
                    "scale_to_metres": 0.001, "basis": "file_declared", "evidence": "declared in the file"}
        monkeypatch.setattr(gh, "interpretation_payload", _interp)

        @asynccontextmanager
        async def _db():
            yield SimpleNamespace(commit=AsyncMock())
        monkeypatch.setattr(dbmod, "get_db", _db)

        class _Sessions:
            async def get_for_owner(self, db, session_id, owner_id, organization_id=""):
                return session

            async def append_message(self, db, session_id, role, content):
                session.messages = [*session.messages, {"role": role, "content": content}]
        monkeypatch.setattr(srmod, "SessionRepository", _Sessions)

        async def _turn(body, owner_id, organization_id):
            turns.append(body.content)
            return SimpleNamespace(model_dump=lambda mode="json": {"reply": "a reply nobody asked for",
                                                                    "engineer_reply": "k-unasked"})
        monkeypatch.setattr(chatmod, "chat_message", _turn)
        monkeypatch.setattr(GC, "enqueue_engineer_talk", lambda **kw: queued.append(kw) or True)
        scout = {"status": "scouted", "named": False, "skin_key": "k", "facts": {
            "size_mm": [200.0, 100.0, 5.0], "scale_to_m": 0.001, "solids": 1, "unit_assumed": False,
            "validity": {"clean": True, "kind": "brep", "summary": "The geometry is clean."},
            "cad_check": {"clean": True, "status": "clean", "summary": "The geometry is clean."}},
            "proposal": {"openings": [], "size_mm": [200.0, 100.0, 5.0], "up_axis": "+z", "unit": "mm"}}
        store = _Store({"scout.json": scout})
        monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
        return session, store
    return _with, turns, queued


def _said(session) -> list[tuple[str, str]]:
    return [(m["role"], m["content"]) for m in session.messages if m.get("role") in ("assistant", "user")]


def _confirmed(store) -> dict:
    return json.loads(store.objects[f"sessions/{SID}/geometry_check/confirmed.json"])


@pytest.mark.asyncio
async def test_the_page_s_confirm_on_an_opus_part_says_nothing_and_starts_no_turn(part):
    make, turns, queued = part
    session, store = make()
    assert EC.owns(session)
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm", size_mm=[200.0, 100.0, 5.0], scale_to_m=0.001),
                                    "alice", "org-1")
    assert out["ok"] is True and out["message"] == "" and out["next"] is None and "continued_with" not in out
    assert _said(session) == [("assistant", PART), ("user", SAID)]      # no "✓ Confirmed" block, no "Go on"
    assert turns == [] and queued == []
    # the bookkeeping stands: the stored copy (with its declaration, for the run's readers) and what the file is
    record = _confirmed(store)
    assert record["check_mode"] == "fea" and record["message"]
    assert session.input_kind == "solid-body"


@pytest.mark.asyncio
async def test_a_second_confirm_on_an_opus_part_says_nothing_either(part):
    make, turns, queued = part
    session, _store = make()
    for _ in range(2):
        out = await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
        assert out["message"] == "" and out["next"] is None
    assert _said(session) == [("assistant", PART), ("user", SAID)] and turns == [] and queued == []


def test_nothing_confirms_the_check_by_itself_any_more():
    import importlib.util
    assert importlib.util.find_spec("meshpipeline.application.check_by_itself") is None
    assert not hasattr(route, "BY_SERVER") and not hasattr(route, "confirm_measured")


@pytest.mark.asyncio
async def test_an_amend_on_an_opus_part_says_nothing_either(part):
    make, turns, _queued = part
    session, store = make()
    await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm", amend=True), "alice", "org-1")
    assert out["amended"] is True and out["message"] == ""
    assert _said(session) == [("assistant", PART), ("user", SAID)] and turns == []


@pytest.mark.asyncio
async def test_a_route_no_opus_path_owns_keeps_its_declaration_and_its_turn(part):
    # (the older intake reads the declaration back from the conversation; its confirm still picks the chat up)
    make, turns, _queued = part
    session, _store = make()
    # Opus routed the part to a route it does not mesh (set_route, opus_meshes false): the real check says not Opus's
    session.messages = kept_part.opus_off([{"role": "assistant", "content": PART}, {"role": "user", "content": SAID}])
    kept_part.assert_kept(session)
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    assert out["message"] and out["message"] in [m["content"] for m in session.messages]
    assert turns == [gh.CONTINUE_TEXT]


@pytest.mark.asyncio
async def test_proceed_on_an_opus_fea_plan_needs_no_confirmed_check(part, monkeypatch):
    # what Proceed needs (card_press.missing): Opus not answering, the part read, no run or study going, the unit known -
    # and, for flow THROUGH a part only, the openings the user confirmed (OPENINGS_FIRST). Never the check confirmed.
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import card_rule as CR
    make, _turns, _queued = part
    session, store = make()
    monkeypatch.setattr(CP, "_opus_answering", lambda sid: False)
    monkeypatch.setattr(CP, "part_reading", lambda sid: {"state": "done"})
    from meshpipeline.application import study_lead as LEAD
    monkeypatch.setattr(LEAD, "running_study", lambda sid: "")
    row = {"kind": "plan", "state": CR.WAITING}
    db_factory = None                                  # no job: nothing is read from the database
    assert f"sessions/{SID}/geometry_check/confirmed.json" not in store.objects
    assert await CP.missing(session, row, db_factory=db_factory) == ""
    await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")     # silent, as above
    assert await CP.missing(session, row, db_factory=db_factory) == ""


@pytest.mark.asyncio
async def test_proceed_through_a_part_waits_for_the_openings_the_silent_confirm_records(part, monkeypatch):
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import card_rule as CR
    make, _turns, _queued = part
    session, _store = make()
    monkeypatch.setattr(CP, "_opus_answering", lambda sid: False)
    monkeypatch.setattr(CP, "part_reading", lambda sid: {"state": "done"})
    monkeypatch.setattr(EC, "early_route", lambda s: EC.EARLY_CFD)
    monkeypatch.setattr(EC, "early_through", lambda s: True)
    row = {"kind": "plan", "state": CR.WAITING}
    assert await CP.missing(session, row, db_factory=None) == CP.OPENINGS_FIRST
    # what the confirm writes on the session (input_kind, intake_patches) is all the press reads
    session.input_kind = "body-surface"
    session.intake_patches = [{"name": "in", "type": "inlet"}, {"name": "out", "type": "outlet"}]
    from meshpipeline.application import study_lead as LEAD
    monkeypatch.setattr(LEAD, "running_study", lambda sid: "")
    assert await CP.missing(session, row, db_factory=None) == ""


@pytest.mark.asyncio
async def test_the_openings_and_unit_lines_on_an_opus_part_point_to_the_chat(part, monkeypatch):
    """engineer R1 / R2 (wave 11): on Opus's part the page takes no opening and has no unit box, so what the card
    lacks is told to Opus in the chat; the kept routes keep the unit box line."""
    from meshpipeline.agents.intake import unit_clarification as uc
    from meshpipeline.application import card_press as CP
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application import study_lead as LEAD
    make, _turns, _queued = part
    session, _store = make()
    assert EC.owns(session)
    monkeypatch.setattr(CP, "_opus_answering", lambda sid: False)
    monkeypatch.setattr(CP, "part_reading", lambda sid: {"state": "done"})
    monkeypatch.setattr(LEAD, "running_study", lambda sid: "")
    session.geometry_interpretation_id = None          # no unit bound yet
    assert uc.needs_confirmation(session)
    row = {"kind": "plan", "state": CR.WAITING}
    assert await CP.missing(session, row, db_factory=None) == CP.UNIT_TO_OPUS
    for line in (CP.OPENINGS_FIRST, CP.UNIT_TO_OPUS):
        assert "Opus in the chat" in line and "Mark " not in line and "unit box" not in line, line
