"""Opus's own script runs at the stop before any build (22 Dec): one that is not through costs seconds and comes back with what is
missing and where, pictures of what it made and its own text; one that is through is set, and the build takes its mesh."""
from __future__ import annotations

import asyncio
import shutil
from types import SimpleNamespace

import pytest
from tests.unit.engineer.recorded import SAID

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engineer.scene import Scene
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.sandbox import picture_jail as JAIL

pytestmark = pytest.mark.skipif(not JAIL.available()[0], reason="this machine cannot lock a script down")
FILLED = """
for part, faces in FACES_OF.items():
    mine = np.isin(FACE, [int(f[1:]) for f in faces])
    new, TETS[part] = fill(NODES, TRIANGLES[mine])
    NODES = np.vstack([NODES, new])
print("looked at", SPOT["parts"])
"""
ONE_GONE = """
gmsh.model.occ.remove([(3, TAG["P2"])], True)
gmsh.model.occ.synchronize()
gmsh.model.mesh.generate(3)
print("one gone")
"""


@pytest.fixture(scope="module")
def stopped(tmp_path_factory):
    """A block with a plate beside it, its surface made, stopped at the volume of the block."""
    import gmsh
    root = tmp_path_factory.mktemp("run")
    cad = str(root / "two.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 4, 3, 1)
        gmsh.model.occ.addBox(6, 0, 0, 1, 3, 1)
        gmsh.model.occ.synchronize()
        gmsh.write(cad)
        route = GmshFea(cad, threads=2)
        folder = root / "builds" / "b1"
        folder.mkdir(parents=True)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 0.8)
        gmsh.model.mesh.generate(2)
        SPOT.keep(gmsh, folder)
        GS.leave(gmsh, folder)
    finally:
        gmsh.finalize()
    scene = route.scene(root)
    FX.write(folder, {"why": "the volume of P1 was not filled", "kind": "volume", "count": 1, "faces": [], "parts": ["P1"],
                      "at_mm": [[2, 1.5, 0.5]], "surface_kept": True})
    return root, route, scene


def _session(stopped):
    root, route, scene = stopped
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.t, s.scene = root, {"warnings": []}, Scene(scene)
    s.routes = {"gmsh": SimpleNamespace(fixer=SPOT)}
    s.s = {"engine": "gmsh", "builds": {"b1": {"ok": False, "engine": "gmsh"}}, "controls": [], "next_control": 1, "looks": {}, "turns": []}
    s._ensure_scene = lambda: s.scene
    s._checker = lambda: SimpleNamespace(review=lambda c: ([], []))
    return s


def _ask(s, code):
    return asyncio.run(s._t_fix_spot({**SAID, "how": "script", "code": code, "why": "gmsh left it empty"}, None))


def test_a_script_that_is_not_through_costs_no_build_and_comes_back_whole(stopped):
    s = _session(stopped)
    got, pics, ends = _ask(s, ONE_GONE)
    assert "P2 (3 mm3, box 6, 0, 0, 7, 3, 1) is not in it" in got["refused"] and "one gone" in got["refused"], got
    assert got["your_script"] == ONE_GONE and "every way there is open" in got["stands"]
    assert len(pics) == len(got["pictures"]) == 3 and got["pictures"][1]["shows"].startswith("what the script made")
    assert not s.s["controls"] and not ends and "spot_tries" not in s.s
    # the same script again, or another, any number of times
    assert "is not in it" in _ask(s, ONE_GONE)[0]["refused"]


def test_a_script_that_is_through_is_set_and_the_build_takes_its_mesh(stopped):
    root, route, _scene = stopped
    s = _session(stopped)
    got, pics, _ends = _ask(s, FILLED)
    assert got["next"] == "build" and "2 part(s)" in got["tried_there"] and "looked at ['P1']" in got["tried_there"], got
    assert len(pics) == 3 and [c["op"] for c in s.s["controls"]] == ["script"] and s.s["controls"][0]["base"] == "b1"
    built = route.build(root, "b2", s.s["controls"])
    assert built.ok, built.error
    assert "as it was tried at the stop" in next(r["note"] for r in built.applied if r["op"] == "script")


def test_a_fault_of_ours_is_told_as_ours(stopped, monkeypatch):
    s = _session(stopped)
    monkeypatch.setattr(GS, "_outside", lambda *a: 1 / 0)
    got, _pics, _ends = _ask(s, FILLED)
    assert "our check failed, your result was not judged: ZeroDivisionError" in got["refused"] and "the script stopped" not in got["refused"]
    assert got["stands"].startswith("the fault is in our code, not in your script, and it counts as no try")
    # our own code round the script, not a Refused at all
    monkeypatch.setattr(GS, "tried", lambda *a, **k: 1 / 0)
    got, _pics, _ends = _ask(s, FILLED)
    assert "our check failed, your result was not judged: ZeroDivisionError" in got["refused"] and "no try" in got["stands"]


def test_a_build_our_own_code_failed_on_is_no_try_and_loses_nothing(stopped):
    from meshpipeline.engineer.routes.base import BuildResult
    root, route, _scene = stopped
    s = _session(stopped)
    s.caps = SimpleNamespace(stall_s=60.0)
    assert _ask(s, FILLED)[0]["next"] == "build"
    fix, key = dict(s.s["controls"][0]), s._spot_key(s.s["controls"][0])
    for why, again in ((f"Refused: {JAIL.RAN_THROUGH}; {JAIL.NOT_JUDGED}KeyError: 7", None), ("Refused: P2 is not in it", "b9")):
        (root / "builds" / "b9" / FX.FILE).unlink(missing_ok=True)
        s.s["builds"]["b9"], s.s["controls"], s.s["spot_tries"] = {"ok": False, "engine": "gmsh", "controls": [fix]}, [fix], {key: 1}
        broken = SimpleNamespace(build=lambda *a, _why=why, **k: BuildResult(build_id="b9", ok=False, seconds=0.0, engine="gmsh", error=_why))
        res = s._made(broken, "b9", [fix])
        s.s["builds"]["b9"]["ours"] = res.ours
        s._reaches_opus(route, "b9", res, [fix])
        assert s._stopped_at("b9")[0] == "b1" and not s.s["controls"]           # the stop it was for stands, on what it kept
        assert s._spot_tried(SPOT, fix) == again


def test_a_script_that_only_looks_is_no_fix_and_no_fault(stopped, monkeypatch):
    class Looked(JAIL.Refused):
        looked = True

    def look(*a, **k):
        raise Looked("it left no mesh; it printed: 42")
    monkeypatch.setattr(GS, "tried", look)
    s = _session(stopped)
    assert _ask(s, "print(42)") == ({"ran": "it left no mesh; it printed: 42"}, [], False) and not s.s["controls"]


def _faces(s, code, faces):
    return asyncio.run(s._t_fix_spot({**SAID, "how": "script", "code": code, "why": "those alone", "faces": faces}, None))


def test_a_script_for_named_faces_is_tried_at_the_stop_too(stopped):
    root, route, _scene = stopped
    s = _session(stopped)
    top = next(f["id"] for f in s.scene.facts["faces"] if f["centre_mm"][2] > 0.99 and f["centre_mm"][0] < 4)
    here = root / "builds" / "b5"           # (the same surface, stopped at one of its faces)
    shutil.copytree(root / "builds" / "b1", here, dirs_exist_ok=True)
    FX.write(here, {**(FX.read(here) or {}), "why": "the surface mesh crosses itself", "kind": "crossing", "faces": [top]})
    s.s["builds"] = {"b5": {"ok": False, "engine": "gmsh"}}
    got, pics, _ends = _faces(s, "print('first'); 1/0", [top])
    assert "ZeroDivisionError" in got["refused"] and "first" in got["refused"] and not s.s["controls"] and "spot_tries" not in s.s
    got, pics, _ends = _faces(s, """
gmsh.model.mesh.generate(2)
n, x, _ = gmsh.model.mesh.getNodes(2, FACES[0])
gmsh.model.mesh.setNode(n[0], [x[0] + 3, x[1], x[2] + 3], [])
""", [top])
    assert "folds over" in got["refused"] and len(pics) == 3 and not s.s["controls"], got
    got, _pics, _ends = _faces(s, "print(SPOT['why'], len(FACES))", [top])
    assert "the surface mesh crosses itself 1" in got["ran"] and not s.s["controls"], got
    got, pics, _ends = _faces(s, "gmsh.model.mesh.generate(2); print('made')", [top])
    assert got["next"] == "build" and "made" in got["tried_there"] and len(pics) == 3 and s.s["controls"][0]["faces"] == [top], got
    built = route.build(root, "b3", s.s["controls"])
    assert built.ok, built.error


def test_a_part_that_numbers_its_faces_anew_keeps_the_names_of_the_stop(tmp_path):
    """A real assembly, 22 Dec: its kept part read again gave F109 the number 267, so nothing could be tried on it. Two of the faces
    here lie on each other, as there."""
    import gmsh

    from meshpipeline.engineer import script_faces as FACES
    occ = gmsh.model.occ
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gone, *_kept = [occ.addBox(x, 0, 0, dx, 3, 1) for x, dx in ((-9, 1), (0, 4), (4, 1))]
        occ.remove([(3, gone)], recursive=True)
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 0.8)
        gmsh.model.mesh.generate(2)
        SPOT.keep(gmsh, tmp_path)
        GS.leave(gmsh, tmp_path)
        both = [t for _d, t in gmsh.model.getEntities(2) if abs(occ.getCenterOfMass(2, t)[0] - 4) < 1e-9]
    finally:
        gmsh.finalize()
    FX.write(tmp_path, {"why": "they cross", "faces": [f"F{f}" for f in both]})
    assert len(both) == 2 and min(both) > 6
    code = "gmsh.model.mesh.generate(2)\nprint('here', FACES, [TAG[f] for f in SPOT['faces']], [list(b) for b in map(gmsh.model.getAdjacencies, [2], FACES)][0][0])"
    for f in both:
        got = FACES.tried(tmp_path, {"faces": [f"F{f}"], "code": code}, cores=1)
        assert f"F{f} meshed by the script" in got["said"], got["said"]
    with pytest.raises(JAIL.Refused, match=f"F{both[1]} with no mesh|left F{both[1]}"):
        FACES.tried(tmp_path, {"faces": [f"F{f}" for f in both], "code": "gmsh.model.mesh.setVisibility = None\ngmsh.model.setVisibility([(2, FACES[1])], 0)\n"
                               "gmsh.model.mesh.generate(2)"}, cores=1)
