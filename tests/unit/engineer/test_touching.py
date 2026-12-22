"""An edge lying on a face the CAD does not split there is shared by both sides' meshes (engineer/touching)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import touching as TOUCH  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _box_with_a_void_reaching_its_wall():
    """A box with a hidden square channel turned 45 degrees, one edge of it exactly on the box's bottom."""
    occ = gmsh.model.occ
    box = occ.addBox(0, 0, 0, 40, 40, 20)
    hole = occ.addBox(10, 0, 0, 20, 5, 5)
    occ.rotate([(3, hole)], 10, 0, 0, 1, 0, 0, np.pi / 4)
    occ.translate([(3, hole)], 0, 20, 0)
    occ.synchronize()
    faces = [t for _d, t in gmsh.model.getEntities(2)]
    inner = [abs(t) for _d, t in gmsh.model.getBoundary([(3, hole)], oriented=False)]
    outer = [f for f in faces if f not in inner]
    solid = occ.addVolume([occ.addSurfaceLoop(outer), occ.addSurfaceLoop(inner)])
    occ.remove([(3, box), (3, hole)])
    occ.synchronize()
    return solid


def test_an_edge_on_an_unsplit_face_is_shared_and_the_volume_fills(model):
    solid = _box_with_a_void_reaching_its_wall()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    met = TOUCH.share(gmsh)
    assert met["edges"] == 1 and len(met["faces"]) == 1 and f"F{met['faces'][0]}" in met["words"]
    gmsh.model.mesh.generate(3)
    vol = gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(4, solid)[0], "volume").sum()
    assert vol == pytest.approx(40 * 40 * 20 - 20 * 25, rel=1e-6)


def test_without_it_the_volume_mesher_stops(model):
    _box_with_a_void_reaching_its_wall()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    with pytest.raises(Exception, match="intersect|failed"):
        gmsh.model.mesh.generate(3)


def test_a_plain_part_has_none(model):
    occ = gmsh.model.occ
    a, b = occ.addBox(0, 0, 0, 10, 10, 10), occ.addBox(10, 2, 2, 5, 5, 5)
    occ.fragment([(3, a)], [(3, b)])
    occ.synchronize()
    assert TOUCH.share(gmsh) is None


def test_an_edge_that_only_crosses_a_face_or_stops_above_it_is_left_alone(model):
    occ = gmsh.model.occ
    occ.addBox(0, 0, 0, 10, 10, 10)
    occ.addBox(2, 2, 5, 3, 3, 10)                      # through the top
    occ.addBox(6, 6, 10.01, 3, 3, 3)                   # a hair above it
    occ.synchronize()
    assert TOUCH.find(gmsh) == []
