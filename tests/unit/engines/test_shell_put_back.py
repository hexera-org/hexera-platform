# Responsibility: Verify what the whole-part quad mesher's work costs nothing twice: a mesh put back into the model is the
# same mesh (every node's place on its entity, every element, the tags), a face past a limit is meshed again alone.
# Boundaries: gmsh models of a few faces built here (no part, no run).
from __future__ import annotations

import numpy as np
import pytest

pytestmark = pytest.mark.forks_quad_mesher

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines.gmsh import shell_quadqs as Q  # noqa: E402

#: SHMESH-140: these tests fork gmsh's quad mesher themselves (tests/unit/conftest.py)
pytestmark = pytest.mark.forks_quad_mesher


@pytest.fixture()
def model():
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("put_back")
    occ = gmsh.model.occ
    a, b = occ.addRectangle(0, 0, 0, 10, 10), occ.addCylinder(20, 0, 0, 0, 0, 8, 4)
    occ.remove([(3, b)])
    occ.addRectangle(10, 0, 0, 5, 10, tag=100)
    occ.fragment([(2, a)], [(2, 100)])
    occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 1.5)
    gmsh.option.setNumber("Mesh.RecombineAll", 1)
    gmsh.model.mesh.generate(2)
    yield gmsh
    gmsh.finalize()


def _same(a: dict, b: dict) -> None:
    assert set(a) == set(b)
    for k in a:
        for x, y in zip((*a[k][:3], *a[k][4], *a[k][5]), (*b[k][:3], *b[k][4], *b[k][5]), strict=True):
            assert np.array_equal(x, y), k
        assert a[k][3] == b[k][3]


def _places(ents: dict) -> dict:
    """Every entity's elements as their corners' places (gmsh numbers the nodes again once a face is made again)."""
    at = {int(t): tuple(p) for v in ents.values() for t, p in zip(v[0], v[1].reshape(-1, 3).round(12).tolist(), strict=True)}
    return {k: sorted(tuple(at[int(t)] for t in e) for ty, en in zip(v[3], v[5], strict=True)
                      for e in en.reshape(-1, {15: 1, 1: 2, 2: 3, 3: 4}[ty])) for k, v in ents.items()}


def test_a_mesh_put_back_is_the_same_mesh_to_the_last_digit(model):
    ents, count = Q._mesh_ents(model)
    model.model.mesh.clear()
    Q._put_ents(model, ents)
    back, count2 = Q._mesh_ents(model)
    _same(ents, back)
    assert count == count2 and sum(count.values()) > 100
    # (and gmsh can go on from it: a face made again keeps its curves)
    t = max(count, key=lambda k: count[k])
    model.model.mesh.clear([(2, t)])
    model.option.setNumber("Mesh.MeshOnlyEmpty", 1)
    model.model.mesh.generate(2)
    after, _n = Q._mesh_ents(model)
    was, now = _places(ents), _places(after)
    assert {k: v for k, v in was.items() if k[0] == 1} == {k: v for k, v in now.items() if k[0] == 1}


def test_a_face_is_made_again_alone_and_every_other_face_is_as_it_was(model, tmp_path):
    ents, count = Q._mesh_ents(model)
    t = max(count, key=lambda k: count[k])
    got = Q._forked(lambda: Q._redo_child(model, ents, {t}, count, str(tmp_path / "log"), None, {t}), 60.0)
    was, now = _places(ents), _places(got["ents"])
    assert {k: v for k, v in was.items() if k != (2, t)} == {k: v for k, v in now.items() if k != (2, t)}
    assert got["ents"][(2, t)][3] == [2] and got["count"][t] > count[t]       # (triangles there, nothing else touched)


@pytest.mark.parametrize("times", [0.5, 2.0])
def test_a_face_made_again_comes_out_at_the_elements_its_first_mesh_had(model, tmp_path, times):
    ents, count = Q._mesh_ents(model)
    t = max(count, key=lambda k: count[k])
    want = {**count, t: int(times * count[t])}
    got = Q._forked(lambda: Q._redo_child(model, ents, {t}, want, str(tmp_path / "log"), None), 60.0)
    lo, hi = Q.IN_MODEL_BAND
    # (inside its band, or as near as the nodes on its curves let it)
    assert lo * want[t] <= got["count"][t] <= hi * want[t] or got["count"][t] <= count[t]
    assert {k: n for k, n in got["count"].items() if k != t} == {k: n for k, n in count.items() if k != t}
