# Responsibility: test a fix made where Opus says on a surface gmsh makes: a size in a place, coarser on a named face, finer only at the crossings named, and the stop's places a fix leaves.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engines.bodyfit import wall_spot as WS

AT = {"at_mm": [[0.0, 7.0, 3.0]], "reach_mm": 8.0}


@pytest.fixture
def g():
    """A flat block meshed at 6 mm by a size field, as a build leaves it."""
    import gmsh

    from meshpipeline.engineer import gmsh_sizes as SIZES
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 60, 60, 6)
    gmsh.model.occ.synchronize()
    every = gmsh.model.mesh.field.add("MathEval")
    gmsh.model.mesh.field.setString(every, "F", "6")
    SIZES.set_background(gmsh, every)
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    gmsh.model.mesh.generate(2)
    yield gmsh
    gmsh.finalize()


def _edges(gmsh, of=None):
    """(the middle, the longest edge, the face) of every triangle."""
    from meshpipeline.engineer import surface_cross as CROSS
    X, T, own = CROSS.surface(gmsh)
    on = np.ones(len(T), bool) if of is None else own == of
    P = X[T[on]]
    return P.mean(axis=1), np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2).max(axis=1), own[on]


def test_a_size_in_a_place_is_made_there_and_a_face_it_does_not_reach_is_kept(g):
    was = WS.face_states(g)
    said = SPOT.fix(g, {"how": "remesh", "size_mm": 1.0, **AT}, cores=1)
    mid, long, own = _edges(g)
    near = np.linalg.norm(mid - AT["at_mm"][0], axis=1)
    assert np.median(long[near < 7]) < 1.4 and np.median(long[near > 40]) > 4.5
    now, there = WS.face_states(g), {int(f) for f in own[near < 7]}
    kept = [f for f in now if now[f] == was[f]]
    assert kept and not there & set(kept) and "round 1 place(s), 8 mm" in said
    # what is told is measured in the place, not on the whole of a face it only touches
    assert "coarser than asked" not in said and f"measured: {int((near <= 8).sum()):,} triangles there" in said


def test_a_box_on_a_named_face_leaves_the_face_beside_it_coarse_inside(g):
    top = next(t for _d, t in g.model.getEntities(2) if abs(g.model.occ.getCenterOfMass(2, t)[2] - 6) < 1e-6)
    low = next(t for _d, t in g.model.getEntities(2) if abs(g.model.occ.getCenterOfMass(2, t)[2]) < 1e-6)
    was = WS.face_states(g)
    SPOT.fix(g, {"how": "remesh", "size_mm": 1.2, "faces": [f"F{top}"], "where": [{"box": [20, 20, -1, 40, 40, 7]}]}, cores=1)
    mid, long, _own = _edges(g, top)
    inside = ((mid[:, :2] > 21) & (mid[:, :2] < 39)).all(axis=1)
    assert np.median(long[inside]) < 1.7 and np.median(long[mid[:, 0] < 8]) > 3 and WS.face_states(g)[low] == was[low]


def test_a_named_face_is_made_coarser_too(g):
    top = next(t for _d, t in g.model.getEntities(2) if abs(g.model.occ.getCenterOfMass(2, t)[2] - 6) < 1e-6)
    before = _edges(g, top)[1]
    SPOT.fix(g, {"how": "remesh", "size_mm": 15.0, "faces": [f"F{top}"]}, cores=1)
    now = _edges(g, top)[1]
    assert np.median(before) < 8 and np.median(now) > 11 and len(now) < len(before) / 3


def test_what_the_place_is_for_is_read_from_the_answer_or_refused():
    fill = {"kind": "volume", "parts": ["P1"], "surface_kept": True, "at_mm": [[1, 2, 3]]}
    ways = SPOT.ways(fill)
    assert "size_mm" in FX.wrong({"how": "size", "why": "x", **AT}, ways)
    assert "faces or at_mm or where" in FX.wrong({"how": "size", "why": "x", "size_mm": 1}, ways)
    a = {"how": "size", "why": "x", "size_mm": 1.0, **AT}
    got = SPOT.own(a, fill)
    assert FX.wrong(a, ways) == "" and FX.lost(a, got) == "" and SPOT.problems(got) == [] and "faces" not in got
    # a reach alone goes round the stop's own places, written out for a build that knows no stop
    cross = {"kind": "crossing", "faces": ["F1", "F2"], "at_mm": [[1, 2, 3], [4, 5, 6]]}
    got = SPOT.own({"how": "size", "why": "x", "reach_mm": 2.0}, cross)
    assert got["how"] == "finer" and got["at_mm"] == [[1, 2, 3], [4, 5, 6]] and got["reach_mm"] == 2.0
    # a place alone has the reach the stop gives the place of its own nearest to it, and only a stop that knows none asks for it
    a = {"how": "size", "why": "x", "size_mm": 1, "at_mm": [[1, 2, 2]]}
    with pytest.raises(ValueError, match="knows no reach"):
        SPOT.own(a, cross)
    got = SPOT.own(a, {**cross, "places": [{"at_mm": [4, 5, 6], "radius_mm": 9.0}, {"at_mm": [1, 2, 3], "radius_mm": 0.7}]})
    assert got["reach_mm"] == 0.7 and got["at_mm"] == a["at_mm"] and FX.lost(a, got) == "" and SPOT.problems(got) == []


@pytest.fixture(scope="module")
def two_tubes(tmp_path_factory):
    """Two thin tubes meshed too coarsely for their walls: each crosses itself."""
    import gmsh

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    run = tmp_path_factory.mktemp("tubes")
    f = str(run / "tubes.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        for x in (0, 60):
            # (the inner wall's seam turned: its nodes then never stand opposite the outer ones, so the two always cross)
            inner = occ.addCylinder(x, 0, 0, 0, 0, 20, 9.9)
            occ.rotate([(3, inner)], x, 0, 0, 0, 0, 1, 0.3)
            occ.cut([(3, occ.addCylinder(x, 0, 0, 0, 0, 20, 10))], [(3, inner)])
        occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    route = GmshFea(f, threads=1)
    route.scene(run)
    size = [{"id": "C1", "op": "order", "order": 1}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 6.0},
            {"id": "C9", "op": "auto_refinement", "on": False},
            # (one face at a time: with several, gmsh splits the edges they share and dies; HXT takes the machine's threads)
            {"id": "C8", "op": "volume_mesher", "algorithm": "delaunay"}]
    assert not route.build(run, "b1", size).ok
    return route, run, size, SPOT.read(run / "builds" / "b1")


def _pairs(stop, x):
    return [p for p in stop["pairs"] if abs(p["at_mm"][0] - x) < 15]


@pytest.mark.parametrize("by", ["faces", "place"])
def test_finer_goes_only_to_the_crossings_named(two_tubes, by):
    route, run, size, stop = two_tubes
    left, right = _pairs(stop, 0), _pairs(stop, 60)
    assert left and right
    a = {"faces": left[0]["faces"]} if by == "faces" else {"where": [{"box": [-12, -12, -1, 12, 12, 21]}]}
    fix = {"id": "C3", "base": "b1", **SPOT.own({"how": "size", "why": "x", **a}, stop)}
    assert SPOT.problems(fix) == [] and SPOT.before(fix, run / "builds/b1", run / "scene/scene.npz")[0] == ""
    r = route.build(run, f"b_{by}", [*size, fix])
    now = SPOT.read(run / f"builds/b_{by}")
    # the other tube still crosses at the same faces, and is the next stop
    assert not r.ok and now["kind"] == "crossing" and not _pairs(now, 0)
    assert sorted(p["faces"] for p in _pairs(now, 60)) == sorted(p["faces"] for p in right)


def test_a_fix_that_cannot_change_anything_there_is_refused_before_a_build(two_tubes):
    _route, run, _size, stop = two_tubes
    built, scene = run / "builds/b1", run / "scene/scene.npz"
    ask = {"how": "remesh", "where": [{"box": [-12, -12, -1, 12, 12, 21]}]}
    why, told = SPOT.before({**ask, "size_mm": 40.0}, built, scene)
    assert "only makes finer" in why and 1.0 < told["triangles_there_now_mm"] < 40.0
    why, told = SPOT.before({**ask, "size_mm": 1.0}, built, scene)
    assert why == "" and told["faces"] and "box" in told["reaches"]
    assert "no wall within" in SPOT.before({"how": "remesh", "size_mm": 1.0, "at_mm": [[30, 0, 0]], "reach_mm": 2.0}, built, scene)[0]
    crossing = {f for p in stop["pairs"] for f in p["faces"]}
    with np.load(scene) as z:
        other = next(f"F{int(f)}" for f in np.unique(z["F"]) if f"F{int(f)}" not in crossing)
    assert "does not cross itself on" in SPOT.before({"how": "finer", "faces": [other]}, built, scene)[0]


def test_the_places_a_fix_leaves_are_told_by_region_as_the_next_answer_takes_them(tmp_path):
    X = np.array([[0, 0, 0], [100, 0, 0], [0, 100, 0], [100, 100, 0.0]])
    np.savez(tmp_path / "scene.npz", X=X, T=np.array([[0, 1, 2], [1, 3, 2]]), F=np.array([4, 9]))
    at = [[10, 10, 0], [12, 10, 0], [80, 80, 0], [82, 80, 0], [84, 80, 0], [20, 5, 0]]
    got = FA.left(at, [True, True, False, False, False, False], 3.0, tmp_path / "scene.npz")
    assert got["places_of_the_stop_reached"] == "2 of 6"
    big, small = got["places_left"]["regions"]
    assert (big["places"], big["faces"], big["box"]) == (3, ["F9"], [77, 77, -3, 87, 83, 3]) and small["faces"] == ["F4"]
    # each is a place as `where` takes it, and it takes in all that was left
    a = FA.area({"where": [{"box": r["box"]} for r in (big, small)]})
    assert all(any(all(b[i] <= p[i] <= b[i + 3] for i in range(3)) for b in a.boxes) for p in at[2:])
    assert set(FA.left(at, [True] * 6, 3.0, tmp_path / "scene.npz")) == {"places_of_the_stop_reached"} and FA.left([], [], 3.0, tmp_path / "scene.npz") == {}


def test_what_reaches_into_a_place_is_measured_on_the_triangle_not_its_corners():
    from meshpipeline.cad.nearest_triangle import into
    big = np.array([[[0, 0, 0], [100, 0, 0], [0, 100, 0]], [[0, 0, 50], [100, 0, 50], [0, 100, 50.0]]])
    assert into(big, balls=[[20, 20, 1, 2]]).tolist() == [True, False] and into(big, boxes=[[20, 20, 49, 21, 21, 51]]).tolist() == [False, True]
    assert not into(big, balls=[[60, 60, 0, 5]]).any() and into(np.array([[[0, 0, 0], [10, 0, 0], [10, 0, 0.0]]]), balls=[[5, 1, 0, 1.5]]).all()


def test_a_finer_size_is_told_what_was_measured_where_the_faces_only_touch_and_is_opuss_to_choose(tmp_path):
    """Real part, 22 Dec: seven crossings, two of them of faces that only touch; one asked finer came out worse, was put
    back, and its row said it had been meshed finer."""
    import json
    pairs = [{"faces": ["F1", "F2"], "touch_in_the_cad": True, "parts": ["P9", "P10"], "at_mm": [0, 0, 0], "crossings": 3},
             {"faces": ["F3", "F4"], "touch_in_the_cad": False, "parts": ["P1"], "at_mm": [9, 0, 0], "crossings": 8}]
    (tmp_path / "spot.json").write_text(json.dumps({"kind": "crossing", "pairs": pairs}))
    why, told = SPOT.before({"how": "finer", "faces": ["F1"]}, tmp_path, tmp_path / "none.npz")
    assert why == "" and "F1 and F2 only touch in the CAD" in told["measured_there"] and "P9, P10" in told["measured_there"]
    assert SPOT.before({"how": "finer", "faces": ["F1", "F3"]}, tmp_path, tmp_path / "none.npz")[0] == ""
    assert SPOT.before({"how": "finer"}, tmp_path, tmp_path / "none.npz")[0] == ""
    (tmp_path / "spot.json").write_text(json.dumps({"kind": "crossing", "pairs": pairs[:1]}))
    assert "only touch" in SPOT.before({"how": "finer"}, tmp_path, tmp_path / "none.npz")[1]["measured_there"]
    (tmp_path / "spot.json").write_text(json.dumps({"kind": "crossing", "pairs": [{**pairs[0], "parts": ["P9"]}]}))
    assert "on one part" in (one := SPOT.before({"how": "finer"}, tmp_path, tmp_path / "none.npz")[1]["measured_there"]) and "apart" not in one
    # and a stop where no crossing can be freed says so beside it, and offers it still (Areen, 22 Dec: Opus judges)
    stop = {"kind": "crossing", "faces": ["F1", "F2"], "parts": ["P9"], "surface_kept": True, "at_mm": [[0, 0, 0]], "pairs": pairs}
    assert "size_mm" not in SPOT.ways(stop)["size"].needs
    only = SPOT.ways({**stop, "pairs": pairs[:1]})["size"]
    assert "Measured here: F1 and F2 only touch" in only.says and not only.needs and not only.cannot
    assert "none does now" in SPOT.finer_words({"first": 8, "left": 0, "rounds": 2})
    assert "put back as it was" in SPOT.finer_words({"first": 8, "left": 8, "rounds": 0, "put_back_at": 113})
    assert "finer does not free them" in SPOT.finer_words({"first": 8, "left": 8, "rounds": 2})


def test_the_row_of_a_finer_fix_says_what_it_did(two_tubes):
    route, run, size, stop = two_tubes
    fix = {"id": "C3", "base": "b1", **SPOT.own({"how": "size", "why": "x"}, stop)}
    r = route.build(run, "b_all", [*size, fix])
    row = next(a for a in r.applied if a["id"] == "C3")
    assert r.ok and row["done"] and f"measured: {sum(p['crossings'] for p in stop['pairs'])} triangles crossed there, none does now" in row["note"]
