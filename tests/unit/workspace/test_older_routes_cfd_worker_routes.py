# Responsibility: Verify A CFD STUDY OR FAMILY WORKER BUILDS ON ITS RECORD'S ENGINE (wave 3 decision 5, end_to_end R13):
#   the worker's route is the one a single run builds that engine on (engines/cfd_engineer.job_for) - a typed
#   snappyHexMesh or cfMesh round a body, any through-a-part mesher inside one - never the hex core pinned; an engine
#   that cannot mesh the flow leaves the worker on the hex core, told to say so; the chat's routes are unchanged.
# Boundaries: application/engineer_part._route_for and study_workers.engineer_runner with every port faked; no part is
#   read, no mesher runs.
from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from meshpipeline.application import study_workers as W
from meshpipeline.engines import cfd_engineer as CE

FLOW = {"flow_topology": "internal", "intake_patches": [{"name": "in", "type": "inlet"},
                                                        {"name": "out", "type": "outlet"}]}


def _part(tmp_path):
    return types.SimpleNamespace(path=tmp_path / "part.step", unit_to_mm=1.0, job=lambda: {})


@pytest.mark.parametrize("engine,flow,cls", [
    ("snappy", None, "SnappyCfd"), ("cfmesh", None, "CfMeshCfd"), ("bodyfit", None, "HexCore"),
    ("snappy", FLOW, "SnappyInside"), ("cfmesh", FLOW, "CfMeshInside"), ("vmtk", FLOW, "VmtkCfd"),
    ("netgen", FLOW, "NetgenCfd"), ("bodyfit", FLOW, "HexCoreInternal")])
def test_a_cfd_worker_s_route_is_the_single_run_s_route_of_its_engine(engine, flow, cls, tmp_path):
    from meshpipeline.application import engineer_part as EP
    make, name, check = EP._route_for(tmp_path, "s1", "o", None, "cfd", flow=flow, engine=engine)
    route = make(_part(tmp_path))
    assert type(route).__name__ == cls and name == engine and check is CE.final_check
    assert tuple(getattr(route, "also_builds", ())) == ()      # the run's own route builds only itself
    if flow:
        assert route.state["intake_patches"] == FLOW["intake_patches"]


@pytest.mark.parametrize("engine", ["snappy", "cfmesh", "bodyfit"])
def test_a_study_s_build_round_a_part_gets_the_plan_s_direction_and_reference_length(engine, tmp_path, monkeypatch):
    from meshpipeline.application import card_part as CARD
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.engineer.routes import hexcore as HC
    monkeypatch.setattr(CARD, "stage_of", lambda sid: {"flow_axis": "-y", "up_axis": "+x",
                                                       "reference_length_mm": 250.0, "reference_length_typed": True})
    around = CARD.around_of("s1")
    make, _name, _check = EP._route_for(tmp_path, "s1", "o", None, "cfd", flow=around, engine=engine)
    route = make(_part(tmp_path))
    assert not hasattr(route, "inside_strategy") and route.state["up_axis"] == "+x"
    HC.flow_round(tmp_path, route.state, [])
    asked = json.loads((tmp_path / "far_field_request.json").read_text())
    assert asked == {"flow_axis": "-y", "reference_length_m": 0.25, "up_axis": "+x"} and "which way" not in HC.not_set(tmp_path, [])
    far = {"op": "domain", "unit": "lengths", "upstream": 4, "downstream": 9, "sides": 3, "bottom": 3}
    assert "how far the far field reaches" in HC.not_set(tmp_path, []) and HC.not_set(tmp_path, [far]) == ""
    # (the plan's own commands stand over what the run staged, whichever mesher reads it)
    HC.flow_round(tmp_path, route.state, [{"op": "flow", "direction": "+z"}, {"op": "ground", "up": "-x", "on": False}])
    asked = json.loads((tmp_path / "far_field_request.json").read_text())
    assert asked == {"flow_axis": "+z", "reference_length_m": 0.25, "up_axis": "-x"}


def test_an_engine_that_cannot_mesh_the_flow_leaves_the_worker_on_the_hex_core(tmp_path):
    from meshpipeline.application import engineer_part as EP
    make, name, _c = EP._route_for(tmp_path, "s1", "o", None, "cfd", flow=None, engine="vmtk")
    assert name == "bodyfit" and type(make(_part(tmp_path))).__name__ == "HexCore"


def test_the_chat_s_routes_still_settle_the_other_engines(tmp_path):
    from meshpipeline.application import engineer_part as EP
    make, name, _c = EP._route_for(tmp_path, "s1", "o", None, "cfd", flow=FLOW)
    route = make(_part(tmp_path))
    assert name == "bodyfit" and set(route.also_builds) == {"snappy", "cfmesh", "vmtk", "netgen"}


def _run(tmp_path, monkeypatch, record, flow):
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.engineer import ports as P
    from meshpipeline.engineer import record as REC
    from meshpipeline.engineer import session as ES

    here = tmp_path / "w"
    seen: dict = {}

    def restore(sid, dest):
        Path(dest).mkdir(parents=True, exist_ok=True)
        (Path(dest) / "session.json").write_text(json.dumps(record))
        return True

    def talk_part(*a, **k):
        seen["engine_asked"] = k.get("engine")
        _make, name, _check = EP._route_for(here, "s1", "o", None, "cfd", flow=k.get("flow"), engine=k.get("engine"))
        return types.SimpleNamespace(name=name, route=object(), check=None)

    class Session:
        def __init__(self, folder, **k):
            seen["routes"] = k["routes"]
            self.s = json.loads((Path(folder) / "session.json").read_text())
            self.t = {}

        async def turn(self, words, pressed=""):
            # (the worker's brief and engine line are the turn's facts: lead decision 2, wave 13)
            seen["words"], seen["engine"] = words + pressed, self.s["engine"]
            return types.SimpleNamespace(delivered=None, mesh_path=None)

        def save(self):
            pass

    monkeypatch.setattr(W, "_session_info", lambda sid: (None, "cfd", [], flow))
    monkeypatch.setattr(W, "worker_dir", lambda *a: here)
    monkeypatch.setattr(REC, "restore", restore)
    monkeypatch.setattr(REC, "save", lambda *a: None)
    monkeypatch.setattr(EP, "talk_part", talk_part)
    monkeypatch.setattr(P, "router_engineer", lambda *a: None)
    monkeypatch.setattr(P, "router_checker", lambda *a: None)
    monkeypatch.setattr(ES, "EngineerSession", Session)
    monkeypatch.setattr(W.SS, "worker_report_of", lambda *a: {})
    monkeypatch.setattr(W.SS, "stopping", lambda *a: False)
    monkeypatch.setattr(W.WR, "keep_all_pictures", lambda *a: [])
    monkeypatch.setattr(W.WR, "build_pictures", lambda *a: [])
    monkeypatch.setattr(W.WR, "record_of", lambda *a: {})
    monkeypatch.setattr(W.WR, "keep_record", lambda *a: None)
    W.engineer_runner(study={"id": "st_1", "session_id": "s1", "owner_id": "o", "name": "Duct study"}, build=2,
                      round_n=1, brief={"commands": [], "mode": "fix"}, doing=lambda *a, **k: None)
    return seen


@pytest.mark.parametrize("engine,flow", [("snappy", None), ("cfmesh", None), ("vmtk", FLOW), ("netgen", FLOW)])
def test_a_worker_on_a_part_whose_record_names_a_typed_engine_builds_on_it(engine, flow, tmp_path, monkeypatch):
    seen = _run(tmp_path, monkeypatch, {"purpose": "cfd", "engine": engine, "engine_as_asked": True}, flow)
    assert seen["engine_asked"] == engine and set(seen["routes"]) == {engine} and seen["engine"] == engine
    assert "cannot mesh this flow" not in seen["words"]


def test_a_worker_whose_engine_cannot_mesh_the_flow_builds_on_the_hex_core_and_says_so(tmp_path, monkeypatch):
    seen = _run(tmp_path, monkeypatch, {"purpose": "cfd", "engine": "vmtk", "engine_as_asked": True}, {})
    assert set(seen["routes"]) == {"bodyfit"} and seen["engine"] == "bodyfit"
    assert "cannot mesh this flow" in seen["words"] and "report_to_lead" in seen["words"]
