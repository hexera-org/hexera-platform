# Responsibility: Verify what cfMesh and Netgen builds stop with (the approved pipeline, steps 6 to 9): every fault checkMesh found is a stop
#   with its places, whatever ended the run is said as what it was with its figures, a fault of the surface is never told as the
#   place a mesher stopped at, a whole mesh stays the finished build it is with the stop beside it, and one whose check died is not
#   made again to be checked.
# Boundaries: no mesher runs. The records its run leaves (native.json, mesh_quality.json) are written here, the measuring child and
#   the mesh machine answer at the seams they are called through.
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engineer.test_surface_fix import _box, _skin

from meshpipeline.cad.stl_io import write_stl_binary
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import surface_fix as SF
from meshpipeline.engineer.routes import base as BASE
from meshpipeline.engineer.routes import foam_cfd, hexcore, netgen_cfd
from meshpipeline.engineer.routes.base import BuildResult
from meshpipeline.engines import check_stops as CS
from meshpipeline.engines.bodyfit import local_rework as LRW

FIXERS = {"cfmesh": SF.CFMESH, "netgen": SF.NETGEN}
SKEWED = {"mesh_ok": False, "cells": 10, "fatal": [], "skew_faces": 40, "max_skewness": 7.2, "skew_points": [[1e-3, 5e-4, 5e-4]]}
INVALID = {"mesh_ok": False, "cells": 10, "fatal": ["negative-volume cells"], "fatal_counts": {"negative-volume cells": 3},
           "fatal_count": 3, "fatal_points": [[1e-3, 5e-4, 5e-4]], "skew_faces": 0}
#: words that tell Opus what to do about it: a stop has facts alone
ADVICE = ("look for", "or use", "change the size", "coarser", "larger count", "allow more", "widen", "try ", "should", "instead", "set a", "set the")


def _run(tmp_path, *, native=None, quality=None, holes: int = 0, controls=(), bid: str = "b1"):
    """A run folder with one build in it, as its mesher left it; `holes`: triangles its surface lacks."""
    out = tmp_path / "builds" / bid
    (out / "case").mkdir(parents=True)
    C = _box()
    write_stl_binary(out / "case" / "input.stl", C[holes:] * 1e-3)
    if not (tmp_path / "scene").exists():
        (tmp_path / "scene").mkdir()
        s = _skin(C)
        np.savez(tmp_path / "scene" / "scene.npz", X=s.P, T=s.T, F=np.ones(len(s.T), dtype=int))
        (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [{"id": "F1", "parts": ["P1"]}]}))
    if native is not None:
        (out / "native.json").write_text(json.dumps(native))
    if quality is not None:
        (out / "case" / "constant" / "polyMesh").mkdir(parents=True)
        (out / "case" / "constant" / "polyMesh" / "owner").write_text("0")
        (out / "case" / "mesh_quality.json").write_text(json.dumps(quality))
        (out / "job.json").write_text(json.dumps({"out": str(out), "controls": list(controls), "polymesh": "x"}))
        (out / "result.json").write_text(json.dumps({"ok": True, "applied": [], "notes": []}))
    return out


def _stopped(tmp_path, *, ok: bool = False, error: str = "it made no mesh", name: str = "cfMesh", bid: str = "b1", **kw):
    r = BuildResult(build_id=bid, ok=ok, seconds=1.0, error="" if ok else error)
    return SF.stopped(tmp_path, bid, r, makes=f"{name}: x", surface=tmp_path / "builds" / bid / "case" / "input.stl", cell_mm=0.1,
                      **{"fixes": False, **kw})


def _told(out, engine: str = "cfmesh") -> dict:
    """The stop as Opus reads it, with no advice in it."""
    raw, fixer = FX.read(out), FIXERS[engine]
    assert raw is not None
    got = FX.told(raw, fixer.step(raw), fixer.ways(raw))
    assert "script" in got["ways"] and "repair" in got["ways"] and got["kept"] == [] and "whole mesh" in got["made_again"], got
    facts = json.dumps({k: v for k, v in got.items() if k not in ("ways", "ways_not_now")}).lower()
    assert not [w for w in ADVICE if w in facts], facts
    return got


@pytest.mark.parametrize("engine", FIXERS)
def test_faults_a_solver_still_runs_on_are_told_beside_a_finished_mesh(engine, tmp_path):
    out = _run(tmp_path, native={"rc": 0}, quality=SKEWED)
    r = _stopped(tmp_path, ok=True)
    got = _told(out, engine)
    assert r.ok and not r.error and json.loads((out / "result.json").read_text())["ok"], r
    assert "40 faces more skewed" in got["reason"] and got["how_much"] == 40 and got["places"][0]["at_mm"] == [1.0, 0.5, 0.5], got
    assert got[FX.STANDS] == FX.STANDS_SAID and "as_is" not in got["ways"] and "go_on" in got["ways_not_now"], got


@pytest.mark.parametrize("engine", FIXERS)
@pytest.mark.parametrize("line", ["Boundary openness (1e-3 0 0) possible hole in boundary description.", "Cells with something new found, number of cells: 4", ""])
def test_a_failed_check_nobody_knows_to_be_harmless_is_a_failed_build(engine, line, tmp_path):
    out = _run(tmp_path, native={"rc": 0}, quality={"mesh_ok": False, "cells": 10, "fatal": [], "failed_checks": 1,
                                                   "failed": [{"said": line, "invalid": False}] if line else []})
    r = _stopped(tmp_path, ok=True, name={"cfmesh": "cfMesh", "netgen": "Netgen"}[engine])
    got = _told(out, engine)
    assert not r.ok and FX.STANDS not in got and (line or "a failed check that has no name") in got["reason"], got


def test_a_figure_under_vmtks_own_floor_is_no_failed_line_of_checkmeshs(tmp_path):
    from meshpipeline.engines import cfd_engineer as CE
    out = _run(tmp_path, native={"rc": 0}, quality={"mesh_ok": False, "cells": 10, "fatal": [], "min_quality": 0.01})
    assert _stopped(tmp_path, ok=True, name="VMTK").ok and FX.read(out) is None
    (row,) = CE.final_check({}, {"quality": {"mesh_ok": False, "inverted": 0, "fatal": [], "min": 0.01}})      # (the product's check holds it)
    assert row["what"] == "checkMesh faults" and not row.get("said_only")


def test_an_invalid_mesh_is_a_failed_build(tmp_path):
    out = _run(tmp_path, native={"rc": 0}, quality=INVALID)
    r = _stopped(tmp_path, ok=True)
    got = _told(out)
    assert FX.STANDS not in got and not json.loads((out / "result.json").read_text())["ok"]
    assert not r.ok and "3 negative-volume cells" in got["reason"] and got["how_much"] == 3 and "as_is" not in got["ways"], got


def test_a_check_that_died_is_told_as_that_with_the_mesh_kept(tmp_path):
    out = _run(tmp_path, native={"rc": 0}, quality=CS.unfinished("checkMesh did not finish: it was killed (SIGKILL); it wrote nothing"), holes=1)
    assert not _stopped(tmp_path, ok=True).ok
    got = _told(out)
    assert got["kind"] == "check" and "SIGKILL" in got["reason"] and got["finished_mesh_kept"] and "check" in got["step"], got
    assert "go_on" in got["ways"] and "as_is" not in got["ways"] and "the_surface_it_was_given" not in got


def test_a_run_out_of_memory_says_so_with_its_figures(tmp_path):
    out = _run(tmp_path, native={"rc": -1, "out_of_memory": True, "used_gib": 60.0, "limit_gib": 64.0, "cells_planned": 31_000_000,
                                 "log_tail": "netgen-python was killed by SIGHUP (rc=-1)"})
    assert not _stopped(tmp_path, error="Netgen made no OpenFOAM mesh of this fluid: netgen-python was killed by SIGHUP", name="Netgen").ok
    got = _told(out, "netgen")
    assert got["kind"] == "memory" and "60 GiB in use of 64" in got["reason"] and "31,000,000 cells" in got["reason"], got
    assert got["used_gib"] == 60.0 and got["cells_planned"] == 31_000_000 and "go_on" in got["ways"] and got["places"] == []


@pytest.mark.parametrize("rc, word", [(-11, "SIGSEGV"), (137, "SIGKILL")])
def test_a_mesher_that_died_says_of_what(rc, word, tmp_path):
    out = _run(tmp_path, native={"rc": rc, "log_tail": "x"})
    _stopped(tmp_path)
    got = _told(out)
    assert word in got["reason"] and got["kind"] == "crashed" and "go_on" in got["ways"], got


def test_the_step_that_failed_is_told_as_its_mesher_recorded_it(tmp_path):
    out = _run(tmp_path, holes=1, native={"rc": 1, "stop": {"step": "layers and volume", "why": "two layers met at a corner",
                                                             "at_mm": [[1.0, 0.0, 0.0], [1.0, 1.0, 1.0]], "count": 7}})
    _stopped(tmp_path, name="Netgen")
    got = _told(out, "netgen")
    assert got["step"] == "layers and volume" and got["how_much"] == 7 and "two layers met at a corner" in got["reason"], got
    assert sorted(p["at_mm"] for p in got["places"]) == [[1.0, 0.0, 0.0], [1.0, 1.0, 1.0]]


def test_faults_of_the_surface_are_not_the_place_it_stopped_at(tmp_path):
    out = _run(tmp_path, native={"rc": 1, "log_tail": "x"}, holes=1)
    _stopped(tmp_path)
    got = _told(out)
    assert got["places"] == [] and got["how_much"] == 0 and got["place"] == "none is known", got
    assert "3 open edges" in got["the_surface_it_was_given"] and "open edges" not in got["reason"]
    assert sum(p["how_many"] for p in got["faults_of_that_surface"]) == 3 and all("open edges" in p["what"] for p in got["faults_of_that_surface"])


def test_a_mesh_given_up_half_way_is_not_one_that_stands(tmp_path):
    """cfMesh lost an opening: its mesh lies in the case, and the run said no."""
    out = _run(tmp_path, native={"rc": 1, "log_tail": "outlet_2 has no faces"}, quality=INVALID)
    (out / "case" / "mesh_quality.json").unlink()
    _stopped(tmp_path, at_mm=[[1.0, 0.5, 0.5]])
    got = _told(out)
    assert got["places"][0]["at_mm"] == [1.0, 0.5, 0.5] and got["how_much"] == 1 and "finished_mesh_kept" not in got, got
    assert "as_is" not in got["ways"] and got["step"] == "making the mesh"


def test_a_count_that_cannot_be_held_is_a_stop_too(tmp_path):
    from meshpipeline.engines.count_aim import CLASH
    out = _run(tmp_path)
    r = _stopped(tmp_path, error=f"{CLASH}cells of 1 mm come to about 900,000,000 cells here, and the largest machine meshes 200,000,000")
    got = _told(out)
    assert not r.ok and r.error.startswith(CLASH) and got["kind"] == "count" and "900,000,000" in got["reason"] and got["step"] == "planning the mesh"


def _seams(monkeypatch, checked: dict | None = None) -> list:
    """The measuring child and the mesh machine, answering; the machine leaves `checked` as the mesh's record."""
    asked: list = []

    def child(_module, args, **_kw):
        out = json.loads(Path(args[1]).read_text())["out"]
        f = Path(out) / "result.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "ok": True, "mesh_path": f"{out}/case/constant/polyMesh"}))
        asked.append("measured")
        return 0, 0.1, ""

    def machine(case, **_kw):
        asked.append(json.loads((case / LRW.REWORK_FILE).read_text()) if (case / LRW.REWORK_FILE).is_file()
                     else [p.name for p in case.iterdir()])
        (case / "mesh_quality.json").write_text(json.dumps(checked or {}))
        return {"rc": 0}
    monkeypatch.setattr(BASE, "run_child", child)
    monkeypatch.setattr(hexcore, "run_case", machine)
    return asked


@pytest.mark.parametrize("cls", [foam_cfd.CfMeshCfd, netgen_cfd.NetgenCfd])
def test_a_check_that_died_is_run_again_alone(cls, tmp_path, monkeypatch):
    size = {"id": "C1", "op": "size", "size_mm": 1.0}
    out = _run(tmp_path, native={"rc": 0}, quality=CS.unfinished("checkMesh did not finish: it was killed (SIGKILL); it wrote nothing"),
               controls=[size])
    _stopped(tmp_path, ok=True)
    asked = _seams(monkeypatch, checked=SKEWED)
    for f in ("_build_once", "_configure"):
        if hasattr(cls, f):
            monkeypatch.setattr(cls, f, lambda *_a, **_k: pytest.fail("the mesh was made again"))
    word = [size, {"id": "S1", "op": FX.OP, "how": "go_on", "base": "b1"}]
    # with anything else changed too the mesh is another one: it is made
    assert SF.finished(tmp_path, [{**size, "size_mm": 2.0}, word[1]]) is None
    r = cls("part.step", 1.0).build(tmp_path, "b2", word)
    assert r.ok and asked[-1] == "measured" and asked[0] == {"base": "b1", "reworks": []}, asked
    assert json.loads((tmp_path / "builds" / "b2" / "case" / "mesh_quality.json").read_text()) == SKEWED
    assert FX.stands(FX.read(tmp_path / "builds" / "b2")) and "b2" in r.mesh_path and out.is_dir()


def _pipe(sheet: bool = False) -> SF.Skin:
    """A square pipe's fluid boundary as it is staged with the part's own skin: bore, end faces and outside one wall, a lid on
    each opening. `sheet`: one more wall triangle standing on an edge of the bore."""
    def ring(r: float, x: float) -> list[list[float]]:
        return [[x, -r, -r], [x, r, -r], [x, r, r], [x, -r, r]]
    P = np.array([*ring(1, 0), *ring(1, 9), *ring(2, 0), *ring(2, 9), [4, 0, 0]], float)
    T: list[list[int]] = []
    for k in range(4):
        j = (k + 1) % 4
        for a, b, c, d in ((k, j, 4 + j, 4 + k), (8 + k, 12 + k, 12 + j, 8 + j), (k, 8 + k, 8 + j, j), (4 + k, 4 + j, 12 + j, 12 + k)):
            T += [[a, b, c], [a, c, d]]
    walls = len(T) + sheet
    T += [[0, 4, 16]] * sheet + [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7]]
    return SF.Skin(P, np.array(T), np.repeat([0, 1, 2], [walls, 2, 2]), ("wall", "inlet", "outlet"))


def test_the_rim_of_an_opening_is_no_fault():
    """A sound pipe's stop said "126 edges with more than two triangles" at its two mouths (real cfMesh, killed on purpose)."""
    assert not [r for r in SF.faults(_pipe()) if "more than two" in r["what"]]
    standing = [r for r in SF.faults(_pipe(sheet=True)) if "more than two" in r["what"]]
    assert standing and standing[0]["count"] == 1


def test_a_program_that_died_is_named_as_itself(tmp_path):
    """gmshToFoam killed (real run, 22 Dec): the stop said "Netgen died"."""
    why = "gmshToFoam, turning Netgen's cells into an OpenFOAM mesh: its process died (signal 9)"
    out = _run(tmp_path, native={"rc": -9, "stop": {"step": "to OpenFOAM", "why": why, "at_mm": []}})
    _stopped(tmp_path, name="Netgen")
    said = json.loads((out / "spot.json").read_text())
    assert said["why"] == why and said["kind"] == "crashed" and said["stage"] == "to OpenFOAM"
