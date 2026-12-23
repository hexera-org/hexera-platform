"""Distance fields lay no more points than their sizes need (engineer/gmsh_sizes.Sizer._sampled). Synthetic shapes."""
from __future__ import annotations

import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _sizer() -> SIZES.Sizer:
    s = SIZES.Sizer.__new__(SIZES.Sizer)
    s.g, s.f = gmsh, gmsh.model.mesh.field
    return s


def _plate_and_studs(n: int) -> list[int]:
    gmsh.model.occ.addBox(0, 0, 0, 800, 800, 2)
    for i in range(n):
        gmsh.model.occ.addBox(10 + 20 * (i % 30), 10 + 20 * (i // 30), 50, 5, 5, 5)
    gmsh.model.occ.synchronize()
    return [t for _d, t in gmsh.model.getEntities(2)]


def _points(field: int) -> int:
    f = gmsh.model.mesh.field
    own = [int(x) for x in f.getNumbers(field, "FieldsList")] if f.getType(field) == "Min" else [field]
    return sum(len(f.getNumbers(k, "SurfacesList")) * int(f.getNumber(k, "Sampling")) ** 2 for k in own)


def test_small_faces_do_not_take_the_sampling_of_the_biggest(model):
    faces = _plate_and_studs(60)
    s = _sizer()
    d = s.f.add("Distance")
    s.f.setNumbers(d, "SurfacesList", faces)
    n = s._sampling(2, faces, 10.0)
    assert len(faces) * n * n > SIZES.WORTH_A_FIELD
    got = s._sampled(d, faces, [], 10.0)
    assert s.f.getType(got) == "Min"
    parts = [int(x) for x in s.f.getNumbers(got, "FieldsList")]
    assert sorted(int(t) for k in parts for t in s.f.getNumbers(k, "SurfacesList")) == sorted(faces)
    for k in parts:             # every face keeps the spacing its own span needs
        for t in s.f.getNumbers(k, "SurfacesList"):
            assert s.f.getNumber(k, "Sampling") >= s._sampling(2, [int(t)], 10.0)
    assert _points(got) < 0.2 * len(faces) * n * n


def test_a_long_face_among_a_few_small_ones_is_not_all_of_them(model):
    # (22 Dec: 33 holes of 4 mm took the sampling of the one long face beside them, 1.9 million points, 3 s of every build)
    faces = _plate_and_studs(5)
    s = _sizer()
    d = s.f.add("Distance")
    s.f.setNumbers(d, "SurfacesList", faces)
    n = s._sampling(2, faces, 20.0)
    assert SIZES.WORTH_A_FIELD < len(faces) * n * n < 2_000_000
    assert _points(s._sampled(d, faces, [], 20.0)) < 0.3 * len(faces) * n * n


def test_a_field_with_few_points_is_left_as_it_was(model):
    faces = _plate_and_studs(1)
    s = _sizer()
    d = s.f.add("Distance")
    s.f.setNumbers(d, "SurfacesList", faces)
    assert s._sampled(d, faces, [], 100.0) == d
    assert s.f.getNumber(d, "Sampling") == s._sampling(2, faces, 100.0)


def test_the_split_field_sizes_the_mesh_as_the_whole_one_did(model, monkeypatch):
    faces = _plate_and_studs(40)
    counts = []
    for bound in (10 ** 12, 0):
        monkeypatch.setattr(SIZES, "WORTH_A_FIELD", bound)
        s = _sizer()
        d = s.f.add("Distance")
        s.f.setNumbers(d, "SurfacesList", faces)
        th = s._threshold(s._sampled(d, faces, [], 20.0), 20.0, 80.0, 0.0, 200.0, True)
        s.f.setAsBackgroundMesh(th)
        for o in ("MeshSizeFromPoints", "MeshSizeExtendFromBoundary"):
            gmsh.option.setNumber(f"Mesh.{o}", 0)
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)
        counts.append(len(gmsh.model.mesh.getNodes()[0]))
    assert abs(counts[0] - counts[1]) <= 0.03 * counts[0]


def test_a_face_smaller_than_the_spacing_is_its_corners(model):
    gmsh.model.occ.addBox(0, 0, 0, 100, 100, 100)
    gmsh.model.occ.addBox(50, 50, 200, 0.001, 0.001, 0.001)
    gmsh.model.occ.synchronize()
    faces = [t for _d, t in gmsh.model.getEntities(2)]
    s = _sizer()
    d = s.f.add("Distance")
    s.f.setNumbers(d, "SurfacesList", faces)
    assert s._sampled(d, faces, [], 5.0) == d
    assert len(s.f.getNumbers(d, "SurfacesList")) == 6 and len(s.f.getNumbers(d, "PointsList")) == 8
