"""A size asked far off the part (engines/gmsh/field_far, 22 Dec): read beside it, in no time, and the same near it."""
from __future__ import annotations

import time

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402
from meshpipeline.engines.gmsh import field_far as FAR  # noqa: E402


@pytest.fixture
def two():
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(10, 0, 0, 10, 10, 10)
    gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
    gmsh.model.occ.synchronize()
    yield gmsh
    gmsh.finalize()


def _sizes(g, samples: int = 20) -> int:
    f = g.model.mesh.field
    d = f.add("Distance")
    f.setNumbers(d, "SurfacesList", [1])
    f.setNumber(d, "Sampling", samples)
    t = f.add("Threshold")
    for k, v in (("InField", d), ("SizeMin", 0.5), ("SizeMax", 4.0), ("DistMin", 0.0), ("DistMax", 12.0)):
        f.setNumber(t, k, v)
    c = f.add("Constant")
    f.setNumber(c, "VIn", 1.0)
    f.setNumber(c, "VOut", 1e22)
    f.setNumbers(c, "VolumesList", [2])
    f.setNumber(c, "IncludeBoundary", 1)
    top = f.add("Min")
    f.setNumbers(top, "FieldsList", [t, c])
    return top


def test_near_the_part_every_size_and_the_mesh_are_the_same(two):
    top = _sizes(two)
    near = FAR.near(two, top)
    x = np.random.default_rng(1).uniform(-15, 35, (500, 3))
    assert near != top and np.allclose(SIZES.field_at(two, near, x), SIZES.field_at(two, top, x), rtol=1e-9)
    counts = []
    for field in (top, near):       # (a part's own size, read by the body it is asked on, stands too)
        two.model.mesh.clear()
        two.model.mesh.field.setAsBackgroundMesh(field)
        two.model.mesh.generate(2)
        counts.append([len(two.model.mesh.getElementsByType(2, s)[0]) for _d, s in two.model.getEntities(2)])
    assert counts[0] == counts[1]


def test_with_many_threads_no_size_is_another_ones(two):
    """gmsh stopped every face of a part on "Wrong mesh element size lc = 0": a bound of this reader stood in a cylinder
    region's formula, read by another thread at that moment."""
    f = two.model.mesh.field
    for i in range(6):
        two.model.occ.addBox(30.0 * (i + 1), 0, 0, 20, 20, 20)
    two.model.occ.synchronize()
    m = f.add("MathEval")
    f.setString(m, "F", "1+min(1,max(0,x/80))+min(1,max(0,y/50))")
    top = f.add("Min")
    f.setNumbers(top, "FieldsList", [m, _sizes(two)])
    f.setAsBackgroundMesh(FAR.near(two, top))
    for k in ("General.NumThreads", "Mesh.MaxNumThreads1D", "Mesh.MaxNumThreads2D"):
        two.option.setNumber(k, 8)
    for k in ("MeshSizeFromPoints", "MeshSizeFromCurvature", "MeshSizeExtendFromBoundary"):
        two.option.setNumber("Mesh." + k, 0)
    two.model.mesh.generate(2)


def test_a_place_that_is_no_place_costs_no_more_than_one_beside_the_part(two):
    top = _sizes(two, samples=700)
    near = FAR.near(two, top)
    SIZES.field_at(two, top, [[5.0, 5.0, 5.0]])
    took = []
    for field in (top, near):
        t = time.perf_counter()
        SIZES.field_at(two, field, np.full((40, 3), 1e22))
        took.append(time.perf_counter() - t)
    assert took[1] < took[0] / 5


def test_sizes_that_are_no_distance_are_left_alone_and_the_sizes_in_force_are_the_near_ones(two):
    f = two.model.mesh.field
    c = f.add("Constant")
    assert FAR.near(two, c) == c
    top = _sizes(two)
    SIZES.set_background(two, top)
    assert f.getType(SIZES.in_force()) == "Param" and SIZES.in_force() == SIZES.background_now()
    SIZES.set_background(two, None)
