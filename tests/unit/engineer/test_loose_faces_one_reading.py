"""A file of loose faces is read as the solids its faces bound, however many, whoever reads it (22 Dec: six real IGES files
whose every face closes read as no solid by gmsh's own healing), and a sealed cavity stays hollow."""
from __future__ import annotations

import pytest

gmsh = pytest.importorskip("gmsh")

BOX, POST = 40.0 * 30.0 * 10.0, 3.141592653589793 * 36.0 * 25.0


def _part(o, case, k):
    """Drawn at size `k` (gmsh's dilate turns a cylinder into a spline 0.9% too big, before anything is read)."""
    o.addBox(0, 0, 0, 40 * k, 30 * k, 10 * k)
    if case in ("touching", "one shared face"):
        o.addCylinder(20 * k, 15 * k, 10 * k, 0, 0, 25 * k, 6 * k)
    if case == "one shared face":
        o.fragment(o.getEntities(3), [])
    if case == "apart":
        o.addCylinder(20 * k, 15 * k, 20 * k, 0, 0, 25 * k, 6 * k)
    if case == "round cavity":
        o.cut([(3, 1)], [(3, o.addSphere(20 * k, 15 * k, 5 * k, 3 * k))])
    if case == "square cavity":
        o.cut([(3, 1)], [(3, o.addBox(10 * k, 10 * k, 3 * k, 10 * k, 8 * k, 4 * k))])


@pytest.mark.parametrize("scale", [1.0, 0.001])
@pytest.mark.parametrize("case,want", [
    ("touching", [BOX, POST]), ("one shared face", [BOX, POST]), ("apart", [BOX, POST]),
    ("round cavity", [BOX - 4.0 / 3.0 * 3.141592653589793 * 27.0]), ("square cavity", [BOX - 320.0])])
def test_loose_faces_are_the_solids_they_bound(tmp_path, case, want, scale):
    from meshpipeline.engineer import gmsh_facts as GF
    f = str(tmp_path / "part.igs")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        o = gmsh.model.occ
        _part(o, case, scale)
        o.synchronize()
        gmsh.write(f)
        gmsh.clear()
        o.importShapes(f)
        o.synchronize()
        assert not gmsh.model.getEntities(3)                 # (the file holds faces only)
        assert GF.close_faces(gmsh, lambda: o.importShapes(f)) == len(want)
        got = sorted((o.getMass(3, t) / scale ** 3 for _d, t in gmsh.model.getEntities(3)), reverse=True)
        assert got == pytest.approx(want, rel=1e-4)
    finally:
        gmsh.finalize()


def test_faces_that_do_not_close_stay_a_surface(tmp_path):
    from meshpipeline.engineer import gmsh_facts as GF
    f = str(tmp_path / "sheet.brep")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        o = gmsh.model.occ
        o.addBox(0, 0, 0, 40, 30, 10)
        o.remove([(3, 1)])
        o.remove([(2, 6)])
        o.synchronize()
        gmsh.write(f)
        gmsh.clear()
        o.importShapes(f)
        o.synchronize()
        assert GF.close_faces(gmsh, lambda: o.importShapes(f)) == 0
        assert len(gmsh.model.getEntities(2)) == 5 and not gmsh.model.getEntities(3)
    finally:
        gmsh.finalize()
