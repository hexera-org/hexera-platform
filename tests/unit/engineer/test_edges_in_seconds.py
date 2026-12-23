# Responsibility: every engineer build and the hex wall place nodes along edges at gmsh's coarse integration step, never
#   its 1e-9 (which took minutes an assembly for the same nodes).
from __future__ import annotations

import pytest

from meshpipeline.engineer.gmsh_sizes import CURVE_PRECISION

gmsh = pytest.importorskip("gmsh")


def test_the_engineers_sizes_and_the_hex_wall_set_it():
    from meshpipeline.engineer.gmsh_sizes import set_background
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM

    for start in (lambda: (gmsh.initialize(["-noenv"]), set_background(gmsh, None)), lambda: BM._start(gmsh, 1)):
        start()
        try:
            assert gmsh.option.getNumber("Mesh.LcIntegrationPrecision") == CURVE_PRECISION
        finally:
            gmsh.finalize()
