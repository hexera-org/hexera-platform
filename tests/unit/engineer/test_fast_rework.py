# Responsibility: Verify a local fix on a built FEA mesh costs its area and not the mesh (22 Dec: 29 nodes moved on 4.3
#   million elements took 673 s, a fix that found nothing to change 346 s) and is as sound as a whole build: the
#   elements outside unchanged, the mesh closed, the new surface on the CAD, and every number the same as measured anew.
# Boundaries: a long bar with a block bonded on it, through the real route; the region tools themselves are
#   test_fea_region_tools and test_region_bonded_bodies.
from __future__ import annotations

import dataclasses
import json

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402
from meshpipeline.engines.gmsh import fea_region_tools as RT  # noqa: E402
from meshpipeline.engines.gmsh import local_window as LW  # noqa: E402
from meshpipeline.engines.gmsh.msh_file import MshFile  # noqa: E402

PLAIN = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2},
         {"id": "C2", "op": "size", "where": ["all"], "size_mm": 2.5},
         {"id": "C3", "op": "joints", "how": "bonded", "gap_mm": 0.1}]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    run = tmp_path_factory.mktemp("run")
    step = run / "bar.step"
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("drawn")
    bar = gmsh.model.occ.addBox(0, 0, 0, 160, 12, 8)
    hole = gmsh.model.occ.addCylinder(20, 6, -1, 0, 0, 10, 2.5)
    gmsh.model.occ.cut([(3, bar)], [(3, hole)])
    gmsh.model.occ.addBox(100, 2, 8, 10, 8, 6)
    gmsh.model.occ.synchronize()
    gmsh.write(str(step))
    gmsh.model.remove()
    route = GmshFea(step, threads=1)         # (the same mesh every run)
    route.scene(run)
    r = route.build(run, "b1", PLAIN)
    assert r.ok, r.error
    yield route, run
    gmsh.finalize()


def fix(built, bid, *reworks, base="b1"):
    route, run = built
    r = route.build(run, bid, [*PLAIN, *({"id": f"R{i}", "op": "rework", "base": base, **c}
                                         for i, c in enumerate(reworks))])
    return r, run / "builds" / bid


def rows_of(path):
    m = MshFile.read(path)
    ids, xyz, _ = m.getNodes()
    at = np.full(int(ids.max()) + 1, -1)
    at[ids] = np.arange(len(ids))
    _k, (tags,), (conn,) = m.getElements(3)
    return m, tags, xyz.reshape(-1, 3)[at[conn.reshape(len(tags), -1)]]


FINER = {"tool": "remesh_size", "where": {"point": [22.5, 6, 8], "radius_mm": 2}, "args": {"size_mm": 1.2}}


@pytest.fixture(scope="module")
def finer(built):
    return finer_of(built, "b2")


def finer_of(built, bid):
    """A finer spot, made: gmsh's base mesh differs a little from run to run, and on some of them the tool rightly
    refuses a size (it would leave a worse worst element), so the first size it takes is used."""
    for size in (1.2, 1.4, 1.6, 1.0, 1.8, 2.0):
        r, out = fix(built, bid, {**FINER, "args": {"size_mm": size}})
        assert r.ok, r.error
        if r.applied[0]["done"]:
            return r, out
    pytest.fail(f"no size was taken: {r.applied}")


def test_every_element_outside_the_area_is_the_one_it_was(built, finer):
    r, out = finer
    assert r.ok and r.applied[0]["done"], r.applied
    _m, tags, X = rows_of(out / "mesh.msh")
    _m0, tags0, X0 = rows_of(out.parent / "b1" / "mesh.msh")
    same, i, j = np.intersect1d(tags, tags0, return_indices=True)
    assert np.array_equal(X[i], X0[j])
    gone = np.setdiff1d(np.arange(len(tags0)), j)
    assert 0 < len(gone) < 0.4 * len(tags0) and len(tags) > len(tags0)
    assert np.linalg.norm(X0[gone][:, :4].mean(axis=1) - [22.5, 6, 8], axis=1).max() < 40


def test_the_mesh_is_closed_and_its_new_surface_and_edges_are_on_the_cad(built, finer):
    route, run = built
    _r, out = finer
    w = LW.Whole.of(MshFile.read(out / "mesh.msh"), {})
    assert LW.closed(w) == "" and len(np.unique(w.ids)) == len(w.ids)
    holed = LW.Whole.of(w.msh, {})
    holed.conn = holed.conn[1:]
    assert LW.closed(holed) and LW.closed(holed, w)
    assert LW.closed(holed, holed) == ""            # (a fault the base had is not this change's)
    gmsh.model.add("check")
    GF.load(gmsh, route.cad, scene=run / "scene" / "scene.json")       # (numbered as the build was)
    try:
        for b in w.msh.elements:
            if b.dim not in (1, 2) or not len(b.rows):
                continue
            nodes = np.unique(b.rows[:, 1:3] if b.dim == 1 else b.rows[:, 1:4])
            P = w.xyz[w.row[nodes]]
            Q = np.reshape(gmsh.model.getClosestPoint(b.dim, b.ent, P.ravel().tolist())[0], (-1, 3))
            assert np.linalg.norm(P - Q, axis=1).max() < 1e-3
        # a node on an edge or face stands there (its seam too): a corner exactly, a midside node the tools drew in to
        # keep its element valid no further off than a straight edge on the hole (radius 2.5) would leave it
        corner = np.zeros(len(w.row), bool)
        corner[w.conn[:, :4]] = True
        X = w.xyz[w.row[w.tri]]
        X = X[(np.linalg.norm(X[:, :, :2] - [20, 6], axis=2) < 2.6).all(axis=1)]
        longest = np.linalg.norm(X - np.roll(X, 1, axis=1), axis=2).max()
        straight = 2.5 - np.sqrt(max(2.5 ** 2 - (longest / 2) ** 2, 0.0))
        for b in w.msh.nodes:
            if b.dim in (1, 2) and len(b.tags):
                P = b.xyz[:, :3]
                Q = np.reshape(gmsh.model.getClosestPoint(b.dim, b.ent, P.ravel().tolist())[0], (-1, 3))
                assert (np.linalg.norm(P - Q, axis=1) <= np.where(corner[b.tags], 1e-3, straight)).all()
        for _d, c in gmsh.model.getEntities(1):         # each edge between two faces is still covered end to end
            if len(gmsh.model.getAdjacencies(1, c)[0]) < 2:
                continue
            line = next(b for b in w.msh.elements if (b.dim, b.ent) == (1, c))
            X = w.xyz[w.row[line.rows[:, 1:3]]]
            assert np.linalg.norm(X[:, 0] - X[:, 1], axis=1).sum() == pytest.approx(
                gmsh.model.occ.getMass(1, c), rel=0.02)
    finally:
        gmsh.model.remove()


def test_its_numbers_are_those_of_measuring_the_whole_mesh_anew(finer):
    _r, out = finer
    gmsh.model.add("again")
    try:
        gmsh.merge(str(out / "mesh.msh"))
        fresh, _arrays = GF.mesh_facts(gmsh)
    finally:
        gmsh.model.remove()
    kept = json.loads((out / "mesh_facts.json").read_text(encoding="utf-8"))
    assert {k: kept[k] for k in fresh} == json.loads(json.dumps(fresh))
    assert kept["joints"] == json.loads((out.parent / "b1" / "mesh_facts.json").read_text())["joints"]


def test_a_fix_at_a_joint_reads_the_joints_again(built):
    from meshpipeline.engineer.routes import gmsh_fea as R

    folder = built[1] / "builds" / "b1"
    pair = json.loads((folder / "mesh_facts.json").read_text())["joints"]["pairs"][0]
    face = int(pair["touch_faces"][0][1:])
    assert R._joints_kept(folder, {face}) is None and R._joints_kept(folder, {face + 1000})


def test_a_fix_that_changes_nothing_is_its_base_and_never_reads_the_cad(built):
    r, out = fix(built, "b3", {"tool": "n_through_wall", "where": {"point": [60, 6, 8], "radius_mm": 5},
                               "args": {"n": 1}})
    assert r.ok and not r.applied[0]["done"] and "nothing changed" in r.applied[0]["note"]
    assert (out / "mesh.msh").samefile(out.parent / "b1" / "mesh.msh")
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert res["same_as"] == "b1" and "wrote the mesh" not in res["rework_seconds"]
    assert "Shapes" not in (out / "build.log").read_text()


def test_a_build_made_again_never_writes_into_the_base_it_was_linked_to(built):
    _r, out = fix(built, "b5", {"tool": "n_through_wall", "where": {"point": [60, 6, 8], "radius_mm": 5}, "args": {"n": 1}})
    base = out.parent / "b1"
    was = {n: (base / n).read_bytes() for n in ("mesh.msh", "elements.npz", "mesh_facts.npz", "mesh_facts.json")}
    finer_of(built, "b5")
    assert {n: (base / n).read_bytes() for n in was} == was


def test_every_patched_file_opens_in_gmsh_with_no_node_missing(built):
    """22 Dec: triangles, edge lines and corner points still named midside and seam nodes the change had taken out, and
    gmsh could not open the file. Two areas at once, on the round face (its seam and its rims) and on edges."""
    base = "b1"
    for i, (tool, at, args) in enumerate([("remesh_size", [17.5, 6, 0], {"size_mm": 1.5}), ("move_nodes", [22.5, 6, 8], {}),
                                          ("remesh_size", [0, 0, 0], {"size_mm": 1.5}), ("move_nodes", [100, 2, 8], {}),
                                          ("improve_quality", [110, 10, 14], {}), ("improve_quality", [22.5, 6, 0], {})]):
        r, out = fix(built, f"c{i}", {"tool": tool, "where": {"point": at, "radius_mm": 4}, "args": args},
                     {"tool": "move_nodes", "where": {"point": [160, 12, 8 * (i % 2)], "radius_mm": 6}}, base=base)
        assert r.ok, r.error
        if any(a["done"] for a in r.applied if a["id"] and a["op"] == "rework"):
            base = f"c{i}"
            assert "gmsh opened the file" in json.loads((out / "result.json").read_text())["rework_seconds"]
        w = LW.Whole.of(MshFile.read(out / "mesh.msh"), {})
        assert LW.unnamed(w) == "" and LW.closed(w) == ""
        gmsh.model.add("opens")
        try:
            gmsh.merge(str(out / "mesh.msh"))
        finally:
            gmsh.model.remove()
    assert base != "b1"


def test_a_file_gmsh_cannot_open_is_refused_with_the_reason(built):
    from meshpipeline.engineer.routes import gmsh_fea as R

    _route, run = built
    whole = LW.Whole.of(MshFile.read(run / "builds" / "b1" / "mesh.msh"), {})
    line = next(i for i, b in enumerate(whole.msh.elements) if b.dim == 1)
    b = whole.msh.elements[line]
    rows = np.array(b.rows)
    rows[0, 1] = 10 ** 6
    whole.msh.elements[line] = dataclasses.replace(b, rows=rows)
    assert "edge lines name nodes that are gone" in LW.unnamed(whole)
    bad = run / "bad.msh"
    whole.msh.write(bad)
    assert "nknown node" in R._opened(gmsh, bad, len(whole.tags))()


def test_the_first_meshs_commands_are_still_answered_for_after_a_fix_at_a_place(built, finer):
    """22 Dec: what the first mesh missed of the card was gone from the list once one place of it had been changed."""
    _route, run = built
    first = {r["id"]: r for r in json.loads((run / "builds" / "b1" / "result.json").read_text(encoding="utf-8"))["applied"]}
    now = {r["id"]: r for r in finer[0].applied if r.get("op") != "rework"}
    assert set(now) == set(first) >= {"C1", "C2", "C3"}
    # (the size is measured again on the mesh as it is now, and said once)
    assert now["C2"]["note"].count("measured") == first["C2"]["note"].count("measured") and now["C2"]["done"] == first["C2"]["done"]
    r, _out = fix(built, "same", {"tool": "n_through_wall", "where": {"point": [60, 6, 8], "radius_mm": 5}, "args": {"n": 1}})
    same = {x["id"]: x for x in r.applied if x.get("op") != "rework"}
    assert set(same) == set(first) and same["C2"]["note"] == first["C2"]["note"]


def test_a_fix_already_in_the_base_is_said_to_be_there(built, finer):
    moved = {"tool": "move_nodes", "where": {"point": [140, 6, 4], "radius_mm": 5}}
    route, run = built
    made = json.loads((finer[1] / "job.json").read_text(encoding="utf-8"))["controls"][-1]
    r = route.build(run, "b4", [*PLAIN, {**made, "id": "R1"},
                                {"id": "R2", "op": "rework", "base": "b2", **moved}])
    assert r.ok, r.error
    first = next(a for a in r.applied if a["id"] == "R1")
    assert first["done"] and "kept in b2" in first["note"]


def test_the_tools_on_a_cut_say_what_they_say_on_the_whole_mesh(built, monkeypatch):
    folder = built[1] / "builds" / "b1"
    msh = MshFile.read(folder / "mesh.msh")
    w = LW.Whole.of(msh, GF.each_of(folder, msh))
    ask = {"n": 2, "growth": 1.3}
    rows, _ = w.area({"point": [60, 6, 8], "radius_mm": 6})
    whole = LW._cut(w, rows, 1e4)
    assert whole[2] is None
    _w, a = LW.rework(w, None, "n_through_wall", rows, ask, GF.tet_measures)
    b = RT.apply_tool(whole[0], None, "n_through_wall", {**ask, "region": RT.Region(frozenset(rows.tolist()))})
    assert a.note.split(";")[0] == b.note.split(";")[0] and a.measured["cut"] < len(w.tags)
    # a cut too narrow for the wall is never read as the wall's end, and holds all the surface on the area's corners
    # (22 Dec: 0.4 of an edge wide it missed some of it, and the count came from 59 lines in place of 60)
    for narrow in (0.4, 1e-6):
        monkeypatch.setattr(LW, "REACH", narrow)
        _w, c = LW.rework(w, None, "n_through_wall", rows, ask, GF.tet_measures)
        assert c.note.split(";")[0] == b.note.split(";")[0] and c.measured["layers"] == b.measured["layers"]


def test_a_line_that_leaves_the_cut_is_followed_through_the_rest_of_the_mesh(built):
    """22 Dec: one line running the long way through a heat sink widened the cut until it was the whole mesh of 2
    million elements, and every step after that cost the whole mesh."""
    folder = built[1] / "builds" / "b1"
    msh = MshFile.read(folder / "mesh.msh")
    w = LW.Whole.of(msh, GF.each_of(folder, msh))
    rows, _ = w.area({"point": [160, 6, 4], "radius_mm": 2})                 # the bar's end: 137 mm to the hole
    mesh, mine, rim = LW._cut(w, rows, 10.0)
    area = RT.Region(frozenset(np.searchsorted(mine, rows).tolist()))
    with RT.inside(rim):
        got = RT.wall_layers(mesh, area)
        # the elements a size would be set on must be in the cut: there it is made wider
        with pytest.raises(RT.PastTheRim):
            RT.wall_layers(mesh, area, under=1e9)
    whole = RT.wall_layers(LW._cut(w, rows, 1e4)[0], RT.Region(frozenset(rows.tolist())))
    assert len(mine) < 0.2 * len(w.tags) and got["wall_m"] > 0.1
    assert got == pytest.approx(whole, rel=1e-6)


def test_a_change_past_the_cut_is_refused(built):
    folder = built[1] / "builds" / "b1"
    msh = MshFile.read(folder / "mesh.msh")
    w = LW.Whole.of(msh, GF.each_of(folder, msh))
    rows, _ = w.area({"point": [60, 6, 8], "radius_mm": 4})
    mesh, _mine, rim = LW._cut(w, rows, 10.0)
    bad = dataclasses.replace(mesh, xyz=mesh.xyz.copy())
    bad.xyz[np.searchsorted(mesh.node_ids, rim.nodes[0])] += 1e-4
    got = RT.ToolResult(True, bad)
    got.base = mesh
    with pytest.raises(ValueError, match="outside the area"):
        LW.put_back(w, got, None, GF.tet_measures)
