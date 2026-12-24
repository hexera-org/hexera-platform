"""A large round face is meshed unrolled (engines/gmsh/flat_face): the same mesh gmsh makes of it, closed with its
neighbours and at the sizes in force, in a fraction of the time."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402
from meshpipeline.engineer.gmsh_prep import generate_volumes, make_surface, surfaces  # noqa: E402
from meshpipeline.engines.gmsh import flat_face as FF  # noqa: E402
from meshpipeline.engines.gmsh import gmsh_log  # noqa: E402

SIZE = 4.0


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(FF, "WORTH_S", 1e-3)         # (parts small enough for a test)
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    yield gmsh
    gmsh.finalize()


def _tube(kind: str = "cylinder", holes: int = 6) -> None:
    occ = gmsh.model.occ
    if kind == "cylinder":
        outer, inner = occ.addCylinder(0, 0, 0, 0, 120, 0, 16), occ.addCylinder(0, -1, 0, 0, 122, 0, 13)
    else:
        outer, inner = occ.addCone(0, 0, 0, 0, 120, 0, 20, 10), occ.addCone(0, -1, 0, 0, 122, 0, 17, 7)
    occ.cut([(3, outer)], [(3, inner)])
    if holes:
        occ.cut(occ.getEntities(3), [(3, occ.addCylinder(-40, 15 + k * 90 / holes, 0, 80, 0, 0, 3)) for k in range(holes)])
    occ.rotate(occ.getEntities(3), 0, 0, 0, 1, 2, 3, 0.7)
    occ.translate(occ.getEntities(3), 100, -50, 30)
    occ.synchronize()


def _sizes(size: float = SIZE) -> None:
    """One size in the part, a third of it at one end."""
    f = gmsh.model.mesh.field
    whole = f.add("Constant")
    f.setNumbers(whole, "VolumesList", [t for _d, t in gmsh.model.getEntities(3)])
    f.setNumber(whole, "VIn", size)
    f.setNumber(whole, "VOut", 1e9)
    flat = [t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getType(2, t) == "Plane"]
    far = f.add("Distance")
    f.setNumbers(far, "SurfacesList", flat[:1])
    f.setNumber(far, "Sampling", 40)
    near = f.add("Threshold")
    for name, value in (("InField", far), ("SizeMin", size / 3), ("SizeMax", size), ("DistMin", 0), ("DistMax", 30)):
        f.setNumber(near, name, value)
    least = f.add("Min")
    f.setNumbers(least, "FieldsList", [whole, near])
    SIZES.set_background(gmsh, least)


def _mesh() -> dict:
    mesh = gmsh.model.mesh
    tags, xyz, _ = mesh.getNodes()
    X = np.zeros((int(tags.max()) + 1, 3))
    X[tags.astype(int)] = xyz.reshape(-1, 3)
    T = mesh.getElementsByType(2)[1].astype(int).reshape(-1, 3)
    way = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    p = X[T]
    q = np.concatenate([mesh.getElementQualities(mesh.getElementsByType(2, t)[0], "minSICN")
                        for _d, t in gmsh.model.getEntities(2)])
    middle = p.mean(axis=1)
    return {"n": len(T), "closed": bool((np.unique(np.sort(way, axis=1), axis=0, return_counts=True)[1] == 2).all()),
            "one_way": len(np.unique(way, axis=0)) == len(way),
            "volume": float(np.einsum("ij,ij->", np.cross(p[:, 0], p[:, 1]), p[:, 2])) / 6,
            "worst": float(q.min()), "mean": float(q.mean()), "middle": middle,
            "edge": np.sqrt(np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2 / 0.433)}


def _both(build) -> tuple[dict, dict, list[int]]:
    """The mesh gmsh makes on its own and the one with faces unrolled, of the same part."""
    build()
    gmsh.model.mesh.generate(2)
    own = _mesh()
    gmsh.model.mesh.clear()
    had = [gmsh.model.getEntities(d) for d in range(4)], len(gmsh.model.mesh.field.list())
    did = FF.generate(gmsh, SIZES.in_force())
    assert ([gmsh.model.getEntities(d) for d in range(4)], len(gmsh.model.mesh.field.list())) == had
    return own, _mesh(), did


def test_points_left_in_gmshs_own_geometry_do_not_move_the_border(model):
    """On an assembly whose sizes had been read from 769 points, the border of a large face took 746 of them for its own: gmsh
    said that it crossed itself, and made the face the slow way."""
    def build():
        _tube()
        _sizes()
        first = 1 + max(t for _d, t in gmsh.model.getEntities(0))
        tags = range(first, first + 40)
        for t in tags:
            gmsh.model.addDiscreteEntity(0, t)
            gmsh.model.setCoordinates(t, 500.0, float(t), 0.0)
        gmsh.model.removeEntities([(0, t) for t in tags])
    build()
    was = gmsh.model.geo.getMaxTag(0)
    assert was > max(t for _d, t in gmsh.model.getEntities(0))         # (they are still there, unseen)
    gmsh.model.mesh.generate(1)
    seen = []
    put = FF._put

    def watch(g, flat):
        put(g, flat)
        for c in (t for d, t in flat.own if d == 1):
            _tags, xyz, at = g.model.mesh.getNodes(1, c, returnParametricCoord=True)
            seen.append(np.abs(np.asarray(g.model.getValue(1, c, at)) - np.asarray(xyz)).max(initial=0.0))
            assert seen[-1] < 1e-6             # (told before gmsh meshes it: on a wrong border it may never end)
    FF._put = watch
    try:
        did = FF.generate(gmsh, SIZES.in_force(), curves=False)
    finally:
        FF._put = put
    assert did and seen
    assert _mesh()["closed"]


@pytest.mark.parametrize("kind", ["cylinder", "cone"])
@pytest.mark.parametrize("holes", [0, 6])
def test_the_mesh_is_the_one_gmsh_makes_of_the_face(model, kind, holes):
    own, got, did = _both(lambda: (_tube(kind, holes), _sizes()))
    assert len(did) >= 2 and all(gmsh.model.getType(2, f) in FF.ROUND for f in did)
    assert got["closed"] and got["one_way"]
    assert got["volume"] == pytest.approx(own["volume"], rel=1e-3) and got["volume"] > 0
    assert got["n"] == pytest.approx(own["n"], rel=0.05)
    assert got["mean"] > own["mean"] - 0.01 and got["worst"] > min(own["worst"], 0.5) - 0.05


def test_the_sizes_are_those_at_the_place_on_the_part(model):
    own, got, _did = _both(lambda: (_tube(holes=0), _sizes()))
    end = np.asarray(gmsh.model.occ.getCenterOfMass(2, next(
        t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getType(2, t) == "Plane")))
    for near, far in ((0, 25), (40, 80), (80, 130)):
        a, b = (np.median(m["edge"][(d >= near) & (d < far)]) for m in (own, got)
                for d in [np.linalg.norm(m["middle"] - end, axis=1)])
        assert b == pytest.approx(a, rel=0.06), (near, far)


def test_the_volume_is_filled_on_it_and_the_surface_stays(model):
    _tube()
    _sizes()
    make_surface(gmsh)
    n = len(gmsh.model.mesh.getElementsByType(2)[0])
    generate_volumes(gmsh)
    gmsh.model.mesh.setOrder(2)
    tets = gmsh.model.mesh.getElementsByType(11)[0]
    assert len(tets) > 1000 and len(gmsh.model.mesh.getElementsByType(9)[0]) == n
    assert gmsh.model.mesh.getElementQualities(tets, "volume").sum() == pytest.approx(gmsh.model.occ.getMass(3, 1), rel=0.01)


@pytest.mark.parametrize("why", ["another_mesher", "not_worth_it", "no_field", "another_algorithm"])
def test_a_face_that_is_not_unrolled_is_gmshs_as_before(model, monkeypatch, why):
    _tube()
    if why != "no_field":
        _sizes()
    else:
        SIZES.set_background(gmsh, None)
        gmsh.option.setNumber("Mesh.MeshSizeMax", SIZE)
    faces = [t for _d, t in gmsh.model.getEntities(2)]
    if why == "another_mesher":
        FF.own_way(gmsh, faces[:3])
        FF.own_way(gmsh, faces[3:])
    elif why == "not_worth_it":
        monkeypatch.setattr(FF, "WORTH_S", 1e9)
    elif why == "another_algorithm":
        gmsh.option.setNumber("Mesh.Algorithm", 5)
    assert FF.generate(gmsh, SIZES.in_force()) == []
    assert _mesh()["closed"]


@pytest.mark.parametrize("stage", ["_put", "_roll_back"])
def test_a_face_that_does_not_mesh_unrolled_is_gmshs_and_the_build_goes_on(model, monkeypatch, stage):
    _tube()
    _sizes()
    right, n = getattr(FF, stage), []

    def breaks(g, flat):
        n.append(flat.face)
        if len(n) == 1:
            raise RuntimeError("no")
        return right(g, flat)
    monkeypatch.setattr(FF, stage, breaks)
    did = FF.generate(gmsh, SIZES.in_force())
    got = _mesh()
    assert n[0] not in did and got["closed"] and got["one_way"]
    assert (len(did) > 0) == (stage == "_roll_back")
    assert not [t for _d, t in gmsh.model.getEntities(2) if not gmsh.model.getVisibility(2, t)]
    assert gmsh.option.getNumber("Mesh.MeshOnlyVisible") == 0 and gmsh.option.getNumber("Mesh.MeshOnlyEmpty") == 0


def test_a_copy_gmsh_stops_at_is_made_by_gmsh_on_the_face(model, monkeypatch):
    _tube()
    _sizes()
    put = FF._put

    def broken(g, flat):
        put(g, flat)
        if flat.face == next(iter(faces)):
            g.model.mesh.clear([(1, t) for d, t in flat.own if d == 1])       # (a copy with no outline cannot be meshed)
    faces = [t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getType(2, t) in FF.ROUND]
    monkeypatch.setattr(FF, "_put", broken)
    did = FF.generate(gmsh, SIZES.in_force())
    assert faces[0] not in did and _mesh()["closed"]


def test_a_face_whose_edge_gmsh_split_meanwhile_is_made_on_the_new_edge(model, monkeypatch):
    """gmsh splits the edges round a face it cannot mesh: a copy made on the old ones no longer fits its neighbours."""
    _tube()
    _sizes()
    put, first = FF._put, []

    def meanwhile(g, flat):
        put(g, flat)
        if not first:
            first.append(flat.face)
            c = next(iter(flat.curves))
            flat.curves[c] = flat.curves[c][:-2]
    monkeypatch.setattr(FF, "_put", meanwhile)
    did = FF.generate(gmsh, SIZES.in_force())
    assert did and first[0] not in did and _mesh()["closed"] and _mesh()["one_way"]


def test_faces_meshed_again_alone_are_unrolled_too_and_the_rest_stays(model):
    from meshpipeline.engineer import surface_cross as CROSS
    _tube()
    _sizes()
    make_surface(gmsh)
    round_ = [t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getType(2, t) in FF.ROUND]
    big = max(round_, key=lambda t: gmsh.model.occ.getMass(2, t))
    kept = {t: np.sort(gmsh.model.mesh.getNodes(2, t)[1]) for _d, t in gmsh.model.getEntities(2) if t != big}
    CROSS.again(gmsh, [(2, big)])
    assert _mesh()["closed"] and _mesh()["one_way"]
    assert all(np.array_equal(np.sort(gmsh.model.mesh.getNodes(2, t)[1]), x) for t, x in kept.items())


def test_hidden_faces_stay_hidden_and_are_meshed_when_gmsh_would(model):
    _tube()
    _sizes()
    gmsh.model.setVisibility([(2, 2)], 0)
    surfaces(gmsh)
    assert _mesh()["closed"] and not gmsh.model.getVisibility(2, 2)


def test_the_log_names_the_face_never_its_copy():
    log = "unrolled: F96=124 F98=125\nInfo    : Meshing surface 3 (Plane, Frontal-Delaunay)\n" \
          "Info    : Meshing surface 125 (Plane, Frontal-Delaunay)\nInfo    : Meshing curve 124 (Line)\n"
    assert gmsh_log.meshings(log) == [("surface", 3), ("surface", 98), ("curve", 124)]
    from meshpipeline.engineer.surface_watch import SurfaceWatch
    watch = SurfaceWatch(quiet_s=5, now=0.0)
    for line in log.splitlines():
        watch.line(line, 1.0)
    assert watch.due(10.0) and [t for t, _a in watch.fired] == [98]


def test_curves_that_only_nearly_meet_are_one_outline():
    """Real CAD leaves a gap where curves meet; a node on the seam is at two places, one on each side."""
    side = [(0, y) for y in range(5)]
    chains = [([(x, 0) for x in range(9)], [0, 1, 2, 3, 4, 5, 6, 7, 0]), ([(x, 4) for x in range(9)], [*range(20, 28), 20]),
              (side, [0, 10, 11, 12, 20]), ([(8, y) for _x, y in side], [0, 10, 11, 12, 20])]
    xy, node, segs, at = [], [], [], 0
    rng = np.random.default_rng(5)
    for places, nodes in chains:
        xy.append(np.array(places, float) + rng.uniform(-0.01, 0.01, (len(places), 2)))
        node += nodes
        segs += [(at + i, at + i + 1) for i in range(len(places) - 1)]
        at += len(places)
    p, of, loops = FF._loops(np.concatenate(xy), np.array(node), np.array(segs))
    assert [len(q) for q in loops] == [24] and len(p) == 24
    assert sorted(np.bincount(of)[[0, 10, 11, 12, 20]]) == [2] * 5 and np.bincount(of).sum() == 24
    # (a curve that ends short of the next one leaves the outline open: the face is gmsh's)
    open_ = np.concatenate(xy)
    open_[8] += (0.5, 0.5)
    assert FF._loops(open_, np.array(node), np.array(segs)) is None


def test_an_unrolled_place_rolls_back_to_itself():
    rng = np.random.default_rng(3)
    for k in (0.0, 0.2, -0.35):
        roll = FF._Roll(np.array([1.0, 2, 3]), np.array([0.0, 1, 0]), np.array([1.0, 0, 0]), np.array([0.0, 0, 1]),
                        20.0, k, 3.0)
        uv = np.column_stack([rng.uniform(3 - np.pi, 3 + np.pi, 500), rng.uniform(-10, 10, 500)])
        if k:
            roll.start = roll.r0 / roll.turn
        assert np.allclose(roll.back(roll.flat(uv)), uv)
        # (lengths are kept: a short step is as long on the plane as on the face)
        step = uv + rng.normal(size=uv.shape) * 1e-5
        flat, on = (np.linalg.norm(f(step) - f(uv), axis=1) for f in (roll.flat, roll.at))
        assert np.allclose(flat, on, rtol=1e-4)
