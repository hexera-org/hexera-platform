"""Every face of the wall looks out of its part, however thin the gap to the part beside it is (engines/bodyfit/bodyfit_mesh._orient)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("pyvista")

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM  # noqa: E402


def _holds(gmsh, X, per, v) -> float:
    """What a volume holds by its faces, each as it is wound: below its own where one of them is turned."""
    T = np.vstack([per[abs(s)] for _d, s in gmsh.model.getBoundary([(3, v)], oriented=False)])
    return float(np.einsum("ij,ij->i", X[T[:, 0]], np.cross(X[T[:, 1]], X[T[:, 2]])).sum() / 6)


def _wall(gmsh) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    row = np.zeros(int(tags.max()) + 1, np.int64)
    row[tags.astype(np.int64)] = np.arange(len(tags))
    return xyz.reshape(-1, 3), {s: row[gmsh.model.mesh.getElementsByType(2, s)[1].astype(np.int64)].reshape(-1, 3)
                                for _d, s in gmsh.model.getEntities(2)}


@pytest.mark.parametrize("gap_mm", [0.0, 0.0005, 0.0101, 3.0])
def test_both_faces_of_a_gap_look_into_it(gap_mm):
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("two parts")
        gmsh.model.occ.addBox(0, 0, 0, 100, 100, 100)
        gmsh.model.occ.addBox(100 + gap_mm, 25, 25, 190, 50, 30)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 12)
        gmsh.model.mesh.generate(2)
        # (some faces the wrong way round to begin with, as a file has them)
        gmsh.model.mesh.reverse([(2, 1), (2, 7), (2, 9)])
        X, per = _wall(gmsh)
        BM._orient(gmsh, X, np.vstack(list(per.values())), per)
        X, per = _wall(gmsh)
        assert _holds(gmsh, X, per, 1) == pytest.approx(100.0 ** 3) and _holds(gmsh, X, per, 2) == pytest.approx(190.0 * 50 * 30)
    finally:
        gmsh.finalize()


@pytest.mark.parametrize("gap_mm", [0.0005, 0.0101])
def test_a_plate_with_others_all_round_it_looks_out_on_every_side(gap_mm):
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("three plates")
        occ = gmsh.model.occ
        for k in range(3):
            occ.addBox(0, 0, k * (5 + gap_mm), 100, 100, 5)
        for k in range(4):      # (bars round the middle one: on its sides too)
            occ.addBox(*((-10 - gap_mm, 0) if k == 0 else (100 + gap_mm, 0) if k == 1 else (0, -10 - gap_mm) if k == 2 else (20, 100 + gap_mm)), 5 + gap_mm,
                       *((10, 100) if k < 2 else (100, 10) if k == 2 else (60, 10)), 5)
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 12)
        gmsh.model.mesh.generate(2)
        gmsh.model.mesh.reverse(gmsh.model.getEntities(2)[::3])
        X, per = _wall(gmsh)
        BM._orient(gmsh, X, np.vstack(list(per.values())), per)
        X, per = _wall(gmsh)
        for _d, v in gmsh.model.getEntities(3):
            assert _holds(gmsh, X, per, v) == pytest.approx(occ.getMass(3, v)), f"P{v}"
    finally:
        gmsh.finalize()


@pytest.mark.parametrize("thick_mm", [0.0101, 5.0])
def test_both_faces_of_a_thin_fin_look_into_the_fluid(thick_mm):
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("the space round a fin")
        occ = gmsh.model.occ
        occ.cut([(3, occ.addBox(0, 0, 0, 100, 100, 100))], [(3, occ.addBox(50, 20, 20, thick_mm, 60, 60))])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 12)
        gmsh.model.mesh.generate(2)
        gmsh.model.mesh.reverse(gmsh.model.getEntities(2)[::3])
        X, per = _wall(gmsh)
        BM._orient(gmsh, X, np.vstack(list(per.values())), per, fluid=True)
        X, per = _wall(gmsh)
        # (every face looks into the fluid: turned round, they hold what the fluid does)
        assert -_holds(gmsh, X, per, gmsh.model.getEntities(3)[0][1]) == pytest.approx(100.0 ** 3 - thick_mm * 3600)
    finally:
        gmsh.finalize()
