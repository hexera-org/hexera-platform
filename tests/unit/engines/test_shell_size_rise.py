"""SHMESH-mh3: a clean quad layout that came out far coarser than the first mesh is not kept (synthetic faces only)."""
from __future__ import annotations

import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines.gmsh import shell_adapter as SA  # noqa: E402


@pytest.fixture
def two_plates():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    big = gmsh.model.occ.addRectangle(0, 0, 0, 100, 90)
    small = gmsh.model.occ.addRectangle(200, 0, 0, 100, 10)
    gmsh.model.occ.synchronize()
    yield big, small
    gmsh.finalize()


def _medians(size: float, faces) -> dict:
    gmsh.model.mesh.clear()
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size)
    gmsh.model.mesh.generate(2)
    return SA._face_medians(gmsh, faces)


def test_a_layout_ten_times_coarser_is_seen_on_the_faces_it_happened_on(two_plates):
    big, small = two_plates
    first, clean = _medians(2.0, [big, small]), _medians(20.0, [big, small])
    share, faces = SA._size_rise(gmsh, first, {**first, big: clean[big]})
    assert faces == [big] and share == pytest.approx(0.9)
    assert share > SA.SIZE_RISE_AREA


def test_a_layout_at_the_planned_size_is_kept_and_a_new_face_is_not_judged(two_plates):
    big, small = two_plates
    first = _medians(2.0, [big, small])
    share, faces = SA._size_rise(gmsh, first, {**first, 99: (50.0, 4)})
    assert (share, faces) == (0.0, [])
