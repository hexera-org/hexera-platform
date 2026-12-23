# Responsibility: no part of an assembly is delivered without elements: one gmsh left empty stops the build at that part
#   (engineer/gmsh_prep.generate_volumes), and Opus is asked.
from __future__ import annotations

import json

import pytest

from meshpipeline.engineer import gmsh_prep as P
from meshpipeline.engineer import spot as SPOT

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


def _leaves_the_second_empty(monkeypatch):
    """gmsh fills the first part, leaves the second without a word, and ends normally."""
    real = gmsh.model.mesh.generate

    def generate(dim):
        if dim == 3:
            gmsh.model.setVisibility([(3, 2)], 0)
        real(dim)
    monkeypatch.setattr(gmsh.model.mesh, "generate", generate)


def test_a_part_left_empty_stops_the_build_and_nothing_is_filled_again(two, monkeypatch, tmp_path):
    _leaves_the_second_empty(monkeypatch)
    with pytest.raises(RuntimeError, match="3D mesh failed: gmsh left volume 2 empty") as got:
        P.generate_volumes(gmsh)
    assert P.empty_volumes(gmsh) == [2] == got.value.parts
    stop = SPOT.failed(gmsh, got.value)
    assert (stop.kind, stop.parts) == ("volume", [2]) and "left volume 2 empty" in str(stop)
    SPOT.keep(gmsh, tmp_path)
    SPOT.say(tmp_path, stop, {"parts": [{"id": "P1", "centre_mm": [5, 5, 5]}, {"id": "P2", "centre_mm": [15, 5, 5]}]})
    raw = json.loads((tmp_path / "spot.json").read_text())
    assert raw["parts"] == ["P2"] and raw["at_mm"] == [[15, 5, 5]] and raw["surface_kept"]
    assert not SPOT.ways(raw)["script"].cannot


def test_a_whole_mesh_goes_through(two):
    P.generate_volumes(gmsh)
    assert P.empty_volumes(gmsh) == []
