"""What the part is meshed for is on one record, written by Opus's tools or the card; the check's own guess from the shape is
never it (Areen, 22 Dec: a propeller planned as external flow was shown with an inlet and six outlets)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.unit.said_route import said_route

from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_check as GC
from meshpipeline.application import plan_record as PLAN
from meshpipeline.application import purpose_map as pm

SID = "aaaa1111-2222-4222-b222-dddddddddddd"


@pytest.mark.parametrize("to", list(PLAN.ANALYSES))
def test_the_record_is_the_route_whatever_the_messages_carry(to):
    row = SimpleNamespace(id=SID, messages=said_route([{"role": "user", "content": "x"}], "internal_cfd"))
    assert PLAN.set_analysis(SID, to, said="x", why="y")
    kind, reading = EC.route_read(row)
    assert (reading.route, reading.topology) == pm.SET_ANALYSES[to][:2]
    assert PLAN.flow(PLAN.read(SID)) == PLAN.ANALYSES[to][1] and kind == pm.set_route_of(to)[0]


@pytest.mark.parametrize("now", [{}, {"flow": "external", "flow_axis": "+x"}])
def test_a_read_of_the_check_never_changes_what_is_set(monkeypatch, now):
    monkeypatch.setattr(GC, "read_opus_stage", lambda sid: dict(now))
    monkeypatch.setattr(GC, "keep_opus_stage", lambda *a: pytest.fail("kept again"))
    stored = {"status": GC.STATUS_READY, "named": True, "opus_stage": now, "vision": {"kind": "body"}}
    assert GC.sync_opus_stage("s", True, stored) is False
