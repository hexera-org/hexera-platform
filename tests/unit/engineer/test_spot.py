"""A build that fails at one spot is fixed there by Opus (Areen, 22 Dec): engineer/spot."""
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.sandbox import picture_jail

SIZE = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1},
        {"id": "C2", "op": "size", "where": ["all"], "size_mm": 4.0}]


@pytest.fixture(scope="module")
def lying(tmp_path_factory):
    """A roller lying in a shallow round trough of a slightly larger radius: the two touch along one line."""
    import gmsh
    f = str(tmp_path_factory.mktemp("cad") / "lying.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        block, trough = occ.addBox(0, 0, 0, 40, 40, 20), occ.addCylinder(20, -1, 25, 0, 42, 0, 15)
        occ.cut([(3, block)], [(3, trough)])
        occ.addCylinder(20, 5, 24.5, 0, 30, 0, 14.5)
        occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


def _route(cad, run):
    r = GmshFea(cad, threads=2)
    r.spots = True
    r.scene(run)
    return r


def _surface(run, build):
    with np.load(run / "builds" / build / SPOT.SURFACE) as z:
        return {k: z[k] for k in z.files}


def _of(z, face):
    i = [tuple(e) for e in z["entities"].tolist()].index((2, face))
    return z["xyz"].reshape(-1, 3)[z["node_start"][i]:z["node_start"][i + 1]]


@pytest.fixture(scope="module")
def stopped(lying, tmp_path_factory):
    run = tmp_path_factory.mktemp("run")
    route = _route(lying, run)
    r = route.build(run, "b1", SIZE)
    return route, run, r


APART = {"id": "C3", "op": "fix_spot", "base": "b1", "how": "fill_apart", "parts": ["P2"]}


@pytest.fixture(scope="module")
def fixed(stopped):
    route, run, _r = stopped
    return route, run, route.build(run, "b2", [*SIZE, APART])


def test_a_build_stops_at_the_spot_and_says_where(stopped):
    _route_, run, r = stopped
    at = SPOT.read(run / "builds" / "b1")
    assert not r.ok and "stopped at one spot" in r.error, r
    assert len(at["faces"]) >= 2 and at["parts"] == ["P1", "P2"] and at["they_touch_in_the_cad"], at
    assert at["surface_kept"] and all(p[2] < 15 for p in at["at_mm"]), at
    assert not (run / "builds" / "b1" / "build_together.log").exists()      # nothing of ours was tried in Opus's place


def test_the_fix_goes_on_from_the_kept_surface(fixed):
    route, run, r = fixed
    assert r.ok and r.elements > 0, r.error
    assert any("only the spot changed" in n for n in r.notes), r.notes
    a, b = _surface(run, "b1"), _surface(run, "b2")
    assert np.array_equal(a["xyz"], b["xyz"])               # the surface, node for node
    log = (run / "builds" / "b2" / "build.log").read_text()
    assert "Meshing surface" not in log and "Meshing curve" not in log      # and gmsh made none of it again
    # with another size since, the surface is another one: made afresh, the fix on it
    r = route.build(run, "b3", [SIZE[0], {**SIZE[1], "size_mm": 5.0}, {"id": "C3", "op": "fix_spot", "base": "b1",
                                                                      "how": "fill_apart", "parts": ["P2"]}])
    assert r.ok and any("made afresh" in n for n in r.notes), (r.error, r.notes)


def test_a_face_is_meshed_again_alone(fixed):
    route, run, _r = fixed
    scene = json.loads((run / "scene" / "scene.json").read_text())
    far = next(f["id"] for f in scene["faces"] if f["centre_mm"][2] < 0.01)       # the block's flat underside
    fixes = [{"id": "C3", "op": "fix_spot", "base": "b1", "how": "fill_apart", "parts": ["P2"]}]
    r = route.build(run, "b4", [*SIZE, *fixes, {"id": "C4", "op": "fix_spot", "base": "b2", "how": "remesh",
                                                "faces": [far], "size_mm": 2.0}])
    assert r.ok, r.error
    a, b, f = _surface(run, "b1"), _surface(run, "b4"), int(far[1:])
    assert len(_of(b, f)) > 2 * len(_of(a, f))
    top = [int(x["id"][1:]) for x in scene["faces"] if x["centre_mm"][2] > 20]
    assert top and all(len(_of(a, t)) == len(_of(b, t)) for t in top)


@pytest.mark.skipif(not picture_jail.available()[0], reason="no jail on this machine")
def test_a_script_meshes_the_spots_faces_and_nothing_else(fixed):
    route, run, _r = fixed
    scene = json.loads((run / "scene" / "scene.json").read_text())
    f = next(x["id"] for x in scene["faces"] if x["centre_mm"][2] < 0.01)
    fixes = [{"id": "C3", "op": "fix_spot", "base": "b1", "how": "fill_apart", "parts": ["P2"]}]
    r = route.build(run, "b5", [*SIZE, *fixes, {
        "id": "C4", "op": "fix_spot", "base": "b2", "how": "script", "faces": [f],
        "code": "gmsh.model.mesh.setAlgorithm(2, FACES[0], 1)\ngmsh.model.mesh.generate(2)\nprint('done', len(FACES))"}])
    assert r.ok, r.error
    assert any("meshed by the script" in (a.get("note") or "") and "done 1" in a["note"] for a in r.applied), r.applied
    a, b = _surface(run, "b1"), _surface(run, "b5")
    for d, t in a["entities"].tolist():
        if d == 2 and t != int(f[1:]):
            assert np.allclose(np.sort(_of(a, t), axis=0), np.sort(_of(b, t), axis=0)), t
    # a script that moves off the CAD is refused with why
    r = route.build(run, "b6", [*SIZE, *fixes, {
        "id": "C4", "op": "fix_spot", "base": "b2", "how": "script", "faces": [f],
        "code": "gmsh.model.mesh.generate(2)\nn = gmsh.model.mesh.getNodes(2, FACES[0])[0]\n"
                "gmsh.model.mesh.setNode(int(n[0]), [20, 20, -3], [])"}])
    assert not r.ok and "leaves" in r.error, r.error
    assert SPOT.read(run / "builds" / "b6")["kind"] == "fix"


def test_the_kept_surface_is_filled_by_another_mesher(fixed):
    route, run, _r = fixed
    r = route.build(run, "b7", [*SIZE, APART, {"id": "C4", "op": "fix_spot", "base": "b2", "how": "fill_with",
                                               "volume_mesher": "delaunay"}])
    assert r.ok, r.error
    assert np.array_equal(_surface(run, "b1")["xyz"], _surface(run, "b7")["xyz"])
    assert json.loads((run / "builds" / "b7" / "result.json").read_text())["speed"]["mesher"] == "delaunay"


def test_a_mesher_that_died_names_the_faces_it_was_on(tmp_path):
    log = "".join(f"Info    : [ 10%] Meshing surface {n} (Plane, Frontal-Delaunay)\n" for n in (3, 4, 9))
    (tmp_path / "build.log").write_text(log)
    scene = {"faces": [{"id": "F4", "centre_mm": [1, 2, 3], "parts": ["P1"]},
                       {"id": "F9", "centre_mm": [4, 5, 6], "parts": ["P2"]}]}
    SPOT.say(tmp_path, SPOT.from_log(tmp_path, "segfault", threads=2), scene)
    at = SPOT.read(tmp_path)
    assert (at["kind"], at["faces"], at["parts"]) == ("crash", ["F4", "F9"], ["P1", "P2"])
    assert at["at_mm"] == [[1, 2, 3], [4, 5, 6]] and "one of them" in at["why"]
    (tmp_path / "build.log").write_text(log + "Info    : Done meshing 2D\nfilling: P1 P2\n")
    assert SPOT.from_log(tmp_path, "segfault", threads=2).parts == [1, 2]
    quiet = SPOT.from_log(tmp_path, "no word for 300 s", threads=2, quiet=[9])
    assert quiet.kind == "quiet" and quiet.faces == [9]


def _stop(run, bid, controls=(), surface=0, **k):
    """A build that stopped, as one leaves it: what it was built with, the surface it kept, and why it stopped."""
    d = run / "builds" / bid
    d.mkdir(parents=True, exist_ok=True)
    (d / "job.json").write_text(json.dumps({"controls": list(controls)}))
    np.savez(d / SPOT.SURFACE, xyz=np.array([0.0, 0, 0, 10, 0, 0, 0, 10, 0, 0, 0, 5 + surface]))
    (d / SPOT.FILE).write_text(json.dumps({"why": "w", "kind": "crossing", "count": 9, "faces": ["F8", "F9"],
                                           "parts": ["P1", "P2"], "at_mm": [], **k}))


def _opus(cad, tmp_path):
    from meshpipeline.engineer.session import EngineerSession
    s = EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": GmshFea(cad, threads=2)}, engineer=None,
                        checker=None)
    s.s["engine"] = "gmsh"
    s.t = {"warnings": []}
    return s


def _again(s, bid, surface=0, **k):
    """The build of what is asked now, stopped too."""
    s.s["builds"][bid] = {"ok": False, "engine": "gmsh"}
    _stop(s.dir, bid, s.s["controls"], surface, **k)


def test_a_way_not_tried_yet_is_never_refused_however_many_came_before(lying, tmp_path):
    s = _opus(lying, tmp_path)
    assert "did not stop" in s._t_fix_spot({"how": "fill_apart", "parts": ["P2"], "why": "x"}, None)["refused"]
    _again(s, "b1")
    # twenty fixes that change nothing at all: the same faces, the same count, the same surface
    ways = [{"how": "fill_apart", "parts": ["P2"]}, {"how": "finer"}] \
        + [{"how": "fill_with", "volume_mesher": m} for m in ("delaunay", "hxt", "frontal")] \
        + [{"how": "remesh", "faces": ["F8"], "size_mm": 1.0 + i} for i in range(15)]
    for i, way in enumerate(ways, 2):
        got = s._t_fix_spot({**way, "why": "x"}, None)
        assert got.get("next") == "build", (i, way, got)
        _again(s, f"b{i}")
    got = s._t_fix_spot({**ways[7], "why": "in other words"}, None)
    assert "b9 did exactly this" in got["refused"], got
    assert len(s.s["controls"]) == len(ways)          # (a refused one is not kept)


@pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")
def test_a_script_not_tried_yet_is_never_refused(lying, tmp_path):
    s = _opus(lying, tmp_path)
    _again(s, "b1")
    for i in range(2, 14):
        got = s._t_fix_spot({"how": "script", "faces": ["F8"], "code": f"x = {i}", "why": "x"}, None)
        assert got.get("next") == "build", (i, got)
        _again(s, f"b{i}", kind="fix")
        s.s["controls"].pop()                         # (as the session does with a fix that did not run)
    assert "did exactly this" in s._t_fix_spot({"how": "script", "faces": ["F8"], "code": "x = 5", "why": "y"},
                                               None)["refused"]


def test_the_same_fix_on_another_surface_is_another_try(lying, tmp_path):
    s = _opus(lying, tmp_path)
    fill = {"how": "fill_with", "volume_mesher": "delaunay", "why": "x"}
    _again(s, "b1")
    assert s._t_fix_spot(fill, None).get("next") == "build"
    _again(s, "b2", kind="volume")
    assert "refused" in s._t_fix_spot(fill, None)
    assert s._t_fix_spot({"how": "remesh", "faces": ["F8"], "size_mm": 1.0, "why": "x"}, None).get("next") == "build"
    _again(s, "b3", surface=1)                        # (it changed the surface)
    assert s._t_fix_spot({**fill, "volume_mesher": "hxt"}, None).get("next") == "build"
    _again(s, "b4", surface=1, kind="volume")
    assert s._t_fix_spot(fill, None).get("next") == "build"


@pytest.fixture(scope="module")
def bearing(tmp_path_factory):
    """Fourteen rollers, each lying in its own trough of one race, and a tube whose wall is thinner than its triangles
    are long: fourteen pairs of faces that only touch, and one that a finer size frees."""
    import gmsh
    f = str(tmp_path_factory.mktemp("cad") / "bearing.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        race = occ.addBox(0, 0, 0, 14 * 40, 40, 20)
        occ.cut([(3, race)], [(3, occ.addCylinder(20 + 40 * i, -1, 25, 0, 42, 0, 15)) for i in range(14)])
        for i in range(14):
            occ.addCylinder(20 + 40 * i, 5, 24.5, 0, 30, 0, 14.5)
        occ.cut([(3, occ.addCylinder(0, 200, 0, 0, 0, 20, 10))], [(3, occ.addCylinder(0, 200, 0, 0, 0, 20, 9.9))])
        occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


def test_every_pair_is_measured_and_told_on_its_own(bearing, tmp_path):
    size = [SIZE[0], {**SIZE[1], "size_mm": 6.0}, {"id": "C9", "op": "auto_refinement", "on": False}]
    route = _route(bearing, tmp_path)
    assert not route.build(tmp_path, "b1", size).ok
    at = SPOT.read(tmp_path / "builds" / "b1")
    on, off = ([p for p in at["pairs"] if p["touch_in_the_cad"] is x] for x in (True, False))
    assert len({tuple(p["parts"]) for p in on}) == 14 and all(len(p["parts"]) == 2 for p in on), at["pairs"]
    assert off and all(len(p["parts"]) == 1 for p in off) and not at["they_touch_in_the_cad"], off
    assert "no finer size frees those" in at["why"]
    # the finer size frees the one it can, and leaves the others to be filled apart
    assert not route.build(tmp_path, "b2", [*size, {"id": "C3", "op": "fix_spot", "base": "b1", "how": "finer"}]).ok
    now = SPOT.read(tmp_path / "builds" / "b2")
    assert now["kind"] == "crossing" and now["they_touch_in_the_cad"], now
    assert {tuple(p["faces"]) for p in now["pairs"]} == {tuple(p["faces"]) for p in on}
    rollers = sorted({q for p in on for q in p["parts"]} - set.intersection(*(set(p["parts"]) for p in on)))
    r = route.build(tmp_path, "b3", [*size, {"id": "C3", "op": "fix_spot", "base": "b1", "how": "finer"},
                                     {"id": "C4", "op": "fix_spot", "base": "b2", "how": "fill_apart", "parts": rollers}])
    assert r.ok, r.error


def test_after_a_fix_that_did_not_run_opus_goes_on_from_the_build_before_it(lying, tmp_path):
    s = _opus(lying, tmp_path)
    for b, kind in (("b1", "crossing"), ("b2", "fix")):
        s.s["builds"][b] = {"ok": False, "engine": "gmsh"}
        _stop(s.dir, b, kind=kind)
    assert s._t_fix_spot({"how": "fill_with", "volume_mesher": "delaunay", "why": "x"}, None)["next"] == "build"
    assert s.s["controls"][-1]["base"] == "b1"


@pytest.mark.parametrize("bad", [{"how": "fill_with"}, {"how": "remesh", "faces": ["F1"]}, {"how": "nope"},
                                 {"how": "fill_apart", "parts": ["F1"]}, {"how": "script", "faces": ["F1"]}])
def test_a_fix_that_says_too_little_is_refused(lying, tmp_path, bad):
    s = _opus(lying, tmp_path)
    s.s["builds"]["b1"] = {"ok": False, "engine": "gmsh"}
    _stop(s.dir, "b1")
    assert "refused" in s._t_fix_spot({**bad, "why": "x"}, None) and not s.s["controls"]


def test_a_face_the_meshers_words_name_is_the_spot(lying):
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(lying)
        got = SPOT.failed(gmsh, RuntimeError("Impossible to mesh periodic surface 9"))
        assert (got.kind, got.faces, got.parts) == ("surface", [9], [2])
        got = SPOT.failed(gmsh, RuntimeError("no such surface 999"))
        assert got.faces == []
        broke = RuntimeError("HXT 3D mesh failed")
        broke.parts = [1, 2]
        assert (SPOT.failed(gmsh, broke).kind, SPOT.failed(gmsh, broke).parts) == ("volume", [1, 2])
    finally:
        gmsh.finalize()


def test_finer_changes_only_the_faces_that_cross(tmp_path):
    """A thin wall whose two sides cross at the size asked: Opus's "finer" frees it there; the far faces stay."""
    import gmsh
    f = str(tmp_path / "shell.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.cut([(3, occ.addCylinder(0, 0, 0, 0, 0, 20, 10))], [(3, occ.addCylinder(0, 0, 0, 0, 0, 20, 9.9))])
        occ.addBox(100, 0, 0, 30, 30, 30)
        occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    size = [SIZE[0], {**SIZE[1], "size_mm": 6.0}, {"id": "C9", "op": "auto_refinement", "on": False}]
    route = _route(f, tmp_path)
    r = route.build(tmp_path, "b1", size)
    at = SPOT.read(tmp_path / "builds" / "b1")
    assert not r.ok
    assert at["kind"] == "crossing" and at["triangles_there_mm"] > 1 and not at["they_touch_in_the_cad"], at
    r = route.build(tmp_path, "b2", [*size, {"id": "C3", "op": "fix_spot", "base": "b1", "how": "finer"}])
    assert r.ok, r.error
    a, b = _surface(tmp_path, "b1"), _surface(tmp_path, "b2")
    far = [t for d, t in a["entities"].tolist() if d == 2 and _of(a, t).size and _of(a, t)[:, 0].min() > 90]
    assert far and all(np.allclose(np.sort(_of(a, t), axis=0), np.sort(_of(b, t), axis=0)) for t in far)


def test_a_build_without_opus_still_gets_itself_through(lying, tmp_path):
    route = GmshFea(lying, threads=2)
    route.scene(tmp_path)
    r = route.build(tmp_path, "b1", SIZE)
    assert r.ok and SPOT.read(tmp_path / "builds" / "b1") is None, r.error


def test_a_local_repair_works_on_a_build_with_a_spot_fixed_and_a_refused_one_is_no_spot(fixed):
    """22 Dec: a build finished after a spot fix still held weak elements; a local repair works on it as on any other."""
    route, run, _r = fixed
    controls = [*SIZE, APART]
    here = {"id": "R1", "op": "rework", "base": "b2", "tool": "improve_quality",
            "where": {"point": [0, 0, 0], "radius_mm": 8}}
    r = route.build(run, "r1", [*controls, here])
    assert r.ok, r.error
    r = route.build(run, "r2", [*controls, {**here, "base": "b99"}])
    assert not r.ok and "rework could not run" in r.error and SPOT.read(run / "builds" / "r2") is None
