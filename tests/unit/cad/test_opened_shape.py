"""A STEP opened once and kept: the same numbers, places and names as gmsh's own import of the file."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.cad import opened_shape as OPENED  # noqa: E402
from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import part_input as PI  # noqa: E402


def _assembly(path, unit="MM"):
    """Two plates and three of one pin, each placed and named by its assembly."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    document = TDocStd_Document(TCollection_ExtendedString("part"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    whole = tool.NewShape()
    TDataStd_Name.Set_s(whole, TCollection_ExtendedString("bracket"))
    places = {"plate": [(0, 0, 0), (0, 0, 40)], "pin": [(10, 10, 5), (50, 10, 5), (30, 30, 5)]}
    shapes = {"plate": BRepPrimAPI_MakeBox(60, 40, 5).Shape(), "pin": BRepPrimAPI_MakeCylinder(4, 35).Shape()}
    for name, shape in shapes.items():
        label = tool.AddShape(shape, False)
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
        for k, at in enumerate(places[name]):
            move = gp_Trsf()
            move.SetTranslation(gp_Vec(*map(float, at)))
            TDataStd_Name.Set_s(tool.AddComponent(whole, label, TopLoc_Location(move)), TCollection_ExtendedString(f"{name} {k}"))
    tool.UpdateAssemblies()
    Interface_Static.SetCVal_s("write.step.unit", unit)
    try:
        writer = STEPCAFControl_Writer()
        assert writer.Transfer(document)
        writer.Write(str(path))
    finally:
        Interface_Static.SetCVal_s("write.step.unit", "MM")
    return path


#: a scene whose numbers are those of gmsh's own import of the file
OWN = {"loaded": {}}


def _model(cad, scene=None):
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        loaded = GF.load(gmsh, str(cad), scene=scene)
        rows = [(d, t, *np.round([gmsh.model.occ.getMass(d, t), *gmsh.model.occ.getCenterOfMass(d, t)], 5))
                for d in (3, 2, 1) for _d, t in gmsh.model.getEntities(d)]
        return loaded, rows, [gmsh.model.getEntityName(3, t) for _d, t in gmsh.model.getEntities(3)]
    finally:
        gmsh.finalize()


@pytest.mark.parametrize("scene", [None, OWN])
def test_a_part_of_one_body_keeps_the_name_the_file_gives_it(tmp_path, scene):
    """The reading takes a join's names off every body and puts the file's back: of one body it had kept none (24 Dec)."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    document = TDocStd_Document(TCollection_ExtendedString("part"))
    label = XCAFDoc_DocumentTool.ShapeTool_s(document.Main()).AddShape(BRepPrimAPI_MakeBox(60, 40, 5).Shape(), False)
    TDataStd_Name.Set_s(label, TCollection_ExtendedString("Lever arm"))
    writer = STEPCAFControl_Writer()
    assert writer.Transfer(document)
    writer.Write(str(tmp_path / "one.step"))
    path, _shape = PI.opened(tmp_path / "one.step", tmp_path / "work")
    assert [n.split("/")[-1] for n in _model(path, scene)[2]] == ["Lever arm"]


@pytest.mark.parametrize("unit", ["MM", "INCH"])
def test_the_kept_shape_gives_the_numbers_the_places_and_the_names_of_the_file(tmp_path, unit):
    cad = _assembly(tmp_path / "asm.step", unit)
    path, shape = PI.opened(cad, tmp_path / "work")
    assert shape is not None and path != cad and OPENED.beside(path) is not None and OPENED.beside(cad) is None
    plain, kept = _model(path, OWN), _model(path)
    assert kept[1:] == plain[1:] and kept[0]["opened"] and not plain[0]["opened"]
    assert len(kept[1]) and [n.split("/")[-1] for n in kept[2]] == ["plate", "plate", "pin", "pin", "pin"]


def test_the_file_itself_is_read_when_its_shape_cannot_be_kept(tmp_path, monkeypatch):
    cad = _assembly(tmp_path / "asm.step")
    monkeypatch.setattr(OPENED, "keep", lambda *_a: (_ for _ in ()).throw(OSError("no room")))
    assert PI.opened(cad, tmp_path / "work") == (cad, None)
    loaded, _rows, names = _model(cad)
    assert len(names) == 5 and not loaded["opened"]


def test_a_build_opens_the_part_the_way_its_scene_was_opened(tmp_path, monkeypatch):
    """The face numbers of a card made before this was so are those of gmsh's import: a build on it takes that, and one on a
    scene of the kept shape never falls back to it without a word."""
    cad = _assembly(tmp_path / "asm.step")
    monkeypatch.setattr(OPENED, "open_step", lambda _p: (_ for _ in ()).throw(RuntimeError("not opened")))
    assert not _model(cad, OWN)[0]["opened"]
    with pytest.raises(RuntimeError, match="not opened"):
        _model(cad, {"loaded": {"opened": True}})
