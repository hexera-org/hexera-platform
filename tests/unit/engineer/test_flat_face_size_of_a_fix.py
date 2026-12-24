"""A size Opus gives a face in a fix is the one a face made unrolled takes too (engineer/spot, engines/gmsh/flat_face)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402
from meshpipeline.engineer import spot as SPOT  # noqa: E402
from meshpipeline.engineer.gmsh_prep import surfaces  # noqa: E402


def _edge(s: int) -> float:
    n, x, _u = gmsh.model.mesh.getNodes()
    X = np.zeros((int(max(n)) + 1, 3))
    X[np.asarray(n, dtype=int)] = np.asarray(x).reshape(-1, 3)
    P = X[np.asarray(gmsh.model.mesh.getElementsByType(2, s)[1], dtype=int).reshape(-1, 3)]
    return float(np.median(np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2)))


def test_a_fixs_size_reaches_a_face_made_unrolled():
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 200, 40)
        gmsh.model.occ.synchronize()
        wall = next(s for _d, s in gmsh.model.getEntities(2) if gmsh.model.getType(2, s) == "Cylinder")
        base = gmsh.model.mesh.field.add("Constant")
        gmsh.model.mesh.field.setNumber(base, "VIn", 12.0)
        gmsh.model.mesh.field.setNumber(base, "VOut", 12.0)
        SIZES.set_background(gmsh, base)
        surfaces(gmsh)
        before = _edge(wall)
        SPOT._remesh(gmsh, [wall], {"size_mm": 4.0})
        assert SIZES.in_force() != base and SIZES.background_now() == base
        assert before > 9.0 and _edge(wall) < 5.0
    finally:
        gmsh.finalize()
