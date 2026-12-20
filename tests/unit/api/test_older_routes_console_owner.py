# Responsibility: Verify the part check the console reads says whose part it is (`opus`, from the one check
# application/engineer_chat.owns) BEFORE THE PLAN STEP, so the panel takes no input Opus sets with its own tools and the
# chat draws no rule-written buttons there - and says False for the routes with no Opus path, which keep theirs.
# Boundaries: the check route with the session, the store and the session row stood in for (the flow-kind question's
# own fixture); ownership itself is stood in for - its rules are engineer_chat's and tested there.
from __future__ import annotations

import pytest
from tests.unit.api.test_geometry_flow_kind_question import BAR, SID, _named, served  # noqa: F401 - the fixture

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import engineer_chat as EC

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("owns", [True, False])
async def test_the_check_says_whose_part_it_is_before_the_plan_step(served, monkeypatch, owns):  # noqa: F811
    session = served({"scout.json": _named(BAR)})
    asked = []
    monkeypatch.setattr(EC, "owns", lambda s: asked.append(s) or owns)
    d = await route.get_check(SID, "alice", "org-1")
    assert d["opus"] is owns
    assert asked and asked[-1] is session                     # the one check, on this conversation's session
    assert not getattr(session, "intake_gate", None)          # no intake approval yet: before the plan step
