"""Only the elements that folded when they were curved are straightened (engineer/curved). Synthetic shapes."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import curved as CURVED  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
    yield gmsh
    gmsh.finalize()


def _worst() -> float:
    tags, _n = gmsh.model.mesh.getElementsByType(11)
    return float(min(gmsh.model.mesh.getElementQualities(list(tags), "minSICN")))


def _volume() -> float:
    tags, _n = gmsh.model.mesh.getElementsByType(11)
    return float(gmsh.model.mesh.getElementQualities(list(tags), "volume").sum())


def _volumes(kinds) -> dict[int, float]:
    """Each volume's size by its curved elements."""
    out: dict[int, float] = {}
    for kind in kinds:
        uvw, w = gmsh.model.mesh.getIntegrationPoints(kind, "Gauss4")
        for _d, v in gmsh.model.getEntities(3):
            if len(gmsh.model.mesh.getElementsByType(kind, v)[0]):
                det = np.asarray(gmsh.model.mesh.getJacobians(kind, uvw, v)[1]).reshape(-1, len(w))
                out[v] = out.get(v, 0.0) + abs(float((det @ np.asarray(w)).sum()))
    return out


def _sphere(size: float) -> None:
    gmsh.model.occ.addSphere(0, 0, 0, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size)
    gmsh.model.mesh.generate(3)
    gmsh.model.mesh.setOrder(2)


def test_nothing_folded_is_left_alone(model):
    _sphere(5.0)
    assert _worst() > 0.0
    before = gmsh.model.mesh.getNodes()[1].copy()
    assert CURVED.unfold(gmsh) is None
    assert np.array_equal(before, gmsh.model.mesh.getNodes()[1])


def test_only_the_folded_element_is_straightened(model):
    _sphere(5.0)
    whole = _volume()
    tags, nodes = gmsh.model.mesh.getElementsByType(11)
    row = np.asarray(nodes, dtype=np.int64).reshape(-1, 10)[0]
    a, b = (np.asarray(gmsh.model.mesh.getNode(int(row[k]))[0]) for k in (0, 1))
    other = np.asarray(gmsh.model.mesh.getNode(int(row[3]))[0])
    gmsh.model.mesh.setNode(int(row[4]), (0.5 * (a + b) + 1.5 * (other - 0.5 * (a + b))).tolist(), [])   # folded by hand
    assert _worst() <= 0.0
    got = CURVED.unfold(gmsh)
    assert got["left"] == 0 and got["folded"] >= 1 and got["straight"] < 0.2 * got["of"]
    assert _worst() > 0.0
    assert abs(_volume() - whole) < 0.02 * whole
    tags2, nodes2 = gmsh.model.mesh.getElementsByType(11)
    assert np.array_equal(nodes, nodes2) and np.array_equal(tags, tags2)


def test_a_mesh_folded_at_its_corners_is_said_not_looped_on(model):
    _sphere(5.0)
    _t, nodes = gmsh.model.mesh.getElementsByType(11)
    row = np.asarray(nodes, dtype=np.int64).reshape(-1, 10)[0]
    a, b = (np.asarray(gmsh.model.mesh.getNode(int(row[k]))[0]) for k in (0, 1))
    gmsh.model.mesh.setNode(int(row[0]), (b + 3.0 * (b - a)).tolist(), [])
    assert CURVED.unfold(gmsh)["left"] > 0


def test_a_thin_tube_is_not_left_half_curved(model):
    a = gmsh.model.occ.addCylinder(0, 0, 0, 100, 0, 0, 15)
    b = gmsh.model.occ.addCylinder(0, 0, 0, 100, 0, 0, 14)
    gmsh.model.occ.cut([(3, a)], [(3, b)])
    ball = gmsh.model.occ.addSphere(50, 100, 0, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 9)
    gmsh.option.setNumber("Mesh.MeshSizeMin", 9)
    gmsh.model.mesh.generate(3)
    gmsh.model.mesh.setOrder(2)
    kinds = [11]
    true = _volumes(kinds)
    assert _worst() <= 0.0
    got = CURVED.unfold(gmsh)
    assert got["left"] == 0 and got["whole"] == 1 and _worst() > 0.0
    now = _volumes(kinds)
    tube = next(v for v in true if v != ball)
    assert abs(now[ball] / true[ball] - 1) < 1e-6            # the ball beside it still follows the CAD
    gmsh.model.mesh.setOrder(1)
    gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
    gmsh.model.mesh.setOrder(2)
    assert now[tube] == pytest.approx(_volumes(kinds)[tube])
    gmsh.option.setNumber("Mesh.SecondOrderLinear", 0)
