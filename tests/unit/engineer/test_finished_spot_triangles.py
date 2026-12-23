# Responsibility: Verify a bad spot on a finished mesh of a TRIANGLE FILE is fixed there as on a CAD part (the pipeline's step
#   9): new surface nodes lie on the file's own triangles, whether gmsh could split the file into faces or not.
# Boundaries: a bar with a hole written as STL, through the real route; the tools themselves are test_fast_rework's and
#   test_finished_spot's.
from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("vtkmodules")

from meshpipeline.cad.nearest_triangle import Ready, nearest  # noqa: E402
from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402
from meshpipeline.engines.gmsh import fea_region_tools as RT  # noqa: E402
from meshpipeline.engines.gmsh import file_triangles as FT  # noqa: E402
from meshpipeline.engines.gmsh import local_window as LW  # noqa: E402
from meshpipeline.engines.gmsh.msh_file import MshFile  # noqa: E402

PLAIN = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2},
         {"id": "C2", "op": "size", "where": ["all"], "size_mm": 2.5}]
#: on the hole's round wall
AT = {"point": [20, 8.5, 4], "radius_mm": 3}


@pytest.fixture(scope="module", params=["split into faces", "one face"])
def built(request, tmp_path_factory):
    run = tmp_path_factory.mktemp("run")
    stl = run / "bar.stl"
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("drawn")
    bar = gmsh.model.occ.addBox(0, 0, 0, 60, 12, 8)
    gmsh.model.occ.cut([(3, bar)], [(3, gmsh.model.occ.addCylinder(20, 6, -1, 0, 0, 10, 2.5))])
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)
    gmsh.model.mesh.generate(2)
    gmsh.option.setNumber("Mesh.Binary", 1)
    gmsh.write(str(stl))
    gmsh.model.remove()
    if request.param == "one face":         # (what a split that failed leaves beside the file: every reader takes it)
        stl.with_name(stl.name + GF.SPLIT_NOTE).write_text(json.dumps(
            {"sha256": hashlib.sha256(stl.read_bytes()).hexdigest(), "why": "gmsh did not split it"}))
    route = GmshFea(stl, threads=1)
    route.scene(run)
    r = route.build(run, "b1", PLAIN)
    assert r.ok, r.error
    yield route, run, GF.surface_triangles(stl)
    gmsh.finalize()


def whole_of(folder):
    msh = MshFile.read(folder / "mesh.msh")
    return LW.Whole.of(msh, GF.each_of(folder, msh))


def skin(whole):
    """The mesh's own surface: the corner nodes of its triangles, mm."""
    rows = np.concatenate([b.rows[:, 1:4] for b in whole.msh.elements if b.dim == 2])
    return whole.xyz[whole.row[rows]]


def rim_off(whole, tris):
    """How far the hole's upper rim, as the file draws it, is from the mesh's surface, mm."""
    a = np.linspace(0, 2 * np.pi, 96, endpoint=False)
    rim = Ready(tris).near(np.column_stack([20 + 2.5 * np.cos(a), 6 + 2.5 * np.sin(a), np.full(96, 8.0)]))[2]
    return float(nearest(rim, skin(whole))[0].max())


def test_a_place_on_a_triangle_file_is_the_nearest_one_on_its_own_triangles(built):
    _route, run, tris = built
    part = FT.of_scene(run / "scene" / "scene.json")
    facts = np.load(run / "builds" / "b1" / "mesh_facts.npz")
    assert part.faces >= set(np.unique(facts["MF"]).tolist())
    for f in sorted(part.faces):
        at = facts["MX"][facts["MT"][facts["MF"] == f]].mean(axis=1) + [0.01, -0.02, 0.03]
        put = part.project(f, at * 1e-3) * 1e3
        assert nearest(put, tris)[0].max() < 1e-9
        assert np.linalg.norm(put - at, axis=1).max() < 1.0          # (gmsh's own answer was 60 mm away on the one face)
    away = np.array([[1.0, 2.0, 3.0]])
    assert np.array_equal(part.project(max(part.faces) + 1, away), away)       # a face the file has not: left where it is


def test_the_curves_are_the_ones_gmsh_numbers_and_their_places_lie_on_the_files_edges(built):
    route, run, _tris = built
    part = FT.of_scene(run / "scene" / "scene.json")
    edges = json.loads((run / "scene" / "scene.json").read_text())["edges"]
    if len(part.faces) == 1:
        assert part.curve_between(1, 1, np.zeros(3)) is None
        return
    cad = RT.Cad(route.cad, load=lambda: GF.load(gmsh, route.cad, 1.0, None))
    try:
        seen = 0
        for e in edges:
            fs = [int(f[1:]) for f in e["faces"]]
            if len(fs) != 2:
                continue
            p = np.array(e["middle_mm"]) * 1e-3
            c = part.curve_between(*fs, p)
            assert c == cad.curve_between(*fs, p)
            q, was = part.project_curve(c, p[None])[0], cad.project_curve(c, p[None])[0]
            assert np.linalg.norm(q - was) < 1e-6
            seen += 1
        assert seen > 10
    finally:
        cad.close()


def test_a_size_at_a_spot_of_a_finished_mesh_is_made_on_the_files_own_surface(built):
    route, run, tris = built
    fix = {"id": "C3", "op": "rework", "base": "b1", "tool": "remesh_size", "where": AT, "args": {"size_mm": 1.0}}
    r = route.build(run, "b2", [*PLAIN, fix])
    row = next(x for x in r.applied if x.get("id") == "C3")
    assert r.ok and row["done"], (r.error, row)
    was, now = whole_of(run / "builds" / "b1"), whole_of(run / "builds" / "b2")
    assert LW.closed(now) == "" and LW.unnamed(now) == ""
    kept = np.isin(now.tags, was.tags)
    assert 0 < (~kept).sum() and kept.sum() > 0.4 * len(was.tags)
    S = skin(now)
    assert nearest(S.reshape(-1, 3), tris)[0].max() < 1e-6                     # every corner node of the skin is on the file
    assert rim_off(now, tris) <= rim_off(was, tris) + 1e-6


def test_better_shapes_at_the_rim_leave_the_files_sharp_edge_where_it_is(built):
    route, run, tris = built
    fix = {"id": "C3", "op": "rework", "base": "b1", "tool": "improve_quality", "where": {"point": [20, 8.5, 8], "radius_mm": 3}}
    r = route.build(run, "b3", [*PLAIN, fix])
    assert r.ok, r.error
    was, now = whole_of(run / "builds" / "b1"), whole_of(run / "builds" / "b3")
    assert LW.closed(now) == "" and LW.unnamed(now) == ""
    assert rim_off(now, tris) <= rim_off(was, tris) + 1e-6


def test_a_file_of_one_face_is_told_by_its_flat_pieces_and_the_folds_between_them():
    # a box whose top is two triangles: twelve triangles, six flat pieces, twelve folds
    X = np.array([[x, y, z] for z in (0, 3) for y in (0, 2) for x in (0, 1)], float)
    T = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
                  [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]])
    part, face = FT.FileTriangles(X, T, np.ones(12, int)), np.ones(12, int)
    got = part.pieces(X * 1e-3, T, face)
    assert np.array_equal(got[::2], got[1::2]) and len(set(got.tolist())) == 6 and min(got) > 1
    bottom, front = got[0], got[4]
    fold = part.curve_between(bottom, front, np.zeros(3))
    assert np.allclose(part.project_curve(fold, [[0.4e-3, 1e-3, 1e-3]]), [[0.4e-3, 0, 0]])
    assert part.curve_between(bottom, got[2], np.zeros(3)) is None                  # bottom and top meet nowhere
    assert np.allclose(part.project(bottom, [[0.4e-3, 1e-3, 1e-3]]), [[0.4e-3, 1e-3, 0]])
    # a skin that is not the file's own triangles is told by its faces, as any CAD's
    assert np.array_equal(part.pieces(X * 1.1e-3, T, face), face)
