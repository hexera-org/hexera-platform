"""Netgen's plan is built once (22 Dec): whatever stops it comes back as one stop with its step, why and where, and a mesh
with invalid cells is kept (engines/netgen/runner.py). The real runner on stand-in programs."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from meshpipeline.engines.netgen import runner as R
from meshpipeline.sandbox import safe_exec as SE

#: a gmshToFoam that makes the five files
CONVERTS = """gmshToFoam() { mkdir -p constant/polyMesh
for f in points faces owner neighbour; do echo x > constant/polyMesh/$f; done
printf '1\\n(\\n    wall\\n    {\\n        type patch;\\n        nFaces 1;\\n    }\\n)\\n' > constant/polyMesh/boundary; }
"""


def _run(ws: Path, monkeypatch, child: str, *, foam: str = CONVERTS, quality: dict | None = None) -> dict:
    """The runner on a stand-in for netgen_mesh.py whose body is `child` (`said(**facts)` writes its record)."""
    (ws / "netgen_spec.json").write_text(json.dumps({"walls": ["wall"], "layers": 5, "feature_angle": 30.0,
                                                     "estimated_cells": 1234}))
    (ws / R.FLUID_BOUNDARY).write_text("x")
    script = ws / "stand_in.py"
    script.write_text("import json, os, sys\nfrom pathlib import Path\nws = Path(sys.argv[1])\n"
                      "open(ws / 'started', 'a').write('x')\n"
                      f"def said(**kw): (ws / {R.RUN_FILE!r}).write_text(json.dumps(kw))\n" + child)
    (ws / "bashrc").write_text(foam)
    monkeypatch.setattr(R, "available", lambda: True)
    monkeypatch.setattr(R, "netgen_python", lambda: sys.executable)
    monkeypatch.setattr(R, "SCRIPT", script)
    monkeypatch.setattr(R, "check_mesh", lambda *_a, **_k: dict(quality or {"mesh_ok": True, "cells": 9}))
    return R._run_netgen_local(ws, timeout=600, bashrc=str(ws / "bashrc"))


MESHED = f"said(step='volume', ok=True, cells=9, by_type={{'tetrahedra': 9}}); (ws / {R.VOLUME_MSH!r}).write_text('x')\n"


@pytest.mark.parametrize(("child", "step", "why", "at"), [
    ("said(step='surface'); os.kill(os.getpid(), 11)", R.SURFACE, "its process died (signal 11); the edge angle was 30 degrees", 0),
    ("said(step='volume'); os.kill(os.getpid(), 6)", R.VOLUME, "making the layers and the volume: its process died (signal 6)", 0),
    ("said(step='surface', edges_not_of_two=2, at_m=[[0, 0, .001], [0, 0, .002]], ok=False, why='no mesh'); sys.exit(2)",
     R.SURFACE, "2 edges of its surface do not join exactly two triangles", 2),
    ("said(step='volume', ok=False, why='Netgen made no volume elements'); sys.exit(2)", R.VOLUME, "Netgen made no volume elements", 0),
    ("said(step='surface', ok=False, why='a face lies on two patches', at_m=[[1, 2, 3]]); sys.exit(3)", R.SURFACE, "lies on two patches", 1),
    ("said(step='volume', ok=False, why='2% filled'); print(' ERROR: mesh has still open quads', flush=True); sys.exit(2)", R.VOLUME,
     "2% filled; Netgen said: ERROR: mesh has still open quads", 0),
    ("sys.exit(5)", R.SURFACE, "ended by itself (exit 5) and said nothing", 0),
    ("said(step='volume')", R.VOLUME, "left no mesh", 0),
])
def test_a_run_that_makes_no_mesh_is_one_stop_and_is_not_tried_again(tmp_path, monkeypatch, child, step, why, at):
    got = _run(tmp_path, monkeypatch, child)
    assert (tmp_path / "started").read_text() == "x", "one plan, one run"
    assert got["rc"] != 0 and got["stop"]["step"] == step and why in got["stop"]["why"], got["stop"]
    assert len(got["stop"]["at_mm"]) == at and got["cells_planned"] == 1234
    assert not (tmp_path / "constant" / "polyMesh").exists()
    assert json.loads((tmp_path / R.REPORT_FILE).read_text())["stop"] == got["stop"]


def test_the_places_of_a_stop_are_in_mm(tmp_path, monkeypatch):
    got = _run(tmp_path, monkeypatch, "said(step='surface', why='x', at_m=[[0.001, 0.002, 0.003]]); sys.exit(2)")
    assert got["stop"]["at_mm"] == [pytest.approx([1.0, 2.0, 3.0])]


@pytest.mark.parametrize(("ends", "field", "why"), [
    (SE.MemoryExpired([], 1, used_gib=30.0, limit_gib=32.0), "out_of_memory", "run out of memory (30 of 32 GiB in use)"),
    (SE.StalledExpired([], 1, silence_s=1800, ran_s=2000), "stalled", "printed nothing for 30 minutes"),
])
@pytest.mark.parametrize("at", ["netgen", "gmshToFoam"])
def test_memory_and_silence_are_told_as_what_they_are_at_either_program(tmp_path, monkeypatch, ends, field, why, at):
    real = R.run_guarded

    def run(cmd, **kw):
        assert kw["stall_s"], "watched for silence, no clock of its own"
        if (at == "netgen") == (cmd[0] == sys.executable):
            raise ends
        return real(cmd, **kw)
    monkeypatch.setattr(R, "run_guarded", run)
    got = _run(tmp_path, monkeypatch, MESHED)
    assert got[field] is True and got["rc"] != 0 and why in got["stop"]["why"]
    assert "SIGHUP" not in got["log_tail"] and not got["signalled"]
    assert got["stop"]["step"] == (R.CONVERT if at == "gmshToFoam" else R.SURFACE)
    if field == "out_of_memory":
        assert (got["used_gib"], got["limit_gib"], got["timed_out"]) == (30.0, 32.0, False)


@pytest.mark.parametrize(("foam", "why"), [
    ("gmshToFoam() { kill -11 $$; }", "died"), ("gmshToFoam() { return 0; }", "no points, faces, owner"),
    ("gmshToFoam() { printf -- '--> FOAM FATAL ERROR:\\nno controlDict\\n'; return 1; }",
     "exit 1 and no points, faces, owner, neighbour, boundary: no controlDict")])
def test_a_mesh_openfoam_cannot_read_stops_at_that_step(tmp_path, monkeypatch, foam, why):
    got = _run(tmp_path, monkeypatch, MESHED, foam=foam)
    assert got["rc"] != 0 and got["stop"]["step"] == R.CONVERT and why in got["stop"]["why"], got["stop"]


def test_a_mesh_with_invalid_cells_is_kept_with_their_places(tmp_path, monkeypatch):
    got = _run(tmp_path, monkeypatch, MESHED, quality={"fatal": ["negative volume cells"], "fatal_points": [[0, 0, 1]]})
    assert got["rc"] == 0 and "stop" not in got
    assert (tmp_path / "constant" / "polyMesh" / "owner").exists()
    q = json.loads((tmp_path / R.QUALITY_FILE).read_text())
    assert q["fatal"] == ["negative volume cells"] and q["fatal_points"] == [[0, 0, 1]]


def test_what_was_not_measured_and_what_was_joined_is_told(tmp_path, monkeypatch):
    from meshpipeline.engines import layer_walls, passage

    def broken(*_a, **_k):
        raise ValueError("no points")
    monkeypatch.setattr(passage, "passage_of_polymesh", broken)
    monkeypatch.setattr(layer_walls, "of_case", broken)
    weld = {"joined": 3, "joined_within_m": 1e-7, "dropped": 0, "flat": 1, "parted": 0}
    got = _run(tmp_path, monkeypatch, MESHED.replace("ok=True", f"ok=True, naming={{'weld': {weld}}}"))
    told = got["quality"]["told"]
    assert got["rc"] == 0 and len(told) == 3
    assert "cells across the passages could not be counted" in told[0] and "layers on the wall could not be counted" in told[1]
    assert "3 corners closer than 0.0001 mm" in told[2] and "1 triangles with no height" in told[2]


def test_a_run_that_worked_says_nothing_it_did_not_do(tmp_path, monkeypatch):
    got = _run(tmp_path, monkeypatch, MESHED.replace("ok=True", "ok=True, naming={'weld': {'joined': 0, 'dropped': 0}}"))
    assert got["rc"] == 0 and not any("Netgen read" in x for x in got["quality"]["told"])
    assert "type            wall;" in (tmp_path / "constant" / "polyMesh" / "boundary").read_text()
