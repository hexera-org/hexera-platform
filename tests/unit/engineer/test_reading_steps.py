"""What a slow reading leaves in the worker's log: which of our own steps took how long, and on how many bodies and faces; nothing of the part."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys

import pytest

from meshpipeline.engineer import reading_steps as STEPS


@pytest.fixture(autouse=True)
def _nothing_started(monkeypatch):
    monkeypatch.setattr(STEPS, "_into", None)


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(STEPS.time, "time", lambda: now[0])
    return now


def test_the_steps_are_said_with_their_seconds_and_what_they_had_before_them(tmp_path, clock):
    told = STEPS.Told(tmp_path, 1000.0, "opening the file")
    clock[0] = 1012.0
    STEPS.start(tmp_path)
    STEPS.step("checking the bodies", bodies=58, faces=2310)
    for _ in range(3):
        clock[0] += 4.0
        STEPS.step("joining the bodies", bodies=58)
        clock[0] += 150.0
        STEPS.step("looking at what the join made", bodies=58)
    clock[0] += 6.0
    assert told.all() == ("opening the file 12.0 s, checking the bodies (58 bodies, 2,310 faces) 4.0 s, joining the bodies (58 bodies, "
                          "3 times) 450.0 s, looking at what the join made (58 bodies, 3 times) 14.0 s")


def test_a_step_that_goes_on_and_on_is_told_while_it_does(tmp_path, clock):
    told = STEPS.Told(tmp_path, 1000.0, "opening the file")
    clock[0] = 1010.0
    STEPS.start(tmp_path)
    STEPS.step("joining the bodies", bodies=2)
    lines = []
    for _ in range(960):
        clock[0] += 0.5
        lines += told.look()
    assert lines == [f"still joining the bodies (2 bodies) after {n} s" for n in (30, 60, 120, 240, 480)]
    STEPS.step("taking the sizes of its faces", faces=1)
    clock[0] += 1.0
    assert told.look() == []


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork here")
def test_what_runs_beside_it_has_its_own_steps(tmp_path, clock):
    told = STEPS.Told(tmp_path, 1000.0, "opening the file")
    STEPS.start(tmp_path)
    STEPS.step("joining the bodies", bodies=2)
    if not (child := os.fork()):
        clock[0] += 1.0
        STEPS.step("taking the sizes of its faces", faces=12)
        os._exit(0)
    os.waitpid(child, 0)
    clock[0] += 9.0
    STEPS.beside_is_over()
    clock[0] += 5.0
    assert told.all() == "joining the bodies (2 bodies) 14.0 s; beside it taking the sizes of its faces (12 faces) 8.0 s"


def test_nothing_is_noted_where_nobody_asked(tmp_path):
    STEPS.step("joining the bodies", bodies=2)
    STEPS.beside_is_over()
    assert not list(tmp_path.rglob(STEPS.FILE))


def test_a_part_read_again_from_the_start_goes_on_counting(tmp_path, clock):
    told = STEPS.Told(tmp_path, 1000.0, "opening the file")
    STEPS.start(tmp_path)
    STEPS.step("checking the bodies", bodies=1)
    clock[0] += 3.0
    STEPS.step("taking the sizes of its faces", faces=6)
    clock[0] += 1.0
    told.look()
    (tmp_path / STEPS.FILE).unlink()
    STEPS.step("checking the bodies", bodies=1)
    clock[0] += 2.0
    assert told.all() == "checking the bodies (1 body, 2 times) 5.0 s, taking the sizes of its faces (6 faces) 1.0 s"


def test_a_real_reading_leaves_its_steps_in_the_log_and_nothing_of_the_part(tmp_path, monkeypatch, caplog):
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.application import engineer_part as EP
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 40, 30, 10)
        gmsh.model.occ.addBox(10, 10, 10, 7, 7, 7)
        gmsh.model.occ.synchronize()
        gmsh.write(str(tmp_path / "secret bracket.step"))
    finally:
        gmsh.finalize()
    monkeypatch.setattr(EP, "_scale_now", lambda sid: None)
    monkeypatch.setattr(STEPS, "LEAST_S", 0.0)
    scene = tmp_path / "scene"
    (tmp_path / "job.json").write_text(json.dumps({"cad": str(tmp_path / "secret bracket.step"), "unit_to_mm": 1.0, "out": str(scene), "part": {}}))
    with caplog.at_level(logging.INFO), EP._looked_at(scene, "s1", lambda *a: None, lambda words: None):
        subprocess.run([sys.executable, "-m", "meshpipeline.engineer.routes.gmsh_fea", "scene", str(tmp_path / "job.json")],
                       check=True, capture_output=True, timeout=300, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    said = [r.getMessage() for r in caplog.records if "the reading" in r.getMessage()]
    whole = next(w for w in said if "the reading's steps" in w)
    for step in ("opening the file", "taking the file in", r"checking the bodies \(2 bodies, 12 faces\)", r"joining the bodies \(2 bodies, 12 faces\)",
                 r"looking at what the join made \(2 bodies, 12 faces\)", r"measuring the edges \(24 edges\)", r"measuring the faces \(12 faces\)",
                 r"measuring the bodies \(2 bodies\)", r"drawing the faces \(12 faces\)", "measuring thicknesses", "measuring narrow gaps"):
        assert re.search(step + r"[^,;]* \d+\.\d s", whole), (step, whole)
    assert "secret" not in "".join(said) and "bracket" not in "".join(said)
