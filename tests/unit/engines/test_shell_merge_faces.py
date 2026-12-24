"""SHMESH-150: faces on one surface made one face before a shell is meshed."""
from __future__ import annotations

import math

import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.engines.gmsh import shell_join as SJ  # noqa: E402


def _one(mm: float) -> dict:
    """Every owner a piece of one wall of one body."""
    return dict.fromkeys(("big", "sliver", "mid", "plate", "wall", "a", "b"), SJ.Wall("Part_1", mm))


def _write(path, build):
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        build(gmsh.model.occ)
        gmsh.model.occ.synchronize()
        n = len(gmsh.model.getEntities(2))
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return n


def test_a_plate_cut_in_three_with_a_sliver_is_one_face(tmp_path):
    def build(occ):
        a = occ.addRectangle(0, 0, 0, 50, 40)
        b = occ.addRectangle(50, 0, 0, 1, 40)        # a 1 mm sliver
        c = occ.addRectangle(51, 0, 0, 30, 40)
        occ.fragment([(2, a)], [(2, b), (2, c)])

    n = _write(tmp_path / "in.brep", build)
    assert n == 3
    own, rec = SJ.merge_same_surface(tmp_path / "in.brep", ["big", "sliver", "mid"], tmp_path / "out.brep", _one(3.0))
    assert rec["faces"] == [3, 1] and rec["merged"] == 2
    assert own == ["big"]


def test_faces_on_other_surfaces_stay_apart(tmp_path):
    def build(occ):
        a = occ.addRectangle(0, 0, 0, 50, 40)
        cyl = occ.addCylinder(0, 0, -30, 0, 0, 30, 20, angle=math.pi)
        occ.synchronize()
        lat = [s for _d, s in gmsh.model.getBoundary([(3, cyl)], oriented=False)
               if gmsh.model.getType(2, s) == "Cylinder"]
        occ.remove([(3, cyl)])
        occ.remove([(2, s) for _d, s in occ.getEntities(2) if s not in lat and s != a], recursive=True)

    _write(tmp_path / "in.brep", build)
    own, rec = SJ.merge_same_surface(tmp_path / "in.brep", ["plate", "wall"], tmp_path / "out.brep", _one(3.0))
    assert own is None and rec["merged"] == 0


def _two_half_walls(occ):
    # (a round wall as the CAD often leaves it: two half cylinders meeting along two lines)
    lats = []
    for k in range(2):
        cyl = occ.addCylinder(0, 0, 0, 0, 0, 20, 15, angle=math.pi)
        occ.rotate([(3, cyl)], 0, 0, 0, 0, 0, 1, k * math.pi)
        occ.synchronize()
        lats += [s for _d, s in gmsh.model.getBoundary([(3, cyl)], oriented=False)
                 if gmsh.model.getType(2, s) == "Cylinder"]
        occ.remove([(3, cyl)])
    occ.remove([(2, s) for _d, s in occ.getEntities(2) if s not in lats], recursive=True)
    occ.removeAllDuplicates()


def test_two_halves_of_a_ring_stay_apart(tmp_path, monkeypatch):
    # (SHMESH-157: made one, the wall would close on itself - its seam stays anyway, and gmsh cannot mesh it after the
    # quad mesher nor lay it as rows)
    _write(tmp_path / "in.brep", _two_half_walls)
    own, rec = SJ.merge_same_surface(tmp_path / "in.brep", ["a", "b"], tmp_path / "out.brep", _one(3.0))
    assert own is None and rec["merged"] == 0 and rec.get("rings_kept")
    monkeypatch.setattr(SJ, "MERGE_NO_RINGS", False)
    own, rec = SJ.merge_same_surface(tmp_path / "in.brep", ["a", "b"], tmp_path / "out.brep", _one(3.0))
    assert rec["merged"] == 1


def test_two_walls_are_one_as_far_as_each_was_read():
    def of(a, b):
        return SJ.one_wall({"a": a, "b": b}, "a", "b")

    W = SJ.Wall
    assert of(W("P", 6.0), W("P", 6.00004)) and not of(W("P", 6.0), W("P", 6.03))      # (exact faces: 0.03 mm is a step)
    assert of(W("P", 0.796554, apart=0.0058), W("P", 0.79996))                         # (one bend read to 0.006 mm)
    assert not of(W("P", 0.78, apart=0.0058), W("P", 0.79996))
    assert not of(W("P", 6.0), W("Q", 6.0)) and not of(W("P", 6.0), W("P", 6.0, even=False)) and not of(W("P", 6.0), W("P", None))
    up, down = W("P", 6.0, aside=(0.0, 0.0, 2.0)), W("P", 6.0, aside=(0.0, 0.0, -2.0))
    assert of(up, up) and not of(up, down) and not of(up, W("P", 6.0))                 # (flush on one side, on the other, on neither)
    assert SJ.one_wall({}, "a", "a")

@pytest.mark.parametrize("other", [SJ.Wall("Part_1", 2.0), SJ.Wall("Part_2", 3.0), SJ.Wall("Part_1", 3.0, even=False),
                                   SJ.Wall("Part_1", None)])
def test_pieces_of_another_wall_or_body_stay_apart(tmp_path, other):
    # (the made face is of one owner alone: its wall, its body)
    def build(occ):
        a = occ.addRectangle(0, 0, 0, 50, 40)
        occ.fragment([(2, a)], [(2, occ.addRectangle(50, 0, 0, 20, 40)), (2, occ.addRectangle(70, 0, 0, 10, 40))])

    _write(tmp_path / "in.brep", build)
    walls = {"plate": SJ.Wall("Part_1", 3.0), "more": SJ.Wall("Part_1", 3.0), "other": other}
    own, rec = SJ.merge_same_surface(tmp_path / "in.brep", ["plate", "more", "other"], tmp_path / "out.brep", walls)
    assert own == ["plate", "other"] and rec["faces"] == [3, 2]
    own, rec = SJ.merge_same_surface(tmp_path / "in.brep", ["plate", "other", "more"], tmp_path / "out.brep", walls)
    assert own is None and rec["merged"] == 0
