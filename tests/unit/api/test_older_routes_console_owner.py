# Responsibility: Verify the part check the console reads says whose part it is (`opus`, from the one check
# application/engineer_chat.owns) BEFORE THE PLAN STEP, so the panel takes no input Opus sets with its own tools and the
# chat draws no rule-written buttons there - and says False for the routes with no Opus path, which keep theirs.
# Boundaries: the check route with the session, the store and the session row stood in for (the flow-kind question's
# own fixture); ownership is the real check (re-audit 8 tests ROUTE 26): the fixture's kept 2D flow (Opus's set_route
# two_d, opus_meshes false) against the same upload with Opus's 3D flow route set (set_route, opus_meshes true).
from __future__ import annotations

import pytest
from tests.unit.agents.intake import kept_part
from tests.unit.api.test_geometry_flow_kind_question import BAR, SID, _named, served  # noqa: F401 - the fixture
from tests.unit.said_route import said_route

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("owns", [True, False])
async def test_the_check_says_whose_part_it_is_before_the_plan_step(served, monkeypatch, owns):  # noqa: F811
    session = served({"scout.json": _named(BAR)})                # a whole thermal model: the kept route's
    if owns:
        # the same upload, where Opus set a 3D internal flow it meshes itself
        session.geometry_source = kept_part.step_upload("part.step")
        session.messages = said_route([{"role": "user", "content": "CFD of the flow through it"}], "internal_cfd")
    assert EC.owns(session) is owns                           # the real check decides, never a stub
    asked = []
    real = EC.owns
    monkeypatch.setattr(EC, "owns", lambda s: asked.append(s) or real(s))
    d = await route.get_check(SID, "alice", "org-1")
    assert d["opus"] is owns
    assert asked and asked[-1] is session                     # the one check, on this conversation's session
    assert not getattr(session, "intake_gate", None)          # no intake approval yet: before the plan step
