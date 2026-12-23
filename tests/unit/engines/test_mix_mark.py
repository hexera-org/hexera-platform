# Responsibility: one place changed on a finished sheet of several parts, a mix of either kind and a surface file, the rest kept.
"""Through the route Opus uses (engineer/routes/gmsh_fea): the base built, one rework on it, read back from the files delivered."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engines import mix_mark as MIX
from meshpipeline.engines import shell_mark as SM


def _step(path, make):
    import gmsh
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("p")
        make(gmsh.model.occ)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return str(path)


def _as(where, kind, cid="C1", **more):
    return {"id": cid, "op": "mesh_as", "where": where, "as": kind, "why": "the test says so", **more}


SIZE = {"id": "C2", "op": "size", "where": ["all"], "size_mm": 5.0}


def _two(occ):                                  # two walls 1.5 mm apart, nothing between them
    occ.addBox(0, 0, 0, 70, 50, 1.5)
    occ.addBox(0, 0, 3, 70, 50, 1.5)


def _block_on_plate(occ):
    a, b = occ.addBox(0, 0, 0, 80, 60, 2), occ.addBox(25, 10, 2, 40, 40, 30)
    occ.fragment([(3, a)], [(3, b)])


def _boss(occ):
    a, b = occ.addBox(0, 0, 0, 100, 70, 2), occ.addBox(35, 20, 0, 30, 30, 22)
    occ.fuse([(3, a)], [(3, b)])


def _built(tmp_path, make, controls, **rework):
    route, run = GmshFea(_step(tmp_path / "p.step", make), 1.0), tmp_path / "run"
    scene = route.scene(run)
    controls = controls(__import__("json").loads(scene.read_text())) if callable(controls) else controls
    base = route.build(run, "b1", controls)
    assert base.ok, base.to_dict()
    got = route.build(run, "b2", [*controls, {"id": "C9", "op": "rework", "base": "b1", **rework}])
    return run, base, got, next((a for a in got.applied if a["id"] == "C9"), {})


def _elements(mesh):
    return {tuple(sorted(map(tuple, mesh.xyz[c].tolist()))): np.mean(mesh.xyz[c], axis=0) for c in mesh.elements()}


def _tets(folder):
    s = MIX.solid_of(folder)
    return {tuple(sorted(map(tuple, np.round(s.xyz[c[:4] - 1], 6).tolist()))) for c in s.tets}


def test_a_place_on_one_of_two_walls_leaves_the_other_and_the_rest_to_the_last_digit(tmp_path):
    run, base, got, row = _built(tmp_path, _two, [_as(["all"], "thin_sheet"), SIZE], tool="remesh_size",
                                 where={"point": [30, 25, 1.5], "radius_mm": 6}, args={"size_mm": 2.5})
    assert got.ok and row["done"], (got.to_dict(), row)
    was, now = (_elements(SM.kept(run / "builds" / b / "sheet" / "_shell")) for b in ("b1", "b2"))
    gone, new = [was[k] for k in was.keys() - now.keys()], [now[k] for k in now.keys() - was.keys()]
    assert gone and max(p[2] for p in gone + new) < 2.0, "the wall above is untouched"
    assert len(new) > len(gone) and all(np.linalg.norm(p[:2] - [30, 25]) < 30 for p in gone)
    assert f"the other {base.elements - len(gone):,} elements are b1's" in row["note"]


@pytest.mark.parametrize("make,controls,thin,thick,folder", [
    (_block_on_plate, [_as(["P1"], "thin_sheet"), _as(["P2"], "solid", "C3"), SIZE], [10, 30, 2], [45, 30, 32], "_shell"),
    (_boss, [_as(["all"], "mix"), SIZE], [12, 35, 2], [50, 35, 22], "_shell/kept")], ids=["a solid part on a sheet", "one part's thick region"])
def test_a_place_on_a_mix_changes_the_one_it_lies_on(tmp_path, make, controls, thin, thick, folder):
    run, base, got, row = _built(tmp_path, make, controls, tool="remesh_size", where={"point": thin, "radius_mm": 5}, args={"size_mm": 2.5})
    assert got.ok and row["done"], (got.to_dict(), row)
    b1, b2 = (run / "builds" / b / "sheet" / folder for b in ("b1", "b2"))
    assert SM.kept(b2).n_elements > SM.kept(b1).n_elements and _tets(b1) == _tets(b2)
    route = GmshFea(str(tmp_path / "p.step"), 1.0)
    # ... and the solid one, on top of the change before it: a change starts from any finished build
    more = route.build(run, "b3", [*controls, {"id": "C9", "op": "rework", "base": "b2", "tool": "remesh_size",
                                               "where": {"point": thick, "radius_mm": 5}, "args": {"size_mm": 2.5}}])
    row = next(a for a in more.applied if a["id"] == "C9")
    assert more.ok and row["done"], (more.to_dict(), row)
    b3 = run / "builds" / "b3" / "sheet" / folder
    assert _elements(SM.kept(b3)).keys() == _elements(SM.kept(b2)).keys()
    was, now = _tets(b2), _tets(b3)
    assert len(now) > len(was) and len(was & now) > 0.1 * len(was)
    names = MIX.solid_of(b1).faces.keys()
    assert MIX.solid_of(b3).faces.keys() == names, "every named face of the solid is still there"
    import json
    rec = json.loads((b3.parents[len(folder.split("/")) - 1] / "shell_run.json").read_text())
    assert (rec["kept_solid"]["counts"]["ties"]) > 0, "the two are joined again"
    assert (run / "builds/b3/mesh_facts.json").is_file()


def test_a_place_and_a_whole_face_on_a_surface_file(tmp_path):
    def sheet(occ):
        occ.addRectangle(0, 0, 0, 60, 40)
    controls = [_as(["all"], "thin_sheet", thickness_mm=2.0), SIZE]
    run, base, got, row = _built(tmp_path, sheet, controls, tool="remesh_size", where={"point": [20, 20, 0], "radius_mm": 5},
                                 args={"size_mm": 2.5})
    assert got.ok and row["done"] and got.elements > base.elements, (got.to_dict(), row)
    was, now = (_elements(SM.kept(run / "builds" / b / "sheet" / "_shell")).keys() for b in ("b1", "b2"))
    assert len(was & now) > 0.4 * len(was)
    route = GmshFea(str(tmp_path / "p.step"), 1.0)
    face = route.build(run, "b3", [*controls, {"id": "C9", "op": "rework", "base": "b1", "tool": "remesh_size",
                                               "where": {"faces": ["F1"]}, "args": {"size_mm": 2.5}}])
    row = next(a for a in face.applied if a["id"] == "C9")
    assert face.ok and row["done"] and " mm -> " in row["note"], row


def test_a_mix_made_before_it_could_be_changed_says_so(tmp_path):
    run, _base, got, _row = _built(tmp_path, _block_on_plate, [_as(["P1"], "thin_sheet"), _as(["P2"], "solid", "C3"), SIZE],
                                   tool="improve_quality", where={"point": [10, 30, 2], "radius_mm": 5})
    assert got.ok
    (run / "builds/b1/sheet/_shell" / MIX.SOLID_FILE).unlink()
    controls = [_as(["P1"], "thin_sheet"), _as(["P2"], "solid", "C3"), SIZE]
    no = GmshFea(str(tmp_path / "p.step"), 1.0).build(run, "b3", [*controls, {
        "id": "C9", "op": "rework", "base": "b1", "tool": "improve_quality", "where": {"point": [10, 30, 2], "radius_mm": 5}}])
    assert not no.ok and "build it again" in no.error


def test_a_kept_sheet_comes_back_as_it_was(tmp_path):
    from meshpipeline.engines.shell_mesh import ShellMesh
    m = ShellMesh(xyz=np.random.default_rng(1).random((5, 3)), quads=np.asarray([[0, 1, 2, 3]]), trias=np.asarray([[0, 1, 4]]),
                  wall=np.asarray([1.0, 2.0]), mid=["Mid_1", "Mid_2"], part=["Part_1", "Part_7"], groups={"g": np.asarray([1])},
                  node_wall=np.linspace(1, 2, 5), notes=["a line"], part_names={"Part_1": "PLATE"})
    SM.keep(tmp_path, m)
    got = SM.kept(tmp_path)
    assert np.array_equal(got.xyz, m.xyz) and np.array_equal(got.node_wall, m.node_wall) and got.zoffs is None and got.varies is None
    assert (got.mid, got.part, got.notes, got.part_names) == (m.mid, m.part, m.notes, m.part_names) and got.groups["g"].tolist() == [1]
    assert SM.kept(tmp_path / "none") is None
