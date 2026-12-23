"""One face gmsh cannot mesh must not cost the faces after it their triangles (pictures, rays, the wrap)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402


def _areas(X, T, F):
    a = 0.5 * np.linalg.norm(np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), axis=1)
    return {int(s): float(a[F == s].sum()) for s in np.unique(F)}


def test_faces_after_a_failed_one_get_the_kernels_triangles(monkeypatch):
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addCylinder(5, 6, 7, 0, 0, 40, 3)
        gmsh.model.occ.addBox(20, 0, 0, 4, 5, 6)
        gmsh.model.occ.synchronize()
        want = {s: gmsh.model.occ.getMass(2, s) for _d, s in gmsh.model.getEntities(2)}
        real = gmsh.model.mesh.generate

        def stops_after_the_first(dim):
            faces = gmsh.model.getEntities(2)
            gmsh.model.setVisibility(faces[1:], 0)
            gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
            real(dim)
            raise RuntimeError("The 1D mesh seems not to be forming a closed loop")

        monkeypatch.setattr(gmsh.model.mesh, "generate", stops_after_the_first)
        X, T, F = GF.tessellate(gmsh, 45.0)
        got = _areas(X, T, F)
        assert set(got) == set(want)
        for s, a in want.items():
            assert got[s] == pytest.approx(a, rel=0.03)
        assert X[T].reshape(-1, 3).max(0) == pytest.approx([24, 9, 47], abs=0.1)
    finally:
        gmsh.finalize()


def test_a_part_gmsh_meshed_whole_is_left_as_it_is(monkeypatch):
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 4, 5, 6)
        gmsh.model.occ.synchronize()
        monkeypatch.setattr(GF, "_kernel_faces", lambda *a: pytest.fail("nothing was empty"))
        _X, _T, F = GF.tessellate(gmsh, 9.0)
        assert len(np.unique(F)) == 6
    finally:
        gmsh.finalize()
