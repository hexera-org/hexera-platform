# Responsibility: Verify that the filled mesh a stopped build keeps comes back node for node on the part read again, that Opus's own
#   script works on it, that a build goes on from it only when nothing else changed, and that a mesher that dies after the fill is
#   told as that step.
# Boundaries: gmsh in this process on small parts of its own; the script's jail for real where this machine has one.
# Collaborates with: meshpipeline.engineer.filled.
from __future__ import annotations

import importlib.util
import json

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")


@pytest.fixture
def model():
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield gmsh
    gmsh.finalize()


def _two_parts(gmsh) -> None:
    """A block with a hole and a plate on it, sharing their face."""
    gmsh.clear()
    occ = gmsh.model.occ
    block = occ.cut([(3, occ.addBox(0, 0, 0, 20, 20, 10))], [(3, occ.addCylinder(10, 10, -1, 0, 0, 12, 4))])[0]
    occ.fragment(block, [(3, occ.addBox(0, 0, 10, 20, 20, 4))])
    occ.synchronize()


def _filled(gmsh) -> None:
    _two_parts(gmsh)
    gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
    gmsh.model.mesh.generate(3)


def _as_it_is(gmsh) -> dict:
    tags, xyz, _u = gmsh.model.mesh.getNodes()
    els, nodes = gmsh.model.mesh.getElementsByType(4)
    order = np.argsort(tags)
    return {"tags": np.asarray(tags)[order], "xyz": np.asarray(xyz).reshape(-1, 3)[order],
            "tets": dict(zip(els.tolist(), map(tuple, np.asarray(nodes).reshape(-1, 4).tolist()), strict=True))}


def test_the_fill_comes_back_node_for_node_on_the_part_read_again(model, tmp_path):
    from meshpipeline.engineer import filled as F
    _filled(model)
    was = _as_it_is(model)
    assert F.keep(model, tmp_path, "a step") and F.kept(tmp_path)
    _two_parts(model)
    assert F.restore(model, tmp_path)
    now = _as_it_is(model)
    assert (was["tags"] == now["tags"]).all() and np.allclose(was["xyz"], now["xyz"]) and was["tets"] == now["tets"]
    # (and gmsh does not mesh its faces again)
    from meshpipeline.engineer.gmsh_prep import surface_once
    surface_once(model)
    assert (_as_it_is(model)["tags"] == was["tags"]).all()


def test_a_part_that_changed_does_not_take_the_fill(model, tmp_path):
    from meshpipeline.engineer import filled as F
    _filled(model)
    F.keep(model, tmp_path)
    model.clear()
    model.model.occ.addBox(0, 0, 0, 20, 20, 10)
    model.model.occ.synchronize()
    assert not F.restore(model, tmp_path) and not len(model.model.mesh.getNodes()[0])
    assert not F.restore(model, tmp_path / "nothing")


def test_a_held_fill_undoes_what_was_done_to_it(model):
    from meshpipeline.engineer import filled as F
    _filled(model)
    was, held = _as_it_is(model), F.hold(model)
    model.option.setNumber("Mesh.SubdivisionAlgorithm", 2)
    model.model.mesh.refine()
    assert len(model.model.mesh.getElementsByType(5)[0])
    held()
    now = _as_it_is(model)
    assert was["tets"] == now["tets"] and np.allclose(was["xyz"], now["xyz"]) and not len(model.model.mesh.getElementsByType(5)[0])


def test_a_build_goes_on_from_the_fill_only_when_the_fix_is_all_that_changed(tmp_path):
    from meshpipeline.engineer import filled as F
    size = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 3}
    fix = {"id": "C2", "op": "fix_split", "how": "script", "code": "x", "base": "b1"}
    b1 = tmp_path / "builds" / "b1"
    b1.mkdir(parents=True)
    (b1 / "job.json").write_text(json.dumps({"controls": [size]}))
    assert F.base_of(tmp_path, [size, fix], "fix_split") is None            # (nothing was kept)
    np.savez(b1 / F.FILE, stage=np.array(""))
    assert F.base_of(tmp_path, [size, fix], "fix_split") == b1
    assert F.base_of(tmp_path, [size, fix], "fix_curving") is None
    assert F.base_of(tmp_path, [{**size, "size_mm": 2}, fix], "fix_split") is None
    assert F.base_of(tmp_path, [size], "fix_split") is None


def test_a_mesher_that_dies_after_the_fill_is_told_as_that_step(model, tmp_path):
    from meshpipeline.engineer import filled as F
    assert F.died(tmp_path, "killed") is None
    _filled(model)
    F.keep(model, tmp_path)
    assert F.died(tmp_path, "killed") is None                               # (kept for no step that was running)
    F.keep(model, tmp_path, "splitting")
    stop = F.died(tmp_path, "killed by signal 11")
    assert stop.kind == "crash" and "splitting" in str(stop) and "signal 11" in str(stop)
    assert stop.more == {"stage": "splitting", **F.KEPT}


def _jailed() -> bool:
    from meshpipeline.sandbox import picture_jail
    return picture_jail.available()[0]


def test_a_script_works_on_the_filled_mesh_in_its_own_numbers(model):
    if not _jailed():
        pytest.skip("this machine cannot lock a script down")
    from meshpipeline.engineer import filled as F
    _filled(model)
    was = _as_it_is(model)
    inside = [int(t) for _d, v in model.model.getEntities(3) for t in model.model.mesh.getNodes(3, v)[0]]
    n = inside[0]
    said = F.scripted(model, f"p = gmsh.model.mesh.getNode({n})[0]; gmsh.model.mesh.setNode({n}, (p + 0.01).tolist(), [])\n"
                             "print(len(PLACES), sorted(t for d, t in gmsh.model.getEntities(3)))", places=[[1.0, 2.0, 3.0]])
    now = _as_it_is(model)
    assert "1 [1, 2]" in said and was["tets"] == now["tets"]
    moved = np.linalg.norm(now["xyz"] - was["xyz"], axis=1)
    assert set(now["tags"][moved > 1e-6].tolist()) == {n}


def test_a_script_that_stops_or_loses_a_part_is_refused_with_why(model):
    if not _jailed():
        pytest.skip("this machine cannot lock a script down")
    from meshpipeline.engineer import filled as F
    _filled(model)
    with pytest.raises(RuntimeError, match="no such thing"):
        F.scripted(model, "raise ValueError('no such thing')")
    with pytest.raises(RuntimeError, match="P2 holds 0 mm3"):
        F.scripted(model, "gmsh.model.mesh.clear([(3, 2)])")


def test_a_script_works_on_a_part_that_is_triangles_alone(model, tmp_path):
    if not _jailed():
        pytest.skip("this machine cannot lock a script down")
    from meshpipeline.engineer import filled as F
    model.model.occ.addBox(0, 0, 0, 5, 5, 5)
    model.model.occ.synchronize()
    model.model.mesh.generate(2)
    model.write(str(tmp_path / "box.stl"))
    model.clear()
    model.merge(str(tmp_path / "box.stl"))
    model.model.mesh.classifySurfaces(0.7)
    model.model.mesh.createGeometry()
    model.model.geo.addVolume([model.model.geo.addSurfaceLoop([t for _d, t in model.model.getEntities(2)])])
    model.model.geo.synchronize()
    model.model.mesh.generate(3)
    n = len(model.model.mesh.getElementsByType(4)[0])
    # (one that only reads the mesh changes nothing, and says all it printed; inside() measures on the triangles)
    with pytest.raises(RuntimeError, match="counts as a look") as got:
        F.scripted(model, "print('seen', len(gmsh.model.mesh.getElementsByType(4)[0]), inside([[2.5, 2.5, 2.5], [9, 9, 9]]).tolist(), PART)")
    assert got.value.looked and f"seen {n} [True, False] None" in str(got.value)
    move = "n, x, _ = gmsh.model.mesh.getNodes(3, gmsh.model.getEntities(3)[0][1])\ngmsh.model.mesh.setNode(int(n[0]), (x[:3] + 0.01).tolist(), [])"
    assert F.scripted(model, move + "\nprint('moved')") == "; it printed:\nmoved"
    assert len(model.model.mesh.getElementsByType(4)[0]) == n
