# Responsibility: the surface gmsh makes from a part's triangles is held against the volume those triangles hold: too
#   coarse a one is refused (the build then remeshes straight from the triangles), or, asked for as it is, said.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engineer import gmsh_facts as GF
from meshpipeline.engineer.routes import gmsh_fea as FEA

gmsh = pytest.importorskip("gmsh")


@pytest.fixture
def box():
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("box")
        gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
        gmsh.model.occ.synchronize()
        gmsh.model.mesh.generate(2)
        yield gmsh
    finally:
        gmsh.finalize()


def test_a_surface_that_holds_the_triangles_volume_goes_on(box):
    box.model.setAttribute(GF.HOLDS, ["1005.0"])
    FEA._held(box, notes := [], False)
    assert notes == []


def test_one_that_does_not_is_refused_and_said_when_asked_for_as_it_is(box):
    box.model.setAttribute(GF.HOLDS, ["1040.0"])
    with pytest.raises(RuntimeError, match=FEA.OFF_TRIANGLES):
        FEA._held(box, None, False)
    FEA._held(box, notes := [], True)
    assert len(notes) == 1 and "-3.8%" in notes[0]


def test_a_part_of_cad_is_not_held(box):
    FEA._held(box, notes := [], False)
    assert notes == [] and np.size(box.model.getAttribute(GF.HOLDS)) == 0
