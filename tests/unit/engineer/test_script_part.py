"""engineer/script_part: Opus's own script on a whole part that has no CAD solid - loose faces, or triangles that do not
close. What the locked box is given, what is checked on the mesh it leaves, and the model made of it."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engineer import script_part as SP

gmsh = pytest.importorskip("gmsh")

#: a unit cube's corners and its six sides, as a file of triangles has them (12 triangles, 6 faces)
P = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * 10.0
SIDES = {1: (0, 1, 3, 2), 2: (4, 6, 7, 5), 3: (0, 4, 5, 1), 4: (2, 3, 7, 6), 5: (0, 2, 6, 4), 6: (1, 5, 7, 3)}
FACES = {f: (P, np.array([[a, b, c], [a, c, d]])) for f, (a, b, c, d) in SIDES.items()}


@pytest.fixture
def g():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("t")
    yield gmsh
    gmsh.finalize()


def _mesh(size, box=(10.0, 10.0, 10.0), lift=0.0):
    """A box meshed with tetrahedra, as the locked box writes a script's mesh."""
    gmsh.model.add("m")
    gmsh.model.occ.addBox(0, 0, 0, *box)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size)
    gmsh.model.mesh.generate(3)
    n, x, _ = gmsh.model.mesh.getNodes()
    _e, c = gmsh.model.mesh.getElementsByType(4)
    gmsh.model.remove()
    gmsh.model.setCurrent("t")
    x = np.array(x).reshape(-1, 3) + [0, 0, lift]
    return {"entities": np.array([[3, 1]]), "node_tags": np.array(n, dtype=np.int64), "xyz": x.ravel(),
            "node_start": np.array([0, len(n)]), "blocks": np.array([[0, 4, 0, len(c)]]), "conn": np.array(c, dtype=np.int64)}


def test_the_outside_of_a_mesh_is_its_outside_and_nothing_between_two_elements(g):
    pts, cells = SP._cells(_mesh(2.0))
    q, _v, behind = SP._skin(cells)
    assert (behind == -1).all()
    # every facet of the outside lies on a side of the cube, together they are its 600 mm2, and nothing inside is among them
    x = pts[q[:, :3]]
    assert all(any(np.ptp(t[:, k]) < 1e-9 and min(abs(t[0, k]), abs(t[0, k] - 10)) < 1e-9 for k in range(3)) for t in x)
    assert SP._area(pts, q[:, :3]).sum() == pytest.approx(600.0)


@pytest.mark.parametrize("missing", [(), (6,)])
def test_a_part_with_no_solid_is_made_by_the_script_and_what_it_closed_is_said(g, missing):
    faces = {f: v for f, v in FACES.items() if f not in missing}
    said = SP.put(g, _mesh(2.0), faces, {})
    assert "the file had no solid" in said and "P1 1000 mm3" in said and "100% of the area" in said
    assert ("tell the user" in said) == bool(missing), said
    # the model: one solid, each face by the file's own number, all of the outside on them once
    assert [t for _d, t in g.model.getEntities(3)] == [1]
    held = {t for _d, t in g.model.getEntities(2)}
    assert set(faces) <= held and len(held) == 6
    area = 0.0
    for _d, t in g.model.getEntities(2):
        n, x, _ = g.model.mesh.getNodes(2, t, includeBoundary=True)
        at = dict(zip(n.tolist(), np.array(x).reshape(-1, 3)))
        tri = np.array([at[int(k)] for k in g.model.mesh.getElementsByType(2, t)[1]]).reshape(-1, 3, 3)
        area += 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum()
    assert area == pytest.approx(600.0)


@pytest.mark.parametrize("mesh, solids, says", [
    ({"size": 2.0, "box": (10.0, 10.0, 5.0)}, {1: (1000.0, [1, 2, 3, 4, 5, 6])}, "holds 500 mm3 where its triangles hold 1000"),
    ({"size": 2.0, "lift": 60.0}, {}, "it is not this part"),
])
def test_a_mesh_of_something_else_is_not_taken_and_the_model_stays(g, mesh, solids, says):
    with pytest.raises(RuntimeError, match=says):
        SP.put(g, _mesh(**mesh), FACES, solids)
    assert g.model.getEntities() == []


def test_a_mesh_that_lies_over_itself_is_not_taken(g):
    z = _mesh(5.0)
    z["conn"] = np.concatenate([z["conn"]] * 2)
    z["blocks"] = np.array([[0, 4, 0, len(z["conn"])]])
    with pytest.raises(RuntimeError, match="lies over itself"):
        SP.put(g, z, FACES, {})


def _of_triangles(g, folder):
    """The cube as triangles alone in a model of its own, as a triangle file and a surface made anew stand in one."""
    from meshpipeline.engineer import gmsh_facts as GF
    GF._write_stl(folder / "cube.stl", np.concatenate([p[t] for p, t in FACES.values()]))
    GF.load_surface(g, folder / "cube.stl")
    assert g.model.getEntities(3)


def test_a_script_is_kept_ready_on_a_model_that_is_triangles_alone(g, tmp_path, capsys):
    """22 Dec, real Opus: "No OpenCASCADE CAD data found for BREP export" after a surface made anew, and a right script was lost."""
    from meshpipeline.engineer import gmsh_script as GS
    _of_triangles(g, tmp_path)
    GS.leave(g, tmp_path)
    assert (tmp_path / GS.WHOLE).is_file() and not (tmp_path / GS.PART).exists(), capsys.readouterr().out
    assert GS._part(g, GS.given(g), tmp_path) == b""


def test_our_own_fault_round_a_script_is_told_as_ours(g, tmp_path, monkeypatch):
    from meshpipeline.engineer import gmsh_script as GS
    monkeypatch.setattr(GS, "given", lambda _g: 1 / 0)
    with pytest.raises(GS.Refused) as no:
        GS.mesh(g, "generate(3)", cores=1)
    assert no.value.ours and "ZeroDivisionError" in str(no.value)


def test_a_script_runs_on_a_part_read_from_a_file_of_triangles(tmp_path):
    """No such script ever ran: the room was handed the part as a CAD file, which gmsh cannot write for triangles (22 Dec)."""
    from meshpipeline.engineer import gmsh_script as GS
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.sandbox import picture_jail as JAIL
    if not JAIL.available()[0]:
        pytest.skip("this machine cannot lock a script down")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 4, 3, 1)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 0.8)
        gmsh.model.mesh.generate(2)
        gmsh.write(str(tmp_path / "box.stl"))
        gmsh.clear()
        gmsh.merge(str(tmp_path / "box.stl"))
        gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop([t for _d, t in gmsh.model.getEntities(2)])])
        gmsh.model.geo.synchronize()
        GS.leave(gmsh, tmp_path)
    finally:
        gmsh.finalize()
    code = ("for part, faces in FACES_OF.items():\n    new, TETS[part] = fill(NODES, TRIANGLES[np.isin(FACE, [int(f[1:]) for f in faces])])\n"
            "    NODES = np.vstack([NODES, new])\nprint(check() or 'taken')")
    got = GS.tried(tmp_path, code, cores=2, stop={"parts": ["P1"]})
    assert got and "taken" in got["said"], got
    route = GmshFea(str(tmp_path / "box.stl"), threads=2)
    route.scene(tmp_path)
    r = route.build(tmp_path, "b1", [{"id": "C1", "op": "elements", "type": "tet", "size_mm": 1.0}, {"id": "C2", "op": "script", "code": code}])
    assert r.ok and "taken" in next(a["note"] for a in r.applied if a["op"] == "script"), r
