# Responsibility: Verify that checkMesh decides a stop the same way for cfMesh and Netgen (the approved pipeline, steps 6 and 8): a check that
#   dies, hangs or runs out of memory is said as that and never as a sound mesh; no clock ends one that is alive; every check it
#   fails is a stop with its places; its log lies beside the mesh. checkMesh is a stand-in program: no mesher runs.
from __future__ import annotations

import importlib
import json
import subprocess

import numpy as np
import pytest
from tests.unit.engines.test_checkmesh_validity import _INVALID, _SKEW_ONLY

from meshpipeline.contracts.native_time import STALL_WINDOW_S
from meshpipeline.engines import check_stops as CS
from meshpipeline.engines import fatal_places as FP
from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired

ENGINES = ("cfmesh", "netgen")
_SOUND = "Mesh stats\n    cells:            10\n    faces:            60\nChecking geometry...\n\nMesh OK.\n\nEnd\n"
_LONG = (_SOUND.replace("Mesh OK.", " ***High aspect ratio cells found, Max aspect ratio: 1520.3, number of cells 4\n"
                                    "  <<Writing 4 cells with high aspect ratio to set highAspectRatioCells\n\nFailed 1 mesh checks."))


def _check(engine, ws, monkeypatch, body: str = "", raises: Exception | None = None) -> dict:
    """check_mesh of this mesher with a checkMesh of `body` (bash) in place of OpenFOAM's."""
    fx = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec")
    monkeypatch.setattr(fx, "scan_case_dicts", lambda _ws: "")
    if raises is not None:
        def run(*_a, **_k):
            raise raises
        monkeypatch.setattr(fx, "run_guarded", run)
    env = ws / "bashrc"
    env.write_text("checkMesh() {\n" + (body or ":") + "\n}\nexport -f checkMesh\n")
    return fx.check_mesh(ws, bashrc=str(env))


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("body, said", [("echo 'Checking topology...'; kill -9 $BASHPID", "SIGKILL"),
                                        ("echo 'Checking topology...'; exit 3", "exit code 3"), ("", "it wrote nothing")])
def test_a_check_that_dies_is_a_stop_of_its_own(engine, body, said, tmp_path, monkeypatch):
    q = _check(engine, tmp_path, monkeypatch, body)
    stop = CS.stops(q)
    assert q["check_unmeasured"] and not q["mesh_ok"] and q["fatal"], q
    assert stop is not None and stop.unmeasured and not stop.valid and stop.at == [] and said in stop.words, stop
    if "topology" in body:
        assert "Checking topology" in stop.words and "Checking topology" in (tmp_path / "log.checkMesh").read_text()


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("exc, said", [
    (StalledExpired("checkMesh", None, silence_s=900.0, ran_s=4000.0), "no sign of life for 15 min"),
    (MemoryExpired("checkMesh", None, used_gib=60.0, limit_gib=64.0), "60 of 64 GiB"),
    (FileNotFoundError("bash"), "could not be started")])
def test_a_check_our_watch_ends_says_which(engine, exc, said, tmp_path, monkeypatch):
    stop = CS.stops(_check(engine, tmp_path, monkeypatch, raises=exc))
    assert stop is not None and stop.unmeasured and said in stop.words, stop


@pytest.mark.parametrize("engine", ENGINES)
def test_no_clock_ends_a_check_that_is_alive(engine, tmp_path, monkeypatch):
    fx = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec")
    seen: dict = {}

    def run(args, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(args, 0, _SOUND, "")
    monkeypatch.setattr(fx, "scan_case_dicts", lambda _ws: "")
    monkeypatch.setattr(fx, "run_guarded", run)
    q = fx.check_mesh(tmp_path)
    assert seen.get("timeout") is None and seen["stall_s"] == STALL_WINDOW_S
    assert q["mesh_ok"] and CS.stops(q) is None and q["failed_checks"] == 0
    assert (tmp_path / "log.checkMesh").read_text() == _SOUND


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("text, valid, said", [
    (_INVALID, False, ["2 zero-area faces", "2 faces 90 degrees or more out of square", "2 faces more skewed", "6.08"]),
    (_SKEW_ONLY, True, ["2 faces more skewed", "6.08"]), (_LONG, True, ["4 cells longer", "1,520 times"])],
    ids=["invalid", "skewed", "long"])
def test_every_check_it_fails_is_a_stop_with_its_places(engine, text, valid, said, tmp_path, monkeypatch):
    asked: list = []

    def read(_ws, named, **_k):
        asked.extend(named)
        return [FP._Set(np.arange(2), [[float(i), len(asked), 0.0]], "") for i in range(len(named))]
    monkeypatch.setattr(FP, "_read", read)
    (tmp_path / "said.txt").write_text(text)
    q = _check(engine, tmp_path, monkeypatch, f"cat '{tmp_path / 'said.txt'}'")
    stop = CS.stops(json.loads(json.dumps(q)))
    n = text.count("***")
    assert stop is not None and stop.valid is valid and not stop.unmeasured and len(stop.checks) == n == q["failed_checks"], stop
    assert all(w in stop.words for w in said), stop.words
    assert len(asked) == len(stop.at) == n and all(kind == ("cellSet" if "Cells" in name else "faceSet") for kind, name in asked), asked
    assert (tmp_path / "log.checkMesh").read_text().count("***") == n


def test_a_fault_with_no_known_place_is_told_with_its_count_and_why(tmp_path, monkeypatch):
    monkeypatch.setattr(FP, "_read", lambda _ws, named, **_k: [FP._Set(np.arange(3), [], "writeMeshObj did not finish") for _ in named])
    (tmp_path / "said.txt").write_text(_INVALID)
    stop = CS.stops(json.loads(json.dumps(_check("cfmesh", tmp_path, monkeypatch, f"cat {tmp_path}/said.txt"))))
    assert "3 zero-area faces (no place is known of them: writeMeshObj did not finish)" in stop.words, stop.words
    assert "more skewed than it allows (the worst 6.08) (no place is known of them: writeMeshObj" in stop.words and not stop.at


def test_a_record_with_no_list_of_its_checks_is_read_too():
    assert CS.stops({"mesh_ok": True, "fatal": [], "skew_faces": 0}) is None and CS.stops({}) is None
    skew = CS.stops({"fatal": [], "skew_faces": 40, "max_skewness": 7.0, "skew_points": [[1, 2, 3]]})
    assert skew.valid and skew.count == 40 and "40 faces more skewed than it allows (the worst 7)" in skew.words and skew.at == [[1.0, 2.0, 3.0]]
    bad = CS.stops({"fatal": ["open cells", "zero-area faces"], "fatal_points": [[0, 0, 1], [0, 0, 2]]})
    assert not bad.valid and bad.count == 2 and "open cells; zero-area faces" in bad.words
