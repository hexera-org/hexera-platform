"""A part staged in any unit is scaled to millimetres with its exact surfaces kept (live, 21 Dec: gmsh's dilate turned
every cylinder and plane of a part staged in metres into a B-spline, and the assembly could not be joined)."""
from __future__ import annotations

import pytest

from meshpipeline.engineer import gmsh_facts as GF


@pytest.mark.parametrize("ext", ["step", "iges", "brep"])
@pytest.mark.parametrize(("per_mm", "unit_to_mm"), [(1.0, 1.0), (0.1, 10.0), (0.001, 1000.0), (1 / 25.4, 25.4),
                                                    (1 / 304.8, 304.8), (1000.0, 0.001)],
                         ids=["mm", "cm", "m", "inch", "foot", "micron"])
def test_every_unit_reads_as_the_same_exact_part(tmp_path, per_mm, unit_to_mm, ext):
    import gmsh

    f = str(tmp_path / f"part.{ext}")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        k = per_mm
        gmsh.model.occ.addBox(0, 0, 0, 40 * k, 30 * k, 10 * k)
        if ext != "iges":                       # (gmsh writes an IGES as loose faces: one body in that one)
            gmsh.model.occ.addCylinder(20 * k, 15 * k, 10 * k, 0, 0, 25 * k, 6 * k)
        gmsh.model.occ.synchronize()
        gmsh.write(f)
        gmsh.clear()
        out = GF.load(gmsh, f, unit_to_mm)
        if ext == "iges":
            assert out["volumes"] == 1, out
            assert {gmsh.model.getType(d, t) for d, t in gmsh.model.getEntities(2)} == {"Plane"}
            assert gmsh.model.occ.getMass(3, gmsh.model.getEntities(3)[0][1]) == pytest.approx(12000, rel=1e-6)
            return
        assert out["volumes"] == 2 and out["bonded"], out                      # joined where the pin stands on the block
        kinds = [gmsh.model.getType(d, t) for d, t in gmsh.model.getEntities(2)]
        assert set(kinds) == {"Plane", "Cylinder"} and kinds.count("Cylinder") == 1, kinds
        x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
        assert (x1 - x0, y1 - y0, z1 - z0) == pytest.approx((40, 30, 35), abs=1e-3)
        volume = sum(gmsh.model.occ.getMass(3, t) for _d, t in gmsh.model.getEntities(3))
        assert volume == pytest.approx(40 * 30 * 10 + 3.141592653589793 * 36 * 25, rel=1e-6)
    finally:
        gmsh.finalize()
