# Responsibility: Verify the cleanout guard on the stage's FEA rule sizing (19 Dec): on a part Opus owns (an FEA solid,
#   before the plan step - no intake approval, no job) the naming starts no sizing, sends nothing to the sizing VM, and
#   the stage's view carries no rule-plan size line, count or offers; a shell part still gets its sizing and its
#   older card. The "Your model" panel drops the word reader's verdicts on every part Opus owns, a CFD part included.
# Boundaries: unit-level with fakes: the scout, the store and the measurement are stood in for; the sizing itself is a
#   recorder (engines/fea_plan_options and application/big_sizing have their own tests).
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from meshpipeline.application import big_sizing as BS
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import fea_check, shell_check
from meshpipeline.application import geometry_check as gc
from meshpipeline.application import purpose_map as pm
from meshpipeline.cad.fea_measure import FACT_KEY
from meshpipeline.contracts import object_storage

SOURCE = {"source_id": "src-1", "owner_id": "owner-1", "object_key": "uploads/part", "sha256": "0" * 64,
          "size_bytes": 1, "original_filename": "part.step", "suffix_hint": ".step"}
#: a part like the customer assembly: its sizing would be predicted far over the VM line (big_sizing.THRESHOLD_S)
BIG = {"measured": True, "basis": "cad", "bodies": 3, "hot_spots": [{}] * 1764, "surface_triangles": 95_000}


# ------------------------------------------------------------------------------------------------------- the naming
@pytest.fixture
def naming(monkeypatch):
    """The FEA naming of a measured CAD part, with every way to the rule sizing recorded: the sizing itself and the
    hand-off to a sizing VM. `mesh_as` is the stage's settled choice (nothing confirmed yet: solid); `opus` the
    OPUS_STAGE marker the naming reads ({}: Opus's part, as the upload keeps it; None: a part an older route answers);
    `started` the shell checks started, `read` the mesh-as model readings."""
    stored = {"status": gc.STATUS_SCOUTED, "source": dict(SOURCE),
              "facts": {"input_kind": "solid-body", "flow": "external", "openings": [], "notes": [],
                        "size_mm": [200.0, 100.0, 5.0], "solids": 1, "scale_to_m": 0.001, "unit_assumed": False},
              "snapshots": []}
    seen = SimpleNamespace(sized=[], sent=[], landed={}, mesh_as="solid", opus={}, started=[], read=[])
    monkeypatch.setattr(gc, "_wait_for_scout", lambda sid, **_k: stored)
    monkeypatch.setattr(gc, "store_status",
                        lambda sid, status, step, **kw: seen.landed.update(status=status, **kw) or seen.landed)
    monkeypatch.setattr(gc, "fea_measurements", lambda s, facts, interp, **_k: dict(BIG))
    monkeypatch.setattr(gc, "fea_blocker", lambda facts: False)
    monkeypatch.setattr(gc, "keep_face_map", lambda *a, **k: None)
    monkeypatch.setattr(gc, "size_fea_plan", lambda sid, *a, **k: seen.sized.append(sid) or {"sized": True})
    monkeypatch.setattr(BS, "send_away", lambda sid, *a, **k: seen.sent.append(sid) or True)
    monkeypatch.setattr(shell_check, "start", lambda *a, **k: seen.started.append(a) and False)
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: seen.mesh_as)
    monkeypatch.setattr(gc, "read_opus_stage", lambda sid: seen.opus)
    # (on Opus's part the naming's route is the one Opus set - the turn's early route, engineer_chat.mark_early - never
    # the words: application R2, wave 3)
    monkeypatch.setattr(gc, "_opus_route_said", lambda sid, text: "fea")
    from meshpipeline.application import mesh_as
    real = mesh_as.read_mesh_as_sync
    monkeypatch.setattr(mesh_as, "read_mesh_as_sync", lambda text, **k: seen.read.append(text) or real(text, **k))
    return seen


def test_an_opus_fea_solid_before_the_plan_step_starts_no_sizing(naming):
    out = gc._name(session_id="s1", owner_id="o", purpose_text="stress testing of this bracket", interpretation=None)
    assert out["status"] == gc.STATUS_READY
    assert naming.sized == [] and naming.sent == []                       # nothing sized, nothing sent to a VM
    assert fea_check.PLAN_FACT_KEY not in out["facts"]                     # no "sizing" marker on the check
    assert "plan" not in fea_check.fea_view(out["facts"])                  # the stage has no size line to draw
    assert BS.predicted_worker_s(out["facts"][FACT_KEY]) > BS.THRESHOLD_S  # (it would have gone to a VM)


def test_on_opus_s_part_the_naming_reads_no_word_and_starts_no_mid_surface(naming):
    # (decision 3: shell or solid is Opus's call - no word table, no mesh-as model, no background mid-surface)
    out = gc._name(session_id="s1", owner_id="o", purpose_text="a shell mesh of this bracket for stress testing",
                   interpretation=None)
    assert out["status"] == gc.STATUS_READY
    assert naming.read == [] and naming.started == [] and naming.sized == []
    assert out["facts"][gc.MESH_AS_KEY]["value"] == ""


def test_a_part_an_older_route_answers_gets_its_background_mid_surface(naming):
    naming.opus = None
    gc._name(session_id="s1", owner_id="o", purpose_text="stress testing of this bracket", interpretation=None)
    assert naming.read and len(naming.started) == 1


def test_a_shell_said_in_the_words_is_still_sized(naming):
    naming.opus = None              # (Opus said it does not mesh a shell: the older route answers)
    out = gc._name(session_id="s1", owner_id="o", purpose_text="a shell mesh of this bracket for stress testing",
                   interpretation=None)
    assert naming.sized == ["s1"]
    mark = out["facts"][fea_check.PLAN_FACT_KEY]
    assert mark["sizing"] is True and mark["until"] > mark["since"]
    assert fea_check.fea_view(out["facts"])["plan"]["state"] == "sizing"


def test_a_shell_already_confirmed_on_the_stage_is_still_sized(naming):
    # (a naming run again after a unit change, on a part the stage settled as a shell or shell + solid)
    naming.opus = None              # (the stage settled a shell: not Opus's part, the marker removed)
    for kind in ("shell", "mixed"):
        naming.mesh_as = kind
        gc._name(session_id=f"s-{kind}", owner_id="o", purpose_text="stress testing", interpretation=None)
    assert naming.sized == ["s-shell", "s-mixed"]


def test_unknown_is_opus_s_solid_and_nothing_starts(monkeypatch):
    def broken(sid):
        raise RuntimeError("store down")
    monkeypatch.setattr(gc, "read_opus_stage", lambda sid: None)
    monkeypatch.setattr(shell_check, "stage_choice", broken)
    assert gc.rule_sizing_due("s1", {}) is False


# -------------------------------------------------------------------------------------------------------- the stage
SID = uuid.UUID("dddd1111-2222-4222-b222-ffffffffffff")
SIZED = {"sized": True, "choice": False, "recommended": "full", "why": "",
         "full": {"elements": 120_000, "standard": True, "minutes": 2},
         "offers": [{"id": "o1", "words": "mesh over the small holes"}]}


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
    """The check's route for a session before its plan step (no approval, no job) whose words say an FEA part; its
    stored check carries a sized rule plan (as one sized before this guard, or for a shell said earlier). `mesh_as`
    is the stage's settled choice; `older` records each older-route step the route runs."""
    from meshpipeline.api.v1 import geometry as route
    from meshpipeline.application import geometry_hold as gh
    from meshpipeline.engines import fea_feature_offers as FO
    from meshpipeline.persistence import session as dbmod

    session = SimpleNamespace(id=SID, owner_id="alice", job_id=None, geometry_source_id=uuid.uuid4(),
                              geometry_interpretation_id=uuid.uuid4(), intake_gate={}, purpose="", dimensionality="",
                              intake_patches=[], user_notes=[], request_txt=None,
                              geometry_source=SimpleNamespace(suffix_hint=".step", original_filename="part.step"),
                              messages=pm.with_route_set([{"role": "user", "content": "stress testing of this bracket"}],
                                                         "fea"))
    seen = SimpleNamespace(mesh_as="solid", older=[])

    async def _owned(session_id, owner_id, organization_id):
        return session
    monkeypatch.setattr(route, "_owned_session", _owned)

    async def _interp(db, sess, owner_id, organization_id):
        return {"interpretation_id": "i1", "geometry_source_id": "s1", "unit": "mm", "scale_to_metres": 0.001,
                "basis": "file_declared", "evidence": "declared in the file"}
    monkeypatch.setattr(gh, "interpretation_payload", _interp)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace(commit=AsyncMock())
    monkeypatch.setattr(dbmod, "get_db", _db)
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FEA))
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: seen.mesh_as)
    monkeypatch.setattr(shell_check, "confirmed_choice", lambda sid, notes=None: (seen.mesh_as, ""))

    async def _stand(session_id, facts, sess, owner_id, organization_id):
        seen.older.append("stand")
        return facts
    monkeypatch.setattr(route, "_with_stand", _stand)
    monkeypatch.setattr(FO, "next_run_offers", lambda *a, **k: seen.older.append("offers"))
    scout = {"status": "scouted", "named": False, "skin_key": "k", "facts": {
        "size_mm": [200.0, 100.0, 5.0], "scale_to_m": 0.001, "solids": 1, "unit_assumed": False,
        "validity": {"clean": True, "kind": "brep", "summary": "The geometry is clean."},
        "cad_check": {"clean": True, "status": "clean", "summary": "The geometry is clean."},
        fea_check.PLAN_FACT_KEY: SIZED},
        "proposal": {"openings": [], "size_mm": [200.0, 100.0, 5.0], "up_axis": "+z"}}
    store = _Store({"scout.json": scout})
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
    return SimpleNamespace(route=route, session=session, seen=seen)


@pytest.mark.asyncio
async def test_the_stage_of_an_opus_solid_before_the_plan_step_has_no_rule_sizing(stage):
    assert not EC.applies(stage.session) and EC.owns(stage.session)        # Opus's, before the plan step
    served = await stage.route.get_check(SID, "alice", "org-1")
    assert served["route"] == fea_check.STAGE_FEA
    assert "plan" in served["fea"] and served["fea"]["plan"] is None       # null takes a drawn line away
    assert stage.seen.older == []                                          # no count asked, no offers read
    assert served["fea"]["bodies"] == 1 and served["fea"]["clean"] is True  # the rest of the stage stands


@pytest.mark.asyncio
async def test_a_shell_part_keeps_its_older_card(stage):
    stage.seen.mesh_as = "shell"
    assert not EC.owns(stage.session)
    served = await stage.route.get_check(SID, "alice", "org-1")
    assert stage.seen.older == ["stand", "offers"]
    plan = served["fea"]["plan"]
    assert plan["state"] == "sized" and "120,000" in plan["words"]


@pytest.mark.asyncio
async def test_the_model_panel_runs_no_word_reader_on_any_part_opus_owns(stage, monkeypatch):
    from meshpipeline.application import card_read
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.engines import cfd_engineer as CE
    panel = {"rows": [{"status": "next_best", "why": "the faces cannot be picked", "name": "Not found yet: blade tips"}]}
    monkeypatch.setattr(SPEC, "view", lambda s: panel)
    monkeypatch.setattr(card_read, "read_shared", lambda s, **k: stage.seen.older.append("read") or dict(panel))
    # an FEA solid, before the plan step: no panel, and the words are not read into one
    assert (await stage.route.get_check_model(SID, "alice", "org-1")) == {"status": "none"}
    assert (await stage.route.read_check_model(SID, "alice", "org-1")) == {"status": "none"}
    assert stage.seen.older == []
    # a CFD part round a body, before the plan step: Opus's too (solid_path alone left it out)
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FLOW, topology="external"))
    monkeypatch.setattr(CE, "engineer_upload", lambda ref: True)
    stage.session.messages = pm.with_route_set([{"role": "user", "content": "airflow around it"}], "external_cfd")
    assert EC.owns(stage.session) and not EC.solid_path(stage.session)
    assert (await stage.route.read_check_model(SID, "alice", "org-1")) == {"status": "none"}
    assert stage.seen.older == []
    # a shell is not Opus's: its panel is read and drawn, the reader's verdicts with it
    monkeypatch.setattr(pm, "reading_for", lambda messages: pm.PurposeReading(route=pm.ROUTE_FEA))
    stage.session.messages = pm.with_route_set([{"role": "user", "content": "stress testing"}], "fea")
    stage.seen.mesh_as = "shell"
    assert (await stage.route.get_check_model(SID, "alice", "org-1"))["rows"][0]["status"] == "next_best"
    assert (await stage.route.read_check_model(SID, "alice", "org-1"))["rows"][0]["status"] == "next_best"
    assert stage.seen.older == ["read"]
