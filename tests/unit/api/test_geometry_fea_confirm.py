# Responsibility: Verify the geometry check's FEA path at the route ON THE KEPT ROUTE (a part Opus said it does not
# mesh: its set_route with opus_meshes false, so the real engineer_chat.owns is False and the older stage reads the
# words): the part is served its own stage (`route` "fea" and the `fea` view), is confirmed as a structural solid
# with no fluid, openings or flow, a said shell or a surface file is a shell, and a gap is refused until a shell is
# said. Opus's part is test_older_routes_fea_stage_words / test_older_routes_part_check (this fixture, kept=None).
# Boundaries: the route with the session, the store and the chat turn stood in for; no database.
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.unit.agents.intake import kept_part

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application.geometry_confirmation import declared_case
from meshpipeline.contracts import object_storage

SID = uuid.UUID("dddd1111-2222-4222-b222-eeeeeeeeeeee")


class _Store:
    def __init__(self, objects: dict):
        self.objects = {f"sessions/{SID}/geometry_check/{k}": json.dumps(v).encode() for k, v in objects.items()}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = local_path.read_bytes()

    def delete_object(self, *, object_key):
        self.objects.pop(object_key, None)

    def create_download_url(self, *, object_key, expires_in):
        return "https://example/" + object_key


@pytest.fixture
def stage(monkeypatch):
    """The routes with a session whose user said `words`, a file declared in millimetres, and the
    stored scout of `solids` bodies; returns (session, store). The session is a real upload (kept_part.session), and
    with `kept` (a purpose_map.SET_ANALYSES key, "fea" by default) Opus's set_route with opus_meshes false is kept on the
    user's latest message (kept_part.opus_off; `two_d` for a 2D case), so the real engineer_chat.owns is False: the
    kept route's (a shell, 2D plane stress, a 2D flow) and its word readers answer. `kept=None` leaves the words as
    typed: the part is Opus's (nothing set yet, or what the test sets)."""
    from meshpipeline.api.v1 import chat as chatmod
    from meshpipeline.persistence import session as dbmod
    from meshpipeline.persistence.repositories import session_repository as srmod


    def _with(words, solids=1, *, kept="fea", two_d=False):
        said = [{"role": "user", "content": w} for w in words]
        if kept and said:
            said = list(said)
        own = {} if kept else {"geometry_source": kept_part.step_upload("part.step")}
        session = kept_part.session(sid=SID, messages=said, geometry_interpretation_id=uuid.uuid4(), **own)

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
        monkeypatch.setattr(srmod, "SessionRepository", _Sessions)

        async def _turn(body, owner_id, organization_id):
            return SimpleNamespace(model_dump=lambda mode="json": {"reply": "What will you analyze?"})
        monkeypatch.setattr(chatmod, "chat_message", _turn)
        scout = {"status": "scouted", "named": False, "skin_key": "k", "facts": {
            "size_mm": [200.0, 100.0, 5.0], "scale_to_m": 0.001, "solids": solids, "unit_assumed": False,
            "validity": {"clean": True, "kind": "brep", "summary": "The geometry is clean."},
            "cad_check": {"clean": True, "status": "clean", "summary": "The geometry is clean."}},
            "proposal": {"openings": [], "size_mm": [200.0, 100.0, 5.0], "up_axis": "+z"}}
        store = _Store({"scout.json": scout})
        monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
        return session, store
    return _with


@pytest.mark.asyncio
async def test_a_kept_fea_part_gets_its_own_view(stage):
    # (clean-out wave 5: the route chosen from the words before any set_route went - with the upload and nothing set,
    # the part is Opus's and its stage is Opus's route: test_older_routes_part_check / test_older_routes_fea_stage_words)
    session, _ = stage(["stress testing"])
    assert not EC.owns(session)                                   # Opus said it does not mesh it: the kept route
    served = await route.get_check(SID, "alice", "org-1")
    assert served["route"] == "fea"
    assert served["fea"]["bodies"] == 1 and served["fea"]["clean"] is True and "assembly" not in served["fea"]
    assert served["proposal"]["unit"] == "mm"
    session, _ = stage(["airflow over it, a 2D section"], kept="cfd", two_d=True)
    assert not EC.owns(session)                                   # a 2D flow: the kept 2D route
    assert (await route.get_check(SID, "alice", "org-1"))["route"] == "flow"


@pytest.mark.asyncio
async def test_an_fea_part_is_confirmed_as_a_structural_solid_with_no_flow(stage):
    session, store = stage(["stress testing"])
    kept_part.assert_kept(session)
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm", size_mm=[200.0, 100.0, 5.0],
                                                         scale_to_m=0.001), "alice", "org-1")
    assert out["patches"] == []
    assert declared_case([{"role": "assistant", "content": out["message"]}]) == ("structural", "solid-body")
    assert "One body." in out["message"] and "No problem found so far." in out["message"]
    assert session.input_kind == "solid-body"
    record = json.loads(store.objects[f"sessions/{SID}/geometry_check/confirmed.json"])
    assert record["check_mode"] == "fea" and record["flow"] is None and record["openings"] == []


@pytest.mark.asyncio
async def test_a_file_of_several_bodies_is_confirmed_as_an_assembly_whose_joins_are_opus_s(stage):
    # (clean-out, 20 Dec: the form sends no join, pair or size, and no rule default is written for the run - on Opus's
    # solid the joins are its set_joints; the older shell route's rule joins are its own: fea_driver.connection_of)
    from meshpipeline.application import fea_check

    session, store = stage(["static stress"], solids=3)
    kept_part.assert_kept(session)
    out = await route.confirm_check(SID, route.ConfirmIn(unit="mm"), "alice", "org-1")
    assert "3 bodies." in out["message"] and "An assembly of several parts, meshed together as solids." in out["message"]
    assert "Parts connected" not in out["message"]
    record = json.loads(store.objects[f"sessions/{SID}/geometry_check/confirmed.json"])
    for rule_default in ("fea_connection", "fea_gap_joins", "fea_pairs", "fea_plan", "fea_shell_elements"):
        assert rule_default not in record
    # (the stage's old join readers are gone: the run leaves fea_connection / fea_gap_joins / fea_pairs unset and
    # engines/fea_driver reads its own defaults)
    from meshpipeline.engines import fea_driver as FD
    assert FD.connection_of({}) == fea_check.DEFAULT_CONNECTION and FD.gap_joins_of({}) is fea_check.DEFAULT_GAP_JOINS


def _cad(store, status=None):
    """The stored check as a STEP part (a mid-surface can be extracted), with a shell check status."""
    key = f"sessions/{SID}/geometry_check/scout.json"
    scout = json.loads(store.objects[key])
    scout["facts"]["source_format"] = "step"
    store.objects[key] = json.dumps(scout).encode()
    if status is not None:
        store.objects[f"sessions/{SID}/geometry_check/shell/status.json"] = json.dumps(status).encode()


_SHELL_PART = {"status": "ready", "scale_to_m": 0.001, "summary": {
    "bodies": [{"body": "Part_1", "verdict": "shell"}], "share": 0.97, "t_min_mm": 2.0, "t_max_mm": 2.0,
    "solid_regions": [], "open_edges": 0, "open_places": [], "open_at_mm": [], "overlay": True,
    "t_min_drawn_mm": 2.0, "t_max_drawn_mm": 2.0}}


def _named(store):
    """The FEA naming has landed: its reading of the words is stored with the facts."""
    key = f"sessions/{SID}/geometry_check/scout.json"
    scout = json.loads(store.objects[key])
    scout["facts"]["mesh_as_words"] = {"value": "", "by": "", "why": "no mesh-as words"}
    store.objects[key] = json.dumps(scout).encode()


# ---------------------------------------------------------------------------------- SURF-1/4/6: a surface file
_SHEET = {"kind": "surface", "why": "it holds no solid and its faces do not close: the open edges span 74% of the "
          "surface", "faces": 11, "sheets": 1, "open_share": 0.74, "sew_tolerance_mm": 0.019, "free_edges": 14,
          "unmet_edges": 0, "size_mm": 149.0}


def _surface_file(store, reading):
    """The stored check as a STEP file with no solid whose faces do not close, measured (its surface reading kept)."""
    key = f"sessions/{SID}/geometry_check/scout.json"
    scout = json.loads(store.objects[key])
    scout["facts"].update(source_format="step", solids=0, validity={
        "clean": False, "kind": "brep", "summary": "The geometry is not clean: the surface is not closed",
        "reasons": [{"code": "open_shell", "severity": "error", "message": "the surface is not closed"}]},
        fea_measure={"measured": True, "bodies": 1, "surface_model": reading},
        mesh_as_words={"value": "", "by": "", "why": "no mesh-as words"})
    store.objects[key] = json.dumps(scout).encode()
