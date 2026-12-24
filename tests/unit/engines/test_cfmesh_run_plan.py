# Responsibility: Verify a cfMesh external case is priced before it runs (its cells, and the time they take, which
# only picks its machine: no plan is made coarser or refused for its time), and that a run stopped at its machine's wall
# is a guard trip whatever it was doing (docs/RULES.md TIME-3).
# Boundaries: engines/cfmesh (cfmesh_runner run plan, native.untangle_stall) and the run_mesh verdict; no
# OpenFOAM runs.
from __future__ import annotations

import json

import pytest

from meshpipeline.engines.cfmesh import cfmesh_runner as R
from meshpipeline.engines.cfmesh.native import untangle_stall
from meshpipeline.engines.registry import get_spec

BODY = [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}]


def _render(ws, *, area, wall, domain=(14.0, 11.0, 11.0), layers=2):
    return R.render_cfmesh_case(ws, surface_file="geom.fms", wall_patch="body", patches=BODY,
                                body_bbox=None, L=1.0, domain_min=[0, 0, 0],
                                domain_max=list(domain), strategy={"wall_cell": wall,
                                                                   "n_layers": layers},
                                cell_budget=8_000_000, max_halvings=R.EXTERNAL_MAX_HALVINGS,
                                snap_wall=True, wall_area=area)


def test_the_estimate_counts_the_background_and_the_walls_shell_and_layers():
    est = R.estimate_cells(volume=1000.0, max_cell=1.0, wall_cell=0.01, wall_area=2.0, n_layers=2)
    assert est == 1000 + int(2.0 / 0.01 ** 2 * (R.EXTERNAL_SHELL_DEPTH + 2))
    assert R.estimate_cells(volume=1000.0, max_cell=1.0, wall_cell=0.01, wall_area=None,
                            n_layers=2) is None


def test_the_render_records_the_plan(tmp_path):
    out = _render(tmp_path, area=1.6, wall=0.004)
    plan = out["run_plan"]
    assert plan["estimated_cells"] > 0
    assert plan["estimated_seconds"] == pytest.approx(plan["estimated_cells"] / R.CELLS_PER_SECOND,
                                                      abs=0.1)
    assert json.loads((tmp_path / R.RUN_PLAN_FILE).read_text()) == plan
    # a case rendered without a plan never runs on a plan written for another case
    R.render_cfmesh_case(tmp_path, surface_file="geom.fms", wall_patch="body", patches=BODY,
                         body_bbox=None, L=1.0, domain_min=[0, 0, 0], domain_max=[14, 11, 11],
                         strategy={"wall_cell": 0.004}, cell_budget=8_000_000)
    assert not (tmp_path / R.RUN_PLAN_FILE).exists()


def test_the_cells_of_a_region_with_its_own_size_are_in_the_plan_the_brake_reads(tmp_path):
    # (lab, 22 Dec: 0.849 mm asked in a box round a bar was planned at 0.1 M cells, stopped at 0.78 M, and told as a mesher killed)
    from meshpipeline.engineer.foam_spot import too_big
    region = {"name": "C1_0", "type": "box", "centre": [7, 5, 5], "lengthX": 1.0, "lengthY": 0.5, "lengthZ": 0.5, "cellSize": 0.01}
    got = {}
    for name, features in (("without", []), ("with", [region])):
        (tmp_path / name).mkdir()
        out = R.render_cfmesh_case(tmp_path / name, surface_file="geom.fms", wall_patch="body", patches=BODY, body_bbox=None, L=1.0,
                                   domain_min=[0, 0, 0], domain_max=[14, 11, 11], strategy={"wall_cell": 0.02, "features": features},
                                   cell_budget=8_000_000, max_halvings=R.EXTERNAL_MAX_HALVINGS, wall_area=1.6)
        got[name] = json.loads((tmp_path / name / R.RUN_PLAN_FILE).read_text())["estimated_cells"]
    far = out["max_cell_size"]                                      # (with its steps back to the background, as it is built)
    built = R._planned_total(base=0.0, narrow=[], wall_cell=0.02, max_cell=far, features=R._stepped([region], far))
    assert got["with"] - got["without"] == pytest.approx(built, rel=1e-3) and built > 0.25 / R.octree_cell(far, 0.01) ** 3
    said = too_big({"stage": "from the octree", "cells": 784_980, "budget": 113_272})
    assert "stopped at 784,980 cells" in said and "113,272 it was planned for" in said


def test_a_plan_past_the_cloud_run_wall_goes_to_a_vm_before_anything_is_made_coarser(tmp_path):
    # 40 m2 of wall at 2 mm: ~60M cells, hours of cfMesh. It used to be made coarser until it fit
    # 50 minutes; now it is planned as asked and sent to a VM, which has no wall (RUN-5)
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.contracts.native_time import CLOUD_RUN_WALL_S
    out = _render(tmp_path, area=40.0, wall=0.002)
    plan = out["run_plan"]
    assert "coarsened_levels" not in plan
    assert plan["estimated_seconds"] * MM.TIME_MARGIN > CLOUD_RUN_WALL_S
    decision = MM.read(tmp_path)
    assert decision["where"] == "gce" and decision["why"] == "time"
    # a plan that fits the Cloud Run job stays there
    _render(tmp_path, area=1.6, wall=0.004)
    assert MM.read(tmp_path)["where"] == "cloud_run"


def test_no_plan_is_made_coarser_for_its_time(tmp_path):
    # ~2,000 m2 of wall at 2 mm: at the cautious rate more than a VM's 20 hours. The wall stays as set
    wall = R.snap_to_octree(14.0 / R.BACKGROUND_FACTOR, 0.002)
    out = _render(tmp_path, area=2000.0, wall=0.002)
    assert out["wall_cell_size"] == pytest.approx(wall, rel=1e-3) and "told" not in out
    assert out["run_plan"]["estimated_seconds"] > 20 * 3600


# a run that timed out still untangling broken cells (e2e sweep, 2026-10-17)

BWB_TAIL = """    Error in face pyramids: 11934 faces pointing the wrong way!
--> FOAM Warning :
    18402 faces with severe warpage(flatness < 0.8) found.
    40115 zero or negative part tetrahedra detected.
Iteration 8. Number of bad faces is 43771"""
SOCCER_TAIL = """    Error in face pyramids: 3 faces pointing the wrong way!
Iteration 8. Number of bad faces is 3
Iteration 1. Number of bad faces is 0
Finished untangling the mesh
Renumbering the mesh
Finished renaming boundary patches"""


def test_a_run_out_of_time_while_untangling_is_broken_and_a_slow_one_is_not():
    assert untangle_stall(BWB_TAIL) == [
        "43,771 bad faces cfMesh could not untangle, 11,934 of them pointing the wrong way"]
    assert untangle_stall(SOCCER_TAIL) == []
    assert untangle_stall("") == [] and untangle_stall("Iteration 2. Number of bad faces is 0") == []
    assert get_spec("cfmesh").run_policy.timed_out_defects(BWB_TAIL)


class _FakeCfMesh:
    name = "cfmesh"

    def __init__(self, res, fatal):
        self.res, self.fatal = res, fatal

    def run_cartesian_mesh(self, ws, *, timeout, context=None):
        self.timeout = timeout
        return dict(self.res)

    def check_mesh(self, ws):
        return {"cells": 10, "mesh_ok": not self.fatal, "fatal": list(self.fatal)}


def test_a_broken_mesh_is_not_run_again_when_the_run_will_move_on(tmp_path, monkeypatch):
    import meshpipeline.engines.runtime as rt
    from meshpipeline.agents.builder.tool_context import BuilderToolContext
    from meshpipeline.agents.builder.tools import meshing

    res = {"rc": 0, "timed_out": False, "log_tail": ""}
    monkeypatch.setattr(rt, "get_engine", lambda n="": _FakeCfMesh(res, ["negative-volume cells"]))
    prepared = meshing.PreparedMeshRun(engine="cfmesh", cap=60)
    moving = BuilderToolContext(workspace=tmp_path, geometry=None, engine="cfmesh",
                                broken_mesh_moves_to="snappy")
    out = meshing._run_and_judge(moving, prepared)
    assert out["success"] is False and out["moves_on_to"] == "snappy"
    assert "Do NOT run_mesh again" in out["guidance"] and out["fatal_defects"]
    staying = BuilderToolContext(workspace=tmp_path, geometry=None, engine="cfmesh")
    kept = meshing._run_and_judge(staying, prepared)
    assert "moves_on_to" not in kept and "Do NOT run_mesh again" not in kept["guidance"]


@pytest.mark.parametrize("moves_to", ["snappy", ""])
def test_a_run_stopped_by_its_guard_is_a_guard_trip_never_a_broken_mesh(tmp_path, monkeypatch,
                                                                        moves_to):
    # docs/RULES.md TIME-3: what a run was doing when its guard clock stopped it (still untangling
    # broken cells, here) depends on how busy the machine was - so it decides nothing: no move to
    # another engine, no "too fine", no broken-mesh refusal. The attempt ends and is replayed.
    import meshpipeline.engines.runtime as rt
    from meshpipeline.agents.builder.tool_context import BuilderToolContext
    from meshpipeline.agents.builder.tools import meshing
    from meshpipeline.engines import determinism as det
    from meshpipeline.engines.preflight import read_refusal

    res = {"rc": -1, "timed_out": True, "log_tail": BWB_TAIL}
    monkeypatch.setattr(rt, "get_engine", lambda n="": _FakeCfMesh(res, []))
    ctx = BuilderToolContext(workspace=tmp_path, geometry=None, engine="cfmesh",
                             broken_mesh_moves_to=moves_to)
    out = meshing._run_and_judge(ctx, meshing.PreparedMeshRun(engine="cfmesh", cap=60))
    assert out["success"] is False and out["guard_tripped"] is True
    assert "moves_on_to" not in out and "end your turn" in out["guidance"]
    assert read_refusal(tmp_path) is None
    trips = det.guard_trips(tmp_path)
    assert [t["where"] for t in trips] == ["cfmesh"] and trips[0]["rule"] == "TIME-3"
    assert "43,771 bad faces" in trips[0]["repairing"]          # words for the record only
    # ...and a second run_mesh in the same attempt is refused: the attempt ends on the trip
    assert meshing._attempt_tripped(tmp_path)


def test_a_result_that_ran_no_mesher_is_told_by_its_own_reason_never_a_key_error(tmp_path, monkeypatch):
    # abc 00063401 on the lab (23 Nov): the run was routed to a 64 GiB VM the lab does not have, and the result -
    # {"rc": 1, "error": ...}, no log tail - crashed run_mesh with KeyError 'log_tail'
    import meshpipeline.engines.runtime as rt
    from meshpipeline.agents.builder.tool_context import BuilderToolContext
    from meshpipeline.agents.builder.tools import meshing

    res = {"rc": 1, "success": False, "timed_out": False,
           "error": "needs a 64 GiB machine (the lab's container has 30 GiB)"}
    monkeypatch.setattr(rt, "get_engine", lambda n="": _FakeCfMesh(res, []))
    ctx = BuilderToolContext(workspace=tmp_path, geometry=None, engine="cfmesh")
    out = meshing._run_and_judge(ctx, meshing.PreparedMeshRun(engine="cfmesh", cap=60))
    assert out["success"] is False and "needs a 64 GiB machine" in out["log_tail"]
