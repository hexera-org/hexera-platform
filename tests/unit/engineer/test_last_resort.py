"""Opus's two last resorts after a build failed (Areen, 21 Dec): the CAD read another way, and a script of its own."""
from __future__ import annotations

import asyncio
import json

import pytest
from tests.unit.engineer.recorded import SAID

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import gmsh_prep as PREP
from meshpipeline.engineer import reread as RR
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.sandbox import picture_jail

ORDER = {"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2}


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    """A pin standing on a block, 40 x 30 mm."""
    import gmsh
    f = str(tmp_path_factory.mktemp("cad") / "pair.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 40, 30, 10)
        gmsh.model.occ.addCylinder(20, 15, 10, 0, 0, 25, 6)
        gmsh.model.occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


def _build(cad, run, controls, reading=None):
    r = GmshFea(cad, threads=2)
    r.reading = dict(reading or {})
    r.scene(run)
    return r.build(run, "b1", [ORDER, *controls])


@pytest.mark.parametrize("reading", [{"scaling": "gmsh"}, {"prepare": False}, {"bond": False}, {"heal": True}],
                         ids=lambda r: next(iter(r)))
def test_every_reading_still_meshes_the_part(pair, tmp_path, reading):
    r = _build(pair, tmp_path, [], reading)
    assert r.ok, r.error
    loaded = json.loads((tmp_path / "scene" / "scene.json").read_text())["loaded"]
    assert loaded["bonded"] is (reading.get("bond", True)), loaded


def test_a_reading_nobody_changed_is_the_builds_own():
    assert PREP.reading_of(None) == PREP.reading_of({"unknown": 1}) == PREP.READING


def test_commands_follow_their_faces_to_the_new_numbers():
    def row(i, at, **k):
        return {"id": i, "centre_mm": at, **k}
    old = {"diag_mm": 100, "faces": [row("F1", [0, 0, 0], area_mm2=10), row("F2", [50, 0, 0], area_mm2=10),
                                     row("F3", [80, 0, 0], area_mm2=5)],
           "parts": [row("P1", [9, 9, 9], volume_mm3=7)], "edges": [{"id": "E1", "middle_mm": [1, 1, 1], "length_mm": 2}]}
    new = {"diag_mm": 100, "faces": [row("F7", [50, 0, 0.01], area_mm2=10), row("F8", [0, 0, 0], area_mm2=10)],
           "parts": [row("P1", [9, 9, 9], volume_mm3=7)], "edges": [{"id": "E4", "middle_mm": [1, 1, 1], "length_mm": 2}]}
    controls = [{"id": "C1", "op": "size", "where": ["F1", "E1"], "size_mm": 1, "note": "F1 is the seat"},
                {"id": "C2", "op": "size", "where": ["F3"], "size_mm": 1}, {"id": "C3", "op": "size", "where": ["all"]},
                {"id": "C4", "op": "size", "where": [{"box": [0, 0, 0, 1, 1, 1]}], "size_mm": 2}]
    got, lost = RR.moved(controls, old, new)
    assert [c["id"] for c in got] == ["C1", "C3", "C4"] and lost == ["F3"]
    assert got[0]["where"] == ["F8", "E4"] and got[0]["note"] == "F1 is the seat"
    assert got[1:] == controls[2:]


needs_jail = pytest.mark.skipif(not picture_jail.available()[0], reason="no Landlock or seccomp on this machine")


@needs_jail
def test_a_script_meshes_the_part_and_the_build_checks_it_as_any_other(pair, tmp_path):
    code = "gmsh.option.setNumber('Mesh.MeshSizeMax', 3)\ngmsh.model.mesh.generate(3)\nprint('done', CORES)"
    r = _build(pair, tmp_path, [{"id": "C2", "op": "script", "code": code}])
    assert r.ok, r.error
    row = next(a for a in r.applied if a["op"] == "script")
    assert row["done"] and "done" in row["note"]
    facts = json.loads((tmp_path / "builds" / "b1" / "result.json").read_text())
    assert facts["elements"] > 1000


@needs_jail
@pytest.mark.parametrize(("code", "why"), [
    ("import os\nos.listdir('/home')", "Permission denied"),
    ("import socket\nsocket.create_connection(('169.254.169.254', 80), 2)", "not permitted"),
    ("import subprocess\nsubprocess.run(['ls'])", "not permitted"),
    ("gmsh.model.occ.remove([(3, 2)], recursive=True)\ngmsh.model.occ.synchronize()\ngmsh.model.mesh.generate(3)",
     "P2 (2827.4 mm3, box 14, 9, 10, 26, 21, 35) is not in it"),
    ("gmsh.clear()", "no volume mesh"),
    ("raise ValueError('my own words')", "my own words")],
    ids=["other_files", "network", "programs", "lost_part", "no_mesh", "its_own_error"])
def test_a_script_reaches_nothing_else_and_its_failure_says_why(pair, tmp_path, code, why):
    r = _build(pair, tmp_path, [{"id": "C2", "op": "script", "code": code}])
    assert not r.ok and why in r.error, r.error


def _session(cad, tmp_path):
    from meshpipeline.engineer.session import EngineerSession
    return EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": GmshFea(cad, threads=2)}, engineer=None,
                           checker=None)


def _read(s, **a):
    return asyncio.run(s._t_read_cad_again(a, None))


def test_the_part_is_read_another_way_at_any_time_and_a_script_waits_for_a_stop(pair, tmp_path):
    s = _session(pair, tmp_path)
    s.s["engine"] = "gmsh"
    assert "no build has stopped or left a mesh" in s._t_fix_spot({**SAID, "how": "script", "code": "pass", "why": "x"}, None)["refused"]
    assert _read(s, bond=False)["read"]["bond"] is False                     # (before any build)
    s.s["builds"]["b1"] = {"ok": True, "engine": "gmsh"}
    assert _read(s, bond=True)["read"]["bond"] is True and s.s["reading"] == {}
    s.s["engine"] = "snappy"
    assert "FEA solid route" in _read(s, bond=False)["refused"]


def test_the_cads_own_triangles_are_a_reading_and_the_way_back_is_open(pair, tmp_path):
    s = _session(pair, tmp_path)
    s.s["engine"] = "gmsh"
    exact = s._ensure_scene().facts
    s.s["controls"] = [{"id": "C1", "op": "size", "where": [exact["faces"][0]["id"]], "size_mm": 2}]
    assert "does nothing" in _read(s, surface="triangles", heal=True)["refused"]
    assert "for a file of triangles" in _read(s, close="fill")["refused"]
    got = _read(s, surface="triangles")
    assert got["read"]["surface"] == "triangles" and s.scene.facts["loaded"]["read_as"] == "skin"
    assert s.scene.facts["diag_mm"] == pytest.approx(exact["diag_mm"], rel=1e-3)
    assert s._route().cad.endswith(".stl") and _read(s, surface="exact")["read"]["scaling"] == "exact"
    assert s._route().cad == pair and len(s.scene.facts["faces"]) == len(exact["faces"])


def test_after_a_failed_build_the_cad_is_read_again_and_a_script_replaces_the_last(pair, tmp_path):
    s = _session(pair, tmp_path)
    s.s["engine"] = "gmsh"
    s.s["builds"]["b1"] = {"ok": False, "engine": "gmsh"}
    assert "already" in _read(s, bond=True)["refused"]
    got = _read(s, bond=False)
    assert got["read"]["bond"] is False and got["read"]["scaling"] == "exact"
    assert s._route().reading == {"bond": False}
    assert s.scene.facts["loaded"]["bonded"] is False
    s.t = {"warnings": []}
    FX.unforeseen(s.dir / "builds" / "b1", "it failed")
    if not picture_jail.available()[0]:
        assert "lock a script down" in s._t_fix_spot({**SAID, "how": "script", "code": "pass", "why": "x"}, None)["refused"]
        return
    s._t_fix_spot({**SAID, "how": "script", "code": "one = 1", "why": "x"}, None)
    s._t_fix_spot({**SAID, "how": "script", "code": "two = 2", "why": "the pin first"}, None)
    scripts = [c for c in s.s["controls"] if c["op"] == "script"]
    assert [c["code"] for c in scripts] == ["two = 2"]
    assert "refused" in s._t_fix_spot({**SAID, "how": "script", "code": "", "why": "x"}, None)
    assert [c["code"] for c in s.s["controls"] if c["op"] == "script"] == ["two = 2"]


@needs_jail
def test_a_script_reads_the_builds_own_sizes_anywhere_and_meshes_by_them(pair, tmp_path):
    """22 Dec, three real files: set_* did not reach the script, which then sized the part by guesses."""
    r = GmshFea(pair, threads=2)
    r.scene(tmp_path / "plain")
    scene = json.loads((tmp_path / "plain" / "scene" / "scene.json").read_text())
    pin = next(p["id"] for p in scene["parts"] if p["volume_mm3"] < 5000)
    top = next(f["id"] for f in scene["faces"] if abs(f["centre_mm"][2] - 35) < 1e-6)
    foot = next(f["id"] for f in scene["faces"] if abs(f["centre_mm"][2]) < 1e-6)
    sizes = [{"id": "S1", "op": "size", "where": ["all"], "size_mm": 5.0}, {"id": "S2", "op": "size", "where": [pin], "size_mm": 2.5},
             {"id": "S3", "op": "size", "where": [top], "size_mm": 1.0}, {"id": "S4", "op": "size", "where": [{"sphere": [3, 3, 5, 2]}], "size_mm": 0.8},
             {"id": "S5", "op": "size", "where": [foot], "size_mm": 7.0}]
    plain = r.build(tmp_path / "plain", "b1", [ORDER, *sizes])
    assert plain.ok, plain.error
    code = f"""
at = {{'block, far': (38, 28, 5), 'pin, half way': (20, 15, 30), 'pin, end': (20, 15, 35), 'the ball': (3, 3, 5), 'off the part': (60, 15, 5)}}
print('SIZES', [round(float(v), 3) for v in size(list(at.values()))])
print('ON', [round(float(size([p], on=n)[0]), 3) for p, n in (((38, 28, 0), '{foot}'), ((20, 15, 30), '{pin}'))])
print('MANY', len(set(size([(38, 28, 0), (20, 15, 35)], on=[{foot[1:]}, {top[1:]}]).round(3).tolist())))
try:
    size([(0, 0, 0)], on='F999')
except KeyError as exc:
    print(exc)
inside = use_sizes()
new, tets = fill([(0, 0, 0), (9, 0, 0), (0, 9, 0), (0, 0, 9)], [(0, 1, 2), (0, 1, 3), (1, 2, 3), (0, 2, 3)])
assert len(tets) < 20, len(tets)
gmsh.model.mesh.generate(2)
gmsh.option.setNumber('Mesh.MeshSizeFactor', inside)
gmsh.model.mesh.generate(3)
"""
    r = GmshFea(pair, threads=2)
    r.scene(tmp_path / "own")
    own = r.build(tmp_path / "own", "b1", [ORDER, *sizes, {"id": "C2", "op": "script", "code": code}])
    assert own.ok, own.error
    note = next(a for a in own.applied if a["op"] == "script")["note"]
    assert "ON [7.0, 2.5]" in note and "MANY 2" in note and "on='F999' is no part, face or edge" in note, note
    got = json.loads(note.split("SIZES ")[1].split("\n")[0])
    # (the end of the pin through the field's own samples of it: what the build itself meshes by)
    assert got[:2] == [5.0, 2.5] and 1.0 <= got[2] < 1.05 and got[3:] == [0.8, 5.0], got
    n = [json.loads((tmp_path / k / "builds" / "b1" / "result.json").read_text())["elements"] for k in ("plain", "own")]
    assert 0.8 < n[1] / n[0] < 1.25, n


@needs_jail
def test_sizes_that_cannot_be_carried_are_said_and_a_lost_face_is_named(pair, capsys):
    import gmsh

    from meshpipeline.sandbox.picture_lib import part_sizes as PS
    from meshpipeline.sandbox.picture_lib.script_room import Tags, numbers
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("one")
        gmsh.model.occ.importShapes(pair)
        gmsh.model.occ.synchronize()
        ents, place = numbers(gmsh)
        f = gmsh.model.mesh.field
        odd = f.add("Laplacian")
        assert "Laplacian" in PS.written(gmsh, odd)["why"]
        with pytest.raises(RuntimeError, match="cannot be given here: .*Laplacian"):
            PS.Sizes(gmsh, PS.written(gmsh, odd), pair, ents, place, Tags).size([(0, 0, 0)])
        far, near = f.add("Distance"), f.add("Threshold")
        f.setNumbers(far, "SurfacesList", [1])
        for k, v in (("InField", far), ("SizeMin", 1), ("SizeMax", 4), ("DistMin", 0), ("DistMax", 10)):
            f.setNumber(near, k, v)
        told = PS.written(gmsh, near)
        gmsh.model.occ.remove([(3, 1)], recursive=True)
        gmsh.model.occ.synchronize()
        capsys.readouterr()
        assert PS.Sizes(gmsh, told, pair, ents, place, Tags).use() == 1.0
        assert "use_sizes: F1 is not in the model as it stands now" in capsys.readouterr().out
    finally:
        gmsh.finalize()


def _fields_the_fea_code_makes() -> set[str]:
    """Every kind of size field its source makes: the engineer's own files, and what they call."""
    import re
    from pathlib import Path

    import meshpipeline
    src = Path(meshpipeline.__file__).parent
    files = [*src.glob("engineer/**/*.py"), src / "engines" / "region_size.py", src / "engines" / "bodyfit" / "wall_spot.py",
             *(src / "engines" / "gmsh" / f"{n}.py" for n in ("flat_face", "field_far", "fea_short", "fea_tiny", "fea_adapter"))]
    return {k for f in files for k in re.findall(r'(?:\badd\(|[\[(]\()"([A-Z][A-Za-z]+)"(?:\)|, \{)', f.read_text(encoding="utf-8"))}


def test_every_kind_of_size_the_fea_code_makes_reaches_a_script_as_it_was(pair):
    import gmsh
    import numpy as np

    from meshpipeline.sandbox.picture_lib import part_sizes as PS
    from meshpipeline.sandbox.picture_lib.script_room import Tags, numbers
    made = _fields_the_fea_code_makes()
    assert {"Constant", "Param", "Ball", "Min"} <= made and made <= set(PS.KINDS), made - set(PS.KINDS)
    rng, X = np.random.default_rng(3), np.random.default_rng(4).uniform((1, 1, 1), (39, 29, 9), (200, 3))
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("one")
        gmsh.model.occ.importShapes(pair)
        gmsh.model.occ.addPoint(3, 4, 1e-7)
        gmsh.model.occ.synchronize()
        ents, place = numbers(gmsh)
        f, spot = gmsh.model.mesh.field, gmsh.model.getEntities(0)[-1][1]
        slope = f.add("MathEval")
        f.setString(slope, "F", "1+0.1*x+0.02*y*z")
        for kind, numbers_of in PS.KINDS.items():
            one = f.add(kind)
            for k in numbers_of:
                size = k.startswith(("V", "Size", "Inner", "Outer")) or k == "Radius"
                f.setNumber(one, k, 1 if k in ("IncludeBoundary", "StopAtDistMax") else 0 if k == "Sigmoid" else 50 if k == "Sampling"
                            else float(rng.uniform(2, 9)) * (3 if k[-5:-1] == "terR" or k == "Radius" else 1) if size else
                            float(rng.uniform(0, 8)) + (20 if k.endswith("Max") or k[1:] in ("Center", "2") else 0))
            for k, text in zip(PS.SAYS.get(kind, ()), ("x+1", "2*y", "sqrt(z*z)"), strict=False):
                f.setString(one, k, text)
            if kind in PS.OF_ONE:
                f.setNumber(one, "InField", slope)
            if kind in ("Min", "Max"):
                f.setNumbers(one, "FieldsList", [slope])
            if kind == "Distance":
                f.setNumbers(one, "SurfacesList", [1, 2])
                f.setNumbers(one, "PointsList", [spot])
            if kind in ("Constant", "Restrict"):
                f.setNumbers(one, "VolumesList", [1])
            told = json.loads(json.dumps(PS.written(gmsh, one)))
            assert not told["why"], told
            got = PS.Sizes(gmsh, told, pair, ents, place, Tags).size(X, on="P1")
            asked = (np.full(len(X), f.getNumber(one, "VIn")) if kind == "Constant" else
                     PS.field_at(gmsh, slope if kind == "Restrict" else one, X))
            assert np.isfinite(asked).all() and np.allclose(got, np.minimum(asked, 1e22), rtol=1e-6), kind
    finally:
        gmsh.finalize()


def test_the_finer_places_of_a_bent_face_reach_a_script_too(tmp_path):
    # they are measured from points that are on the model no more: a script was told no size at all of a part with such a face
    import gmsh
    import numpy as np

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer import gmsh_sizes as SIZES
    from meshpipeline.sandbox.picture_lib import part_sizes as PS
    from meshpipeline.sandbox.picture_lib.script_room import Tags, numbers
    part, X = tmp_path / "cone.brep", np.random.default_rng(4).uniform((-3, -3, 0), (3, 3, 60), (300, 3))
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("one")
        gmsh.model.occ.addCone(0, 0, 0, 0, 0, 60, 30, 1.0)
        gmsh.model.occ.synchronize()
        gmsh.write(str(part))
        facts, _arrays = GF.scene_facts(gmsh)
        gmsh.model.mesh.clear()
        ents, place = numbers(gmsh)
        sizer = SIZES.Sizer(gmsh, facts)
        top = sizer.run([{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0}])
        assert sizer.bent_rows
        told = json.loads(json.dumps(PS.written(gmsh, top)))
        assert not told["why"], told["why"]
        # (the part's own size speaks on the part alone, not at a bare point)
        asked = np.minimum(PS.field_at(gmsh, top, X), 6.0)
        assert asked.min() < 1.5 and asked.max() > 5.0                # (fine at the tip, and not from end to end)
        sizes = PS.Sizes(gmsh, told, str(part), ents, place, Tags)
        assert np.allclose(sizes.size(X, on="P1"), asked, rtol=1e-4)
        gmsh.model.mesh.field.setAsBackgroundMesh(top)
        had = gmsh.model.getEntities()
        sizes.use()
        again = np.minimum(PS.field_at(gmsh, int(gmsh.model.mesh.field.list()[-1]), X), 6.0)
        assert gmsh.model.getEntities() == had and np.allclose(again, asked, rtol=1e-4)
    finally:
        gmsh.finalize()
