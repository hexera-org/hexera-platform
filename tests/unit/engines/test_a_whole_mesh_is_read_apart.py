# Responsibility: Verify that what reads a whole finished flow mesh (its measuring, its trial solve) is a program of its own, on the
#   machine the job holds or beside the worker: it says its steps, takes no more memory than is free, and however it ends the mesh stands
#   and the worker reads how.
# Boundaries: a small block of cells and the real programs; Cloud Storage and Compute Engine are stood in for (test_build_on_its_machine's
#   Machine: the machine's side runs in this process on its own copy).
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from tests.unit.engines.test_build_on_its_machine import Machine

from meshpipeline.cad import fork_map
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.contracts import mesh_progress
from meshpipeline.engineer.routes import base
from meshpipeline.engines import build_machine as BM
from meshpipeline.engines import cell_size as CS
from meshpipeline.engines import child_says, foam_write, solve_job
from meshpipeline.pipeline import delivery_checks as DC
from meshpipeline.settings import runtime as rtcfg


def block(ws: Path, n: int = 5, cut: bool = False) -> Path:
    """A case of n x n x n cubes; `cut`: in two halves that do not touch (their common faces are walls)."""
    at = lambda i, j, k: (i * (n + 1) + j) * (n + 1) + k                        # noqa: E731
    cell = lambda i, j, k: (i * n + j) * n + k                                  # noqa: E731
    inner, rim = [], []
    for axis in range(3):
        for p in np.ndindex(*[n + (a == axis) for a in range(3)]):
            u, v = np.eye(3, dtype=int)[(axis + 1) % 3], np.eye(3, dtype=int)[(axis + 2) % 3]
            quad = [at(*p), at(*(p + u)), at(*(p + u + v)), at(*(p + v))]
            lo, hi = (cell(*(np.array(p) - np.eye(3, dtype=int)[axis])) if p[axis] else None), (cell(*p) if p[axis] < n else None)
            if lo is not None and hi is not None and not (cut and axis == 0 and p[0] == n // 2):
                inner.append((lo, hi, quad))
            else:
                rim += ([(lo, -1, quad)] if lo is not None else []) + ([(hi, -1, quad[::-1])] if hi is not None else [])
    inner.sort()
    faces = [*inner, *rim]
    foam_write.write(ws / "constant" / "polyMesh", {
        "points": np.array(list(np.ndindex(n + 1, n + 1, n + 1)), float) * 1e-3, "verts": np.array([f[2] for f in faces]).ravel(),
        "size": np.full(len(faces), 4), "owner": np.array([f[0] for f in faces]), "neighbour": np.array([f[1] for f in inner]),
        "n_cells": n ** 3, "patches": [{"name": "body", "type": "wall", "nFaces": len(rim), "startFace": len(inner)}]})
    (ws / "system").mkdir()
    (ws / "system" / "controlDict").write_text("FoamFile{}\n")
    (ws / "mesh_quality.json").write_text(json.dumps({"cells": n ** 3, "fatal": [], "mesh_ok": True}))
    return ws


@pytest.fixture
def machine(tmp_path, monkeypatch):
    m = Machine(tmp_path / "far")
    monkeypatch.setattr(ME, "_executor", m)
    return m


@pytest.fixture
def heard():
    said: list[dict] = []
    with mesh_progress.relaying(said.append):
        yield said


# ------------------------------------------------------------------ the trial solve
@pytest.mark.parametrize("engine", ["bodyfit", "snappy"])
def test_the_trial_solve_beside_the_worker_says_its_steps(tmp_path, heard, engine):
    got = DC.trial_solve(block(tmp_path / "case"), engine, kept_in=tmp_path)
    assert got.ok is True and not got.why and got.metrics == {"regions": 1, "passages": 1}
    words = [s.get("words") for s in heard if s.get("key") == solve_job.STEP]
    assert "Reading which cells touch" in words and words[-1] == "Counting the pieces they hang together in"
    assert not list(tmp_path.glob("trial_solve_*/")), "its own copy of the case is gone"


def test_it_runs_on_the_machine_the_job_holds_with_what_it_reads_alone(tmp_path, machine, heard):
    ws = block(tmp_path / "case")
    here = DC.trial_solve(ws, "bodyfit")
    got = DC.trial_solve(ws, "bodyfit", kept_in=tmp_path)
    assert machine.runs == 2 and got.ok is here.ok is True and got.metrics["regions"] == 1
    there = tmp_path / "far" / "m2" / BM.RUN / "builds" / "mesh"
    assert not (there / "case").exists() or not [p for p in (there / "case").rglob("*") if p.is_file()], "what it only read stays there"
    assert (there / solve_job.ANSWER).is_file()
    assert [s.get("words") for s in heard if s.get("key") == solve_job.STEP][-1] == "Counting the pieces they hang together in"
    assert not [s for s in heard if s.get("key") in ("uploading", "collecting")], "no mesh is being built"


@pytest.mark.parametrize("engine", ["bodyfit", "snappy"])
@pytest.mark.parametrize("pieces", [1, 2])
def test_the_mesh_checks_own_count_answers_it_and_nothing_is_started(tmp_path, machine, monkeypatch, engine, pieces):
    ws = block(tmp_path / "case")
    (ws / "mesh_quality.json").write_text(json.dumps({"cells": 125, "fatal": [], "mesh_ok": True, "regions": pieces}))
    monkeypatch.setattr(base, "run_watched", lambda *_a, **_k: pytest.fail("a program was started"))
    got = DC.trial_solve(ws, engine, kept_in=tmp_path)
    assert got.ok is (pieces == 1) and got.metrics["regions"] == pieces and not got.why
    assert bool(got.facts.get("disconnected")) is (pieces == 2) and not list(tmp_path.glob("trial_solve_*"))


@pytest.mark.skipif(not Path(rtcfg.OPENFOAM_BASHRC).is_file(), reason="no OpenFOAM on this machine")
@pytest.mark.parametrize("cut", [False, True])
def test_the_mesh_check_counts_the_pieces_as_they_are_counted_here(tmp_path, cut):
    from meshpipeline.engines import one_piece
    from meshpipeline.engines.bodyfit import foam_exec
    ws = block(tmp_path / "case", cut=cut)
    (ws / "mesh_quality.json").unlink()
    (ws / "system" / "controlDict").write_text(
        "FoamFile{version 2.0;format ascii;class dictionary;object controlDict;}\napplication x;startFrom startTime;startTime 0;stopAt endTime;"
        "endTime 1;deltaT 1;writeControl timeStep;writeInterval 1;\n")
    assert foam_exec.check_mesh(ws)["regions"] == one_piece.count(ws) == (2 if cut else 1)


def test_only_what_the_solve_reads_of_a_case_goes_with_it(tmp_path):
    ws = block(tmp_path / "case")
    solve_job.lay(ws, tmp_path / "laid")
    assert {p.relative_to(tmp_path / "laid").as_posix() for p in (tmp_path / "laid").rglob("*") if p.is_file()} == {
        "constant/polyMesh/owner", "constant/polyMesh/neighbour", "mesh_quality.json", "system/controlDict"}
    (ws / "mesh_quality.json").unlink()         # (checkMesh is run there: it reads them all)
    solve_job.lay(ws, tmp_path / "whole")
    assert (tmp_path / "whole" / "constant" / "polyMesh" / "points").is_file()


@pytest.mark.parametrize("fails", ["[CLOUD_RUN_FAILED] gone", ""])
def test_with_no_machine_for_it_it_is_made_beside_the_worker(tmp_path, machine, heard, monkeypatch, fails):
    machine.fails = fails
    if not fails:           # (every machine it was given was lost)
        monkeypatch.setattr(machine, "run", lambda *_a, **_k: {"rc": 1, "log_tail": "stopped", ME.MACHINE_LOST_KEY: True})
    got = DC.trial_solve(block(tmp_path / "case"), "bodyfit")
    assert got.ok is True
    (line,) = [s["words"] for s in heard if s.get("key") == "shell_local"]
    assert line.startswith("The mesh machine could not take this step") and "built" not in line


def _no_room(argv, log, **_k):
    """A program beside the worker that finds no memory left."""
    with open(log, "a", encoding="utf-8") as fh:
        return subprocess.Popen([sys.executable, "-c", f"print({child_says.no_room_words(1.0)!r}); raise SystemExit({child_says.NO_ROOM})"],
                                stdout=fh, start_new_session=True)


@pytest.mark.parametrize("ends", ["no room", "killed", "its machine says so"])
def test_a_step_with_no_room_goes_one_machine_up_until_it_fits(tmp_path, machine, heard, monkeypatch, ends):
    ws, went, real = block(tmp_path / "case"), [], machine.run
    machine.up = ""

    def run(case, **k):
        on = MM.read(case)
        went.append(on["machine"] or on["where"])
        if len(went) == 1:
            return {"no room": {"rc": 0, "engineer_build": {"code": child_says.NO_ROOM}}, "killed": {"rc": 0, "engineer_build": {"code": -9}},
                    "its machine says so": {"rc": 1, "vm_ended": {"why": "out_of_memory"}}}[ends]
        return real(case, **k)
    monkeypatch.setattr(machine, "run", run)
    monkeypatch.setattr(base, "_here", _no_room)
    monkeypatch.setattr(fork_map, "limits", lambda: {"cpus": 2, "free_mb": 8192.0, "known": True})
    got = DC.trial_solve(ws, "bodyfit")
    assert went == ["cloud_run", "n2-highmem-8"] and got.ok is True and not got.why
    said = [s["words"] for s in heard if s.get("key") == "shell_local"]
    assert len(said) == 2 and all("bigger machine" in w and "Your mesh is safe" in w for w in said)


def test_one_whose_next_machine_is_not_to_be_had_says_that_and_nothing_of_memory(tmp_path, machine, monkeypatch):
    machine.up, machine.fails = "", "[CLOUD_RUN_FAILED] gone"
    monkeypatch.setattr(base, "_here", _no_room)
    got = DC.trial_solve(block(tmp_path / "case"), "bodyfit")
    assert got.ok is None and machine.runs == 1 and "memory" not in got.why and "machine" in got.why


def test_one_that_does_not_fit_the_largest_says_so_with_its_number(tmp_path, machine, monkeypatch):
    machine.up = MM.CEILING.name
    monkeypatch.setattr(machine, "run", lambda *_a, **_k: {"rc": 0, "engineer_build": {"code": child_says.NO_ROOM}})
    code, _s, tail = base.run_where_it_fits(solve_job.MODULE, [solve_job.VERB, str(_job(tmp_path))], mesh=tmp_path, log=tmp_path / "x.log",
                                            watch=tmp_path, reader=child_says.Reader(tmp_path / "x.log"))
    assert child_says.ended_words(code, tail).startswith(child_says.NO_ROOM_SAID)


def _job(d):
    (d / "run" / "builds" / "b1").mkdir(parents=True)
    (d / "run" / "builds" / "b1" / "job.json").write_text("{}")
    return d / "run" / "builds" / "b1" / "job.json"


def test_a_mesh_in_pieces_does_not_solve_and_is_refused(tmp_path):
    got = DC.trial_solve(block(tmp_path / "case", cut=True), "bodyfit")
    assert got.ok is False and not got.why and "2 disconnected regions" in got.facts["disconnected"]


def test_a_solve_that_breaks_is_not_made_and_says_why(tmp_path):
    ws = block(tmp_path / "case")
    (ws / "constant" / "polyMesh" / "owner").write_text("no labels")
    got = DC.trial_solve(ws, "bodyfit", kept_in=tmp_path)
    assert got.ok is None and got.why, "no solve that failed"
    (kept,) = tmp_path.glob("trial_solve_*.json")
    assert json.loads(kept.read_text())["why"] == got.why
    assert DC.trial_solve(ws, "bodyfit", kept_in=tmp_path) == got


# ------------------------------------------------------------------ the memory
_ASKS = """
import sys
import numpy as np
from meshpipeline.cad import fork_map
from meshpipeline.engines import child_says
real = fork_map.limits
fork_map.limits = lambda: {**real(), "free_mb": 400.0}
def work():
    child_says.say("measuring", "Reading the finished mesh")
    print("held", len(np.ones(int(float(sys.argv[1]) * 2**27))), flush=True)
    return 0
sys.exit(child_says.run(work))
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the limit is the kernel's")
@pytest.mark.parametrize("gib,ends", [(0.1, 0), (1.0, child_says.NO_ROOM)])
def test_a_program_that_needs_more_than_is_free_ends_itself_and_says_so(tmp_path, gib, ends):
    prog = tmp_path / "asks.py"
    prog.write_text(_ASKS)
    ran = subprocess.run([sys.executable, str(prog), str(gib)], capture_output=True, text=True, timeout=120)
    assert ran.returncode == ends, ran.stderr
    words = child_says.ended_words(ran.returncode, ran.stdout)
    assert words == "" if not ends else words.startswith(child_says.NO_ROOM_SAID) and "GiB free when it began" in words


def test_a_program_nobody_started_as_one_says_nothing(capsys):
    child_says.say("measuring", "Reading the finished mesh")
    assert capsys.readouterr().out == ""


def test_the_end_of_a_program_is_told_without_its_step_lines():
    step = child_says.MARK + '{"key": "measuring"}'
    assert child_says.ended_words(0, step) == ""
    said = child_says.ended_words(1, f"Traceback\nRuntimeError: no such patch\n{step}\n")
    assert said.endswith("RuntimeError: no such patch") and child_says.MARK not in said


def test_the_reader_hands_on_each_step_and_begins_anew_with_its_machine(tmp_path, heard):
    log = tmp_path / "x.log"
    log.write_text(child_says.MARK + json.dumps({"key": "measuring", "label": "measuring", "words": "A", "n": 1, "of": 4}) + "\nother\n" + child_says.MARK + '{"key"')
    reader = child_says.Reader(log)
    reader.poll()
    assert [s["words"] for s in heard] == ["A"], "a line half written waits"
    log.write_text(child_says.MARK + json.dumps({"key": "measuring", "label": "measuring", "words": "B"}) + "\n")
    reader.anew(0.0)
    reader.poll()
    assert [s["words"] for s in heard] == ["A", "B"]


def test_a_measuring_with_no_room_is_a_fault_of_ours_and_the_mesh_stays(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import base, stands
    out = tmp_path / "b1"
    out.mkdir()
    monkeypatch.setattr(base, "run_child", lambda *_a, **_k: (child_says.NO_ROOM, 3.0, child_says.no_room_words(1.0)))
    said = stands.measure(SimpleNamespace(module="x"), out, 60.0)
    assert said.startswith(child_says.NO_ROOM_SAID) and "exit" not in said


# ------------------------------------------------------------------ what the user reads
def test_a_step_says_what_it_does_and_how_far_it_is_once_a_count(tmp_path):
    lines = []

    class Page:
        async def anarrate(self, _kind, line, **kw):
            lines.append((line, kw["n"], kw["of"], kw["unit"]))

    async def run():
        sink = mesh_progress.narrating(lambda: Page(), asyncio.get_running_loop(), op_prefix="after:1")
        with mesh_progress.relaying(sink):
            for n in (None, 10, 10, 40):
                await asyncio.to_thread(mesh_progress.report, {
                    "key": solve_job.STEP, "label": solve_job.STEP, "words": "Checking that all cells hang together",
                    **({} if n is None else {"n": n, "of": 100, "unit": "percent"})})
        await asyncio.sleep(0.05)
    asyncio.run(run())
    words = "Checking that all cells hang together"
    assert lines == [(words, None, None, ""), (words, 10, 100, "percent"), (words, 40, 100, "percent")]


def test_a_check_not_made_stands_with_the_delivered_mesh_and_is_no_pass():
    from meshpipeline.application import final_result as fr
    from meshpipeline.engines.resolution_policy import CHECK_NOT_MADE
    why = f"{child_says.NO_ROOM_SAID}: 1.0 GiB free when it began"
    note = DC.not_made_caveat(DC.SOLVE, why)
    assert note["kind"] == CHECK_NOT_MADE == fr._CHECK_NOT_MADE
    record = {"status": "succeeded", "reviewer_verdict": "passed", "requirement_caveats": [note]}
    assert fr.review_outcome_of(record) == "passed_with_notes"
    assert any(why in w for w in fr.review_concerns_of(record))


# ------------------------------------------------------------------ the same numbers however the work is split
def test_the_size_of_a_hexahedron_is_the_same_in_blocks_of_any_length(tmp_path, monkeypatch):
    from meshpipeline.engines import cfd_cell_measures as CM
    rng = np.random.default_rng(1)
    mesh = CM.read(block(tmp_path / "case", 7))
    mesh = {**mesh, "points": mesh["points"] * np.array([1.0, 2.0, 5.0]) + rng.random(mesh["points"].shape) * 1e-4}
    V, _C = CM.volumes_and_centres(mesh)
    whole = CS.of_cells(mesh, V, CM.kind_of_cells(mesh))
    assert np.allclose(whole, 2e-3, rtol=0.2), "the middle one of its three directions"
    monkeypatch.setattr(CS, "_BLOCK", 50)
    monkeypatch.setattr(CS, "_BOXES", 100)
    assert np.array_equal(CS.of_cells(mesh, V, CM.kind_of_cells(mesh)), whole)


def test_the_highest_come_first_and_equal_ones_in_the_mesh_s_order():
    from meshpipeline.engineer.fluid_cells import _highest
    vals = np.array([1.0, 5.0, 3.0, 5.0, 0.0, 3.0])
    assert _highest(vals, 3).tolist() == [1, 3, 2] and _highest(vals, 9).tolist() == [1, 3, 2, 5, 0, 4]
