# Responsibility: Verify a local change on a bonded assembly (22 Dec: every re-lay on one was refused, and its nodes
# were put on the wrong CAD faces) and that one bad node move does not cost an area its other moves.
# Boundaries: two small bonded blocks made with gmsh here, and a synthetic cube; the single-body behaviour is
# test_fea_region_tools and test_region_move_nodes.
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engines.gmsh import fea_region_tools as RT  # noqa: E402
from meshpipeline.engines.gmsh.abaqus_deck import from_gmsh  # noqa: E402


@pytest.fixture(scope="module")
def bonded(tmp_path_factory):
    """A 20 x 20 x 6 mm plate with a hole and a 10 x 10 x 8 mm block standing on it, read and meshed as a build does."""
    step = tmp_path_factory.mktemp("two") / "two.step"
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("drawn")
    plate = gmsh.model.occ.addBox(0, 0, 0, 20, 20, 6)
    hole = gmsh.model.occ.addCylinder(3, 3, -1, 0, 0, 8, 1.5)
    gmsh.model.occ.cut([(3, plate)], [(3, hole)])
    gmsh.model.occ.addBox(7, 7, 6, 10, 10, 8)
    gmsh.model.occ.synchronize()
    gmsh.write(str(step))
    gmsh.model.remove()
    assert GF.load(gmsh, str(step))["bonded"]
    gmsh.option.setNumber("Mesh.MeshSizeMax", 2.0)
    gmsh.model.mesh.generate(3)
    gmsh.model.mesh.setOrder(2)
    mesh = from_gmsh(gmsh, [t for _d, t in gmsh.model.getEntities(3)], by_tag=True)
    mesh.xyz = np.asarray(mesh.xyz, float) * 1e-3
    gmsh.model.remove()
    cad = RT.Cad(step, load=lambda: GF.load(gmsh, str(step)))
    yield mesh, cad
    cad.close()
    gmsh.finalize()


def test_the_cad_a_change_reads_names_the_faces_as_the_mesh_does(bonded):
    mesh, cad = bonded
    ix = RT._Ix(mesh)
    assert cad.faces == set(mesh.faces)
    for t in mesh.faces:
        X = ix.X[np.unique(ix.T[ix.tag == t])]
        assert np.linalg.norm(cad.project(t, X) - X, axis=1).max() < 1e-8


def test_a_finer_spot_across_the_bond_is_made_in_both_bodies(bonded):
    mesh, cad = bonded
    core = RT.region_from_ball(mesh, np.array([7, 7, 6]) * 1e-3, 0.004)
    vol = np.asarray(mesh.element_volume)
    assert len(set(vol[sorted(core.elements)].tolist())) == 2
    reg = RT.with_room(mesh, core, 0.0009)
    res = RT.apply_tool(mesh, cad, "remesh_size", {"region": reg, "core": core, "size_mm": 0.9})
    assert res.ok and res.frozen_ok, res.note
    assert res.limits_after["inverted"] == 0 and len(res.mesh.elements) > len(mesh.elements)
    assert set(np.asarray(res.mesh.element_volume)[res.touched].tolist()) == set(vol.tolist())
    # still one conformal mesh: a face stands on one element (outside) or two, and each body keeps its volume
    ix = RT._Ix(res.mesh)
    u, c = np.unique(RT._key3(ix.C[:, RT.TET_FACES].reshape(-1, 3), len(ix.X)), return_counts=True)
    skin = np.unique(RT._key3(ix.T, len(ix.X)))
    assert c.max() == 2 and np.isin(u[c == 1], skin).all() and np.isin(skin, u).all()

    def size(m, v):
        i = RT._Ix(m)
        P = i.X[i.C[np.asarray(m.element_volume) == v]]
        return np.einsum("ij,ij->i", np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), P[:, 3] - P[:, 0]).sum() / 6
    for v in set(vol.tolist()):
        assert size(res.mesh, v) == pytest.approx(size(mesh, v), rel=2e-3)


def test_a_wider_area_stays_in_the_body_it_started_in(bonded):
    mesh, _cad = bonded
    vol = np.asarray(mesh.element_volume)
    one = int(np.flatnonzero(vol == vol.max())[0])
    assert set(vol[sorted(RT.grow(mesh, RT.Region(frozenset([one])), 20).elements)].tolist()) == {int(vol.max())}


def test_the_room_a_size_needs_stays_in_the_body_it_was_asked_in(bonded):
    """22 Dec: the room round a finer spot beside a bonded face reached into the next body, whose elements the tool
    then took as this one's: every such fix was refused ("would not meet the kept ones node to node")."""
    mesh, cad = bonded
    vol = np.asarray(mesh.element_volume)
    ball = np.asarray(sorted(RT.region_from_ball(mesh, np.array([9, 9, 6]) * 1e-3, 0.002).elements))
    for v in sorted(set(vol[ball].tolist())):
        core = RT.Region(frozenset(ball[vol[ball] == v].tolist()))
        assert set(vol[sorted(RT.with_room(mesh, core, 0.0006).elements)].tolist()) == {v}
        res = RT.apply_tool(mesh, cad, "remesh_size", {"region": core, "size_mm": 0.8})
        assert "node to node" not in res.note
        assert res.ok, res.note


def test_a_move_past_a_limit_is_put_back_and_the_others_are_kept(bonded):
    mesh, _cad = bonded
    ix = RT._Ix(mesh)
    on = np.zeros(len(ix.X), bool)
    on[ix.T.ravel()] = True
    inner = [v for v in np.unique(ix.C).tolist() if not on[v]]
    a = inner[0]
    near = set(np.unique(ix.C[(ix.C == a).any(axis=1)]).tolist())
    b = next(v for v in inner if not near & set(np.unique(ix.C[(ix.C == v).any(axis=1)]).tolist()))
    Y = ix.X.copy()
    Y[a] += 1e-6                                     # a hair
    Y[b] += 0.02                                     # right out of the part
    rows = np.arange(len(ix.C))
    Z, went = RT._moves_that_hold(ix, None, rows, Y, 2)
    assert went.tolist() == [a]
    assert np.array_equal(Z[b], ix.X[b]) and np.array_equal(Z[a], Y[a])


def test_nodes_moved_together_share_no_element(bonded):
    mesh, _cad = bonded
    ix = RT._Ix(mesh)
    tets, first = RT._node_tets(ix.C, len(ix.X))
    nodes = np.unique(ix.C)
    groups = RT._apart(lambda v: tets[first[v]:first[v + 1]], ix.C, nodes)
    assert sorted(np.concatenate(groups).tolist()) == nodes.tolist()
    for g in groups:
        assert np.isin(ix.C, g).sum(axis=1).max() <= 1


def test_a_face_is_misjoined_by_its_own_nodes_whatever_the_row_order():
    """22 Dec: one triangle on three elements refused every re-lay anywhere on the assembly. A fault is named by its node
    tags, so one the mesh had is known again in the changed mesh, and a new one is not."""
    class Ix:
        def __init__(self, C, T, n):
            self.C, self.T, self.X = np.asarray(C), np.asarray(T).reshape(-1, 3), np.zeros((n, 3))

    class M:
        def __init__(self, ids):
            self.node_ids = np.asarray(ids)

    three = [[0, 1, 2, 3], [0, 1, 2, 4], [0, 1, 2, 5]]
    skin = [f for k in (3, 4, 5) for f in ([0, 1, k], [1, 2, k], [0, 2, k])]
    old = RT._misjoined(Ix(three, skin, 6), M([10, 11, 12, 13, 14, 15]))
    assert old == {(10, 11, 12)}
    turned = [[5 - v for v in row] for row in three]
    assert RT._misjoined(Ix(turned, [[5 - v for v in f] for f in skin], 6), M([15, 14, 13, 12, 11, 10])) == old
    torn = RT._misjoined(Ix(three, skin[1:], 6), M([10, 11, 12, 13, 14, 15]))
    assert torn - old == {(10, 11, 13)}                  # a hole the change made is still one
    assert not RT._misjoined(Ix(three[:2], [*skin[:6]], 6), M([10, 11, 12, 13, 14, 15]))
