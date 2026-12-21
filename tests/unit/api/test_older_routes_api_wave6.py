# Responsibility: Verify wave 6 group D (api): the dead routes are gone (the conversation list, the parts card's
#   pictures, Finalize notes and the parts pick); on a part Opus owns, the part check's confirm BEFORE THE PLAN STEP
#   (no intake approval) writes no rule-written line of the scout's into the declaration Opus reads (api R1); the
#   refusals of a run with nothing to look at say what is true and end on GO_AGAIN; a send-back whose session row is
#   gone is Opus's (lead decision 4) and is said plainly, never answered by the older path; and a change the chat could
#   not send never shows the user a Python class name.
# Boundaries: the routes with the session, the store, the database and the reply writer stood in for; no model, no
#   worker. engineer_chat, geometry_check and pipeline/opus_run are the real ones where named.
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests.unit.api.test_geometry_fea_confirm import SID, stage  # noqa: F401 - the fixture

from meshpipeline.api.schemas.job import DisputeIn
from meshpipeline.api.v1 import geometry as route
from meshpipeline.api.v1 import simulation as SIM
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import fea_check
from meshpipeline.contracts.failure_cause import GO_AGAIN
from meshpipeline.persistence.models import JobStatus
from meshpipeline.pipeline import opus_run as OR

#: a rule-written doubt of the scout's (geometry_check._proposal with no owner known): never shown on Opus's stage
DOUBT = "This looks like a reducer, but both ends measure 96 mm."


# ------------------------------------------------------------------------------------------ the dead routes ----
def test_the_dead_routes_are_not_served():
    from meshpipeline.api.app import app
    served = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    for gone in [("GET", "/api/v1/chat"),
                 ("GET", "/api/v1/geometry/{session_id}/check/parts/{name}.png"),
                 ("POST", "/api/v1/geometry/{session_id}/check/parts"),
                 ("POST", "/api/v1/geometry/{session_id}/check/parts/finalize")]:
        assert gone not in served, gone
    # the console's own reads of the checklist stay
    assert ("GET", "/api/v1/geometry/{session_id}/check/parts") in served
    assert ("GET", "/api/v1/geometry/{session_id}/check/parts/model") in served


# ------------------------------------------------------------------ the confirm on Opus's part (api R1) ----
@pytest.mark.asyncio
async def test_on_opus_s_part_before_the_plan_step_the_confirm_never_quotes_the_scout_s_rule_doubt(stage, monkeypatch):  # noqa: F811
    session, store = stage(["water flows through it"], kept=None)
    key = f"sessions/{SID}/geometry_check/scout.json"
    scout = json.loads(store.objects[key])
    scout["facts"].update(body_kind="bar", flow="internal", input_kind="fluid-domain", openings=[
        {"id": 1, "role": "inlet", "normal": [0, 0, -1], "centroid_mm": [20, 20, 0], "diameter_mm": 40.0},
        {"id": 2, "role": "outlet", "normal": [0, 0, 1], "centroid_mm": [20, 20, 200], "diameter_mm": 40.0}])
    scout["proposal"]["part_doubt"] = DOUBT                  # the scout drew it with no owner known
    store.objects[key] = json.dumps(scout).encode()
    # Opus's set_route: a flow through the uploaded part (opus_meshes true) - the real check owns it, its stage a flow
    from meshpipeline.application import purpose_map as pm
    session.messages = pm.with_route_set(session.messages, "internal_cfd")
    assert EC.owns(session) and EC.early_route(session) == EC.EARLY_CFD
    assert fea_check.opus_stage(session) == fea_check.STAGE_FLOW
    monkeypatch.setattr(EC, "ask", lambda session, **kw: "k")
    assert not getattr(session, "intake_gate", None)        # before the plan step
    await route.confirm_check(SID, route.ConfirmIn(unit="mm", input_kind="solid-body", flow="internal",
                                                   openings=[]), "alice", "org-1")
    record = json.loads(store.objects[f"sessions/{SID}/geometry_check/confirmed.json"])
    assert DOUBT not in json.dumps(record)
    assert "reducer" not in str(record.get("check_said") or "")


# --------------------------------------------------------------- a run with nothing to look at (voice) ----
def _parent(status, **over):
    row = {"id": uuid.uuid4(), "status": status, "artifacts": [], "workspace_purged": False,
           "dispatch_payload": {}}
    row.update(over)
    return SimpleNamespace(**row)


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_ok", [True, False])
async def test_a_cancelled_run_s_refusal_says_what_is_true_and_ends_on_go_again(monkeypatch, failed_ok):
    async def _get(db, job_id, owner_id, organization_id=""):
        return _parent(JobStatus.cancelled)
    monkeypatch.setattr(SIM.svc, "get_job", _get)
    with pytest.raises(HTTPException) as got:
        await SIM._finished_parent(None, uuid.uuid4(), "alice", "", failed_ok=failed_ok)
    assert got.value.status_code == 409 and got.value.detail == SIM.CANCELLED_NO_MESH
    assert got.value.detail.endswith(GO_AGAIN) and "in the chat instead" not in got.value.detail


@pytest.mark.asyncio
async def test_a_failed_run_with_no_valid_mesh_says_so_and_ends_on_go_again(monkeypatch):
    async def _get(db, job_id, owner_id, organization_id=""):
        return _parent(JobStatus.failed)

    async def _no_mesh(job_id, owner_id, db, organization_id=""):
        return {}
    monkeypatch.setattr(SIM.svc, "get_job", _get)
    monkeypatch.setattr(SIM, "_viewer_data_or_empty", _no_mesh)
    with pytest.raises(HTTPException) as got:
        await SIM._finished_parent(None, uuid.uuid4(), "alice", "")
    assert got.value.detail == SIM.NO_VALID_MESH and got.value.detail.endswith(GO_AGAIN)
    assert "describe the change" not in got.value.detail


@pytest.mark.asyncio
async def test_a_change_with_no_conversation_kept_is_said_plainly_with_no_say_it_there():
    with pytest.raises(HTTPException) as got:
        await SIM._on_the_card("", uuid.uuid4(), DisputeIn(comment="finer here"), facts=None, operation="op")
    assert got.value.detail == SIM.CHAT_GONE
    assert "say it" not in got.value.detail.lower() and "upload the part again" not in got.value.detail.lower()


# ------------------------------------------------- a send-back whose session row is gone (decision 4) ----
def _no_session(monkeypatch, payload):
    """The run is finished; its session row cannot be found by the job or by the payload's session id."""
    from meshpipeline.persistence.repositories import session_repository as srmod

    async def _parent_of(db, job_id, owner_id, organization_id, **kw):
        return _parent(JobStatus.succeeded, dispatch_payload=payload)
    monkeypatch.setattr(SIM, "_finished_parent", _parent_of)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace()
    monkeypatch.setattr(SIM, "get_db", _db)

    class _Repo:
        async def get_by_job_id(self, db, job_id):
            return None

        async def get_for_owner(self, db, session_id, owner_id, organization_id=""):
            return None
    monkeypatch.setattr(srmod, "SessionRepository", _Repo)
    monkeypatch.setattr(EC, "owns", lambda s: pytest.fail("owns read with no session"))


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {},                                                          # nothing readable: a finished run had an upload
    {OR.RUN_OWNER: OR.OWNER_OPUS, "session_id": str(uuid.uuid4())},   # the run says it is Opus's
])
async def test_a_send_back_with_no_session_row_on_opus_s_run_is_said_plainly(monkeypatch, payload):
    _no_session(monkeypatch, payload)
    out = await SIM._to_opus(uuid.uuid4(), DisputeIn(comment="finer at the inlet"), mode="rebuild",
                             owner_id="alice", organization_id="", from_chat=False)
    assert out is not None and out.kind == SIM.KIND_OPUS and out.reply == SIM.CHAT_GONE
    assert out.job_id is None and out.session_id is None and out.engineer_reply is None


@pytest.mark.asyncio
async def test_a_send_back_with_no_session_row_on_a_kept_run_goes_to_the_kept_route(monkeypatch):
    _no_session(monkeypatch, {OR.RUN_OWNER: OR.OWNER_KEPT})
    out = await SIM._to_opus(uuid.uuid4(), DisputeIn(comment="finer at the edge"), mode="rebuild",
                             owner_id="alice", organization_id="", from_chat=False)
    assert out is None


def test_an_unreadable_run_payload_is_opus_s():
    assert SIM._run_is_opus(None) and SIM._run_is_opus({})
    assert SIM._run_is_opus({OR.RUN_OWNER: OR.OWNER_OPUS})
    assert not SIM._run_is_opus({OR.RUN_OWNER: OR.OWNER_KEPT})


# ---------------------------------------------------------- a change the chat could not send (chat.py:971) ----
@pytest.mark.asyncio
async def test_a_change_the_chat_could_not_send_never_names_a_python_class(monkeypatch):
    from meshpipeline.agents.intake import reply_writer as RW
    from meshpipeline.api.v1 import chat as chatmod

    async def _boom(*a, **k):
        raise KeyError("internal")
    monkeypatch.setattr(SIM, "send_change", _boom)
    seen: dict = {}

    async def _write(brief, *, fallback, **kw):
        seen["brief"] = brief
        return {"text": ""}
    monkeypatch.setattr(RW, "write", _write)

    @asynccontextmanager
    async def _db():
        yield SimpleNamespace(commit=lambda: None)
    monkeypatch.setattr(chatmod, "get_db", _db)

    class _Repo:
        async def append_message(self, *a, **k):
            return None
    out = await chatmod._send_back({"of_job": str(uuid.uuid4())}, [], session_id=uuid.uuid4(), owner_id="alice",
                                   organization_id="", plan="free", words="finer here", session_repo=_Repo())
    assert "KeyError" not in out.reply and "KeyError" not in json.dumps(seen["brief"], default=str)
    assert out.reply.startswith("The change could not be started")
