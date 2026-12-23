# Responsibility: Verify the chat turn carries the caller's ORGANISATION to every write it can reach.
# Boundaries: the threading only - what the repositories then do with it is tenant_scope's contract.
#
# WHY THIS FILE EXISTS. Reads scope on organization_id and fall back to owner_id; writes stamp
# both. A write that forgets the organisation therefore produces a row that no later read can see,
# because `NULL = <uuid>` is NULL rather than false - and nothing re-stamps it afterwards. Two
# writes on this path had exactly that defect: the job created by a chat approval, and the
# geometry interpretation recorded when the user names a unit in conversation.
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import meshpipeline.agents.intake.message as msg
from meshpipeline.api.security import org_dep, owner_dep
from meshpipeline.api.v1.chat import router as chat_router

SID = uuid.UUID("bbbbcccc-2222-4222-b222-bbbbbbbbbbbb")
OWNER = "person@example.com"
ORG = "0e6a2a2a-1111-4111-a111-0e6a2a2a1111"


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(chat_router, prefix="/api/v1/chat")
    app.dependency_overrides[owner_dep] = lambda: OWNER
    app.dependency_overrides[org_dep] = lambda: ORG
    return app


def _session(**over):
    """A kept route's session with no unit bound yet: the part's upload (sessions are created only by one), and Opus's
    set_route on the user's message saying the part is a shell Opus does not mesh (kept_part.opus_off), so the older
    intake reads the user's words on it."""
    from tests.unit.agents.intake import kept_part as KP
    base = {"id": SID, "owner_id": OWNER,
            "messages": KP.opus_off([{"role": "user", "content": "a shell mesh of this sheet-metal bracket for FEA"}]),
            "review_brief_txt": "", "mesh_engine": "", "domain": "", "engine_params": {},
            "requested_mesh_fidelity": None, "geometry_source": KP.step_upload("bracket.ecxml", owner_id=OWNER),
            "geometry_interpretation_id": None, "llm_metadata": [],
            "intake_gate": {}}
    base.update(over)
    session = KP.session(**base)
    KP.assert_kept(session)
    return session


@asynccontextmanager
async def _db():
    yield AsyncMock()


async def test_the_inbound_message_carries_the_callers_organisation():
    seen: dict = {}

    async def _accept(inbound, **kw):
        seen["inbound"] = inbound
        return msg.MessageOutcome(status=msg.MessageStatus.not_found)

    with patch.object(msg, "accept", _accept):
        async with AsyncClient(transport=ASGITransport(app=_app()),
                               base_url="http://test") as c:
            await c.post("/api/v1/chat/message", json={"session_id": str(SID), "content": "hi"})

    assert seen["inbound"].organization_id == ORG, (
        "the route did not carry the caller's organisation into the turn, so every write the "
        "turn makes would be stamped with the owner alone")


@pytest.mark.parametrize("organisation", [ORG, ""], ids=["organisation", "owner alone"])
async def test_a_unit_the_conversation_records_is_stamped_with_owner_and_organisation(organisation, monkeypatch):
    # The file's fixed unit is the ONE geometry write a kept route's message makes (a unit the upload could not record).
    # api/v1/upload.py stamps the interpretation it writes with the organisation; this path must stamp its own the same
    # way, or the dispute route's org-scoped read of it returns None. With no organisation the owner stands alone.
    from meshpipeline.application import geometry_hold as gh
    from meshpipeline.contracts.intake_formats import format_for_suffix
    from meshpipeline.persistence.repositories import geometry_interpretation_repository as girmod
    from meshpipeline.persistence.repositories import session_repository as srmod
    seen: dict = {}

    class _Interpretations:
        async def record(self, db, **kw):
            seen.update(kw)
            raise _Recorded

    class _Recorded(Exception):
        """The write was made: nothing after it is this test's."""

    monkeypatch.setattr(girmod, "GeometryInterpretationRepository", _Interpretations)
    monkeypatch.setattr(srmod, "SessionRepository", MagicMock())
    monkeypatch.setattr(gh, "unit_fixing_format", AsyncMock(return_value=format_for_suffix(".ecxml")))
    monkeypatch.setattr(gh, "interpretation_payload", AsyncMock(return_value=None))
    locked = _session()
    with pytest.raises(_Recorded):
        await msg._settle(msg.InboundMessage(session_id=SID, owner_id=OWNER, content="mesh it", organization_id=organisation),
                          AsyncMock(), gate={}, locked=locked, messages=list(locked.messages), session_repo=MagicMock(),
                          logger=MagicMock())
    assert seen["owner_id"] == OWNER and seen["organization_id"] == organisation
    assert str(seen["geometry_source_id"]) == str(locked.geometry_source_id), "the unit was recorded off the part's upload"
