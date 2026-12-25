# Responsibility: Verify that a meshing program which ends with no result never ends without a word, on every route: its step, its
#   error, where in the code, and the end of what it wrote come home, from the program itself or from its machine when the
#   program can say nothing any more.
# Boundaries: the real sending, entry point and way home over a bucket in memory, and the real startup script of the machine over
#   stand-ins of its programs; the mesher is stood in. What the engineer is told of it is tests/unit/engineer/test_fault_of_ours.py.
from __future__ import annotations

import base64
import json
import subprocess
import sys

import pytest
from tests.unit.engines.test_mesh_vm_cleanup import BASH, G, _shims
from tests.unit.platform.test_a_case_with_its_mesh_reaches_the_machine import ROUTES, Machine, _case, _sent

from meshpipeline.adapters.mesh_execution import cloud_run_client as C
from meshpipeline.adapters.mesh_execution import gcs_exchange
from meshpipeline.contracts import last_words as LW
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts.narration import stage_words
from meshpipeline.engineer.routes import base
from meshpipeline.engineer.routes.stands import LOST
from meshpipeline.engines import build_machine as BM
from meshpipeline.engines import dispatch
from meshpipeline.engines.mesher_stage import note
from meshpipeline.engines.snappy import stages

UNREAD = "an OpenFOAM list could not be read"
VM = {"where": "gce", "machine": "c2d-standard-32"}


def _breaks(ws, *, engine, timeout):
    note(ws, "cells")
    stages._counted(b"(half a file", 0)


@pytest.mark.parametrize("name", list(ROUTES))
def test_an_error_of_ours_comes_home_with_its_step_and_its_place(name, tmp_path, monkeypatch):
    Machine(monkeypatch)
    monkeypatch.setattr(dispatch, "run_engine_local", _breaks)
    engine, put = ROUTES[name]
    ws = tmp_path / "ws"
    ws.mkdir()
    put(ws)
    got = _sent(ws, engine)
    said = LW.of(got)
    assert got["rc"] == 1 and said["step"] == "cells" and said["error"] == f"RuntimeError: {UNREAD}"
    assert said["at"].startswith("engines/snappy/stages.py:") and said["at"].endswith(" in _counted") and "Traceback" in said["log"]
    first = LW.words(said).splitlines()[0]
    assert stage_words("cells")[1] in first and UNREAD in first and said["at"] in first
    assert got["log_tail"] == LW.words(said) and LOST not in got["log_tail"]


def test_a_mesh_that_cannot_be_sent_back_is_said_too(tmp_path, monkeypatch):
    Machine(monkeypatch)
    real = gcs_exchange.upload_result
    monkeypatch.setattr(dispatch, "run_engine_local", lambda ws, **k: {"rc": 0, "returned_bytes": dispatch.returned_bytes(ws)})

    def full(uri, ws, result):
        if result["rc"] == 0:
            raise OSError(28, "No space left on device")
        real(uri, ws, result)
    monkeypatch.setattr(gcs_exchange, "upload_result", full)
    ws = tmp_path / "ws"
    ws.mkdir()
    _case(ws)
    got = _sent(ws, "bodyfit")
    assert got["rc"] == 1 and "No space left on device" in got["log_tail"] and LW.of(got)["step"] == "returning"


CRASH = """import faulthandler, sys
def filling():
    faulthandler._sigsegv()
print("Meshing 3D...", flush=True)
filling()
"""


@pytest.mark.skipif(BASH is None or sys.platform == "win32", reason="the machine's own shell")
def test_a_program_that_can_say_nothing_is_told_by_its_machine(tmp_path):
    # a real crash of a real program, its last words read off the container by the real startup script
    (tmp_path / "crash.py").write_text(CRASH)
    died = subprocess.run([sys.executable, "crash.py"], cwd=tmp_path, env={"PYTHONFAULTHANDLER": "1"}, capture_output=True, text=True)
    (tmp_path / "said").write_text(died.stdout + died.stderr)
    vm = tmp_path / "vm"
    vm.mkdir()
    env, log = _shims(vm, delete_code="200", container_runs_s=60, ended="false 139")
    docker = vm / "bin" / "docker"
    docker.write_text(docker.read_text().replace('case "$1" in\n', f'case "$1" in\n  logs) cat {tmp_path}/said ;;\n', 1))
    (vm / "startup.sh").write_text(G.STARTUP_SCRIPT)
    subprocess.run([BASH, str(vm / "startup.sh")], env=env, timeout=60, check=False, capture_output=True)
    calls = log.read_text()
    assert "PYTHONFAULTHANDLER=1" in calls
    assert calls.index("docker logs") < calls.index("docker rm -f mesh", calls.index("docker logs"))
    sent = next(ln for ln in calls.splitlines() if '"vm_ended"' in ln)
    doc = json.loads(sent[sent.index('{"rc"'):sent.rindex("}") + 1])
    got = C._vm_ended("bodyfit", doc["vm_ended"], VM, "cells")
    said = LW.of(got)
    assert said["error"] == "Fatal Python error: Segmentation fault" and said["at"].endswith("crash.py:3 in filling")
    assert "exit code 139 on a c2d-standard-32 VM" in LW.words(said) and "Meshing 3D..." in said["log"]
    assert said["step"] == "cells" and "said" not in got["vm_ended"]


def test_how_the_machine_ended_it_is_part_of_its_last_words_and_a_lost_machine_has_none():
    log = base64.b64encode(b"Traceback (most recent call last):\n  File \"/app/src/meshpipeline/engines/x.py\", line 7, in go\n"
                           b"ValueError: no owner file\n").decode()

    def ended(why, code="1"):
        return C._vm_ended("bodyfit", {"why": why, "exit_code": code, "said": log}, VM, "cells")
    assert LW.of(ended(G.END_EXIT))["at"] == "engines/x.py:7 in go"
    assert "ValueError: no owner file" in LW.words(LW.of(ended(G.END_EXIT))).splitlines()[0]
    assert "ran out of memory" in LW.words(LW.of(ended(G.END_OUT_OF_MEMORY, "137")))
    assert "still working" in LW.words(LW.of(ended(G.END_DEADLINE, "143")))
    assert not LW.of(ended(G.END_MACHINE)) and not LW.of(ended(G.END_STOPPED))
    # (one from before it said anything, and one whose word was cut off)
    for junk in ({}, {"said": "%%%"}):
        said = LW.of(C._vm_ended("bodyfit", {"why": G.END_EXIT, "exit_code": "1", **junk}, None))
        assert "exit code 1 on the mesh VM" in LW.words(said) and "at a step it had not named" in LW.words(said)


@pytest.mark.parametrize("module", list(BM.PROGRAMS))
@pytest.mark.parametrize("at_work", [True, False], ids=["at work", "not begun"])
def test_a_solid_or_thin_part_whose_machine_s_program_broke(module, at_work, tmp_path, monkeypatch):
    (tmp_path / "run" / "scene").mkdir(parents=True)
    out = tmp_path / "run" / "builds" / "b1"
    base.write_json(out / "job.json", {"out": str(out)})
    said = LW.said("Traceback (most recent call last):\nValueError: the block broke", step="cells")

    class Executor:
        def machine_up_now(self):
            return "c2d-standard-32"

        def run(self, ws, *, engine, timeout):
            if at_work:
                ME.waited_build().heard({"from": 0, "text": "Meshing 3D...\n", "moves": 0})
            return LW.result(said)
    here = []
    monkeypatch.setattr(ME, "_executor", Executor())
    monkeypatch.setattr(base, "_here", lambda *a, **k: here.append(1) or subprocess.Popen([sys.executable, "-c", "pass"]))
    code, _s, tail = base.run_child(module, [*BM.PROGRAMS[module], str(out / "job.json")], log=out / "build.log", poll_s=0.05)
    if at_work:
        assert code == 1 and "the block broke" in tail and not here
        assert LW.of_build(out)["error"] == "ValueError: the block broke"
    else:                                               # (nothing of the build had run: it runs on this machine)
        assert code == 0 and here == [1]
