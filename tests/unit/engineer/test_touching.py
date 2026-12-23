"""An edge lying on a face the CAD does not split there: the build stops, and the stop says which and where (engineer/touching)."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import spot as SPOT  # noqa: E402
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


def test_an_edge_on_an_unsplit_face_stops_the_volume_and_the_edge_is_told(model, tmp_path):
    from meshpipeline.engineer.routes import gmsh_fea as ROUTE
    solid = _box_with_a_void_reaching_its_wall()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    with pytest.raises(Exception, match="intersect|failed"):
        ROUTE._volume(gmsh, 1.0, [], None, tmp_path)
    (row,) = TOUCH.told(gmsh, [solid])
    assert row["at_mm"] == pytest.approx([20, 20, 0], abs=1e-3) and len(row["faces"]) == 3 and int(row["face"][1:]) in row["faces"]
    assert TOUCH.told(gmsh, [solid + 1]) == []


def test_a_build_that_stops_so_names_the_place(tmp_path):
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        _box_with_a_void_reaching_its_wall()
        gmsh.write(str(tmp_path / "part.brep"))
    finally:
        gmsh.finalize()
    route = GmshFea(str(tmp_path / "part.brep"), threads=2)
    route.scene(tmp_path)
    got = route.build(tmp_path, "b1", [{"id": "C1", "op": "order", "order": 1}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 6.0},
                                       {"id": "C9", "op": "auto_refinement", "on": False}])
    raw = SPOT.read(tmp_path / "builds" / "b1")
    assert not got.ok and raw["kind"] == "volume" and raw["surface_kept"] and raw["count"] == 1, (got.error, raw)
    (row,) = raw["edges_on_a_face_not_split_there"]
    assert row["at_mm"] == pytest.approx([20, 20, 0], abs=1e-3) and row["face"] in raw["faces"] and raw["at_mm"] == [row["at_mm"]]
    assert not SPOT.ways(raw)["script"].cannot


def test_a_plain_part_has_none(model):
    occ = gmsh.model.occ
    a, b = occ.addBox(0, 0, 0, 10, 10, 10), occ.addBox(10, 2, 2, 5, 5, 5)
    occ.fragment([(3, a)], [(3, b)])
    occ.synchronize()
    assert TOUCH.find(gmsh) == []


def test_an_edge_that_only_crosses_a_face_or_stops_above_it_is_left_alone(model):
    occ = gmsh.model.occ
    occ.addBox(0, 0, 0, 10, 10, 10)
    occ.addBox(2, 2, 5, 3, 3, 10)                      # through the top
    occ.addBox(6, 6, 10.01, 3, 3, 3)                   # a hair above it
    occ.synchronize()
    assert TOUCH.find(gmsh) == []
