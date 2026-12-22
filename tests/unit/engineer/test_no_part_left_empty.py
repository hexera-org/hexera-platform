# Responsibility: no part of an assembly is delivered without elements: one gmsh left empty is filled on its own, and one
#   that stays empty fails the build by name (engineer/gmsh_prep.fill_empty).
from __future__ import annotations

import pytest

from meshpipeline.engineer import gmsh_prep as P

gmsh = pytest.importorskip("gmsh")


@pytest.fixture
def two():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(10, 0, 0, 10, 10, 10)
    gmsh.model.occ.fragment([(3, 1)], [(3, 2)])
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 4)
    yield gmsh
    gmsh.finalize()


def _count(t):
    return sum(len(e) for e in gmsh.model.mesh.getElements(3, t)[1])


def _only_first():
    gmsh.model.mesh.generate(2)
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
    gmsh.model.setVisibility([(3, 1)], 1, recursive=True)
    gmsh.model.mesh.generate(3)
    gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 0)


def test_a_part_left_empty_is_filled_on_its_own_and_the_rest_is_kept(two):
    _only_first()
    kept, faces = _count(1), len(gmsh.model.mesh.getElements(2)[1][0])
    assert kept and P.empty_volumes(gmsh) == [2]
    P.fill_empty(gmsh)
    assert P.empty_volumes(gmsh) == [] and _count(2) and _count(1) == kept
    assert len(gmsh.model.mesh.getElements(2)[1][0]) == faces
    assert gmsh.option.getNumber("Mesh.MeshOnlyVisible") == 0


def test_a_part_that_stays_empty_fails_the_build_by_name(two, monkeypatch):
    _only_first()
    monkeypatch.setattr(gmsh.model.mesh, "generate", lambda _d: None)
    with pytest.raises(RuntimeError, match="3D mesh failed: gmsh left volume 2 empty"):
        P.fill_empty(gmsh)
