"""A script whose first way ends in an error of gmsh's and that then tries another gets its mesh: gmsh kept a lock from the error, and
every later call meshed nothing and said nothing (23 Dec: a hole that could be filled was called crossing, and given up)."""
from __future__ import annotations

import pytest
from tests.unit.engines.test_spot_cells import block, spot

from meshpipeline.engines import spot_cells as SC
from meshpipeline.sandbox import picture_jail as JAIL

pytestmark = pytest.mark.skipif(not JAIL.available()[0], reason="this machine cannot lock a script down")

#: a box as triangles, two of them through each other, and each filled by gmsh's own calls: how many tetrahedra, or its error
BOXES = """
import gmsh
import numpy as np
def box(at):
    P = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)], float) + at
    Q = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return P, np.array([t for a, b, c, d in Q for t in ((a, b, c), (a, c, d))])
one, two = box(0.0), box(0.5)
through = np.vstack([one[0], two[0]]), np.vstack([one[1], two[1] + 8])
def cells(skin, way):
    was = gmsh.model.getCurrent()
    gmsh.model.add("mine")
    gmsh.model.addDiscreteEntity(2, 1)
    gmsh.model.mesh.addNodes(2, 1, list(range(1, len(skin[0]) + 1)), skin[0].ravel().tolist())
    gmsh.model.mesh.addElementsByType(1, 2, [], (skin[1] + 1).ravel().tolist())
    gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop([1])], 1)
    gmsh.model.geo.synchronize()
    gmsh.option.setNumber("Mesh.Algorithm3D", way)
    try:
        gmsh.model.mesh.generate(3)
        return len(gmsh.model.mesh.getElementsByType(4)[0])
    except Exception as exc:
        return str(exc)
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(was)
"""
TWICE = BOXES + "print('GOT', [cells(s, {way}) for s in (one, through, one, through, one)])\n"
OPEN = "import gmsh\ngmsh.initialize(['-noenv'], interruptible=False)\n"
#: the side of a cylinder with a hole through it, its rims in two pieces each: gmsh cannot mesh that face
FACE = """
def triangles(cut, dim):
    was, o = gmsh.model.getCurrent(), gmsh.model.occ
    gmsh.model.add("mine")
    a = o.addCylinder(0, 0, 0, 0, 0, 2, 1)
    if cut:
        o.cut([(3, a)], [(3, o.addCylinder(0, 0, 1, 3, 0, 0, .5))])
    o.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", .5)
    for _d, c in gmsh.model.getEntities(1):
        gmsh.model.mesh.setTransfiniteCurve(c, 2 if cut else 12)
    try:
        gmsh.model.mesh.generate(dim)
        return len(gmsh.model.mesh.getElementsByType(2)[0])
    except Exception as exc:
        return str(exc)
    finally:
        gmsh.model.remove()
        gmsh.model.setCurrent(was)
"""


@pytest.fixture(scope="module")
def part(tmp_path_factory):
    import gmsh
    f = tmp_path_factory.mktemp("cad") / "box.brep"
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 4, 3, 1)
        gmsh.model.occ.synchronize()
        gmsh.write(str(f))
    finally:
        gmsh.finalize()
    return f.read_bytes()


def printed(room: str, code: str, part: bytes, tmp_path) -> JAIL.Run:
    """The script run in that room: a solid's (FEA), the cells of a flow mesh's (CFD), or one that leaves rows and no mesh (both)."""
    if room == "a solid":
        return JAIL.run_mesh(code, part, tmp_path / "mesh.npz")
    if room == "the cells of a mesh":
        m = block()
        return JAIL.run_cells(code, SC.given(m, spot(m, 21), {"why": "a bad cell"}), tmp_path / "mesh.npz")
    return JAIL.run(OPEN + code, {})


def got(run: JAIL.Run) -> list:
    assert "GOT" in run.printed, run.error
    return eval(run.printed.split("GOT", 1)[1].splitlines()[0])  # noqa: S307 - the test's own list


ROOMS = ["a solid", "the cells of a mesh", "rows only"]


@pytest.mark.parametrize("room", ROOMS)
@pytest.mark.parametrize("way", [1, 10], ids=["Delaunay", "HXT"])
def test_a_space_is_filled_after_one_that_could_not_be(part, tmp_path, room, way):
    n, no, again, no2, last = got(printed(room, TWICE.replace("{way}", str(way)), part, tmp_path))
    assert n == again == last > 0
    assert no == no2 and ("PLC Error" if way == 1 else "HXT 3D mesh failed") in no, no


@pytest.mark.parametrize("dim", [2, 3])
def test_a_surface_is_meshed_after_one_that_could_not_be(part, tmp_path, dim):
    code = "import gmsh\n" + FACE + f"print('GOT', [triangles(c, {dim}) for c in (0, 1, 0, 1, 0)])\n"
    n, no, again, _no, last = got(printed("a solid", code, part, tmp_path))
    assert n == again == last > 0 and "Impossible to mesh periodic surface" in no, no


@pytest.mark.parametrize("room", ROOMS)
def test_an_error_nobody_catches_still_ends_the_script_in_gmshs_words(part, tmp_path, room):
    code = BOXES.replace("    except Exception as exc:\n        return str(exc)\n", "") + "cells(through, 1)\nprint('went on')\n"
    run = printed(room, code, part, tmp_path)
    assert not run.ok and "went on" not in run.printed, run.printed
    assert "PLC Error" in run.why() and "cells(through, 1)" in run.why(), run.why()


def test_a_call_gmsh_turns_away_is_an_error_and_no_empty_mesh(part, tmp_path):
    # (the lock left on by gmsh's own C call, which nothing of ours stands before)
    code = TWICE.replace("{way}", "1").replace("print(", "import ctypes\nkept = gmsh.model.mesh.generate\n"
                                               "gmsh.model.mesh.generate = lambda d: gmsh.lib.gmshModelMeshGenerate(d, ctypes.byref(ctypes.c_int()))\n"
                                               "cells(through, 1)\ngmsh.model.mesh.generate = kept\nprint(")
    first = got(printed("a solid", code, part, tmp_path))[0]
    assert "I'm busy" in str(first) and "Nothing was meshed" in first, first


def test_what_a_script_set_for_errors_and_words_stays(part, tmp_path):
    code = BOXES + """
for errors, words in ((0, 5), (2, 0)):
    gmsh.option.setNumber("General.AbortOnError", errors)
    gmsh.option.setNumber("General.Verbosity", words)
    print("GOT", [cells(through, 1), gmsh.option.getNumber("General.AbortOnError"), gmsh.option.getNumber("General.Verbosity"), cells(one, 1)])
"""
    run = printed("a solid", code, part, tmp_path)
    quiet, silent = (eval(line.split("GOT", 1)[1]) for line in run.printed.splitlines() if "GOT" in line)  # noqa: S307
    assert quiet[0] == 0 and quiet[1:3] == [0, 5] and quiet[3] > 0          # (it asked for no error, and gets none)
    assert "PLC Error" in silent[0] and silent[1:3] == [2, 0] and silent[3] > 0


def test_a_script_that_reads_gmshs_log_itself_or_opens_gmsh_anew_hears_the_errors(part, tmp_path):
    code = BOXES + """
gmsh.logger.start()
no = cells(through, 1)
said = [line for line in gmsh.logger.get() if line.startswith("Error")]
gmsh.finalize()
gmsh.initialize(["-noenv"], interruptible=False)
gmsh.model.add("anew")
print("GOT", [no, len(said), cells(one, 1), cells(through, 1), cells(one, 1)])
import sys
sys.stdout.flush()
"""
    no, said, n, again, last = got(printed("a solid", code, part, tmp_path))
    assert "PLC Error" in no and said >= 1 and n == last > 0 and "PLC Error" in str(again), (no, said, n, again, last)


@pytest.mark.parametrize("room", ["a solid", "the cells of a mesh"])
def test_the_ready_fill_goes_on_after_an_error_and_calls_nothing_crossing_that_it_did_not_check(part, tmp_path, room):
    call = "fill(*s)[1]" if room == "a solid" else "fill(s[1], nodes=s[0])[1]"
    code = BOXES + f"""
out = []
for s in (one, through, one, (one[0], one[1][:-1])):
    try:
        out.append(len({call}))
    except Exception as exc:
        out.append(str(exc))
print("GOT", out)
"""
    n, no, again, hole = got(printed(room, code, part, tmp_path))
    assert n == again > 0 and "PLC Error" in no, no
    assert "or cross each other" not in str(hole), hole
    if "told no error" in str(hole):
        assert "3 edge(s) of the triangles are not met by two of them" in hole, hole
