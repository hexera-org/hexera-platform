# Responsibility: a surface meshed again keeps what the part shows, whatever its size: how far it may stand off and which
#   folds are edges are measured on the surface itself, a lost feature is seen, and a finer size asked at one place gets there.
# Boundaries: parts drawn by gmsh here; the remesher itself only where its program is on the machine.
# Collaborates with: meshpipeline.engineer.surface_detail, surface_remesh, gmsh_sizes (Sizer.on_faces, regions_again).
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.cad.alpha_wrap import remesh as MMG
from meshpipeline.engineer import surface_detail as DETAIL
from meshpipeline.engineer import surface_remesh as RE

gmsh = pytest.importorskip("gmsh")

#: the holes of the plate below, in its own units: middle, radius
THROUGH, BLIND = ((200.0, 300.0), 3.0), ((700.0, 150.0), 2.0)
SCALES = (0.05, 1.0, 100.0)


@pytest.fixture(autouse=True)
def g():
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    yield
    gmsh.finalize()


def _plate(k: float, long: float = 1000.0):
    """The CAD kernel's triangles of a plate `long` x 600 x 40 with a 6 mm hole through it, a 4 mm blind one and a rib
    1.5 mm thick, all of it times k: (points, triangles, the face of each)."""
    from meshpipeline.cad.triangle_solid import weld
    from meshpipeline.engineer import kernel_surface as KERNEL
    from meshpipeline.engineer.gmsh_facts import kernel_triangles

    occ = gmsh.model.occ
    gmsh.clear()
    slab = occ.addBox(0, 0, 0, long * k, 600 * k, 40 * k)
    holes = [occ.addCylinder(c[0] * k, c[1] * k, z * k, 0, 0, h * k, r * k)
             for (c, r), z, h in ((THROUGH, -1, 50), (BLIND, 34, 10))]
    cut, _m = occ.cut([(3, slab)], [(3, h) for h in holes])
    occ.fuse(cut, [(3, occ.addBox(400 * k, 100 * k, 39 * k, 1.5 * k, 400 * k, 31 * k))])
    occ.synchronize()
    box = np.array(gmsh.model.getBoundingBox(-1, -1))
    faces, _off = kernel_triangles(gmsh, float(np.linalg.norm(box[3:] - box[:3])), DETAIL.sag(12) * 60 * k)
    drawn = KERNEL._one_corner(np.concatenate([q[t] for q, t in faces.values()]))
    xyz, tri = weld(drawn)
    assert len(tri) == len(drawn)
    return xyz, KERNEL._outward(xyz, tri), np.concatenate([np.full(len(t), s) for s, (_q, t) in faces.items()])


def _one(size: float):
    return lambda at, _on: np.full(len(at), size)


def _hole(xyz, tri, face, k, hole):
    """The faces with every corner on the hole's wall."""
    (cx, cy), r = hole
    on = np.abs(np.hypot(xyz[:, 0] - cx * k, xyz[:, 1] - cy * k) - r * k) < 1e-6 * k * 1000
    return [s for s in np.unique(face).tolist() if on[tri[face == s]].all()]


def test_how_far_a_hole_may_be_stood_off_goes_by_the_hole_not_by_the_part():
    """A share of the whole part let a 10 m plate's surface stand 5 mm off: more than the hole's own radius."""
    off = []
    for k, long in ((1.0, 1000.0), (1.0, 10000.0), (0.05, 1000.0), (100.0, 1000.0)):
        xyz, tri, face = _plate(k, long)
        d = DETAIL.Detail(xyz, tri, face, _one(60 * k), points_per_circle=12)
        wall = [d.off[s] / k for s in _hole(xyz, tri, face, k, THROUGH)]
        assert wall and max(wall) < 0.05 * THROUGH[1], (k, long, wall)
        off.append(max(wall))
    assert np.allclose(off, off[0], rtol=1e-3), off


def test_the_turn_past_which_a_fold_is_an_edge_is_read_from_the_part():
    # a drum of 40 flats: they turn 9 degrees, its two rims 90
    n = 40
    a = 2 * np.pi * np.arange(n) / n
    ring = np.column_stack([np.cos(a), np.sin(a)])
    xyz = np.vstack([np.column_stack([ring, np.zeros(n)]), np.column_stack([ring, np.ones(n)]), [[0, 0, 0], [0, 0, 1]]])
    i, j = np.arange(n), (np.arange(n) + 1) % n
    tri = np.vstack([np.column_stack([i, j, n + j]), np.column_stack([i, n + j, n + i]),
                     np.column_stack([j, i, np.full(n, 2 * n)]), np.column_stack([n + i, n + j, np.full(n, 2 * n + 1)])])
    _pair, turn, _across, long = DETAIL.folds(xyz, tri)
    best, *more = DETAIL.edge_folds(turn, long, 12)
    assert 9 < best < 90 and abs(best - np.sqrt(9 * 90)) < 3 and more == [30.0]
    # folds of every angle (a scan): no line to be read, so an edge turns more than two elements of a circle do
    spread = np.radians(np.linspace(1, 120, 5000))
    assert DETAIL.edge_folds(spread, np.ones(5000), 12) == (30.0,)
    assert DETAIL.edge_folds(spread, np.ones(5000), 24) == (15.0,)


@pytest.mark.parametrize("k", SCALES)
def test_a_hole_that_is_gone_is_seen_at_every_scale(k):
    xyz, tri, face = _plate(k)
    d = DETAIL.Detail(xyz, tri, face, _one(60 * k), points_per_circle=12)
    assert not len(DETAIL.lost(xyz, tri, d, xyz, tri))
    gone = _hole(xyz, tri, face, k, BLIND)
    closed = xyz.copy()                             # the blind hole drawn together to its axis: 0.0003% of the volume
    at = np.unique(tri[np.isin(face, gone)])
    closed[at, :2] = np.array(BLIND[0]) * k
    lost = DETAIL.lost(xyz, tri, d, closed, tri)
    assert set(np.unique(face[lost]).tolist()) & set(gone)


def test_a_patch_of_two_long_triangles_has_the_radius_they_turn_by():
    """(22 Dec, a propeller: read over neighbours it has none of, its radius came out 0 and it was held to nothing.)"""
    xyz = np.array([[0, 0, 0], [180, 0, 0], [90, 12, 0], [90, -12, 3]], dtype=float)
    d = DETAIL.Detail(xyz, np.array([[0, 1, 2], [1, 0, 3]]), np.array([1, 1]), _one(36.0), points_per_circle=12)
    assert 20 < d.radius.min() < 100 and d.off[1] > 0.5


def test_a_hair_off_the_edge_of_a_face_is_no_feature_lost_and_a_bump_without_edges_is():
    n = 60
    x, y = np.meshgrid(np.linspace(0, 60, n + 1), np.linspace(0, 60, n + 1), indexing="ij")
    bump = 4.0 * np.exp(-((x - 30) ** 2 + (y - 30) ** 2) / 8.0)                 # smooth, on 1% of the face
    i = np.arange((n + 1) ** 2).reshape(n + 1, n + 1)
    a, b, c, e = (i[:-1, :-1].ravel(), i[1:, :-1].ravel(), i[1:, 1:].ravel(), i[:-1, 1:].ravel())
    tri = np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, e])])
    xyz = np.column_stack([x.ravel(), y.ravel(), bump.ravel()])
    d = DETAIL.Detail(xyz, tri, np.ones(len(tri), dtype=int), _one(2.0), points_per_circle=12)
    assert len(d.off) == 1 and int(d.patch.max()) == 0
    flat = xyz.copy()
    flat[:, 2] = 0.0
    assert len(DETAIL.lost(xyz, tri, d, flat, tri))
    hair = xyz.copy()
    at = np.argmin(np.hypot(xyz[:, 0], xyz[:, 1]))                              # one corner of the face, a little off
    hair[at, 2] -= 1.5
    assert (DETAIL.beyond(xyz[tri].mean(axis=1), d.lost_at, hair, tri)).any()
    assert not len(DETAIL.lost(xyz, tri, d, hair, tri))


def test_triangles_cut_smaller_do_not_read_as_a_tighter_curve():
    xyz, tri, face = _plate(1.0)

    def sizes(at, _on):
        far = np.hypot(at[:, 0] - BLIND[0][0], at[:, 1] - BLIND[0][1])
        return np.minimum(60.0, 1.0 + 0.3 * np.maximum(0.0, far - 10.0))
    d = DETAIL.Detail(xyz, tri, face, sizes, points_per_circle=12)
    x, u, g, of, whole = RE._cut_fine(xyz, tri, face, sizes, 60.0)
    assert whole and len(u) > 5 * len(tri) and np.array_equal(g, face[of])
    fine = DETAIL.Detail(x, u, g, sizes, points_per_circle=12, whole=(d, of))
    assert min(fine.off.values()) > 0.3 * min(d.off.values())
    assert fine.size.min() == pytest.approx(1.0) and fine.size.max() <= 60.0


def test_a_face_that_runs_out_to_nothing_is_not_held_to_its_edge_and_a_thin_fin_is_to_its_wall():
    n = 40
    x = np.linspace(0, 100, n + 1)

    def flat(high):                                 # two skins 100 x 20, `high` apart
        q = np.array([[a, b, h] for z in (high(x), 0 * x) for b in (0.0, 20.0) for a, h in zip(x, z, strict=True)])
        i = np.arange(n)
        a, b, c, d = i, i + 1, n + 1 + i, n + 2 + i
        up = np.vstack([np.column_stack([a, b, d]), np.column_stack([a, d, c])])
        return q, np.vstack([up, up[:, ::-1] + 2 * (n + 1)]), np.repeat([1, 2], 2 * n), high(q[up].mean(axis=1)[:, 0])
    for high, held, seen in ((lambda a: 10.0 * a / 100, 0.1 * 0.5, 0.5 * 5.0), (lambda a: 0.2 + 0 * a, 0.1 * 0.2, 0.1)):
        q, t, f, wall = flat(high)
        d = DETAIL.Detail(q, t, f, _one(10.0), points_per_circle=12, walls=np.tile(wall, 2))
        assert d.wall[1] == pytest.approx(held, rel=0.2)                    # (where its two skins meet)
        assert d.lost_at.min() == pytest.approx(min(2 * d.off[1], seen), rel=0.1)


@pytest.mark.parametrize("k", SCALES)
def test_a_fine_place_in_the_middle_of_a_great_triangle_is_found(k):
    """None of the triangle's corners or edges is near it (22 Dec: a finer ball on a plate's face was lost)."""
    xyz = np.array([[0, 0, 0], [100, 0, 0], [0, 100, 0], [100, 100, 0]], dtype=float) * k
    tri = np.array([[0, 1, 2], [1, 3, 2]])
    spot = np.array([28.0, 24.0, 0.0]) * k

    def sizes(at, _on):
        return np.minimum(8.0 * k, 0.5 * k + 0.5 * np.maximum(0.0, np.linalg.norm(at - spot, axis=1) - k))
    x, u, g, of, whole = RE._cut_fine(xyz, tri, np.array([4, 5]), sizes, 8.0 * k)
    assert whole and np.array_equal(g, np.array([4, 5])[of])
    c = x[u]
    long = np.linalg.norm(c - c[:, [1, 2, 0]], axis=2).max(axis=1)
    near = np.linalg.norm(c.mean(axis=1) - spot, axis=1) < k
    assert near.sum() > 10 and long[near].max() <= 0.5 * k and len(u) < 5000
    area = 0.5 * np.linalg.norm(np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0]), axis=1)
    assert area.sum() == pytest.approx(1e4 * k * k)                         # (the same surface, whole)


@pytest.mark.skipif(not MMG.mmgs_binary(), reason="the surface remesher is not on this machine")
@pytest.mark.parametrize("k", SCALES)
def test_small_holes_a_thin_rib_and_a_local_size_come_through_the_remesh_at_every_scale(k):
    xyz, tri, face = _plate(k)

    def sizes(at, _on):
        far = np.linalg.norm(at - np.array([*BLIND[0], 40.0]) * k, axis=1)
        return np.minimum(60.0 * k, 0.4 * k + 0.3 * np.maximum(0.0, far - 10.0 * k))
    p, t, _f, how = RE.remesh(xyz, tri, face, 60.0 * k, sizes=sizes, drawn=False)
    ends = np.unique(np.sort(np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1), axis=0)
    assert len(np.unique(t)) - len(ends) + len(t) == 0, how             # one hole right through: neither closed nor new
    assert abs(RE.volume(p, t) / RE.volume(xyz, tri) - 1) < 1e-3
    for (cx, cy), r in (THROUGH, BLIND):
        far = np.hypot(p[t, 0] / k - cx, p[t, 1] / k - cy)
        assert (np.abs(far - r) < 0.05 * r).all(axis=1).sum() > 20                      # its wall stands
    rib = p[np.unique(t)] / k
    rib = rib[rib[:, 2] > 45]
    assert np.ptp(rib[:, 0]) == pytest.approx(1.5, abs=0.05) and np.ptp(rib[:, 1]) == pytest.approx(400, abs=1)
    long = np.linalg.norm(p[t] - p[np.roll(t, 1, axis=1)], axis=2).mean(axis=1) / k
    near = np.linalg.norm(p[t].mean(axis=1) / k - np.array([*BLIND[0], 40.0]), axis=1) < 8
    assert np.median(long[near]) < 0.6 and long[~near].max() > 20 and "every feature" in how


def test_the_sizes_asked_reach_a_surface_made_without_gmshs_own_faces():
    """A surface remeshed from triangles had one size: every finer size the user asked was dropped (22 Dec)."""
    from meshpipeline.engineer.gmsh_facts import scene_facts
    from meshpipeline.engineer.gmsh_sizes import Sizer
    occ = gmsh.model.occ
    occ.fragment([(3, occ.addBox(0, 0, 0, 100, 100, 100))], [(3, occ.addBox(100, 0, 0, 100, 100, 100))])
    occ.synchronize()
    scene = scene_facts(gmsh)[0]
    at = {tuple(np.round(f["centre_mm"]).astype(int)): f["id"] for f in scene["faces"]}
    left, top, right = at[(0, 50, 50)], at[(50, 50, 100)], at[(200, 50, 50)]
    sizer = Sizer(gmsh, scene)
    field = sizer.run([{"op": "size", "where": ["all"], "size_mm": 10.0}, {"op": "size", "where": ["P2"], "size_mm": 6.0},
                       {"op": "size", "where": [left], "size_mm": 2.0},
                       {"op": "size", "where": [{"sphere": [50, 50, 100, 8]}], "size_mm": 1.0}])
    sizes = sizer.on_faces(field, 10.0)
    where = {left: [0, 50, 50], top: [50, 50, 100], right: [200, 50, 50]}
    got = dict(zip(where, sizes(np.array(list(where.values()), float), np.array([int(s[1:]) for s in where])), strict=True))
    assert got[left] == pytest.approx(2.0, rel=0.1) and got[top] == pytest.approx(1.0, rel=0.1)
    assert got[right] == pytest.approx(6.0, rel=0.1)                   # (a part's own size, on its own faces)
    away = sizes(np.array([[95.0, 95.0, 0.0]]), np.array([int(at[(50, 50, 0)][1:])]))
    assert 5.0 < float(away[0]) <= 10.0
    gmsh.option.setNumber("Mesh.MeshSizeFactor", 0.5)                   # (a count target scales every size)
    assert sizes(np.array([[0.0, 50, 50]]), np.array([int(left[1:])]))[0] == pytest.approx(1.0, rel=0.1)


def test_a_hole_sized_by_hand_is_that_size_on_a_surface_meshed_again():
    """(12 elements round a hole of 3 mm radius are 1.6 to 2.1 mm: the rule holds where nobody named the hole.)"""
    xyz, tri, face = _plate(1.0)
    its = _hole(xyz, tri, face, 1.0, THROUGH)
    on = np.isin(face, its)
    rule = DETAIL.Detail(xyz, tri, face, _one(3.0), points_per_circle=12).natural[on]
    named = DETAIL.Detail(xyz, tri, face, DETAIL.NamedSizes(_one(3.0), frozenset(its)), points_per_circle=12).natural
    assert rule.max() < 2.1 and named[on].min() == pytest.approx(3.0)
    assert named[np.isin(face, _hole(xyz, tri, face, 1.0, BLIND))].min() < 1.4


def test_the_sizes_in_space_are_asked_again_of_the_model_made_anew():
    from meshpipeline.engineer.gmsh_sizes import field_at, regions_again
    gmsh.model.occ.addBox(0, 0, 0, 100, 100, 100)
    gmsh.model.occ.synchronize()
    controls = [{"op": "size", "where": ["all"], "size_mm": 10.0},
                {"op": "size", "where": [{"sphere": [50, 50, 50, 10]}], "size_mm": 1.0},
                {"op": "size", "where": ["F1"], "size_mm": 2.0}]
    field = regions_again(gmsh, controls, 10.0)
    assert field is not None
    entities, nodes = gmsh.model.getEntities(), len(gmsh.model.mesh.getNodes()[0])
    mid, far = field_at(gmsh, field, [[50, 50, 50], [5, 5, 5]])
    assert mid == pytest.approx(1.0) and far >= 10.0
    assert gmsh.model.getEntities() == entities and len(gmsh.model.mesh.getNodes()[0]) == nodes      # (as it was)
    assert regions_again(gmsh, [controls[0], controls[2]], 10.0) is None      # (a face's size is in the surface already)
