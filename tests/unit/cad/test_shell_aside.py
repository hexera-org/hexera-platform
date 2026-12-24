"""What a file holds beside the bodies of a shell: a body drawn twice, a surface no body owns (cad/shell_aside.py)."""
from __future__ import annotations

import pytest

pytest.importorskip("OCP")
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
from OCP.TopoDS import TopoDS_Compound

from meshpipeline.cad.shell_aside import aside, words


def _comp(*shapes):
    b, c = BRep_Builder(), TopoDS_Compound()
    b.MakeCompound(c)
    for s in shapes:
        b.Add(c, s)
    return c


def _plate(x=0.0, t=2.0):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, 0, 0), 50.0, 60.0, t).Solid()


def test_a_body_drawn_twice_is_named_and_the_user_told_it_counts_twice():
    got = aside(_comp(_plate(), _plate(60.0), _plate()), mm_per_unit=1.0)
    assert got == {"twice": [["Part_3", "Part_1"]]}
    assert words(got).startswith("Part_3 is Part_1 drawn a second time") and "Leave one out" in words(got)


def test_a_surface_no_body_owns_is_told_with_its_size_and_place():
    sheet = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(20, 20, 5), gp_Dir(0, 0, 1)), 0.0, 10.0, 0.0, 20.0).Face()
    got = aside(_comp(_plate(), sheet), mm_per_unit=1.0)
    assert got["loose"]["faces"] == 1 and got["loose"]["area_mm2"] == pytest.approx(200.0)
    assert "1 surface no body owns" in words(got) and "it is not in this mesh" in words(got)


def test_two_plates_that_are_not_the_same_and_a_file_of_surfaces_alone_are_told_nothing():
    assert aside(_comp(_plate(), _plate(0.0, 2.001), _plate(50.0)), mm_per_unit=1.0) == {}
    assert aside(BRepBuilderAPI_MakeFace(gp_Pln(), 0.0, 10.0, 0.0, 20.0).Face(), mm_per_unit=1.0) == {} and words({}) == ""
