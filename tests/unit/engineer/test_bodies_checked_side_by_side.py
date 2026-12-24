# Responsibility: The check of a part's bodies before anything is joined, and their volumes: made on every core, with the same answer as one body after the other, and every body keeps its own name.
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")

from meshpipeline.cad import fork_map as FM  # noqa: E402
from meshpipeline.cad import zero_skins as Z  # noqa: E402
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
from meshpipeline.engineer import kernel_drawing as DRAWN  # noqa: E402


def _plate():
    spec = importlib.util.spec_from_file_location("zero_skins_fixture", Path(__file__).resolve().parents[1] / "cad" / "test_zero_skins.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    got = module._plate_with_a_skin()
    return got[0] if isinstance(got, tuple) else got


def _moved(shape, x: float, y: float, z: float, turn: float = 0.0):
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location
    a, b = gp_Trsf(), gp_Trsf()
    a.SetTranslation(gp_Vec(x, y, z))
    b.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(1, 1, 0)), turn)
    return shape.Moved(TopLoc_Location(a.Multiplied(b)))


def _tube(outer: float, inner: float, long: float):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    cut = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(outer, long).Shape(), BRepPrimAPI_MakeCylinder(inner, long).Shape()).Shape()
    return TopoDS.Solid_s(TopExp_Explorer(cut, TopAbs_SOLID).Current())


@pytest.fixture
def three_workers(monkeypatch):
    """Everything shared among three programs at once, however small it is."""
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "3")
    monkeypatch.setenv("HEXERA_SHELL_MEMORY_MB", "16000")
    monkeypatch.setattr(FM, "ALONE_S", 0.0)
    real, shares = FM.fork_map, []
    monkeypatch.setattr(FM, "fork_map", lambda fn, items, **k: shares.append(len(items)) or real(fn, items, **k))
    return shares


def test_the_bodies_are_looked_at_on_every_core_and_a_skin_is_found_where_it_was(three_workers):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    plate, box = _plate(), BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Solid()
    alone = Z.find(plate)
    assert alone
    three_workers.clear()
    assert Z.find_all([box, plate, box]) == [[], alone, []]
    assert three_workers[0] > 3          # (their faces, not three bodies: one large body has as many hands as hundreds)


def test_a_body_that_cannot_be_read_has_no_skin_and_takes_nothing_from_the_others():
    plate = _plate()
    assert Z.find_all([None, plate]) == [[], Z.find(plate)]


def test_volumes_made_face_by_face_are_the_kernels_own(three_workers):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone, BRepPrimAPI_MakeTorus
    bodies = {1: _moved(_tube(20.0, 11.0, 70.0), 900.0, -40.0, 3.0, 0.7), 2: _moved(BRepPrimAPI_MakeTorus(30.0, 4.0).Solid(), 0.0, 0.0, 500.0),
              7: BRepPrimAPI_MakeCone(5.0, 1.0, 9.0).Solid()}
    bodies |= {n: _moved(_tube(6.0, 4.0, 9.0), 40.0 * n, 0.0, 0.0) for n in range(8, 14)}
    got = DRAWN.volumes(bodies)
    assert list(got) == list(bodies) and three_workers
    for v, body in bodies.items():
        volume, middle = DRAWN.size_of(body, 3)
        assert got[v][0] == pytest.approx(volume, rel=1e-13) and got[v][1] == pytest.approx(middle, abs=1e-9)


def test_a_bolt_in_its_tube_keeps_its_name_when_another_body_is_changed(tmp_path):
    """A bolt and the tube round it have one middle, but not one box; two bodies in one place have both, and keep their numbers."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Compound
    whole, build = TopoDS_Compound(), BRep_Builder()
    build.MakeCompound(whole)
    for body in (_moved(_tube(8.0, 5.0, 40.0), 300.0, 0.0, 0.0), _moved(BRepPrimAPI_MakeCylinder(5.0, 40.0).Solid(), 300.0, 0.0, 0.0),
                 _moved(BRepPrimAPI_MakeCylinder(5.0, 40.0).Solid(), 300.0, 0.0, 0.0), _plate()):
        build.Add(whole, body)
    BRepTools.Write_s(whole, str(tmp_path / "part.brep"))
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(tmp_path / "part.brep"))
        gmsh.model.occ.synchronize()
        names = ["tube", "bolt", "the bolt again", "plate"]
        for (_d, t), name in zip(gmsh.model.getEntities(3), names, strict=True):
            gmsh.model.setEntityName(3, t, name)
        assert PREP.prepare_solids(gmsh)["skins"]
        assert [gmsh.model.getEntityName(3, t) for _d, t in gmsh.model.getEntities(3)] == names
    finally:
        gmsh.finalize()


def test_a_piece_that_fails_says_why_on_one_core_as_on_many(monkeypatch):
    def fails(x):
        if x == 2:
            raise ValueError("no such face")
        return x
    monkeypatch.setattr(FM, "ALONE_S", 0.0)
    for cores in ("1", "3"):
        monkeypatch.setenv("HEXERA_SHELL_WORKERS", cores)
        with pytest.raises(ValueError, match="no such face"):
            FM.shared(fails, range(4))
