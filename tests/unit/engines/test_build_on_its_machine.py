# Responsibility: Pin the engineer's build on the machine its job holds (RUN-20, engines/build_machine): the same mesh and
# files as here, its log as it is written, stopped when asked, and made here when the machine does not run it.
# Boundaries: Cloud Storage and Compute Engine are stood in for: the machine's side runs in this process on its own copy.
from __future__ import annotations

import json
import shutil
import sys
import threading
import time

import pytest
from tests.unit.engineer import synthetic_parts as SP

from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts.execution_guard import JobGivenUp
from meshpipeline.engineer.routes import base
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engines import build_machine as BM


class Machine:
    """The executor and the machine: the workspace copied there, run_job on it, its log said, the files copied back."""

    def __init__(self, where, fails=""):
        self.where, self.fails, self.runs, self.up = where, fails, 0, "c2d-standard-32"

    def machine_up_now(self):
        return self.up

    def run(self, ws, *, engine, timeout):
        self.runs += 1
        if self.fails:
            return {"rc": ME.RC_INFRASTRUCTURE, "timed_out": False, "log_tail": self.fails}
        there = self.where / f"m{self.runs}"
        shutil.copytree(ws, there)
        got: dict = {}
        t = threading.Thread(target=lambda: got.update(BM.run_job(there)))
        t.start()
        child = ME.waited_build()
        while t.is_alive():
            time.sleep(0.05)
            try:
                child.heard(BM.said(there))
            except (OSError, ValueError):
                continue
            if child.stopping():
                (there / BM.STOP_FILE).touch()
        shutil.copytree(there, ws, dirs_exist_ok=True)
        return got


@pytest.fixture
def machine(tmp_path, monkeypatch):
    m = Machine(tmp_path)
    monkeypatch.setattr(ME, "_executor", m)
    return m


def _built(tmp_path, name, controls):
    run = tmp_path / name
    route = GmshFea(SP.two_blocks(tmp_path))
    route.scene(run)
    return run, route, route.build(run, "b1", controls)


SIZE = [{"id": "S1", "op": "size", "where": ["all"], "size_mm": 5.0}]


def test_a_build_there_is_the_build_here(tmp_path, machine):
    run, route, there = _built(tmp_path, "there", SIZE)
    assert machine.runs == 1 and there.ok, there.error
    machine.up = ""
    _run, _route, here = _built(tmp_path, "here", SIZE)
    assert machine.runs == 1 and here.ok
    assert abs(there.elements - here.elements) < 0.05 * here.elements       # (HXT on several threads varies a little)
    out = run / "builds" / "b1"
    assert {p.name for p in out.iterdir()} == {p.name for p in (_run / "builds" / "b1").iterdir()}
    assert there.mesh_path.startswith(str(run)) and "/m1/" not in (out / "result.json").read_text()
    assert "Meshing" in (out / "build.log").read_text()
    # a build that starts from an earlier one finds it there
    machine.up = "c2d-standard-32"
    again = route.build(run, "b2", [*SIZE, {"id": "R1", "op": "rework", "base": "b1", "tool": "remesh_size",
                                         "where": {"faces": ["F1"]}, "args": {"size_mm": 3.0}}])
    assert machine.runs == 2 and again.ok, again.error


def test_one_the_machine_does_not_run_is_made_here(tmp_path, machine):
    machine.fails = "[CLOUD_RUN_FAILED] gone"
    _run, _route, got = _built(tmp_path, "run", SIZE)
    assert machine.runs == 1 and got.ok


def test_a_script_the_machine_cannot_lock_in_is_given_back(tmp_path, monkeypatch):
    from meshpipeline.sandbox import picture_jail
    monkeypatch.setattr(picture_jail, "available", lambda: (False, "no Landlock"))
    build = tmp_path / BM.RUN / "builds" / "b1"
    build.mkdir(parents=True)
    (build / "job.json").write_text(json.dumps({"controls": [{"op": "fix_spot", "how": "script", "code": "x = 1"}]}))
    module = "meshpipeline.engineer.routes.gmsh_fea"
    (tmp_path / BM.JOB_FILE).write_text(json.dumps({"module": module, "job": f"{BM.RUN}/builds/b1/job.json"}))
    got = BM.run_job(tmp_path)
    assert "engineer_build" not in got and "no Landlock" in got["log_tail"]     # (so the worker makes it beside itself)
    assert not (build / "build.log").exists()


def test_a_job_that_moved_on_starts_nothing_here(tmp_path, machine):
    machine.fails = "[CLOUD_RUN_ABANDONED] gmsh: cancelled"
    _run, _route, got = _built(tmp_path, "run", SIZE)
    assert not got.ok


def test_a_cancel_reaches_the_machine_before_the_job_lets_go_of_it(tmp_path, machine, monkeypatch):
    told, gone = [], []

    def run(ws, *, engine, timeout):            # (what the wait on a machine does: cloud_run_client)
        gone.append("cancelled by its owner")
        while not ME.abandonment_reason():
            time.sleep(0.02)
        time.sleep(0.3)
        told.append(engine)
        return {"rc": ME.RC_INFRASTRUCTURE, "log_tail": f"[CLOUD_RUN_ABANDONED] {engine}: {gone[0]}"}
    monkeypatch.setattr(machine, "run", run)
    monkeypatch.setattr(base, "_here", lambda *a, **k: pytest.fail("a cancelled job started a build here"))
    out = tmp_path / "run" / "builds" / "b1"
    (tmp_path / "run" / "scene").mkdir(parents=True)
    base.write_json(out / "job.json", {"out": str(out)})
    with ME.abandonment_watch(lambda: gone[0] if gone else None), pytest.raises(JobGivenUp):
        base.run_child("meshpipeline.engineer.routes.gmsh_fea", ["build", str(out / "job.json")],
                       log=out / "build.log", poll_s=0.05)
    assert told == ["gmsh"]


def test_a_quiet_child_is_stopped_on_its_machine(tmp_path, machine, monkeypatch):
    prog = tmp_path / "quiet_child.py"
    prog.write_text("import time\nprint('started', flush=True)\ntime.sleep(60)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(BM.PROGRAMS, "quiet_child", ("build",))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    out = tmp_path / "run" / "builds" / "b1"
    (tmp_path / "run" / "scene").mkdir(parents=True)
    base.write_json(out / "job.json", {"out": str(out)})
    code, seconds, tail = base.run_child("quiet_child", ["build", str(out / "job.json")], log=out / "build.log",
                                         stall_s=1.0, poll_s=0.1)
    assert code == base.STALLED and seconds < 30 and "started" in tail


def test_a_child_in_which_nothing_moves_is_ended_by_its_machine_without_the_worker_s_word(tmp_path, machine, monkeypatch):
    from meshpipeline.sandbox import liveness
    monkeypatch.setattr(liveness, "STILL_S", 1.0)
    prog = tmp_path / "still_child.py"
    prog.write_text("import time\nprint('Meshing 3D...', flush=True)\ntime.sleep(60)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(BM.PROGRAMS, "still_child", ("build",))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    out = tmp_path / "run" / "builds" / "b1"
    (tmp_path / "run" / "scene").mkdir(parents=True)
    base.write_json(out / "job.json", {"out": str(out)})
    # (the worker's own rule would wait 20 minutes)
    code, seconds, tail = base.run_child("still_child", ["build", str(out / "job.json")], log=out / "build.log", poll_s=0.1)
    assert code == base.STALLED and seconds < 30 and "Meshing 3D" in tail


def test_nothing_else_is_run_from_a_job_file(tmp_path):
    (tmp_path / "x.json").write_text("{}")
    (tmp_path / BM.JOB_FILE).write_text(json.dumps({"module": "os", "job": "x.json"}))
    assert BM.run_job(tmp_path)["rc"] == 2
    assert BM.job_path("meshpipeline.engineer.routes.gmsh_fea", ["scene", "j"]) is None
    assert sys.executable
