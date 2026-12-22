"""The flow Opus set stands on the part check: the check's own guess from the shape never does (Areen, 22 Dec: a
propeller planned as external flow was shown with an inlet and six outlets)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_check as GC
from meshpipeline.application import purpose_map as pm


def _session(analysis):
    line = pm.SET_ANALYSES[analysis][2]
    return SimpleNamespace(messages=[{"role": "user", "content": line}])


@pytest.mark.parametrize("route,flow", [("internal", "internal"), ("external", "external"), (None, "")])
def test_the_flow_is_the_one_opus_set(monkeypatch, route, flow):
    reading = SimpleNamespace(route=pm.ROUTE_FLOW, topology=route)
    monkeypatch.setattr(pm, "opus_route", lambda m: ("", reading))
    assert EC.set_flow(SimpleNamespace(messages=[])) == flow


def test_a_part_that_is_no_flow_sets_none(monkeypatch):
    monkeypatch.setattr(pm, "opus_route", lambda m: ("", SimpleNamespace(route="fea", topology="external")))
    assert EC.set_flow(SimpleNamespace(messages=[])) == ""


@pytest.mark.parametrize("was", [{}, {"flow": "internal"}])
def test_the_stage_is_drawn_again_with_opus_flow(monkeypatch, was):
    kept, drawn = [], []
    monkeypatch.setattr(GC, "read_opus_stage", lambda sid: dict(was))
    monkeypatch.setattr(GC, "keep_opus_stage", lambda sid, s: kept.append(s) or True)
    monkeypatch.setattr(GC, "restage", lambda sid: drawn.append(sid) or {})
    stored = {"status": GC.STATUS_READY, "named": True, "opus_stage": was, "vision": {"openings": []},
              "facts": {"a": 1}}
    stored["vision"] = {"kind": "body"}
    assert GC.sync_opus_stage("s", True, stored, "external") is True
    assert kept[-1]["flow"] == "external" and drawn == ["s"]


def test_nothing_moves_when_it_already_says_so(monkeypatch):
    now = {"flow": "external", "flow_axis": "+x"}
    monkeypatch.setattr(GC, "read_opus_stage", lambda sid: dict(now))
    monkeypatch.setattr(GC, "keep_opus_stage", lambda *a: pytest.fail("kept again"))
    stored = {"status": GC.STATUS_READY, "named": True, "opus_stage": now, "vision": {"kind": "body"}}
    assert GC.sync_opus_stage("s", True, stored, "external") is False
