# Responsibility: a build's mesh.msh is read for its pictures without touching this process's gmsh: gmsh holds one model
#   per process and is not thread-safe, and the run writes its delivery with it while the pictures are made on a thread.
from __future__ import annotations

import threading

import pytest

from meshpipeline.render import stage_views as SV

gmsh = pytest.importorskip("gmsh")


@pytest.fixture
def box_msh(tmp_path):
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("box")
        gmsh.model.occ.addBox(0, 0, 0, 30, 20, 10)
        gmsh.model.occ.synchronize()
        gmsh.model.addPhysicalGroup(2, [t for _d, t in gmsh.model.getEntities(2)], name="skin")
        gmsh.model.addPhysicalGroup(3, [1], name="solid")
        gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
        gmsh.model.mesh.generate(3)
        gmsh.write(str(tmp_path / "mesh.msh"))
        yield tmp_path / "mesh.msh"
    finally:
        gmsh.finalize()


def test_the_views_thread_leaves_the_runs_own_gmsh_model_alone(box_msh, monkeypatch):
    from meshpipeline.engines.gmsh import viewer_surface as VS

    def never(*_a, **_k):
        raise AssertionError("read in the run's own process")

    monkeypatch.setattr(VS, "read_msh", never)
    gmsh.model.add("the run's own")
    gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
    gmsh.model.occ.synchronize()
    got: list = []
    th = threading.Thread(target=lambda: got.append(SV.read_build(box_msh, scale_hint=37.4)))
    th.start()
    while th.is_alive():                # the run goes on using gmsh meanwhile
        gmsh.model.mesh.generate(2)
        gmsh.model.mesh.clear()
    th.join()
    assert got[0] is not None and len(got[0].points) > 20
    assert gmsh.model.getCurrent() == "the run's own"


def test_a_mesh_that_cannot_be_read_gives_no_views(tmp_path):
    (tmp_path / "mesh.msh").write_text("not a mesh")
    assert SV.read_build(tmp_path / "mesh.msh") is None
