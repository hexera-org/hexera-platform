# Responsibility: Verify that a run whose worker is lost in a build, or round it, goes on from what is made, on every route: the
#   mesh is built once, what stopped alone runs again, Opus is asked nothing twice, and it reads what was built and why.
# Boundaries: the real driver, meshers and checks in processes killed for real (tests/unit/engineer/going_run); no model. The flow
#   routes need OpenFOAM: without it they are left out.
from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.unit.engineer.going_run import POINTS

import meshpipeline.settings.runtime as rtcfg

#: a thin part is measured in the program that meshes it: a worker is not lost between the two
THIN = [p for p in POINTS if p != "measuring"]
#: on a flow mesh the measuring and the trial solve are programs of their own; the other points are the same code as the solid's
FLOW = ["made", "measuring", "solving"]
needs_foam = pytest.mark.skipif(not Path(rtcfg.OPENFOAM_BASHRC).is_file(), reason="needs OpenFOAM")
LOSSES = [*(("gmsh", p) for p in POINTS), *(("sheet", p) for p in THIN),
          *(pytest.param(r, p, marks=needs_foam) for r in ("bodyfit", "snappy") for p in FLOW)]


def _worker(root, die_at: str = "", route: str = "gmsh", **env_too: str) -> int:
    got = subprocess.run([sys.executable, "-m", "tests.unit.engineer.going_run", str(root), die_at, route], capture_output=True,
                         text=True, timeout=1200, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), **env_too})
    (root / f"worker_{die_at or 'last'}.log").write_text(got.stdout + got.stderr)
    return got.returncode


def _ran(root, what: str = "", does: str = "") -> list[dict]:
    rows = [json.loads(ln) for ln in (root / "ran.jsonl").read_text().splitlines()]
    return [r for r in rows if (not what or r["ran"] == what) and (not does or r.get("does") == does)]


@pytest.fixture(scope="module")
def unbroken(tmp_path_factory):
    @functools.cache
    def run(route: str):
        root = tmp_path_factory.mktemp(f"unbroken_{route}")
        assert _worker(root, route=route) == 0, (root / "worker_last.log").read_text()[-3000:]
        assert _ran(root, "ended")[-1]["done"], _ran(root)[-5:]
        return root
    return run


@pytest.mark.parametrize(("route", "dies_at"), LOSSES)
def test_a_run_lost_round_a_build_goes_on_from_what_is_made(tmp_path, unbroken, route, dies_at):
    assert _worker(tmp_path, dies_at, route) == 9, (tmp_path / f"worker_{dies_at}.log").read_text()[-3000:]
    assert _worker(tmp_path, route=route) == 0, (tmp_path / "worker_last.log").read_text()[-3000:]
    assert _ran(tmp_path, "ended")[-1]["done"]
    # THE MESH IS BUILT ONCE - twice only when the worker went before there was one
    assert [r["build"] for r in _ran(tmp_path, "program", "build")] == (["b1", "b1"] if dies_at == "meshing" else ["b1"])
    if route in ("bodyfit", "snappy"):
        # ... and of the steps after it only the one the worker was lost in runs again
        assert len(_ran(tmp_path, "program", "measure")) == (1 if dies_at == "solving" else 2)
        assert len(_ran(tmp_path, "solved")) == (2 if dies_at == "solving" else 1)
    # OPUS IS ASKED NOTHING TWICE: as often as in a run nobody broke, and once more for the question it was lost in
    lost_in_a_question = dies_at in ("planning", "deciding", "reporting")
    assert len(_ran(tmp_path, "asked")) == len(_ran(unbroken(route), "asked")) + lost_in_a_question
    if dies_at in ("made", "measuring", "meshing"):
        after = [r for r in _ran(tmp_path, "asked") if r["after"] == "build"]
        assert len(after) == 1, "Opus did not read the build as the answer to its own call"
    # the user reads from what it goes on, once
    said = [r["words"] for r in _ran(tmp_path, "said") if "machine was lost" in r["words"]]
    assert len(said) == 1 and ("the finished mesh" in said[0]) == (dies_at not in ("planning", "meshing")), said


@pytest.mark.parametrize(("route", "dies_at"), [
    ("gmsh", "deciding"), ("gmsh", "handing over"), ("sheet", "deciding"),
    pytest.param("bodyfit", "made", marks=needs_foam), pytest.param("snappy", "made", marks=needs_foam)])
def test_a_run_whose_machine_went_with_its_disk_goes_on_from_the_mesh_that_was_kept(tmp_path, route, dies_at):
    assert _worker(tmp_path, dies_at, route, DISK_GOES="1") == 9, (tmp_path / f"worker_{dies_at}.log").read_text()[-3000:]
    shutil.rmtree(tmp_path / "job")
    assert _worker(tmp_path, route=route, DISK_GOES="1") == 0, (tmp_path / "worker_last.log").read_text()[-3000:]
    assert _ran(tmp_path, "ended")[-1]["done"]
    assert [r["build"] for r in _ran(tmp_path, "program", "build")] == ["b1"], "the mesh was built again"
    assert [r["words"] for r in _ran(tmp_path, "said") if "machine was lost" in r["words"]] == [
        "say The machine was lost, going on from the finished mesh."]


@pytest.mark.parametrize("claimed", [False, True], ids=["sent while no machine had the run", "taken by the lost worker, and not written down"])
def test_a_message_sent_meanwhile_is_read_by_the_worker_that_goes_on(tmp_path, claimed):
    from tests.unit.engineer.going_run import JOB, SID, Folder

    from meshpipeline.engineer import record as REC
    assert _worker(tmp_path, "planning") == 9
    words, store = "Finer round the holes please.", Folder(tmp_path / "store")
    note = {"id": "m1", "time": 1.0, "words": words, "picks": [], "pictures": [], "answer": "It goes in.", "about": "fits_plan",
            "chat": [{"role": "user", "text": words, "time": 1.0}]}
    assert REC.add_midrun(tmp_path / "chat", SID, note, store=store)
    if claimed:
        assert REC.decide_midrun(SID, "m1", "this", JOB, store=store) == "this"
    assert _worker(tmp_path) == 0, (tmp_path / "worker_last.log").read_text()[-3000:]
    asked = [r for r in _ran(tmp_path, "asked") if r["sent"]]
    assert asked and words in asked[0]["sent"][0] and asked[0]["after"] == "", "Opus built without having read it"
    assert [r["words"] for r in _ran(tmp_path, "said") if words in r["words"]] == [f"say Your message is going into this mesh: “{words}”."]


#: where two workers are lost in a row -> the step as the user and Opus read it, and whether there is a mesh to hand over
TWICE = [("gmsh", "planning", "waiting for Opus", False), ("gmsh", "meshing", "building the mesh", False),
         ("gmsh", "measuring", "comparing the mesh with the part", True), ("gmsh", "deciding", "waiting for Opus", True),
         ("gmsh", "reporting", "waiting for Opus", True), ("gmsh", "handing over", "writing the mesh's files", True),
         pytest.param("bodyfit", "measuring", "measuring the finished mesh", True, marks=needs_foam),
         pytest.param("bodyfit", "solving", "the trial solve", True, marks=needs_foam)]


@pytest.mark.parametrize(("route", "dies_at", "step", "mesh"), TWICE)
def test_a_step_that_ended_two_workers_is_told_by_name_and_the_mesh_there_is_goes_out(tmp_path, route, dies_at, step, mesh):
    for _ in range(2):
        assert _worker(tmp_path, dies_at, route) == 9, (tmp_path / f"worker_{dies_at}.log").read_text()[-3000:]
    before = len(_ran(tmp_path))
    third = _worker(tmp_path, route=route)
    ran = _ran(tmp_path)[before:]
    assert [r["words"].removeprefix("say ") for r in ran if r["ran"] == "said" and "The program ended twice" in r["words"]] == [
        f"The program ended twice in the same step ({step}), so it is not run a third time."]
    # that step does not run again, and no mesh is built again
    assert not [r for r in ran if r["ran"] == "program" and r["does"] == {"measuring": "measure"}.get(dies_at, "build")]
    assert not [r for r in ran if r["ran"] == {"measuring": "measured", "solving": "solved"}.get(dies_at)]
    assert bool([r for r in ran if r["ran"] == "handed over"]) is mesh, ran
    if dies_at == "handing over":      # (the mesh goes out without what takes the most to write, and the user reads that)
        ws = tmp_path / "job" / "generation_1" / "attempt_1"
        assert (ws / "mesh.msh").is_file() and (ws / "mesh.inp").is_file() and not list(ws.glob("*.bdf"))
        (said,) = [r["words"] for r in ran if r["ran"] == "said" and "handed over without them" in r["words"]]
        assert "Nastran (.bdf) and Ansys (.cdb)" in said and "Ask for them here" in said
        # asked for, the same mesh is handed over by the next run with both, and is not made again
        before = len(_ran(tmp_path))
        assert _worker(tmp_path, route=route, NEXT_RUN="1") == 0, (tmp_path / "worker_last.log").read_text()[-3000:]
        ran, ws = _ran(tmp_path)[before:], tmp_path / "next_job" / "generation_1" / "attempt_1"
        assert not [r for r in ran if r["ran"] == "program" and r["does"] == "build"] and [r for r in ran if r["ran"] == "handed over"]
        assert (ws / "mesh.bdf").is_file() and (ws / "mesh.cdb").is_file()
        return
    if dies_at == "meshing":           # (the scripted engineer has one way: told that its build did not run, it leaves)
        assert third == 5 and step in ran[-1]["why"], ran[-1]
        return
    assert third == 0 and ran[-1]["ran"] == "ended" and ran[-1]["done"] is mesh, ran[-3:]
