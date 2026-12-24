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


def _cells(size: float, faces) -> dict:
    gmsh.model.mesh.clear()
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size)
    gmsh.model.mesh.generate(2)
    return SA._face_cells(gmsh, faces)


def test_a_layout_ten_times_coarser_is_seen_on_the_faces_it_happened_on(two_plates):
    big, small = two_plates
    first, clean = _cells(2.0, [big, small]), _cells(20.0, [big, small])
    share, faces = SA._size_rise(gmsh, first, {**first, big: clean[big]})
    assert faces == [big] and share == pytest.approx(0.9)
    assert share > SA.SIZE_RISE_AREA


def test_a_layout_at_the_planned_size_is_kept_and_a_new_face_is_not_judged(two_plates):
    big, small = two_plates
    first = _cells(2.0, [big, small])
    share, faces = SA._size_rise(gmsh, first, {**first, 99: 4.0})
    assert (share, faces) == (0.0, [])


def test_the_same_rows_turned_from_one_side_of_a_long_element_to_the_other_are_no_rise(two_plates):
    """A bend's elements are long: their median edge is the short side or the long one by a hair, their number is not."""
    big, small = two_plates
    was = {big: 900.0, small: 120.0}
    assert SA._size_rise(gmsh, was, {big: 900.0, small: 96.0}) == (0.0, [])
    assert SA._size_rise(gmsh, was, {big: 900.0, small: 24.0})[1] == [small]
