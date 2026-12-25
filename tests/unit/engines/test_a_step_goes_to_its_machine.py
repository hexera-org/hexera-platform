# Responsibility: Pin where one step of a run is sent: to the run's own machine whenever it is there, and never to one its mesh
#   does not fit, whatever the step before it was told.
# Boundaries: the engine and the machines are stand-ins; the decision, and what is read of the case for it, are the platform's.
from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from meshpipeline.adapters.mesh_execution import gce_vm as G
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.engineer.routes import hexcore as H
from meshpipeline.engines import child_says

M = MM.READY_MACHINES[0]
FELL_BACK = {**MM.choose(process_gib=1, workspace_gib=1), "why": "vm_unavailable"}


@pytest.fixture
def sent(monkeypatch):
    """What each run of a case found written for its machine; `sent.there`: the machine the job has up now."""
    class Sent(list):
        there = ""
    got = Sent()

    class Engine:
        @staticmethod
        def run_cartesian_mesh(ws, timeout):
            got.append(MM.read(ws) or {})
            return {"rc": 0}
    monkeypatch.setattr(ME, "mesh_executor_bound", lambda: True)
    monkeypatch.setattr(ME, "ready_machine", lambda _job: got.there)
    monkeypatch.setattr("meshpipeline.engines.runtime.get_engine", lambda _name: Engine)
    return got


def _mesh(ws, cells: int) -> None:
    pm = ws / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    (pm / "owner").write_text(f'FoamFile {{ note "nPoints:9  nCells:{cells}  nFaces:9"; }}\n')


@pytest.mark.parametrize("engine", ["bodyfit", "snappy"])
def test_a_change_of_a_large_mesh_is_never_sent_to_the_small_machine(tmp_path, sent, engine):
    """A case that had once fallen back passed that on to every step after it, however large its mesh."""
    _mesh(tmp_path, 20_000_000)
    MM.write(tmp_path, FELL_BACK)
    H.run_case(tmp_path, job_id="j", engine=engine)
    assert sent[0]["where"] == "gce" and MM.usable_gib_of(sent[0]) >= 20 * MM.FLOW_GIB_PER_MCELL


def test_the_runs_own_machine_is_looked_for_at_every_step(tmp_path, sent):
    _mesh(tmp_path, 400_000)
    MM.write(tmp_path, FELL_BACK)
    H.run_case(tmp_path, job_id="j")
    sent.there = M
    H.run_case(tmp_path, job_id="j")
    assert [d["where"] for d in sent] == ["cloud_run", "gce"] and sent[1]["machine"] == M


def test_a_small_case_with_no_machine_there_runs_where_it_always_did(tmp_path, sent):
    (tmp_path / "bodyfit_spec.json").write_text(json.dumps({"estimated_cells": 400_000, "planner_estimated_cells": 500_000}))
    H.run_case(tmp_path, job_id="j")
    assert sent == [{}]


def test_the_cells_a_case_has_to_hold_are_those_made_of_it_before_its_plans(tmp_path):
    assert H.cells_to_carry(tmp_path) == 0
    (tmp_path / "bodyfit_spec.json").write_text(json.dumps({"estimated_cells": 4_000_000, "planner_estimated_cells": None}))
    assert H.cells_to_carry(tmp_path) == 4_000_000
    (tmp_path / "bodyfit_report.json").write_text(json.dumps({"routes": [{"route": "P", "cells": 9_000_000}, {"route": "P"}]}))
    assert H.cells_to_carry(tmp_path) == 9_000_000
    (tmp_path / "mesh_quality.json").write_text(json.dumps({"cells": 11_000_000}))
    assert H.cells_to_carry(tmp_path) == 11_000_000


@pytest.mark.parametrize(("change", "says"), [
    ({"up": False}, "it is terminated"), ({"roomy": False}, "disk is too small"), ({"idle_s": None}, "last run was heard from"),
    ({"since": float("inf")}, "its hold lapsed"), ({"timeout": 10 ** 7}, "of its lifetime left"), ({}, "did not take the change")])
def test_why_the_runs_own_machine_was_not_taken_is_in_the_log(change, says):
    vm = {"status": "TERMINATED" if change.get("up") is False else "RUNNING", "scheduling": {"maxRunDuration": {"seconds": "90000"}},
          "creationTimestamp": datetime.fromtimestamp(time.time() - 600, UTC).isoformat()}
    k = {"timeout": 3600, "up": True, "roomy": True, "idle_s": 30.0, "since": time.time() - 500, **change}
    assert says in G._not_reusable(vm, k["timeout"], k["up"], k["roomy"], k["idle_s"], k["since"])


@pytest.mark.parametrize(("code", "left", "tried"), [
    (child_says.NO_ROOM, {}, False), (-9, {}, False), (0, {"changed": False, "ran_out": True, "note": "n"}, False),
    (0, {"changed": True, "note": "n"}, True), (1, {}, True)])
def test_a_change_this_machine_has_no_memory_to_try_is_made_by_the_build(tmp_path, monkeypatch, code, left, tried):
    """It was refused as "the tool itself broke, and a build would break the same way": the build has a mesh machine."""
    (tmp_path / "builds" / "b1" / "case").mkdir(parents=True)
    (tmp_path / "builds" / "b1" / "plan.json").write_text("{}")

    def child(_module, args, **_kw):
        (Path(args[1]).parent / "tried.json").write_text(json.dumps(left))
        return code, 1.0, "its last words"
    monkeypatch.setattr(H, "run_child", child)
    monkeypatch.setattr(H, "_rework_items", lambda *_a, **_k: ([{"id": "c1", "tool": "layers", "where": {}, "args": {}}], []))
    got = H.try_rework(None, tmp_path, {"base": "b1", "tool": "layers"}, [])
    assert (got is not None) is tried and (got or {}).get("crashed", False) is (code == 1)
