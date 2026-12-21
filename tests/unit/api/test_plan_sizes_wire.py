# Responsibility: Verify GET /geometry/{sid}/check/plan-sizes (the rule planner's per-face sizes, read with the user's
#   notes) is a kept entry with its tripwire (re-audit 9 api ROUTE 1): on Opus's part it is a plain 404 and the rule
#   planner is never asked; on a kept route's part the sizes are served and the kept branch went through
#   pipeline/opus_run.never_on_opus (which, on that part, does not trip).
# Boundaries: the session lookup and plan_sizes.next_payload stood in for; the ownership check (engineer_chat.owns) and
#   the tripwire are the real ones. Opus's part is an upload with Opus's set_route (opus_meshes true), a kept one the
#   same upload with opus_meshes false (tests/unit/agents/intake/kept_part).
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from tests.unit.agents.intake import kept_part

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import plan_sizes
from meshpipeline.application import purpose_map as pm
from meshpipeline.pipeline import opus_run

SID = uuid.UUID("11111111-2222-4333-8444-555555555555")
WORDS = [{"role": "user", "content": "a bracket, bolted at the two holes, 2 kN on the lug"}]


def _served(monkeypatch, session) -> tuple[list, list]:
    async def _owned_session(session_id, owner_id, organization_id):
        return session
    monkeypatch.setattr(route, "_owned_session", _owned_session)
    planned: list = []

    async def _next(sid, s):
        planned.append(sid)
        return {"faces": [{"face": 1, "size_mm": 2.0, "why": "the plan's size"}]}
    monkeypatch.setattr(plan_sizes, "next_payload", _next)
    wired: list = []
    real = opus_run.never_on_opus

    def _spy(what, subject):                    # records the wire and calls the real one through
        wired.append(what)
        return real(what, subject)
    monkeypatch.setattr(opus_run, "never_on_opus", _spy)
    return planned, wired


@pytest.mark.asyncio
async def test_on_opus_s_part_the_rule_planner_s_sizes_are_a_plain_404_and_never_planned(monkeypatch):
    session = kept_part.session(sid=SID, messages=pm.with_route_set(WORDS, "fea"))
    assert EC.owns(session)
    planned, wired = _served(monkeypatch, session)
    with pytest.raises(HTTPException) as got:
        await route.get_check_plan_sizes(SID, owner_id="alice", organization_id="org-1")
    assert got.value.status_code == 404 and "AI mesh engineer" in got.value.detail
    assert planned == [] and wired == []


@pytest.mark.asyncio
async def test_on_a_kept_part_the_sizes_are_served_through_the_tripwire(monkeypatch):
    session = kept_part.session(sid=SID, messages=kept_part.opus_off(WORDS, "fea"))
    kept_part.assert_kept(session)
    planned, wired = _served(monkeypatch, session)
    got = await route.get_check_plan_sizes(SID, owner_id="alice", organization_id="org-1")
    assert got["faces"][0]["size_mm"] == 2.0 and planned == [str(SID)]
    assert wired == ["the rule planner's sizes (api/v1/geometry.get_check_plan_sizes)"]
