# Responsibility: Prove faces meshed as one are made after every other face, group by group, on one thread, and that a group gmsh dies on
#                 or cannot make stops the build with its own faces named.
# Boundaries: gmsh on a small plate, in this process where nothing dies and in a build's own program where it does.
from __future__ import annotations

import json
import os
from collections import Counter

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
from meshpipeline.engineer import spot as SPOT  # noqa: E402
from meshpipeline.engineer.routes import gmsh_fea as G  # noqa: E402
from meshpipeline.engines.gmsh import as_one, flat_face, gmsh_log  # noqa: E402


def _plate(lines=(23,)) -> None:
    """A plate whose top is cut into faces by lines along it."""
    occ = gmsh.model.occ
    occ.fragment([(3, occ.addBox(0, 0, 0, 200, 100, 40))], [(2, occ.addRectangle(0, 0, 40, 200, y)) for y in lines])
    occ.synchronize()


def _top() -> list[int]:
    """The faces of the top, along the plate's width."""
    box = {t: gmsh.model.getBoundingBox(2, t) for _d, t in gmsh.model.getEntities(2)}
    return sorted((t for t, b in box.items() if b[2] > 39.9), key=lambda t: box[t][1])


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.MeshSizeMax", 20)
    yield gmsh
    gmsh.finalize()


def _open_edges() -> int:
    """How many edges of the surface's triangles are not between exactly two of them."""
    t = gmsh.model.mesh.getElementsByType(2)[1].astype(np.int64).reshape(-1, 3)
    return sum(n != 2 for n in Counter(tuple(sorted(e)) for row in t.tolist() for e in (row[:2], row[1:], row[::2])).values())


def _watched(monkeypatch, also=lambda n, seen: None) -> list[tuple[set[int], int]]:
    """Every surface step from here on: the part's faces gmsh was given to make, and on how many threads."""
    steps, was = [], gmsh.model.mesh.generate

    def generate(dim):
        faces = as_one.empty(gmsh) if gmsh.option.getNumber("Mesh.MeshOnlyEmpty") else [t for _d, t in gmsh.model.getEntities(2)]
        only = gmsh.option.getNumber("Mesh.MeshOnlyVisible")
        seen = {f for f in faces if f not in as_one.added(gmsh).values() and (not only or gmsh.model.getVisibility(2, f))}
        steps.append((seen, int(gmsh.option.getNumber("Mesh.MaxNumThreads2D") or gmsh.option.getNumber("General.NumThreads"))))
        was(dim)
        also(len(steps), seen)
    monkeypatch.setattr(gmsh.model.mesh, "generate", generate)
    return steps


def test_a_group_is_made_after_the_other_faces_and_on_one_thread(model, monkeypatch):
    _plate((23, 40, 60))
    a, b, c, d = _top()
    faces = {t for _d, t in gmsh.model.getEntities(2)}
    gmsh.option.setNumber("General.NumThreads", 4)
    options = ("Mesh.MeshOnlyVisible", "Mesh.MeshOnlyEmpty", "Mesh.MaxNumThreads2D", "Mesh.Renumber")
    was = [gmsh.option.getNumber(o) for o in options]
    as_one.join(gmsh, [a, b])
    as_one.join(gmsh, [c, d])
    steps = _watched(monkeypatch)
    flat_face.generate(gmsh, None)
    assert steps == [(faces - {a, b, c, d}, 4), ({a, b}, 1), ({c, d}, 1)]
    assert [gmsh.option.getNumber(o) for o in options] == was and all(gmsh.model.getVisibility(*e) for e in gmsh.model.getEntities())
    assert not as_one.empty(gmsh) and _open_edges() == 0
    # (made again from nothing, as an element count asks for: one surface, not a second one on the first)
    flat_face.generate(gmsh, None)
    assert not as_one.empty(gmsh) and _open_edges() == 0


def test_faces_joined_twice_are_one_group(model):
    _plate((23, 40, 60))
    a, b, c, d = _top()
    assert as_one.join(gmsh, [a, b]) == sorted((a, b)) and as_one.join(gmsh, [c, d]) == sorted((c, d))
    assert as_one.join(gmsh, [b, c]) == sorted((a, b, c, d)) and as_one.groups(gmsh) == [sorted((a, b, c, d))]
    flat_face.generate(gmsh, None)
    assert not as_one.empty(gmsh) and _open_edges() == 0


def test_only_the_group_with_a_face_to_make_is_made_again(model, monkeypatch):
    _plate((23, 40, 60))
    a, b, c, d = _top()
    as_one.join(gmsh, [a, b])
    as_one.join(gmsh, [c, d])
    flat_face.generate(gmsh, None)
    gmsh.model.mesh.clear([(2, a)])
    gmsh.option.setNumber("Mesh.MeshOnlyEmpty", 1)
    steps = _watched(monkeypatch)
    flat_face.generate(gmsh, None, curves=False)
    assert [s for s, _n in steps] == [set(), {a, b}] and not as_one.empty(gmsh) and _open_edges() == 0


def test_a_group_whose_triangles_went_with_a_face_beside_it_is_made_again(model, monkeypatch):
    _plate((23, 40, 60))
    a, b, c, d = _top()
    as_one.join(gmsh, [a, b])
    as_one.join(gmsh, [c, d])

    def emptied(n, seen):       # (as gmsh does to every face on an edge it cuts finer)
        if seen == {c, d}:
            gmsh.model.mesh.clear([(2, b)])
    steps = _watched(monkeypatch, emptied)
    flat_face.generate(gmsh, None)
    assert [s for s, _n in steps[1:]] == [{a, b}, {c, d}, {a, b}] and not as_one.empty(gmsh) and _open_edges() == 0


def test_a_group_gmsh_cannot_make_is_named_and_the_others_are_made(model, monkeypatch):
    _plate((23, 40, 60))
    a, b, c, d = _top()
    as_one.join(gmsh, [a, b])
    as_one.join(gmsh, [c, d])

    def refused(_n, seen):
        if seen == {a, b}:
            raise RuntimeError("Wrong topology of triangulation for surface 100007")
    _watched(monkeypatch, refused)
    with pytest.raises(RuntimeError) as stopped:
        flat_face.generate(gmsh, None)
    stop = SPOT.failed(gmsh, stopped.value)
    assert stop.faces == sorted((a, b)) and stop.kind == "surface" and not stop.unnamed
    assert f"F{a}, F{b} could not be meshed as one" in str(stop) and not set(as_one.empty(gmsh)) & {c, d}


def test_a_group_that_fails_before_it_has_a_surface_of_its_own_leaves_the_rest_of_the_mesh(model):
    """(23 Dec: gmsh was given an empty list to clear, and cleared the edges and faces of the whole part.)"""
    _plate((23, 40))
    a, b, c = _top()
    gmsh.model.mesh.generate(2)
    front = next(t for _d, t in gmsh.model.getEntities(1) if np.allclose(gmsh.model.occ.getCenterOfMass(1, t), (100, 0, 40)))
    gmsh.model.mesh.clear([(2, a), (2, b)])
    gmsh.model.mesh.removeElements(1, front)
    as_one.join(gmsh, [a, b])
    gmsh.option.setNumber("General.AbortOnError", 2)
    failed = as_one._made(gmsh, [[a, b]])
    assert [g for g, _why in failed] == [[a, b]] and not as_one.added(gmsh)
    assert set(as_one.empty(gmsh)) == {a, b}
    assert all(len(gmsh.model.mesh.getElements(1, t)[1]) for _d, t in gmsh.model.getEntities(1) if t != front)


def test_a_log_that_ends_in_a_group_names_its_faces(tmp_path):
    log = "Meshing 2D...\nMeshing surface 7 (Plane, Frontal-Delaunay)\nDone meshing 2D (Wall 1s, CPU 1s)\n" \
          "meshed as one: F5 F6\nMeshing 2D...\nMeshing surface 5 (Plane, Frontal-Delaunay)\nMeshing surface 100005 (Discrete surface, Frontal-Delaunay)\n"
    (tmp_path / "build.log").write_text(log, encoding="utf-8")
    stop = SPOT.from_log(tmp_path, "gmsh was ended by signal 11", threads=8)
    assert stop.faces == [5, 6] and "while meshing F5, F6 as one" in str(stop)
    assert gmsh_log.as_one(log + "Done meshing 2D (Wall 1s, CPU 1s)\nMeshing 3D...\n") == []
    assert gmsh_log.as_one("Meshing surface 7 (Plane, Frontal-Delaunay)\n") == []


def _built(tmp_path, group, lines=(23,), threads=2, join=None, size=20.0, more=lambda faces: []):
    """(what a build in its own program ends with, the stop it left, the group's faces)."""
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        _plate(lines)
        gmsh.write(str(tmp_path / "plate.step"))
    finally:
        gmsh.finalize()
    route, run = G.GmshFea(str(tmp_path / "plate.step"), threads=threads), tmp_path / "run"
    faces = [f["id"] for f in json.loads(route.scene(run).read_text(encoding="utf-8"))["faces"] if group(f["box_mm"])]
    res = route.build(run, "b1", [{"id": "C1", "op": "size", "where": ["all"], "size_mm": size}, *more(faces),
                                  join or {"id": "C2", "op": "mesh_faces_as_one", "faces": faces}])
    return res, SPOT.read(run / "builds" / "b1"), faces


def test_the_one_mesh_of_a_round_wall_stands_on_it(model, monkeypatch):
    """Points stood 0.2 mm off a wall of 20 mm radius joined at a command, and gmsh looked for those of its curved edges for 9 s."""
    from meshpipeline.engineer import second_order as SECOND
    occ = gmsh.model.occ
    occ.fragment([(3, occ.addCylinder(0, 0, 0, 0, 0, 60, 20))], [(1, occ.addCircle(0, 0, 23, 20)), (1, occ.addCircle(0, 0, 40, 20))])
    occ.synchronize()
    wall = [t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getType(2, t) == "Cylinder"]
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    as_one.join(gmsh, wall)
    flat_face.generate(gmsh, None)
    PREP.one_mesh(gmsh)
    on = [set(gmsh.model.mesh.getNodes(2, f, includeBoundary=False)[0].tolist()) for f in wall]
    ends = gmsh.model.mesh.getElementsByType(2)[1].reshape(-1, 3).tolist()
    assert len(wall) == 3 and any(set(t) & on[0] and set(t) & on[1] or set(t) & on[1] and set(t) & on[2] for t in ends)     # (it runs across)
    said = []
    monkeypatch.setattr(SECOND, "make", lambda g, was=SECOND.make: (said.append(g.option.getNumber("Mesh.SecondOrderLinear")), was(g)))
    assert SECOND.curve(gmsh) == {} and said == [1]                    # (gmsh was not asked where the curved edges go)
    tags, at, _uv = gmsh.model.mesh.getNodes()
    at = dict(zip(tags.tolist(), at.reshape(-1, 3), strict=True))
    for f in wall:
        rows = gmsh.model.mesh.getElementsByType(9, f)[1].reshape(-1, 6)
        X = np.array([[at[n] for n in r] for r in rows.tolist()])
        assert abs(np.linalg.norm(X[:, :, :2], axis=2) - 20).max() < 1e-6
        for i, j, k in ((0, 1, 3), (1, 2, 4), (2, 0, 5)):
            long = np.linalg.norm(X[:, i] - X[:, j], axis=1)
            assert (np.linalg.norm(X[:, k] - 0.5 * (X[:, i] + X[:, j]), axis=1) < 0.1 * long).all()


STRIP = {"id": "C2", "op": "small_features", "merge": True, "size": False}


@pytest.mark.parametrize("lines, threads, join", [((23,), 2, None), ((23, 23.05), 8, STRIP)])
def test_faces_meshed_as_one_are_filled(tmp_path, monkeypatch, lines, threads, join):
    """gmsh left the segments on the line between the two faces, the one mesh ran across them, and HXT stopped there. A strip far
    narrower than the elements is joined to its neighbour, and its short ends to the edges they run on in, by the clean-up."""
    monkeypatch.setattr(G, "machine_cpus", lambda: threads)
    res, _stop, top = _built(tmp_path, lambda box: box[2] > 39.9, lines, threads, join)
    assert len(top) == 1 + len(lines) and res.ok, res.error
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(res.mesh_path)
        tags, at, _uv = gmsh.model.mesh.getNodes()
        on = np.concatenate([np.concatenate(gmsh.model.mesh.getElements(3)[2]), np.concatenate(gmsh.model.mesh.getElements(2)[2])])
        assert not set(tags.tolist()) - set(on.tolist())        # (no point is left that nothing uses)
        # (a triangle that stands in a part read from triangles while it is filled was put into this one's edges, and stayed there)
        assert not (abs(at.reshape(-1, 3) - [0, 1, 0]).max(axis=1) < 0.01).any()
        assert "read_from_triangles" not in (tmp_path / "run" / "builds" / "b1" / "result.json").read_text(encoding="utf-8")
    finally:
        gmsh.finalize()


def _faces(res) -> dict[str, dict]:
    with open(res.facts_path, encoding="utf-8") as fh:
        return json.load(fh)["faces"]


@pytest.mark.parametrize("lines, join", [((23, 63), None), ((23, 23.05), STRIP)])
def test_the_size_of_the_part_holds_on_its_joined_faces(tmp_path, lines, join):
    """gmsh makes the one mesh on a surface of its own, which is on no part: where 10 mm were asked its edges were up to 50 mm long."""
    res, _stop, top = _built(tmp_path, lambda box: box[2] > 39.9, lines, join=join, size=10.0)
    assert res.ok, res.error
    every = _faces(res)
    plain = max((r for f, r in every.items() if f not in top), key=lambda r: r["count"])        # (the bottom, one plain face as large)
    joined = [every[f] for f in top if every[f]["count"]]
    middle, longest = max(joined, key=lambda r: r["count"])["median"], max(r["max"] for r in joined)
    assert abs(middle / plain["median"] - 1) < 0.1 and longest < 1.3 * plain["max"], (joined, plain)
    assert abs(sum(r["count"] for r in joined) / plain["count"] - 1) < 0.15, (joined, plain)
    assert next(a for a in res.applied if a["id"] == "C1")["done"]


def test_a_finer_size_on_one_of_the_joined_faces_holds_there(tmp_path):
    res, _stop, top = _built(tmp_path, lambda box: box[2] > 39.9, (23, 63), size=12.0,
                             more=lambda t: [{"id": "C5", "op": "size", "where": t[:1], "size_mm": 4.0}])
    assert res.ok, res.error
    here, *beside = (_faces(res)[f]["median"] for f in top)
    assert abs(here / 4.0 - 1) < 0.15 and 1.5 * here < max(beside) < 1.15 * 12.0, (here, beside)


@pytest.mark.parametrize("faces, mm", [(slice(0, 1), 8.0), (slice(None), 16.0)])
def test_a_coarser_size_holds_on_the_one_mesh_when_all_its_faces_have_it(tmp_path, faces, mm):
    """One face that may be coarser does not take the size of the faces it is joined to from them."""
    res, _stop, top = _built(tmp_path, lambda box: box[2] > 39.9, (23, 63), size=8.0,
                             more=lambda t: [{"id": "C5", "op": "size", "where": t[faces], "size_mm": 16.0}])
    assert res.ok, res.error
    got = _faces(res)
    assert abs(max((got[f] for f in top), key=lambda r: r["count"])["median"] / mm - 1) < 0.2, [got[f] for f in top]


def test_the_sizes_are_as_they_were_after_the_surface_step(model):
    _plate((23, 40))
    a, b, _c = _top()
    f = gmsh.model.mesh.field
    whole, both, one = f.add("Constant"), f.add("Restrict"), f.add("Constant")
    f.setNumber(whole, "VIn", 9.0)
    f.setNumbers(whole, "VolumesList", [1])
    f.setNumber(both, "InField", whole)
    f.setNumbers(both, "SurfacesList", [a])
    f.setNumber(one, "VIn", 30.0)
    f.setNumber(one, "VOut", 0.0)
    f.setNumbers(one, "SurfacesList", [a])

    def now():
        return [(list(f.getNumbers(x, n)), f.getNumber(x, "IncludeBoundary"), f.getNumber(x, "IncludeEmbedded"))
                for x in (whole, both, one) for n in as_one._LISTS]
    was, there = now(), as_one.ABOVE + min(a, b)
    as_one.join(gmsh, [a, b])
    with as_one.sized(gmsh):
        assert [there in f.getNumbers(x, "SurfacesList") for x in (whole, both, one)] == [True, True, False]
        assert {t for _d, t in gmsh.model.getEntities(2)} <= set(f.getNumbers(whole, "SurfacesList"))
        assert {t for _d, t in gmsh.model.getEntities(1)} <= set(f.getNumbers(whole, "CurvesList"))
    assert now() == was


def test_a_mesher_that_dies_on_a_group_stops_the_build_there(tmp_path, monkeypatch):
    (tmp_path / "sitecustomize.py").write_text(
        "import os, signal, gmsh\n"
        "was = gmsh.model.mesh.generate\n"
        "def generate(dim=3):\n"
        "    one = gmsh.option.getNumber('Mesh.MaxNumThreads2D') == 1\n"
        "    if dim == 2 and one and sum(gmsh.model.getVisibility(*e) for e in gmsh.model.getEntities(2)) == 2:\n"
        "        os.kill(os.getpid(), signal.SIGSEGV)\n"
        "    was(dim)\n"
        "gmsh.model.mesh.generate = generate\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", f"{tmp_path}{os.pathsep}{os.environ.get('PYTHONPATH', '')}")
    res, stop, top = _built(tmp_path, lambda box: box[2] > 39.9)
    assert len(top) == 2 and not res.ok and "as one" in res.error and "signal" in res.error, res.error
    assert sorted(stop["faces"]) == sorted(top) and stop["kind"] == "crash", stop


def test_a_group_gmsh_has_no_mesh_for_stops_the_build_there(tmp_path):
    """The whole skin of a part has no edge to be laid flat from."""
    res, stop, every = _built(tmp_path, lambda _box: True)
    assert len(every) == 7 and not res.ok and "could not be meshed as one" in res.error, res.error
    assert sorted(stop["faces"]) == sorted(every) and stop["kind"] == "surface", stop
