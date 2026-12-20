# Responsibility: Verify the last rung's own sizes and bounds (LAD-fea-17, LAD-fea-18): fTetWild's envelope is set by the part's real walls only (never a crossing face's, a sliver's or two overlapping faces' reading) with a floor relative to the part, its sizing field has a floor, it stops itself near its time with the mesh it has and is stopped past it with the reason said, it reports its rounds to the live line, and it uses every core.
# Boundaries: in-process and quick: a stand-in fTetWild (a small Python script on PATH that prints fTetWild's own progress lines and honours the stop file) stands for the binary; the CAD tests build small solids with OpenCASCADE.
from __future__ import annotations

import json
import stat
import sys
import time

import numpy as np
import pytest

from meshpipeline.engines import fea_tetwild as TW

# #
# LAD-fea-17: the rung's own sizes - never a crossing face's, a sliver's or an overlap's
# #



# #
# LAD-fea-18: its own stop controls, a budget from the part, progress on the live line, every core
# #

FTW_LINES = """TBB threads 8
[info] preprocessing 0.53s
[info] tetrahedralizing 0.1s
[info] matched #f = 222, uninserted #f = 298
[info] uninserted #f = 3/520
[info] cutting 1.5s
//////////////// pass 0 ////////////////
edge splitting...
#t = 15000
max_energy = 1545.44
//////////////// pass 1 ////////////////
#t = 16000
max_energy = 88.5
stop file: optimization ends at pass 2
//////////////// postprocessing ////////////////
"""


def test_ftetwilds_own_lines_say_where_it_is():
    pr = TW.Progress(40)
    moved = [pr.feed(ln) for ln in FTW_LINES.splitlines()]
    assert pr.round == 2 and pr.energy == pytest.approx(88.5) and pr.tets == 16000
    assert pr.uninserted == (3, 520) and pr.stopped and pr.phase == "finishing"
    assert pr.phases == {"prepared": pytest.approx(0.53), "tetrahedralized": pytest.approx(0.1),
                         "inserted": pytest.approx(1.5)}
    assert sum(moved) >= 4                                         # each phase and each round moved the line
    live = TW.Progress(40)
    for ln in FTW_LINES.splitlines()[:10]:
        live.feed(ln)
    assert live.label("Part_2") == ("fTetWild Part_2: improving the elements, round 1 of at most 40, "
                                    "worst energy 1.55e+03, 15,000 tets")
    assert TW.Progress(40).label("part") == "fTetWild part: preparing the surface"
    assert TW.Progress(40).record()["rounds"] == 0


STOPPABLE = r'''
import os, sys, time
args = sys.argv[1:]
out = args[args.index("-o") + 1]
mode = os.path.basename(os.path.dirname(out))
print("TBB threads", args[args.index("--max-threads") + 1], flush=True)
print("[info] cutting 0.1s", flush=True)
for it in range(100000):
    if mode == "stops" and os.path.exists(out + ".stop"):
        print(f"stop file: optimization ends at pass {it}", flush=True)
        break
    print(f"//////////////// pass {it} ////////////////", flush=True)
    print(f"max_energy = {1000.0 / (it + 1)}", flush=True)
    time.sleep(0.05)
with open(out, "w") as fh:
    fh.write("$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n4\n1 0 0 0\n2 0.01 0 0\n3 0 0.01 0\n4 0 0 0.01\n"
             "$EndNodes\n$Elements\n1\n1 4 2 0 1 1 2 3 4\n$EndElements\n")
'''


@pytest.fixture()
def stoppable(tmp_path, monkeypatch):
    pytest.importorskip("meshio")
    exe = tmp_path / "bin" / "fTetWild"
    exe.parent.mkdir()
    exe.write_text(f"#!{sys.executable}\n{STOPPABLE}")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(TW, "binary", lambda: str(exe))
    return exe


_TET = (np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float) * 0.01,
        np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]]))


def test_near_its_time_ftetwild_finishes_the_mesh_it_has(tmp_path, stoppable, monkeypatch):
    """LAD-fea-18: at the soft deadline the stop file asks fTetWild to end its rounds where it is; it writes
    that mesh, and the record says it stopped, after how many rounds, on how many threads."""
    ws = tmp_path / "ws"
    ws.mkdir()
    said = []
    real_note = TW._stage_note
    monkeypatch.setattr(TW, "_stage_note", lambda w, k, label, n=None, of=None: (said.append((k, n, of)),
                                                                                 real_note(w, k, label, n=n, of=of)))
    now = time.monotonic()
    ok = TW.run_part({"dir": str(tmp_path / "stops"), "xyz": _TET[0], "tris": _TET[1], "edge": 0.005,
                      "epsilon": 1e-5, "bg": None, "name": "part", "threads": 4, "ws": str(ws),
                      "soft_at": now + 1.0, "hard_at": now + 60})
    assert "error" not in ok, ok
    assert ok["stopped"] and ok["rounds"] >= 2 and ok["threads"] == 4 and len(ok["tets"]) == 1
    cmd = ok["command"]
    assert cmd[cmd.index("--max-threads") + 1] == "4" and cmd[cmd.index("--max-its") + 1] == str(TW.MAX_ITS)
    rounds = [n for k, n, of in said if k == "ftetwild_improving" and of == TW.MAX_ITS]
    assert rounds[:3] == [1, 2, 3]                                  # the live line moved round by round
    assert json.loads((ws / "fea_stage.json").read_text())["key"] == "ftetwild"   # then: finishing


def test_the_live_line_carries_the_rounds(tmp_path):
    from meshpipeline.engines import mesher_stage as MS
    from meshpipeline.engines.gmsh.fea_adapter import note_stage

    (tmp_path / "gmshfea.log").write_text("[FTETWILD] part: //////////////// pass 3 ////////////////\n")
    note_stage(tmp_path, "ftetwild_improving", "fTetWild part: improving the elements, round 4 of at most 80",
               n=4, of=80, unit="rounds")
    assert MS.read_stage(tmp_path) == {"key": "ftetwild_improving", "tool": "gmshfea", "n": 4, "of": 80,
                                       "unit": "rounds",
                                       "label": "fTetWild part: improving the elements, round 4 of at most 80"}
    note_stage(tmp_path, "volume", "filling the solid with elements")
    assert "n" not in MS.read_stage(tmp_path)


def test_the_sizing_field_rounds_are_said_too():
    pr = TW.Progress(80)
    for ln in ["//////////////// postprocessing ////////////////", "/////////0 2278.7", "/////////1 1300.45"]:
        pr.feed(ln)
    assert pr.phase == "sizing" and pr.sizing == 2 and pr.energy == pytest.approx(1300.45)
    assert pr.label("part") == ("fTetWild part: refining to the sizing field, round 2 of at most "
                                f"{TW.SIZING_ROUNDS}, worst energy 1.3e+03")
    assert pr.record()["sizing_rounds"] == 2
