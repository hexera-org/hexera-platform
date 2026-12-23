"""A build that fails at one spot is fixed there by Opus (Areen, 22 Dec): engineer/spot."""
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes.gmsh_fea import GmshFea, _landing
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


def test_progress_is_a_smaller_or_another_failure():
    def s(faces, count, kind="crossing"):
        return {"kind": kind, "faces": faces, "parts": ["P1"], "count": count}
    assert FX.same_stop(s(["F1"], 9), s(["F1"], 12))
    assert not FX.same_stop(s(["F1"], 9), s(["F1"], 4))                 # less of it
    assert not FX.same_stop(s(["F1"], 9), s(["F2"], 9))                 # another place
    assert not FX.same_stop(s(["F1"], 9), s(["F1"], 9, "volume"))       # further on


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
    assert "did not stop" in s._t_fix_spot({"how": "apart", "parts": ["P2"], "why": "x"}, None)["refused"]
    _again(s, "b1")
    # twenty fixes that change nothing at all: the same faces, the same count, the same surface
    ways = [{"how": "apart", "parts": ["P2"]}, {"how": "size"}] \
        + [{"how": "again", "by": m} for m in ("delaunay", "hxt", "frontal")] \
        + [{"how": "size", "faces": ["F8"], "size_mm": 1.0 + i} for i in range(15)]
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
    fill = {"how": "again", "by": "delaunay", "why": "x"}
    _again(s, "b1")
    assert s._t_fix_spot(fill, None).get("next") == "build"
    _again(s, "b2", kind="volume")
    assert "refused" in s._t_fix_spot(fill, None)
    assert s._t_fix_spot({"how": "size", "faces": ["F8"], "size_mm": 1.0, "why": "x"}, None).get("next") == "build"
    _again(s, "b3", surface=1)                        # (it changed the surface)
    assert s._t_fix_spot({**fill, "by": "hxt"}, None).get("next") == "build"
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
    assert s._t_fix_spot({"how": "again", "by": "delaunay", "why": "x"}, None)["next"] == "build"
    assert s.s["controls"][-1]["base"] == "b1"


@pytest.mark.parametrize("bad", [{"how": "again"}, {"how": "again", "by": "nope"}, {"how": "nope"},
                                 {"how": "apart", "parts": ["F1"]}, {"how": "script", "faces": ["F1"]}])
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


# ------------------------------------------------------------------------- the surface made without gmsh's own faces

@pytest.fixture(scope="module")
def holed(tmp_path_factory):
    """A 60 x 40 x 10 mm block with a 6 mm hole through it, as CAD and as the triangles of it."""
    import gmsh
    d = tmp_path_factory.mktemp("holed")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.cut([(3, occ.addBox(0, 0, 0, 60, 40, 10))], [(3, occ.addCylinder(15, 20, -1, 0, 0, 12, 3))])
        occ.synchronize()
        gmsh.write(str(d / "holed.step"))
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)
        gmsh.model.mesh.generate(2)
        gmsh.write(str(d / "holed.stl"))
    finally:
        gmsh.finalize()
    return d


def _never(*_a, **_k):
    raise AssertionError("a way of ours was tried in Opus's place")


def _edges(run, build, at, r):
    """The mean edge of the surface triangles within `r` of `at`, and of the rest."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(run / "builds" / build / "mesh.msh"))
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        row = np.zeros(int(tags.max()) + 1, dtype=int)
        row[tags.astype(int)] = np.arange(len(tags))
        p = xyz.reshape(-1, 3)[row[gmsh.model.mesh.getElementsByType(2)[1].astype(int)]].reshape(-1, 3, 3)
    finally:
        gmsh.finalize()
    long, far = np.linalg.norm(p - np.roll(p, 1, axis=1), axis=2).mean(axis=1), np.linalg.norm(p.mean(axis=1) - at, axis=1)
    return float(long[far < r].mean()), float(long[far > 3 * r].mean())


@pytest.mark.parametrize("name", ["holed.step", "holed.stl"])
def test_opus_has_the_surface_made_without_gmshs_faces_at_the_sizes_asked(holed, tmp_path, monkeypatch, name):
    from meshpipeline.cad.alpha_wrap import remesh as MMG
    if not MMG.mmgs_binary():
        pytest.skip("the surface remesher is not on this machine")
    for way in ("_as_worked_before", "_triangles_again", "_kernel_again", "_delaunay_again", "_each_part_again", "_plain_again"):
        monkeypatch.setattr(GmshFea, way, _never)
    route = _route(str(holed / name), tmp_path)
    fine = {"id": "C3", "op": "size", "where": [{"sphere": [50, 20, 10, 4]}], "size_mm": 0.8}
    asked = {"id": "C4", "op": "fix_spot", "base": "b0", "how": "resurface", "surface": "remeshed"}
    r = route.build(tmp_path, "b1", [*SIZE, fine, asked])
    assert r.ok, r.error
    assert any("meshed again" in n for n in r.notes), r.notes
    near, rest = _edges(tmp_path, "b1", [50, 20, 10], 3.0)
    assert near < 1.3 and rest > 2.0, (near, rest)                      # (the finer size the user asked is in it)
    # what Opus sets in place of what is measured on the part is used as said
    r = route.build(tmp_path, "b2", [*SIZE, {**asked, "distance_mm": 0.05, "fold_deg": 40.0}])
    log = (tmp_path / "builds" / "b2" / "build.log").read_text()
    assert r.ok and "0.05 to 0.05 mm off, folds over 40 deg kept" in log, (r.error, log[-2000:])
    assert log.count("surface remesh: ") - log.count("surface remesh: not used") == 1


def test_a_surface_that_cannot_be_made_the_way_asked_stops_and_says_so(holed, tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import gmsh_fea as R
    monkeypatch.setattr(R.GmshFea, "_kernel_again", _never)
    route = _route(str(holed / "holed.step"), tmp_path)
    r = route.build(tmp_path, "b1", [*SIZE, {"id": "C3", "op": "fix_spot", "base": "b0", "how": "resurface",
                                             "surface": "as_drawn", "distance_mm": 0.1}])
    # (the CAD kernel's own triangles close, but are no mesh: filled as asked or refused, never swapped for another way)
    assert r.ok or "stopped at one spot" in r.error, r.error
    assert not list((tmp_path / "builds" / "b1").glob("build_*.log"))


def test_a_resurface_that_comes_to_nothing_is_a_fix_that_did_not_work(holed, tmp_path, monkeypatch):
    """(Opus's next fix then goes on from the surface before it, with this one taken off.)"""
    from meshpipeline.engineer.routes import gmsh_fea as R
    said = R._no_surface("no surface", ValueError("it does not close"), {"surface": "remeshed"})
    assert isinstance(said, SPOT.Stopped) and said.kind == "fix" and "it does not close" in str(said)
    assert not isinstance(R._no_surface("no surface", ValueError("open"), None), SPOT.Stopped)
    # a place to open again, and no surface kept from the build before
    monkeypatch.setattr(SPOT, "resurfaced", lambda *_a: {"surface": "mended", "folder": str(tmp_path), "places": [[0, 0, 0]]})
    r = _route(str(holed / "holed.stl"), tmp_path).build(
        tmp_path, "b1", [*SIZE, {"id": "C3", "op": "fix_spot", "base": "b0", "how": "resurface", "surface": "mended"}])
    assert not r.ok and SPOT.read(tmp_path / "builds" / "b1")["kind"] == "fix" and "did not work" in r.error


def test_what_a_resurface_may_say():
    ok = {"op": "fix_spot", "how": "resurface", "surface": "wrapped", "distance_mm": 2.0}
    assert SPOT.problems(ok) == []
    assert "surface" in SPOT.problems({**ok, "surface": "nicer"})[0]
    assert SPOT.problems({**ok, "distance_mm": 0}) == ["distance_mm: above 0"]
    assert SPOT.problems({**ok, "fold_deg": 200}) == ["fold_deg: between 0 and 180"]


def test_a_surface_is_opened_again_where_the_volume_stopped_only_at_the_same_sizes(tmp_path):
    made = {"id": "C3", "op": "fix_spot", "base": "b0", "how": "resurface", "surface": "remeshed", "distance_mm": 0.2}
    d = tmp_path / "builds" / "b1"
    d.mkdir(parents=True)
    (d / "job.json").write_text(json.dumps({"controls": [*SIZE, made]}))
    (d / "build.log").write_text("Info    : two facets intersect at point ( 1.5 , -2 , 3e-1 )\n")
    mend = {"id": "C4", "op": "fix_spot", "base": "b1", "how": "resurface", "surface": "mended"}
    assert SPOT.resurfaced(tmp_path, SIZE) is None
    assert SPOT.resurfaced(tmp_path, [*SIZE, made]) == {"surface": "remeshed", "distance_mm": 0.2}
    assert SPOT.resurfaced(tmp_path, [*SIZE, made, mend]) == {"surface": "mended", "folder": str(d),
                                                              "places": [[1.5, -2.0, 0.3]]}
    other = [SIZE[0], {**SIZE[1], "size_mm": 5.0}]
    assert SPOT.resurfaced(tmp_path, [*other, made, mend]) == {"surface": "remeshed", "distance_mm": 0.2}


def test_a_crossing_is_cut_out_of_the_kept_surface_when_opus_says_so():
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 60, 40, 2)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
        gmsh.model.mesh.generate(2)
        with pytest.raises(RuntimeError, match="no crossing"):
            SPOT.fix(gmsh, {"how": "cut_out"}, cores=1)
        top = max((t for _d, t in gmsh.model.getEntities(2)), key=lambda t: gmsh.model.occ.getCenterOfMass(2, t)[2])
        tags, xyz, _uv = gmsh.model.mesh.getNodes(2, top)
        k = int(np.argmin(np.linalg.norm(np.reshape(xyz, (-1, 3)) - [30, 20, 2], axis=1)))
        gmsh.model.mesh.setNode(int(tags[k]), [*np.reshape(xyz, (-1, 3))[k][:2], -1.0], [])      # through the bottom
        assert "cut out and closed again" in SPOT.fix(gmsh, {"how": "cut_out"}, cores=1)
        SPOT.check(gmsh)
    finally:
        gmsh.finalize()
    assert SPOT.problems({"op": "fix_spot", "how": "cut_out"}) == []


@pytest.fixture(scope="module")
def stl(tmp_path_factory):
    import gmsh
    f = str(tmp_path_factory.mktemp("stl") / "part.stl")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.cut([(3, occ.addBox(0, 0, 0, 40, 30, 10))], [(3, occ.addCylinder(20, 15, -1, 0, 0, 12, 6))])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
        gmsh.model.mesh.generate(2)
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


def test_a_part_read_from_triangles_goes_on_from_its_surface_too(stl, tmp_path, monkeypatch):
    """22 Dec: a mixer's surface took 315 s to mesh, again before every volume, as gmsh never counts it as made."""
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer import gmsh_prep as PREP
    from meshpipeline.engineer import surface_cross as CROSS
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        GF.load(gmsh, stl)
        assert PREP.from_triangles(gmsh) and PREP.can_mesh_again(gmsh)
        # its faces are meshed at the volume's own factor (coarser ones gave three times the poor elements)
        whole, volume = _landing(gmsh)
        assert whole < 1 and volume == 1
        raw = gmsh.model.mesh.getNodes(2, -1, True)[1].copy()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
        PREP.surface_once(gmsh)
        ents = gmsh.model.getEntities()

        def face(t):
            return np.sort(gmsh.model.mesh.getNodes(2, t, True)[1].reshape(-1, 3), axis=0)

        def all_of():
            return {t: face(t) for _d, t in gmsh.model.getEntities(2)}

        made = all_of()
        assert sum(map(len, made.values())) * 3 != len(raw)            # its real surface, not the triangles read
        SPOT.keep(gmsh, tmp_path)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
        CROSS.again(gmsh, None)
        assert sum(map(len, all_of().values())) < sum(map(len, made.values())) and gmsh.model.getEntities() == ents
        gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
        assert SPOT.restore(gmsh, tmp_path)
        PREP.generate_volumes(gmsh)
        now = all_of()
        assert all(np.array_equal(made[t], now[t]) for t in made)
        assert gmsh.model.mesh.getElementsByType(4)[0].size and gmsh.model.getEntities() == ents
        assert SPOT.restore(gmsh, tmp_path)
        big = max(made, key=lambda t: len(made[t]))
        SPOT.fix(gmsh, {"how": "remesh", "faces": [f"F{big}"], "mesher": "meshadapt"}, cores=1)
        now = all_of()
        assert all(np.allclose(made[t], now[t]) for t in made if t != big) and len(now[big]) > 3
        assert CROSS.find(gmsh)["count"] == 0 and gmsh.model.getEntities() == ents
        PREP.generate_volumes(gmsh)
        assert gmsh.model.mesh.getElementsByType(4)[0].size
        with pytest.raises(RuntimeError, match="read from triangles"):
            SPOT.fix(gmsh, {"how": "script", "faces": [f"F{big}"], "code": "pass"}, cores=1)
    finally:
        gmsh.finalize()


def test_a_fix_the_mesher_dies_in_leaves_the_good_surface_where_it_was(stopped, monkeypatch):
    """22 Dec: a face asked far too fine hung the mesher, and the next fix began from an empty surface."""
    route, run, _r = stopped
    from meshpipeline.engineer.routes import gmsh_fea as ROUTE

    def dies(self, run_dir, build_id, controls, **_how):
        out = run_dir / "builds" / build_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "job.json").write_text(json.dumps({"controls": controls}), encoding="utf-8")
        (out / "build.log").write_text("Info    : Meshing surface 3 (Plane, Frontal-Delaunay)\n", encoding="utf-8")
        return ROUTE.BuildResult(build_id=build_id, ok=False, seconds=1.0, engine="gmsh", applied=[], notes=[],
                                 error="exit -11")

    monkeypatch.setattr(GmshFea, "_build_once", dies)
    route.build(run, "d2", [*SIZE, {"id": "C3", "op": "fix_spot", "base": "b1", "how": "remesh", "faces": ["F3"],
                                    "size_mm": 1e-6}])
    at = SPOT.read(run / "builds" / "d2")
    assert at["kind"] == "fix" and "F3" in at["faces"] and "as it was in b1" in at["why"]


@pytest.fixture
def g():
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _where(gmsh, kind, of=None):
    return [t for _d, t in (gmsh.model.getBoundary([(3, of)], oriented=False) if of else gmsh.model.getEntities(2))
            if gmsh.model.getType(2, t) == kind]


@pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")
def test_a_script_may_mesh_a_tiny_hole_as_coarsely_as_the_edge_round_it(g):
    """Four edges round a blind hole: its bottom is a square then, 36% less than the CAD's circle."""
    occ = g.model.occ
    occ.cut([(3, occ.addBox(0, 0, 0, 20, 20, 10))], [(3, occ.addCylinder(10, 10, 7, 0, 0, 5, 1))])
    occ.synchronize()
    g.option.setNumber("Mesh.MeshSizeMin", 1.6)
    g.option.setNumber("Mesh.MeshSizeMax", 1.6)
    for _d, c in g.model.getEntities(1):
        if g.model.getType(1, c) == "Circle":
            g.model.mesh.setTransfiniteCurve(c, 5)
    g.model.mesh.generate(2)
    wall = _where(g, "Cylinder")[0]
    bottom = next(t for t in _where(g, "Plane") if abs(occ.getMass(2, t) - np.pi) < 1e-6)
    assert [len(g.model.mesh.getElements(1, c)[1][0]) for c in SPOT.curves_of(g, [bottom])] == [4]
    said = SPOT.fix(g, {"how": "script", "faces": [f"F{wall}", f"F{bottom}"], "code": "gmsh.model.mesh.generate(2)"},
                    cores=1)
    assert "the edges round it up to 0.29" in said, said
    _fills(g)


def _fills(g):
    from meshpipeline.engineer import gmsh_prep as PREP
    PREP.generate_volumes(g)
    assert g.model.mesh.getElementsByType(4)[0].size


def test_a_scripts_mesh_must_leave_the_part_closed(g):
    occ, mesh = g.model.occ, g.model.mesh
    # half a round bar, its straight edges one segment long
    occ.intersect([(3, occ.addCylinder(0, 0, 0, 0, 0, 10, 5))], [(3, occ.addBox(-6, 0, -1, 12, 6, 12))])
    occ.synchronize()
    f = _where(g, "Cylinder")[0]
    for _d, c in g.model.getEntities(1):
        mesh.setTransfiniteCurve(c, 2 if g.model.getType(1, c) == "Line" else 7)
    mesh.generate(2)
    assert all(SPOT.covers(g, [t]) for _d, t in g.model.getEntities(2))        # (gmsh's own meshes pass)
    els, nodes = (mesh.getElements(2, f)[i][0] for i in (1, 2))
    top = int(mesh.getMaxElementTag()) + 1
    mesh.addElementsByType(f, 2, [top], nodes[:3])
    with pytest.raises(RuntimeError, match="more than once"):
        SPOT.covers(g, [f])
    mesh.removeElements(2, f, [top, int(els[0])])
    with pytest.raises(RuntimeError, match="open: .* on one side only"):
        SPOT.covers(g, [f])
    # closed, but flat across the bar instead of round it: taken, with how far off it stands, for Opus to judge
    mesh.removeElements(2, f, els[1:])
    ends = []
    for _d, c in g.model.getBoundary([(2, f)], oriented=False):
        if g.model.getType(1, c) != "Line":
            n, x, _p = mesh.getNodes(1, c, True)
            ends.append(n[np.argsort(np.reshape(x, (-1, 3))[:, 0])])
    a, b = sorted(ends, key=lambda n: mesh.getNode(int(n[0]))[0][2])
    flat = [[a[0], a[-1], b[-1]], [a[0], b[-1], b[0]]]
    flat += [[a[0], a[i], a[i + 1]] for i in range(1, len(a) - 1)] + [[b[0], b[i + 1], b[i]] for i in range(1, len(b) - 1)]
    mesh.addElementsByType(f, 2, [], np.array(flat).ravel())
    said = SPOT.covers(g, [f])
    assert "the edges round it up to 0.17 mm" in said and "face away from it" in said, said
    assert float(said.split("stands up to ")[1].split()[0]) > 3


def test_a_face_meshed_finer_grows_at_the_builds_own_rate_and_lands_at_its_size(g):
    from meshpipeline.engineer import gmsh_sizes as SIZES
    from meshpipeline.engineer import surface_cross as CROSS
    g.model.occ.addBox(0, 0, 0, 60, 60, 6)
    g.model.occ.synchronize()
    g.option.setNumber("Mesh.MeshSizeMax", 6)
    g.option.setNumber("Mesh.MeshSizeFactor", 0.8)          # (as a count asked for sets it)
    g.model.mesh.generate(2)
    side = next(t for _d, t in g.model.getEntities(2) if g.model.occ.getCenterOfMass(2, t)[0] < 1e-6)
    made = {}
    for rate in (1.1, 1.6):
        SIZES.set_background(g, None)
        g.model.setAttribute(CROSS.GROWTH_ATTRIBUTE, [repr(rate)])
        SPOT.fix(g, {"how": "remesh", "faces": [f"F{side}"], "size_mm": 1.5}, cores=1)
        X, T, own = CROSS.surface(g)
        long = np.linalg.norm(X[T[own == side]] - np.roll(X[T[own == side]], 1, axis=1), axis=2)
        assert np.median(long) == pytest.approx(1.5, rel=0.15)
        made[rate] = len(T)
    assert made[1.1] > 1.5 * made[1.6], made


def test_opus_is_told_when_its_finer_mesh_itself_fails(stopped, monkeypatch):
    """22 Dec: the repair died on a KeyError that only the log said, and Opus saw the same crossing again."""
    import gmsh

    from meshpipeline.engineer import surface_cross as CROSS
    from meshpipeline.engineer.routes import gmsh_fea as ROUTE
    _route_, run, _r = stopped
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        from meshpipeline.engineer import gmsh_facts as GF
        GF.load(gmsh, _route_.cad)
        assert SPOT.restore(gmsh, run / "builds" / "b1")
        n = len(gmsh.model.mesh.getNodes()[0])

        def dies(gmsh, remesh, *_a, **_k):
            gmsh.model.mesh.clear(gmsh.model.getEntities(2)[:1])
            raise KeyError(2357)
        monkeypatch.setattr(CROSS, "mend", dies)
        with pytest.raises(SPOT.Stopped, match="this fix did not work .KeyError: 2357") as got:
            ROUTE._uncross(gmsh, [], None, True)
        assert got.value.kind == "fix" and len(gmsh.model.mesh.getNodes()[0]) == n and not SPOT.empty(gmsh)
        ROUTE._uncross(gmsh, [], None, False)       # (without Opus: the volume mesher judges the surface as it is)
    finally:
        gmsh.finalize()


def test_an_open_surface_is_told_by_its_place_not_as_a_failed_fill(g):
    """22 Dec, a hinge: "HXT 3D mesh failed" with no face named, on a surface gmsh had left open at one hole."""
    occ, mesh = g.model.occ, g.model.mesh
    occ.cut([(3, occ.addBox(0, 0, 0, 20, 20, 10))], [(3, occ.addCylinder(10, 10, -1, 0, 0, 12, 3))])
    occ.addBox(40, 0, 0, 5, 5, 5)
    occ.synchronize()
    g.option.setNumber("Mesh.MeshSizeMax", 3)
    mesh.generate(2)
    parts = [t for _d, t in g.model.getEntities(3)]
    assert SPOT.left_open(g, parts) is None
    assert SPOT.failed(g, RuntimeError("HXT 3D mesh failed")).kind == "volume"
    f = _where(g, "Cylinder")[0]
    mesh.removeElements(2, f, [int(mesh.getElements(2, f)[1][0][0])])
    exc = RuntimeError("HXT 3D mesh failed")
    exc.parts = parts
    got = SPOT.failed(g, exc)
    assert got.kind == "open" and f in got.faces and "HXT 3D mesh failed" in str(got) and got.count == 3, got
    assert got.parts == [p for p in parts if f in SPOT._skin(g, p)] and np.allclose(np.hypot(*(np.array(got.at)[:, :2] - 10).T), 3, atol=0.5)
    with pytest.raises(SPOT.Stopped, match="open at 3 edge"):
        SPOT.filled(g)


def test_a_file_with_no_solid_is_told_before_it_is_meshed_with_where_its_faces_are_open(g):
    """22 Dec, a dome: only faces in the file, and four builds ended in "gmsh made no volume elements"."""
    occ = g.model.occ
    occ.cut([(3, occ.addBox(0, 0, 0, 20, 20, 10))], [(3, occ.addSphere(10, 10, 5, 2)), (3, occ.addCylinder(4, 4, -1, 0, 0, 12, 1))])
    occ.synchronize()
    SPOT.solid(g)                                                                # (a solid: nothing to say)
    v = g.model.getEntities(3)[0][1]
    occ.remove([(3, v)])
    occ.synchronize()
    with pytest.raises(SPOT.Stopped, match="no solid.*the faces do close") as got:      # (seams and poles are not gaps)
        SPOT.solid(g)
    assert got.value.kind == "no_solid" and got.value.faces == []
    top = next(t for _d, t in g.model.getEntities(2) if g.model.getBoundingBox(2, t)[2] > 9)
    rim = {c for _k, c in g.model.getBoundary([(2, top)], oriented=False)}
    beside = {t for _d, t in g.model.getEntities(2) if {c for _k, c in g.model.getBoundary([(2, t)], oriented=False)} & rim} - {top}
    occ.remove([(2, top)])
    occ.synchronize()
    with pytest.raises(SPOT.Stopped, match=f"{len(rim)} of their .* edges belong to one face only") as got:
        SPOT.solid(g)
    assert len(rim) == 5 and set(got.value.faces) == beside and all(abs(p[2] - 10) < 1e-6 for p in got.value.at)


def test_faces_that_only_lie_edge_on_edge_are_told_by_the_edges_really_open(g):
    """An IGES gives every face its own edges: only those no other face runs along are open."""
    occ = g.model.occ
    box = occ.addBox(0, 0, 0, 20, 10, 5)
    occ.synchronize()
    faces = [t for _d, t in g.model.getBoundary([(3, box)], oriented=False)]
    apart = [occ.copy([(2, t)])[0][1] for t in faces]
    occ.remove([(3, box)], recursive=True)
    occ.synchronize()
    assert not g.model.getEntities(3) and len(g.model.getEntities(1)) == 24
    with pytest.raises(SPOT.Stopped, match="the faces do close"):
        SPOT.solid(g)
    # (and when a curve cannot be projected on: an IGES may draw it on its face alone)
    class Flat:
        def __getattr__(self, name):
            return getattr(g.model, name)

        def getClosestPoint(self, *_a):  # noqa: N802 - gmsh's own name
            raise RuntimeError("OpenCASCADE curve is null in projection")
    c = g.model.getEntities(1)[0][1]
    mid = np.reshape(g.model.occ.getCenterOfMass(1, c), (1, 3))
    assert SPOT._off_curve(Flat(), c, mid, {})[0] < 1e-9
    away = mid + [[30.0, 40.0, 50.0]]
    assert SPOT._off_curve(Flat(), c, away, {})[0] == pytest.approx(SPOT._off_curve(g.model, c, away, {})[0])
    lone = {c: np.reshape(g.model.getValue(1, c, np.linspace(*(float(v[0]) for v in g.model.getParametrizationBounds(1, c)), 3)), (-1, 3))
            for _d, c in g.model.getEntities(1)}
    assert SPOT._met(Flat(), lone) == SPOT._met(g.model, lone) == set(lone)
    top = next(t for t in apart if g.model.getBoundingBox(2, t)[2] > 4)
    occ.remove([(2, top)], recursive=True)
    occ.synchronize()
    with pytest.raises(SPOT.Stopped, match="4 of their 20 edges") as got:
        SPOT.solid(g)
    assert len(got.value.faces) == 4 and all(abs(p[2] - 5) < 1e-6 for p in got.value.at)


def test_every_stop_offers_every_way_and_says_as_a_fact_what_cannot_run_there():
    """An open surface is meshed again at its faces; a file with no solid has no part to size; a script always runs."""
    hole = {"kind": "open", "why": "open at 3 edges", "faces": ["F7"], "parts": ["P1", "P2"], "at_mm": [[0, 0, 0]], "surface_kept": True}
    got, every = SPOT.ways(hole), {"size", "again", "apart", "cut_out", "resurface", "script", "repair"}
    assert set(got) == every and "size_mm" in got["size"].needs and set(got["again"].by) == set(SPOT.MESHERS)
    assert [h for h, w in got.items() if w.cannot] == ["cut_out"] and "still missing" in got["cut_out"].cannot
    assert SPOT.ways({**hole, "parts_in_all": 1})["apart"].cannot == "this file is one part"
    none = SPOT.ways({"kind": "no_solid", "why": "70 faces but no solid", "faces": ["F1"], "parts": [], "at_mm": []})
    assert set(none) == every and [h for h, w in none.items() if w.cannot] == ["size", "again", "apart", "cut_out"]
    assert "read_cad_again" in none["repair"].says and none["script"].needs == ("code",)
    stl = SPOT.ways({"kind": "volume", "why": "no elements", "faces": [], "parts": ["P1"], "surface_kept": True, "read_from_triangles": True})
    assert set(stl) == every and not stl["script"].cannot and "discrete surface" in stl["script"].says and "again" in stl


def test_opus_is_offered_a_surface_without_gmshs_faces_and_a_mended_one_only_of_a_surface_made_so():
    from meshpipeline.contracts import fix_spot as FX
    raw = {"kind": "surface", "why": "F7 has no mesh", "faces": ["F7"], "parts": ["P1"], "at_mm": [[0, 0, 0]]}
    ways = SPOT.ways(raw)
    assert ways["cut_out"].cannot and ways["resurface"].by == ("remeshed", "as_drawn", "wrapped")
    ask = {"how": "resurface", "by": "wrapped", "more": {"distance_mm": 2.0}, "why": "its triangles cross everywhere"}
    assert FX.wrong(ask, ways) == "" and FX.wrong({**ask, "by": "mended"}, ways)
    assert SPOT.own(ask, raw) == {"op": "fix_spot", "how": "resurface", "surface": "wrapped", "distance_mm": 2.0}
    with pytest.raises(ValueError, match="distance_mm"):
        SPOT.own({**ask, "more": {"distance_mm": -1}}, raw)
    made = SPOT.ways({**raw, "kind": "volume", "surface_made": "remeshed"})
    assert "mended" in made["resurface"].by and "mended" in made["resurface"].says
    crossing = {**raw, "kind": "crossing"}
    assert SPOT.own({"how": "cut_out", "why": "a sliver"}, crossing) == {"op": "fix_spot", "how": "cut_out"} and "cut_out" in SPOT.ways(crossing)
