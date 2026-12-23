"""What Opus's own meshing script leaves is read whatever kinds of elements it holds, and an error that is no line of the script
says so (22 Dec: a right script was called stopped, by a fault in our reading, and Opus gave that way up)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.sandbox import picture_jail as JAIL

pytestmark = pytest.mark.skipif(not JAIL.available()[0], reason="this machine cannot lock a script down")

FLAT = """
s = gmsh.model.addDiscreteEntity(2, 900)
gmsh.model.mesh.addNodes(2, s, [901, 902, 903, 904, 905], [0,0,0, 1,0,0, 1,1,0, 0,1,0, 2,.5,0])
gmsh.model.mesh.addElementsByType(s, 3, [], [901, 902, 903, 904])
gmsh.model.mesh.addElementsByType(s, 2, [], [902, 905, 903])
"""
SOLID = """
v = gmsh.model.addDiscreteEntity(3, 900)
gmsh.model.mesh.addNodes(3, v, [901, 902, 903, 904, 905, 906, 907],
                         [0,0,0, 1,0,0, 0,1,0, 0,0,1, 1,0,1, 0,1,1, .3,.3,2])
gmsh.model.mesh.addElementsByType(v, 6, [], [901, 902, 903, 904, 905, 906])
gmsh.model.mesh.addElementsByType(v, 4, [], [904, 905, 906, 907])
"""


@pytest.fixture(scope="module")
def box(tmp_path_factory):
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


@pytest.fixture(scope="module")
def left(tmp_path_factory):
    """What a stopped build leaves of a block and a plate beside it."""
    import gmsh

    from meshpipeline.engineer import gmsh_script as GS
    d = tmp_path_factory.mktemp("left")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 4, 3, 1)
        gmsh.model.occ.addBox(6, 0, 0, 1, 3, 1)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 0.8)
        gmsh.model.mesh.generate(2)
        GS.leave(gmsh, d)
    finally:
        gmsh.finalize()
    return d


def _run(box, tmp_path, code, **k):
    got = tmp_path / "mesh.npz"
    return JAIL.run_mesh(code, box, got, **k), got


@pytest.mark.parametrize(("code", "dim", "kinds"), [(FLAT, 2, {2, 3}), (SOLID, 3, {4, 6})], ids=["quads and triangles", "prisms and tetrahedra"])
def test_a_mesh_of_two_kinds_of_elements_is_read(box, tmp_path, code, dim, kinds):
    run, got = _run(box, tmp_path, code, dim=dim)
    assert run.ok, run.error
    with np.load(got) as z:
        ents = z["entities"]
        assert {int(k) for i, k, _a, _b in z["blocks"] if tuple(ents[i]) == (dim, 900)} == kinds


def test_our_own_fault_after_the_script_is_not_called_the_scripts(box, tmp_path):
    # (the reading breaks on purpose: what it asks gmsh for the nodes is no longer what it expects)
    run, _got = _run(box, tmp_path, SOLID + "gmsh.model.mesh.getNodes = lambda *a, **k: (1,)")
    assert not run.ok and "our check failed, your result was not judged: ValueError" in run.why() and "stopped" not in run.why(), run.why()


def test_what_a_script_did_not_leave_is_a_fact_about_it(box, tmp_path):
    run, _got = _run(box, tmp_path, "gmsh.model.occ.remove(gmsh.model.occ.getEntities(3), True)\ngmsh.model.occ.synchronize()")
    assert run.why().startswith("your script ran through, but it left no solid and no volume mesh (nothing is meshed for a script: "), run.why()
    assert run.looked


@pytest.mark.parametrize("code", ["x = 1\nx.nothing", "x = ("], ids=["its line", "its syntax"])
def test_the_scripts_own_error_is_still_its_own(box, tmp_path, code):
    run, _got = _run(box, tmp_path, code)
    assert run.why().startswith("the script stopped: ") and "ran through" not in run.why() and "x" in run.error


# ------------------------------------------------------------------------------------------------- what its room holds
def _tried(folder, code):
    from meshpipeline.engineer import gmsh_script as GS
    return GS.tried(folder, code, cores=2, stop={"why": "it crossed itself", "faces": ["F3"], "at_mm": [[1, 2, 3]]})


FILLED = """
for part, faces in FACES_OF.items():
    mine = np.isin(FACE, [int(f[1:]) for f in faces])
    new, TETS[part] = fill(NODES, TRIANGLES[mine])
    NODES = np.vstack([NODES, new])
"""


def test_a_script_can_fill_the_surface_the_stopped_build_kept(left):
    got = _tried(left, FILLED + 'print(SPOT["faces"], check() == "", TAG["P2"], len(bodies()))')
    assert "2 part(s)" in got["said"] and "['F3'] True 2 2" in got["said"], got["said"]


def test_a_part_that_is_not_there_any_more_is_named_with_its_volume_and_place(left):
    code = """
gmsh.model.occ.remove([(3, TAG["P2"])], True)
gmsh.model.occ.synchronize()
print([b["name"] for b in bodies()])
gmsh.model.mesh.generate(3)
"""
    with pytest.raises(JAIL.Refused) as no:
        _tried(left, code)
    said = str(no.value)
    assert "P2 (3 mm3, box 6, 0, 0, 7, 3, 1) is not in it" in said and "the other 1 do" in said and "['P1']" in said, said
    assert no.value.at == [[6.5, 1.5, 0.5]] and no.value.surface is not None and not no.value.ours


def test_a_cut_through_a_part_is_said_and_taken(left):
    got = _tried(left, 't = gmsh.model.occ.addBox(1, 0, 0, 1, 3, 1)\nprint(join(["P1", t], "fragment"))\ngmsh.model.mesh.generate(3)')
    assert "2 part(s)" in got["said"] and "fragment (line 2): P1 (12 mm3, box 0, 0, 0, 4, 3, 1) became" in got["said"], got["said"]


def test_a_join_that_loses_a_body_says_so_at_its_line_and_stops(left):
    # (a kernel that drops what it was given, as OpenCascade did with a real bracket: here the cut stands for its fuse)
    code = """
import script_room
occ = gmsh.model.occ
t = occ.addBox(-1, -1, -1, 1.5, 1, 1)
real = occ.cut
import types
occ.fuse = types.SimpleNamespace
b = script_room.Bodies.__new__(script_room.Bodies)
b.gmsh, b.tags, b.names, b.lost = gmsh, TAG, None, ""
occ.fuse = b._watched("fuse", lambda a, c, *k: real(c, a))
print("before")
b.join(["P1", t])
print("never")
"""
    with pytest.raises(JAIL.Refused, match=r"fuse \(line 12\): P1 \(12 mm3, box 0, 0, 0, 4, 3, 1\) IS GONE: what came out is") as no:
        _tried(left, code)
    assert "never" not in str(no.value).split("it printed")[1]


def test_a_skin_with_no_face_on_part_of_it_is_refused_with_the_place(left):
    with pytest.raises(JAIL.Refused, match="are on none of its faces, the first near") as no:
        _tried(left, FILLED + "keep = np.arange(len(FACE)) > 3\nTRIANGLES, FACE = TRIANGLES[keep], FACE[keep]")
    assert no.value.at


# ------------------------------------------------------------------------------------------------- a script that only looks
@pytest.mark.parametrize("code", ["print(round(bodies()[0]['volume_mm3'], 6))\nprint('last')",
                                  "print(12.0)\ngmsh.model.mesh.generate(2)\nprint('last')"], ids=["it measures", "it meshes faces to look at them"])
def test_a_script_that_leaves_no_mesh_looked_and_all_it_printed_comes_back(left, code):
    with pytest.raises(JAIL.Looked) as saw:
        _tried(left, code)
    said = str(saw.value)
    assert said.startswith("your script ran to its end; it left no volume mesh") and "counts as a look, not as a fix" in said, said
    assert "it printed:\n12.0\nlast" in said and "stopped" not in said and not saw.value.ours, said


def test_a_page_of_numbers_comes_back_whole_and_a_cut_is_said(left):
    with pytest.raises(JAIL.Looked) as saw:
        _tried(left, "for i in range(3000):\n    print(i, i * i)")
    assert all(f"\n{i} {i * i}\n" in str(saw.value) + "\n" for i in range(3000))
    with pytest.raises(JAIL.Looked, match=r"\.\.\. \([\d,]+ characters left out here\) \.\.\.") as saw:
        _tried(left, "for i in range(20000):\n    print(i, i * i)")
    said = str(saw.value)
    assert JAIL.PRINTED < len(said) < JAIL.PRINTED + 500 and "\n0 0\n" in said and said.endswith(f"19999 {19999 ** 2}")


def test_a_script_that_looks_may_ask_the_check_and_fails_only_by_its_own_error(left):
    with pytest.raises(JAIL.Looked, match="nothing to check yet: it left no volume mesh"):
        _tried(left, "print(check())\nprint(check())")
    with pytest.raises(JAIL.Refused) as no:
        _tried(left, "print('seen')\n1 / 0")
    assert not isinstance(no.value, JAIL.Looked) and "ZeroDivisionError" in str(no.value) and "seen" in str(no.value)


# ------------------------------------------------------------------------------------------------- silence, and nothing else, ends it
def test_a_script_that_stands_still_is_ended_and_says_where_it_was(box, tmp_path, monkeypatch):
    monkeypatch.setattr(JAIL, "_mesh_limits", lambda cores=1: JAIL.Limits(cpu_s=None, wall_s=None))
    run = JAIL.run("print('one')\nimport time\nfor i in range(3):\n    time.sleep(1.5); print(i)\nwhile True: pass",
                   {"part.brep": box}, limits=JAIL.Limits(cpu_s=None, wall_s=None), mesh_to=tmp_path / "m.npz", silent_s=7)
    assert not run.ok and "it said nothing for" in run.error and "line 5 (while True: pass)" in run.error, run.error
    assert run.printed.split() == ["one", "0", "1", "2"] and "it printed" in run.told()
    run = JAIL.run("import time\nwhile True:\n    time.sleep(3)\n    time.sleep(3.3)", {"part.brep": box},
                   limits=JAIL.Limits(cpu_s=None, wall_s=None), mesh_to=tmp_path / "m.npz", silent_s=21)
    assert "going round between lines 3 and 4" in run.error, run.error


def test_a_script_cannot_hand_over_a_file_it_may_not_read(box, tmp_path):
    secret = tmp_path / "secret.npz"
    np.savez(secret, P=np.zeros((1, 3)))
    run, got = _run(box, tmp_path, f"import os\nos.symlink({str(secret)!r}, 'ask_1.npz')\nos.symlink({str(secret)!r}, 'out/left.npz')\n"
                                   f"os.symlink({str(secret)!r}, 'out/mesh.npz')\nraise SystemExit")
    assert not run.ok and run.left is None and not got.exists()


def test_a_surface_drawn_after_the_parts_faces_were_taken_away_is_the_scripts_own(box, tmp_path):
    """Real Opus, 22 Dec: the kernel gave its new surface the number of a face it had removed, and we took it for the part's."""
    code = """
occ = gmsh.model.occ
occ.remove(gmsh.model.getEntities(3), recursive=True)
new = occ.addRectangle(0, 0, 0.5, 7, 3)
occ.synchronize()
print("number", new)
gmsh.option.setNumber("Mesh.MeshSizeMax", 1)
gmsh.model.mesh.generate(2)
"""
    got, _mesh = _run(box, tmp_path, code, dim=2)
    assert got.ok, got.error
    assert "number 1" in got.printed


# ------------------------------------------------------------------------------------------------- names
def test_a_row_asked_by_a_wrong_name_says_which_there_are(left):
    with pytest.raises(JAIL.Refused, match=r"'tag': it has name, body, volume_mm3, box_mm, middle_mm"):
        _tried(left, "print(bodies()[0]['body'])\nprint(bodies()[0]['tag'])")
    with pytest.raises(JAIL.Refused, match=r"'P9': it has P1, P2"):
        _tried(left, "FACES_OF['P9']")


def test_spot_has_the_same_names_at_every_stop(box, tmp_path):
    ask = "print(SPOT['why'], SPOT['faces'], SPOT['parts'], SPOT['at_mm'], SPOT['count'])\nprint(SPOT['places'])"
    for stop, said in ((None, "[] [] [] 0"), ({"why": "it hung", "at_mm": [[1, 2, 3]]}, "it hung [] [] [[1, 2, 3]] 0")):
        run = JAIL.run_mesh(ask, box, tmp_path / "m.npz", spot=stop)
        assert said in run.printed and "'places': it has why, kind, count, faces, parts, at_mm" in run.error, (run.printed, run.error)


# ------------------------------------------------------------------------------------------------- flat facets on round faces
def test_what_flat_triangles_cut_off_round_faces_is_measured():
    """22 Dec: a pin meshed at the build's own sizes was refused for the volume its straight edges cut off."""
    import gmsh
    occ, made = gmsh.model.occ, {}
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        for name, draw in {"box": lambda: occ.addBox(0, 0, 0, 4, 3, 1), "pin": lambda: occ.addCylinder(0, 0, 0, 0, 0, 25, 6),
                           "ring": lambda: occ.addTorus(0, 0, 0, 10, 2),
                           "hole": lambda: occ.cut([(3, occ.addBox(-7, -7, 0, 14, 14, 5))], [(3, occ.addCylinder(0, 0, -1, 0, 0, 7, 6))])}.items():
            gmsh.clear()
            draw()
            occ.synchronize()
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 6)
            gmsh.model.mesh.generate(3)
            tags, xyz, _uv = gmsh.model.mesh.getNodes()
            P = np.zeros((int(tags.max()) + 1, 3))
            P[tags.astype(int)] = xyz.reshape(-1, 3)
            cells = gmsh.model.mesh.getElementsByType(4)[1].astype(int).reshape(-1, 4)
            faces = [gmsh.model.mesh.getElementsByType(2, f)[1].astype(int).reshape(-1, 3) for _d, f in gmsh.model.getEntities(2)]
            was = occ.getMass(3, gmsh.model.getEntities(3)[0][1])
            made[name] = (GS._volume(P, cells) / was - 1, GS.chords(P, [cells], faces) / was)
    finally:
        gmsh.finalize()
    assert made["ring"][0] < -0.1 and made["hole"][0] > 0.01
    assert all(abs(lost + cut) < 0.1 * abs(lost) + 0.004 for lost, cut in made.values()), made


def test_looking_at_where_a_script_is_never_ends_it(tmp_path):
    """The looks at a script's own lines: thousands of them beside python that makes and drops calls, and none of them ends it; one
    long call that holds all of python is looked at too."""
    code = """
import sys, time
sys.path.insert(0, sys.argv[1])
import picture_child as PC
where = open(sys.argv[2], "w", encoding="utf-8")
def deep(n):
    return [deep(n - 1), n][1] if n else 0
def work():
    until = time.time() + 6
    while time.time() < until:
        deep(400)
def held():
    return sum(range(int(1.2e8)))
PC.watched(where, 0.0005, 1.0)
work()
where.write("HELD\\n")
where.flush()
exec(compile(sys.argv[3], "<opus>", "exec"), {"held": held})
print("done", flush=True)
"""
    log = tmp_path / "where.log"
    ran = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(Path(JAIL.__file__).parent), str(log), "\nheld()\n"],
                         capture_output=True, text=True, timeout=120)
    assert ran.returncode == 0 and ran.stdout.split() == ["done"], ran.stderr[-800:]
    before, after = log.read_text(encoding="utf-8").split("HELD\n")
    assert before.count("Timeout (") > 200 and before.count("in deep") > 200 and '"<opus>", line 2' in after


def test_how_long_a_script_is_on_a_line_counts_a_late_look_whole(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "code.py").write_text("a = 1\nslow()\n", encoding="utf-8")
    ours = 'Timeout (5 s)\n  File "<opus>", line {} in <module>\n'
    late = 'Timeout (0:00:15)!\nThread 0x1 (most recent call first):\n  File "<opus>", line {} in <module>\n'
    log = tmp_path / "where.log"
    log.write_text(ours.format(1) * 4 + ours.format(2) + late.format(2) * 6, encoding="utf-8")
    assert JAIL._where(tmp_path, 60) == "line 2 (slow()), on it for 1.6 minutes"
    log.write_text(ours.format(2) * 30 + ours.format(1) * 3 + ours.format(2) * 3, encoding="utf-8")
    assert "between lines 1 and 2: 12 looks" in JAIL._where(tmp_path, 60)
