"""SHMESH-mh1: a mid-surface edge far under the mesh floor is merged as gmsh reads it (synthetic faces only)."""
from __future__ import annotations

import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.engines.gmsh import shell_edges as SE  # noqa: E402


def _plate(path, notch: float) -> None:
    """A 100 x 50 mm plate face whose outline has one edge `notch` mm long (a split a writer left near a corner)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt

    poly = BRepBuilderAPI_MakePolygon()
    for x, y in ((0.0, 0.0), (100.0 - notch, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)):
        poly.Add(gp_Pnt(x, y, 0.0))
    poly.Close()
    BRepTools.Write_s(BRepBuilderAPI_MakeFace(poly.Wire(), True).Face(), str(path))


def _read(path, floor):
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("shell")
        got = SE.read(gmsh, path, floor)
        curves = sorted(gmsh.model.occ.getMass(1, c) for _d, c in gmsh.model.getEntities(1))
        faces = gmsh.model.getEntities(2)
        area = sum(gmsh.model.occ.getMass(2, t) for _d, t in faces)
        tol = gmsh.option.getNumber("Geometry.Tolerance")
        fix = gmsh.option.getNumber("Geometry.OCCFixSmallEdges")
        return got, curves, len(faces), area, tol, fix
    finally:
        gmsh.finalize()


def test_cut_off_is_the_smaller_anchor():
    assert SE.cut_off(1.0, 1000.0) == pytest.approx(min(SE.FLOOR_SHARE * 1.0, SE.DIAG_SHARE * 1000.0))
    assert SE.cut_off(0.0, 100.0) == 0.0
    assert SE.cut_off(1.0, float("nan")) == 0.0


def test_micron_edge_is_merged_and_said(tmp_path):
    p = tmp_path / "plate.brep"
    _plate(p, 0.001)                       # a 1 micron edge, floor 1 mm: cut-off min(0.05, 0.011) mm
    got, curves, faces, area, tol, fix = _read(p, 1.0)
    assert got == {"edges": 1, "cut_off": pytest.approx(SE.cut_off(1.0, (100.0 ** 2 + 50.0 ** 2) ** 0.5))}
    assert faces == 1 and area == pytest.approx(5000.0, rel=SE.AREA_SHARE)
    assert min(curves) > got["cut_off"]
    # gmsh's options are as they were (the fix is for this read only)
    assert fix == 0 and tol == pytest.approx(1e-8)
    assert "1 mid-surface edge(s)" in SE.WORDS.format(n=1, mm=0.011)


def test_an_edge_the_mesh_can_follow_is_kept(tmp_path):
    p = tmp_path / "plate.brep"
    _plate(p, 0.5)                         # 0.5 mm: over the cut-off, a real edge
    got, curves, faces, _area, _tol, _fix = _read(p, 1.0)
    assert got is None
    assert faces == 1 and len(curves) == 5


def test_the_plate_meshes_after_the_merge(tmp_path):
    p = tmp_path / "plate.brep"
    _plate(p, 1e-4)
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("shell")
        assert SE.read(gmsh, p, 2.0)["edges"] == 1
        gmsh.option.setNumber("Mesh.MeshSizeMin", 2.0)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 2.0)
        gmsh.model.mesh.generate(2)
        assert len(gmsh.model.mesh.getElements(2)[1][0]) > 0
    finally:
        gmsh.finalize()


def _plate_and_sliver(path, notch: float, wide: float) -> None:
    """The plate with its `notch` edge beside a face `wide` mm wide and 10 long, one surface file."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt
    from OCP.TopoDS import TopoDS_Compound

    b, both = BRep_Builder(), TopoDS_Compound()
    b.MakeCompound(both)
    plate = ((0.0, 0.0), (100.0 - notch, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0))
    for ring in (plate, ((0.0, 60.0), (10.0, 60.0), (10.0, 60.0 + wide), (0.0, 60.0 + wide))):
        poly = BRepBuilderAPI_MakePolygon()
        for x, y in ring:
            poly.Add(gp_Pnt(x, y, 0.0))
        poly.Close()
        b.Add(both, BRepBuilderAPI_MakeFace(poly.Wire(), True).Face())
    BRepTools.Write_s(both, str(path))


def _breaks_over(monkeypatch, tol: float) -> list[float]:
    """gmsh giving up on the narrow face when edges longer than `tol` are merged, its model left half read; the lengths
    it was asked to merge at."""
    real, asked = SE._faces, []

    def faces(gmsh):
        if gmsh.option.getNumber("Geometry.OCCFixSmallEdges"):
            asked.append(gmsh.option.getNumber("Geometry.Tolerance"))
            if asked[-1] > tol:
                gmsh.model.occ.remove([(2, 2)])
                gmsh.model.occ.synchronize()
                raise RuntimeError("Could not fix wire in surface 2")
        return real(gmsh)

    monkeypatch.setattr(SE, "_faces", faces)
    return asked


def test_a_narrow_face_the_merge_breaks_does_not_keep_the_other_edges_from_merging(tmp_path, monkeypatch):
    p = tmp_path / "two.brep"
    _plate_and_sliver(p, 1e-4, 5e-3)       # both under the cut-off, 0.011 mm
    asked = _breaks_over(monkeypatch, 4e-3)
    got, curves, faces, area, tol, fix = _read(p, 1.0)
    assert len(asked) == 2 and got == {"edges": 1, "cut_off": pytest.approx(asked[1])} and 1e-4 < asked[1] < 5e-3
    assert faces == 2 and area == pytest.approx(5000.05, rel=1e-6)
    assert curves[0] == pytest.approx(5e-3) and len(curves) == 8       # the narrow face as it was
    assert fix == 0 and tol == pytest.approx(1e-8)


def test_a_surface_no_edge_of_which_can_be_merged_is_read_again_whole(tmp_path, monkeypatch):
    # (cen_r0527: gmsh gave up on one narrow face with the edges merged, the model it had half read was kept, and each
    # of the next meshes was stopped at the next face missing from it)
    p = tmp_path / "two.brep"
    _plate_and_sliver(p, 1e-4, 5e-3)
    asked = _breaks_over(monkeypatch, 0.0)
    got, curves, faces, area, tol, fix = _read(p, 1.0)
    assert len(asked) == 2 and got is None
    assert faces == 2 and len(curves) == 9 and area == pytest.approx(5000.05, rel=1e-6)
    assert fix == 0 and tol == pytest.approx(1e-8)
