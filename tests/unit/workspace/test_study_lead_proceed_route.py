# Responsibility: The harness of the one-live-card tests (Areen, 18 Dec: "The chat will never go on to mesh unless u click
#   the approve/proceed button"): the REAL chat route (api/v1/chat) and message authority (agents/intake/message), the
#   real card record and press (application/card_rule, card_press, api/v1/chat_card), the real start gate, package 04's
#   study engine and 06's families on their memory stores. Fakes: the database (a session row in memory), Opus's turn
#   (EC.ask: each test scripts what Opus does) and the queue behind the approval authority (the job is recorded, after
#   the real gate let it pass). And the first rule of all: a study's press starts its study, never a mesh job.
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import meshpipeline.application.study_service  # noqa: F401 - the card and Opus suite needs it
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import message as msg
from meshpipeline.api.v1 import chat, chat_card
from meshpipeline.application import card_rule as CR
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import study_service as SS
from meshpipeline.application import version_service as VS
from meshpipeline.contracts import start_gate
from meshpipeline.engineer.ws_tools import study_lead as T

from .test_study_lead_fakes import Lead, says

SID = uuid.UUID("cccc0000-1111-4222-8333-444455556666")
#: the run a dispatch starts (the approval authority, faked)
JOB = uuid.UUID("dddd0000-1111-4222-8333-444455556666")


def _plan() -> dict:
    # (offered for the user's next message - the 3rd: the plan card's Proceed answers exactly that one)
    now = time.time()
    return {"id": "a1", "status": ap.AWAITING, "payload": {"mesh_engine": "gmsh", "request_txt": ap.ENGINEER_REQUEST}, "summary": ap.PROCEED_ASK,
            "expires_at": now + 600, "created_at": now, "expected_confirmation_msg_count": 3}


#: THE PART'S UPLOAD (sessions are created only by an upload): a STEP the generic part check reads
STEP = SimpleNamespace(id=uuid.UUID("eeee0000-1111-4222-8333-444455556666"), owner_id="alice",
                       object_key="uploads/bracket.step", sha256="0" * 64, size_bytes=1000,
                       original_filename="bracket.step", suffix_hint=".step")
#: ...read at its unit (a STEP file carries one: the interpretation is bound at the upload)
STEP_UNIT = uuid.UUID("ffff0000-1111-4222-8333-444455556666")


def _row(live_plan: bool = True) -> SimpleNamespace:
    """A REAL FEA SOLID (lead decision 10, 20 Dec): structural, a STEP upload, the stage's settled choice a solid (the
    `route` fixture settles it) - so the real ownership check (engineer_chat.owns / applies) says Opus's, with nothing
    patched over it: Opus's from the upload on, and at the plan step once the plan is up (`live_plan`)."""
    return SimpleNamespace(
        id=SID, owner_id="alice", job_id=None, request_txt="the engineer's plan" if live_plan else "",
        messages=[{"role": "user", "content": "Mesh this for FEA."},
                  {"role": "assistant", "content": ap.PROCEED_ASK},
                  {"role": "user", "content": "Find the best base size under 30,000 cells."}],
        intake_gate={"approval": _plan()} if live_plan else {}, purpose="structural", geometry_source_id=STEP.id,
        geometry_interpretation_id=STEP_UNIT, geometry_source=STEP, review_brief_txt="", intake_patches=[],
        dimensionality="3D", input_kind="", mesh_engine="", domain="", engine_params={},
        requested_mesh_fidelity=None, llm_metadata=[])


class Repo:
    """The session row in memory, with the calls the route and the message authority make."""

    def __init__(self, row):
        self.row = row

    async def get_for_update(self, db, sid):
        return self.row

    async def get_for_owner(self, db, sid, owner, organization_id=None):
        return self.row

    async def append_message(self, db, sid, role, text, extra=None):
        self.row.messages.append({"role": role, "content": text, **dict(extra or {})})

    async def set_intake_gate(self, db, sid, gate):
        self.row.intake_gate = gate

    async def release_job(self, db, sid):
        self.row.job_id = None

    async def set_purpose(self, db, sid, value):
        self.row.purpose = value

    async def set_dimensionality(self, db, sid, value):
        self.row.dimensionality = value

    async def set_input_kind(self, db, sid, value):
        self.row.input_kind = value

    async def set_intake_patches(self, db, sid, value):
        self.row.intake_patches = value


@asynccontextmanager
async def _db():
    class _D:
        async def commit(self):
            return None
    yield _D()


def plan_up(text: str = "4 mm hexahedra, 3 layers at the holes", *, size: float = 4.0, delivered: int | None = None) -> dict:
    """Opus told a plan this turn: the record it leaves, put on the card by the code that ends a turn."""
    s = {"plan_to_build": True, "card_plan": text, "engine": "gmsh", "controls": [], "delivered": delivered}
    EC._plan_card(str(SID), SimpleNamespace(s=s, t={"plan_given": True}), time.time())
    return CR.front(str(SID))


@pytest.fixture
def route(fake_ledger, fake_session, monkeypatch):
    """The chat route over one engineer session, a study engine on memory, Opus's turn scripted by the test."""
    from meshpipeline.agents.intake import agent as intake_agent
    from meshpipeline.application import chat_extras as CX
    from meshpipeline.application import part_matches as PM
    from meshpipeline.persistence.repositories import session_repository

    SS.reset()
    SS.use_memory()
    SS.configure(ledger=fake_ledger, starter=lambda study_id, build: None, owner=lambda sid: ("alice", None),
                 pool=8)
    lead = Lead(fake_ledger, fake_session(session_id=str(SID)), monkeypatch)
    lead.LEAD.set_ports(engine=SS)
    got = SimpleNamespace(lead=lead, s=lead.s, jobs=[], asked=[], repo=Repo(_row()), opus=None, changes=[])
    monkeypatch.setattr(VS, "_store", VS.MemoryStore(creator="Areen"))
    monkeypatch.setattr(VS, "_studies", lambda: SS)

    async def _confirm(session, session_repo, owner_id, session_id, **kw):
        """The approval authority's dispatch: the real gate first (pipeline_run.dispatch asks it), then the queue."""
        start_gate.require_job(str(session_id), str(JOB))
        got.jobs.append(session_id)
        return SimpleNamespace(ok=True, job_id=JOB, message="Mesh generation accepted and queued.", status=None)

    def _ask(session, **kw):
        got.asked.append(kw)
        if got.opus is not None:
            got.opus(says(lead.s, kw.get("text") or "", kw.get("context") or {}), kw)
        return "key1"

    async def _nothing(*a, **k):
        return None

    async def _never(*a, **k):
        raise AssertionError("the old intake answered a message of the engineer's session")
    monkeypatch.setattr(session_repository, "SessionRepository", lambda: got.repo)
    monkeypatch.setattr(chat, "get_db", _db)
    monkeypatch.setattr(chat_card, "get_db", _db)
    monkeypatch.setattr(chat, "_keep_unasked_before", _nothing)
    monkeypatch.setattr(ap, "confirm_pending_approval", _confirm)
    from tests._geometry_support import source_ref

    from meshpipeline.application import geometry_materializer as GM

    async def uploaded(db, session, owner_id):
        return source_ref(owner_id="alice", filename="bracket.step")
    monkeypatch.setattr(GM, "source_ref_for_session", uploaded)         # (the database's row of the upload)
    monkeypatch.setattr(chat, "build_brief", lambda *a, **k: {"card": "the engineer's plan"})
    monkeypatch.setattr(PM, "view", lambda *a, **k: {})
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: "solid")   # (the stage settled a solid)
    monkeypatch.setattr(EC, "ask", _ask)
    monkeypatch.setattr(EC, "owed", lambda sid: None)
    monkeypatch.setattr(EC, "card_state", lambda sid: EC.UP)       # (Opus's plan has been shown)
    monkeypatch.setattr(CX, "keep_context", lambda *a, **k: None)
    monkeypatch.setattr(msg, "keep_asks_since_run", _nothing)
    monkeypatch.setattr(intake_agent, "node_intake", _never)

    async def send(content: str, context: dict | None = None):
        body = chat.ChatMessageWithContext(session_id=SID, content=content, context=context)
        return await chat.chat_message(body, owner_id="alice", organization_id="", plan="free")

    async def card() -> dict | None:
        got_card = (await chat_card.read_card(SID, owner_id="alice", organization_id="")).card
        return got_card.model_dump(mode="json") if got_card is not None else None

    async def press(card_id: str | None = None, revision: int | None = None):
        now = await card() or {}
        return await chat_card.approve_card(
            SID, chat_card.PressIn(id=card_id or now["id"], revision=revision or now["revision"]),
            owner_id="alice", organization_id="", plan="free")
    got.send, got.card, got.press = send, card, press
    yield got
    SS.reset()
    lead.close()


POINTS = [{"commands": [{"op": "size", "where": ["all"], "size_mm": m}]} for m in (3, 6)]


def _study(route, n: int = 2, name: str = "Bracket base size vs worst shape") -> str:
    """Opus puts a study of `n` builds on the card; its id."""
    got = T.propose_study(route.lead.s, {
        "name": name, "aim": {"field": "worst_shape", "better": "high"},
        "limits": [{"field": "cells", "op": "<=", "value": 30_000}],
        "vary": [{"field": "base_size_mm", "from": 2, "to": 9}], "worker_mode": "fix", "plan": f"a map of {n}",
        "budget": 6, "card_numbers": ["cells", "worst_shape"],
        "points": [{"commands": [{"op": "size", "where": ["all"], "size_mm": 3 + k}]} for k in range(n)]})
    assert "study" in got, got
    return got["study"]


async def test_a_studys_press_starts_its_first_round_and_never_a_mesh_job(route):
    plan_up()
    st = _study(route)
    assert SS.get_study(st).status == "waiting_proceed"
    got = await route.press()
    assert route.jobs == [] and got.job_id is None and got.study_id == st, "the study's press started a mesh job"
    assert SS.get_study(st).status == "running" and len(SS.get_study(st).rounds[0].workers) == 2
    # the same press again (a second click, a lost answer) starts nothing more and answers the same
    again = await route.press(got.card.id, got.card.revision)
    assert again.study_id == st and len(SS.get_study(st).rounds) == 1
