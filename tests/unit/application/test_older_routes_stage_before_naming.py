# Responsibility: Verify the part check before its naming lands, on a part Opus owns (older-routes clean-out, wave 5,
#   application R1 / R2 and the intake slice's "the naming gets the user's words"): a scouted check (the scout drew it
#   with no owner known) is served with no older-route fixed question on the stage; an upload whose owner cannot be
#   read is marked Opus's; the naming is handed only the analysis line Opus set, never the user's words, by every
#   queue of it; and an FEA part's named record carries Opus's marker, so drawing it again reads no word rule. A part no
#   Opus path owns keeps all of it. Before the plan step throughout (no intake approval).
# Boundaries: the store, the session and the queue are stood in for; the proposal, the naming's FEA branch, the
#   served read and the queue helpers are the real ones. No model, no CAD.
from __future__ import annotations

import copy
import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from meshpipeline.application import flow_kind as fk
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import part_understanding as pu
from meshpipeline.application import purpose_map as pm
from meshpipeline.contracts import object_storage

SID = "dddd1111-2222-4222-b222-dddddddddddd"
ROLES = "Which way does the fluid go? The roles are a guess: in at inlet, out at outlet. Change the roles below if it runs another way."
#: a straight bar with two flat ends, read as a passage
BAR = {"body_kind": "bar", "flow": "internal", "input_kind": "fluid-domain", "size_mm": [40.0, 40.0, 200.0],
       "scale_to_m": 0.001,
       "openings": [{"id": 1, "role": "inlet", "normal": [0, 0, -1], "centroid_mm": [20, 20, 0], "diameter_mm": 40.0},
                    {"id": 2, "role": "outlet", "normal": [0, 0, 1], "centroid_mm": [20, 20, 200], "diameter_mm": 40.0}]}


class _Store:
    def __init__(self, objects: dict | None = None):
        self.objects = {gc.check_object_key(SID, n): json.dumps(v).encode() for n, v in (objects or {}).items()}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def put_bytes(self, *, object_key, data, **_):
        self.objects[object_key] = data

    def delete_object(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        del self.objects[object_key]

    def json(self, name: str):
        got = self.objects.get(gc.check_object_key(SID, name))
        return None if got is None else json.loads(got)


@pytest.fixture
def store(monkeypatch):
    def _with(objects: dict | None = None) -> _Store:
        s = _Store(objects)
        monkeypatch.setattr(object_storage, "get_object_store", lambda: s)
        monkeypatch.setattr(gc, "_store_json", lambda key, value: s.objects.__setitem__(key, json.dumps(value).encode()))
        return s
    return _with


@pytest.fixture
def asks_roles(monkeypatch):
    """The older route's roles question, always due: what the scout's proposal carries off Opus's part."""
    monkeypatch.setattr(pu, "roles_question", lambda und, ops: ROLES)


def _scouted() -> dict:
    facts = copy.deepcopy(BAR)
    return {"status": "scouted", "named": False, "facts": facts, "proposal": gc._proposal(copy.deepcopy(facts), None),
            "snapshots": [], "skin_key": None}


# ------------------------------------------------------------------- the scouted stage (R1) ----
def test_a_scouted_check_on_opus_s_part_is_served_with_no_fixed_question(store, asks_roles):
    store({gc.OPUS_STAGE: {}})
    record = _scouted()
    assert record["proposal"]["roles_question"] == ROLES                 # as the scout drew it, no owner known
    served = gc.served_for_opus(SID, record)
    assert served["proposal"]["roles_question"] == "" and served["proposal"]["fitting_note"] == ""
    assert served["proposal"]["part_doubt"] == ""
    assert [o.get("role") for o in served["proposal"]["openings"]] == ["inlet", "outlet"]   # the measured roles stay
    assert record["proposal"]["roles_question"] == ROLES                 # nothing stored: the naming writes next


def test_a_named_or_marked_record_is_not_drawn_again_here(store, asks_roles):
    store({gc.OPUS_STAGE: {}})
    named = {**_scouted(), "named": True}
    assert gc.served_for_opus(SID, named) is named                       # restage's (sync_opus_stage)
    marked = {**_scouted(), "opus_stage": {}}
    assert gc.served_for_opus(SID, marked) is marked


@pytest.fixture
def served(monkeypatch):
    from meshpipeline.api.v1 import geometry as route
    from meshpipeline.application import geometry_hold as gh
    session = SimpleNamespace(id=uuid.UUID(SID), owner_id="alice", job_id=None, geometry_source_id=uuid.uuid4(),
                              geometry_interpretation_id=uuid.uuid4(), purpose="", dimensionality="",
                              intake_gate={}, intake_patches=[], user_notes=[],
                              messages=[{"role": "user", "content": "CFD please"}])

    async def _owned(session_id, owner_id, organization_id):
        return session
    monkeypatch.setattr(route, "_owned_session", _owned)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace()
    from meshpipeline.persistence import session as dbmod
    monkeypatch.setattr(dbmod, "get_db", _db)

    async def _none(*a, **k):
        return None
    monkeypatch.setattr(gh, "interpretation_payload", _none)
    monkeypatch.setattr(gh, "unit_fixing_format", _none)
    return route, session


@pytest.mark.asyncio
async def test_the_poll_serves_opus_s_scouted_stage_with_no_roles_question(store, served, asks_roles):
    route, session = served
    session.geometry_source = SimpleNamespace(suffix_hint=".step", original_filename="bar.step")
    store({"scout.json": _scouted()})
    d = await route.get_check(uuid.UUID(SID), "alice", "org-1")
    assert d["status"] == "scouted" and d["proposal"]["roles_question"] == ""


@pytest.mark.asyncio
async def test_the_poll_keeps_the_roles_question_on_a_part_no_opus_path_owns(store, served, asks_roles):
    route, session = served
    session.geometry_source = SimpleNamespace(suffix_hint=".ecxml", original_filename="board.ecxml")
    store({"scout.json": _scouted()})
    d = await route.get_check(uuid.UUID(SID), "alice", "org-1")
    assert d["proposal"]["roles_question"] == ROLES


# ------------------------------------------------------------ the upload's marker (decision 2) ----
def test_an_upload_whose_owner_cannot_be_read_is_opus_s(store, monkeypatch):
    from meshpipeline.api.v1 import upload
    s = store()
    monkeypatch.setattr(upload, "opus_owns_upload", lambda *a, **k: None)
    monkeypatch.setattr(gc, "start_scout", lambda *a, **k: True)
    upload._enqueue_geometry_check(SID, "alice", interpretation_payload=None,
                                   source_payload={"original_filename": "bar.step", "suffix_hint": ".step"})
    assert s.json(gc.OPUS_STAGE) == {}


# ------------------------------------------------------------------- the naming's words ----
def test_the_naming_is_handed_only_opus_s_analysis_line_on_opus_s_part(store, monkeypatch):
    from meshpipeline.application import geometry_hold as gh
    from meshpipeline.contracts import geometry_check as seam
    line = pm.SET_ANALYSES["fea"][2]
    queued: list = []
    monkeypatch.setattr(seam, "enqueue_naming", lambda **k: queued.append(k["purpose_text"]) or True)
    s = store({gc.OPUS_STAGE: {}})
    assert gh.queue_naming(SID, "alice", "it is a bracket, about 2 m long", None) is True
    assert gh.queue_naming(SID, "alice", f"it is a bracket\n{line}", None) is True
    assert queued == ["", line] and s.json("naming.json")["purpose_text"] == line
    # restart_naming (the retry and the automatic rerun) goes the same way
    s.objects[gc.check_object_key(SID, "scout.json")] = json.dumps(_scouted()).encode()
    assert gc.restart_naming(SID, "alice", purpose_text="air flows round it", interpretation=None) is True
    assert queued[-1] == ""
    # a part no Opus path owns: the words as said
    del s.objects[gc.check_object_key(SID, gc.OPUS_STAGE)]
    assert gh.queue_naming(SID, "alice", "it is a bracket", None) is True and queued[-1] == "it is a bracket"


# ---------------------------------------------------------- the FEA naming keeps the marker (R2) ----
def test_an_fea_part_s_named_record_carries_opus_s_marker_and_is_drawn_again_without_word_rules(store, monkeypatch):
    from meshpipeline.cad.fea_measure import FACT_KEY
    store({gc.OPUS_STAGE: {}})
    monkeypatch.setattr(gc, "naming_is_fea", lambda sid, text, opus: True)
    monkeypatch.setattr(gc, "fea_measurements", lambda *a, **k: {"measured": False})
    monkeypatch.setattr(gc, "keep_face_map", lambda *a, **k: None)
    monkeypatch.setattr(gc, "_land_named", lambda sid, result, stored: {**result, "status": "ready"})
    stored = {"status": "scouted", "facts": copy.deepcopy(BAR), "snapshots": []}
    landed = gc._name_after_wait(session_id=SID, owner_id="alice", purpose_text="stress it, internal flow too",
                                 interpretation=None, started=0.0, stored=stored, early=None)
    # (on Opus's part nothing is measured: Areen, 21 Dec - its plan and build read Opus's own reading)
    assert landed["opus_stage"] == {}
    assert landed["facts"][FACT_KEY] == {"measured": False, "why": gc.OPUS_NOT_MEASURED}

    def _read(*a, **k):
        raise AssertionError("a word rule read the user's words on a part Opus owns")
    monkeypatch.setattr(fk, "words_reading", _read)
    out = gc.merged_onto_full(landed, stored, {"status": "ready", "facts": copy.deepcopy(BAR)})
    assert out["opus_stage"] == {} and out["proposal"]["flow_kind"]["by"] != "words"
