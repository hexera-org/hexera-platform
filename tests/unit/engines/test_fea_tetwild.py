# Responsibility: Verify fTetWild's runner as CAD repair's tolerant probe uses it (cad/repair/tolerant_probe): the envelope from the measured part, and a part's peak memory read as its own. The FEA ladder's last rung (LAD-fea-9) that also ran it is gone (R1, 20 Dec).
# Boundaries: in-process and quick: the real fTetWild binary lives in the mesh image (tests/native), so these tests stand a small stand-in on PATH that fills the given surface with gmsh.
from __future__ import annotations

import stat
import sys
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines import fea_tetwild as TW

# #
# the settings: from the plan and the measured part, never guessed
# #


def test_the_envelope_is_ftetwilds_default_unless_a_wall_is_thinner():
    # 100 mm part, no wall measured: a thousandth of the diagonal
    assert TW.envelope_m(0.1, None) == pytest.approx(1e-4)
    # a 0.5 mm wall: never more than a tenth of it
    assert TW.envelope_m(0.1, 0.0005) == pytest.approx(5e-5)
    # a 1 micron film: held under half of it, never below the minimum share of the diagonal (LAD-fea-17)
    assert TW.envelope_m(0.1, 1e-6) == pytest.approx(TW.EPS_MIN_SHARE * 0.1)


def test_a_parts_peak_memory_is_its_own_not_the_process_that_started_it(tmp_path, fake_ftetwild):
    """The reaped rusage carries the starting process's resident memory across fork and exec: beside a 1.5 GB
    parent every small part read 1.5 GB (lab, 26 Oct). The peak is fTetWild's own high-water mark."""
    import os

    if not Path("/proc/self/status").exists():
        pytest.skip("no /proc here")
    assert TW._hwm_kb(os.getpid()) > 0 and TW._hwm_kb(2 ** 22 + 7) == 0
    ballast = np.ones(400 * 1024 * 1024 // 8)                 # this process: 400 MB more than the stand-in
    xyz = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float) * 0.01
    tris = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    r = TW.run_part({"dir": str(tmp_path / "p"), "xyz": xyz, "tris": tris, "edge": 0.005, "epsilon": 1e-5,
                     "bg": None, "name": "tet"})
    assert "error" not in r, r
    mine = TW._hwm_kb(os.getpid()) / 1024.0 ** 2
    assert 0.0 < r["peak_gib"] < mine, (r["peak_gib"], mine)
    assert float(ballast[-1]) == 1.0


# #
# a stand-in fTetWild on PATH
# #

FAKE = r'''
import sys
import numpy as np
import gmsh

args = sys.argv[1:]
src, out = args[args.index("-i") + 1], args[args.index("-o") + 1]
la = float(args[args.index("--la") + 1])
v, f = [], []
for line in open(src):
    if line.startswith("v "):
        v.append([float(x) for x in line.split()[1:4]])
    elif line.startswith("f "):
        f.append([int(x) - 1 for x in line.split()[1:4]])
v, f = np.array(v), np.array(f)
stl = out + ".stl"
with open(stl, "w") as fh:
    fh.write("solid s\n")
    for a, b, c in f:
        n = np.cross(v[b] - v[a], v[c] - v[a])
        fh.write(f"facet normal {n[0]} {n[1]} {n[2]}\nouter loop\n")
        for k in (a, b, c):
            fh.write(f"vertex {v[k][0]!r} {v[k][1]!r} {v[k][2]!r}\n")
        fh.write("endloop\nendfacet\n")
    fh.write("endsolid s\n")
print("stand-in fTetWild: filling", len(f), "triangles", flush=True)
gmsh.initialize()
gmsh.option.setNumber("General.Terminal", 0)
gmsh.merge(stl)
loop = gmsh.model.geo.addSurfaceLoop([t for _d, t in gmsh.model.getEntities(2)])
gmsh.model.geo.addVolume([loop])
gmsh.model.geo.synchronize()
gmsh.option.setNumber("Mesh.MeshSizeMax", la)
gmsh.model.mesh.generate(3)
gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
gmsh.write(out)
gmsh.finalize()
'''


@pytest.fixture()
def fake_ftetwild(tmp_path, monkeypatch):
    pytest.importorskip("gmsh")
    pytest.importorskip("meshio")
    exe = tmp_path / "bin" / "fTetWild"
    exe.parent.mkdir()
    exe.write_text(f"#!{sys.executable}\n{FAKE}")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setattr(TW, "binary", lambda: str(exe))
    return exe


def test_nothing_here_reads_an_environment_variable():
    # the binary is found on PATH or at its install path, never through a setting (settings/inventory)
    src = Path(TW.__file__).read_text()
    assert "os.environ" not in src and "optional_env" not in src

