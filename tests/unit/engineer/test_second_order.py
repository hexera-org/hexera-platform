"""The quadratic mesh made fast is gmsh's own, node for node (engineer/second_order), and what else a build no longer does
twice: the prepared part, the faces' neighbours, the arrays kept."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402
from meshpipeline.engineer import second_order as SECOND  # noqa: E402

TET10 = 11


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
    gmsh.option.setNumber("General.NumThreads", 1)
    yield gmsh
    gmsh.finalize()


def _one():
    gmsh.model.occ.addSphere(0, 0, 0, 10)


def _bonded():
    a = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 10, 6)
    b = gmsh.model.occ.addCylinder(0, 0, 10, 0, 0, 10, 6)
    c = gmsh.model.occ.addBox(4, -3, 5, 10, 6, 10)
    gmsh.model.occ.fragment([(3, a)], [(3, b), (3, c)])


def _corners():
    """Every element as its own nodes' places, by volume and element number (node numbers may differ)."""
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    X = np.zeros((int(max(tags)) + 1, 3))
    X[np.asarray(tags, dtype=int)] = np.asarray(xyz).reshape(-1, 3)
    out = {}
    for _d, v in gmsh.model.getEntities(3):
        els, nodes = gmsh.model.mesh.getElementsByType(TET10, v)
        order = np.argsort(els)
        out[v] = X[np.asarray(nodes, dtype=int).reshape(-1, 10)[order]]
    return out, len(tags)


def _mesh(shape, make, straight=0):
    gmsh.clear()
    shape()
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
    gmsh.option.setNumber("Mesh.SecondOrderLinear", straight)
    gmsh.model.mesh.generate(3)
    make()
    return _corners()


@pytest.mark.parametrize("shape", [_one, _bonded])
@pytest.mark.parametrize("straight", [0, 1])
def test_the_same_mesh_as_gmsh(model, shape, straight):
    want, n = _mesh(shape, lambda: gmsh.model.mesh.setOrder(2), straight)
    got, m = _mesh(shape, lambda: SECOND.make(gmsh), straight)
    assert m == n and want.keys() == got.keys()
    for v in want:
        assert len(want[v]) and np.allclose(want[v], got[v], atol=1e-9)


def test_trouble_part_way_leaves_it_to_gmsh(model, monkeypatch):
    want, n = _mesh(_bonded, lambda: gmsh.model.mesh.setOrder(2))

    def broken(*_a):
        raise RuntimeError("no")
    monkeypatch.setattr(SECOND, "_joined", broken)
    got, m = _mesh(_bonded, lambda: SECOND.make(gmsh))
    assert m == n
    for v in want:
        assert np.allclose(want[v], got[v], atol=1e-9)


def test_it_can_be_made_straight_again(model):
    def twice():
        SECOND.make(gmsh)
        gmsh.model.mesh.setOrder(1)
        gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
        SECOND.make(gmsh)
    want, n = _mesh(_bonded, lambda: gmsh.model.mesh.setOrder(2), 1)
    got, m = _mesh(_bonded, twice)
    assert m == n
    for v in want:
        assert np.allclose(want[v], got[v], atol=1e-9)


def test_kept_arrays_read_back(tmp_path):
    a = {"x": np.arange(30, dtype=float).reshape(10, 3), "n": np.arange(5), "none": np.zeros((0, 3))}
    GF.keep_arrays(tmp_path / "a.npz", a)
    with np.load(tmp_path / "a.npz") as z:
        assert sorted(z.files) == sorted(a)
        assert all(np.array_equal(z[k], v) and z[k].dtype == v.dtype for k, v in a.items())


def _faces():
    return {t: (gmsh.model.getType(2, t), np.round(gmsh.model.getBoundingBox(2, t), 5).tolist())
            for _d, t in gmsh.model.getEntities(2)}


def test_a_build_takes_the_part_the_scene_prepared(model, tmp_path, monkeypatch):
    _bonded()
    gmsh.model.occ.synchronize()
    cad = tmp_path / "part.brep"
    gmsh.write(str(cad))
    gmsh.clear()
    GF.load(gmsh, str(cad), 1000.0, keep=tmp_path)            # (metres: rewritten in millimetres)
    first = _faces()
    assert (tmp_path / PREP.KEPT_BREP).exists()
    gmsh.clear()
    with monkeypatch.context() as m:
        m.setattr(PREP, "to_mm", lambda *_a: pytest.fail("prepared twice"))
        GF.load(gmsh, str(cad), 1000.0, kept=tmp_path)
    assert _faces() == first
    gmsh.clear()                                              # another unit: prepared for itself
    GF.load(gmsh, str(cad), 10.0, kept=tmp_path)
    assert _faces() != first
    (tmp_path / PREP.KEPT_BREP).write_bytes(b"not a part")    # a broken file: prepared again
    gmsh.clear()
    GF.load(gmsh, str(cad), 1000.0, kept=tmp_path)
    assert _faces() == first


def test_nearly_equal_automatic_sizes_share_one_field():
    got = SIZES.like_sizes({(1.0, 5.0): [1], (1.02, 5.0): [2, 3], (1.03, 5.0): [4], (2.0, 5.0): [5], (1.01, 6.0): [6]})
    assert sorted(map(sorted, got.values())) == [[1, 2, 3, 4], [5], [6]]
    assert (2.0, 5.0) in got and (1.01, 6.0) in got                # alone: exactly the size it had
    size = next(s for (s, u), f in got.items() if 1 in f)
    assert 1.0 < size < 1.03
    assert SIZES.like_sizes({}) == {}
