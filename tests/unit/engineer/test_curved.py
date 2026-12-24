"""The folded elements of a quadratic mesh: found with their place, and laid straight where asked (engineer/curved). Synthetic shapes."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import curved as CURVED  # noqa: E402
from meshpipeline.engineer import fix_args as FA  # noqa: E402
from meshpipeline.engineer import second_order as SECOND  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
    yield gmsh
    gmsh.finalize()


def _mesh(size: float) -> None:
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", size)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size)
    gmsh.model.mesh.generate(3)


def _ball(size: float = 5.0) -> None:
    gmsh.model.occ.addSphere(0, 0, 0, 10)
    _mesh(size)


def _bend(row: int = 0) -> tuple[int, np.ndarray]:
    """One element folded by hand, by its first middle node: (the node, the element's middle)."""
    n = np.asarray(gmsh.model.mesh.getElementsByType(11)[1], dtype=np.int64).reshape(-1, 10)[row]
    C = np.array([gmsh.model.mesh.getNode(int(k))[0] for k in n[:4]])
    half = 0.5 * (C[0] + C[1])
    gmsh.model.mesh.setNode(int(n[4]), (half + 1.5 * (C[3] - half)).tolist(), [])
    return int(n[4]), C.mean(axis=0)


def test_nothing_folded_is_said_so(model):
    _ball()
    gmsh.model.mesh.setOrder(2)
    now = CURVED.Curved(gmsh)
    assert CURVED.worst(gmsh) > 0 and now.folded() == 0 and now.places() == []


def test_a_folded_element_is_named_with_its_place_and_shape(model):
    _ball()
    gmsh.model.mesh.setOrder(2)
    _node, at = _bend()
    now = CURVED.Curved(gmsh)
    rows = now.places()
    assert now.folded() == len(rows) >= 1 and rows[0]["shape"] == pytest.approx(CURVED.worst(gmsh), abs=1e-3)
    mine = next(r for r in rows if np.allclose(r["at_mm"], at, atol=1e-3))
    assert mine["part"] == "P1" and mine["shape"] <= 0 < mine["off_straight_mm"] and mine["curved_edge_mm"] <= mine["across_mm"]


def test_only_the_elements_asked_for_are_laid_straight(model):
    _ball()
    gmsh.model.mesh.setOrder(2)
    node, at = _bend()
    now = CURVED.Curved(gmsh)
    was = now.X.copy()
    got = now.lay_straight(now.within(FA.area({"at_mm": [at.tolist()]}), []), beside=False)
    assert got["elements"] == 1 and got["nodes"] <= 6 and now.folded() == 0 < CURVED.worst(gmsh)
    moved = np.flatnonzero((now.X != was).any(axis=1))
    assert node in moved and len(moved) == got["nodes"]


def test_a_place_takes_in_the_elements_that_reach_into_it(model):
    _ball(3.0)
    gmsh.model.mesh.setOrder(2)
    now = CURVED.Curved(gmsh)
    k = now.kinds[0]
    ball = now.within(FA.area({"at_mm": [[0, 0, 0]], "reach_mm": 4.0}), [])[0]
    corner = np.linalg.norm(now.X[k.nodes[:, :4]], axis=2).min(axis=1) <= 4.0
    assert ball[corner].all() and 0 < ball.sum() < len(ball)
    assert now.within(FA.area({"at_mm": [[1.1, 0.7, 0.3]], "reach_mm": 1e-6}), [])[0].sum() == 1
    assert now.within(FA.area({"where": [{"box": [-20, -20, -20, 20, 20, 20]}]}), [])[0].all()
    assert now.within(FA.area({}), [1])[0].all()
    skin = now.within(FA.area({"faces": ["F1"]}), [])[0]
    assert 0 < skin.sum() < len(skin)


def test_the_volume_a_fix_changed_is_measured(model):
    _ball()
    gmsh.model.mesh.setOrder(2)
    now = CURVED.Curved(gmsh)
    was = now.X.copy()
    now.lay_straight([np.ones(len(k.tags), dtype=bool) for k in now.kinds], beside=False)
    tets = np.asarray(gmsh.model.mesh.getElementsByType(11)[1], dtype=np.int64).reshape(-1, 10)[:, :4]
    flat = float(np.abs(np.linalg.det(now.X[tets[:, 1:]] - now.X[tets[:, :1]])).sum() / 6)
    assert now.grown(was)[1] == pytest.approx(flat - 4 / 3 * np.pi * 1000, rel=0.02)


def _from_outside(misfile: bool = False) -> None:
    """The mesh as a script's comes in: the same nodes and elements, no parameters on the curves and faces."""
    mesh = gmsh.model.mesh
    held = [(e, mesh.getNodes(*e)[:2], mesh.getElements(*e)) for e in gmsh.model.getEntities()]
    mesh.clear()
    for e, (tags, xyz), _els in held:
        if len(tags):
            mesh.addNodes(*e, tags, xyz)
    for e, _n, (kinds, tags, nodes) in held:
        if len(kinds) and not (misfile and e[0] == 1):
            mesh.addElements(*e, kinds, tags, nodes)


def test_a_mesh_from_outside_is_curved_without_asking_gmsh_for_parameters(model):
    _ball(4.0)
    _from_outside()
    assert SECOND.curve(gmsh) == {}
    skin = np.asarray(gmsh.model.mesh.getElementsByType(9)[1], dtype=np.int64).reshape(-1, 6)[:, 3:]
    now = CURVED.Curved(gmsh)
    assert len(skin) and np.allclose(np.linalg.norm(now.X[skin.ravel()], axis=1), 10.0, atol=1e-6) and now.folded() == 0


def test_a_middle_node_whose_face_is_not_there_stays_put_and_is_counted(model):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    _mesh(5.0)
    _from_outside()
    kinds, tags, nodes = gmsh.model.mesh.getElements(2, 1)             # the triangles of F1 laid on F2, 10 mm away
    gmsh.model.mesh.removeElements(2, 1)
    gmsh.model.mesh.addElements(2, 2, kinds, tags, nodes)
    off = SECOND.curve(gmsh)
    assert off and {r[0] for r in off.values()} == {"F2"} and all(away > 0.5 * long for _e, away, long in off.values()), off
    now = CURVED.Curved(gmsh, off)
    rows = now.places()
    assert now.folded() == 0 and rows and all(r["no_place_on"] == ["F2"] and r["away_mm"] > 0 for r in rows)
    assert not now.lay_straight(now.wrong(), beside=True)["nodes"] and not now.off and now.places() == []


def test_the_finishing_keeps_only_the_folded_ones_straight_and_says_where(model):
    _ball(4.0)
    SECOND.make(gmsh)
    now = CURVED.Curved(gmsh)
    assert now.finish() == {}
    T, X = now.kinds[0].nodes, now.X.copy()
    skin = np.unique(np.asarray(gmsh.model.mesh.getElementsByType(9)[1], dtype=np.int64).reshape(-1, 6)[:, 3:])
    m = int(skin[0])
    now.put(np.array([m]), 0.2 * X[m][None])                    # one middle node pushed deep into the ball: what has it folds
    folded = now.folded()
    assert folded
    got = now.finish()
    assert folded <= got["elements"] <= (T == m).any(axis=1).sum() + 3 and now.folded() == 0 and got["of"] == len(T)
    # (how far off the ball they stand, not the 8 mm its middle had been pushed)
    assert 0 < got["off_the_cad_mm"] < 1 < np.linalg.norm(0.8 * X[m]) and got["places"][0]["off_the_cad_mm"] == got["off_the_cad_mm"]
    assert all(p["part"] == "P1" and p["faces"] and p["shape"] > 0 for p in got["places"])
    held = np.zeros(len(X), dtype=bool)
    at = np.array([p["middle_mm"] for p in got["places"]])
    laid = np.linalg.norm(X[T[:, :4]].mean(axis=1)[:, None] - at[None], axis=2).min(axis=1) < 1e-3
    held[T[laid][:, 4:]] = True
    assert laid.sum() == got["elements"] and np.allclose(now.X[~held], X[~held])


def test_how_far_a_straight_edge_is_off_the_cad_is_not_how_far_gmsh_had_thrown_its_middle(model):
    """Many times the element's own size was told for elements that stand about one element off at most."""
    _ball()
    gmsh.model.mesh.setOrder(2)
    a, b, _c, node = np.asarray(gmsh.model.mesh.getElementsByType(9)[1], dtype=np.int64)[:4].tolist()
    at = np.array(gmsh.model.mesh.getNode(node)[0])
    gmsh.model.mesh.setNode(node, (-at).tolist(), [])            # (on the ball still, on its other side)
    half = 0.5 * (np.array(gmsh.model.mesh.getNode(a)[0]) + gmsh.model.mesh.getNode(b)[0])
    got = CURVED.Curved(gmsh).finish()
    mine = [r["off_the_cad_mm"] for r in got["places"]]
    assert got["elements"] == len(mine) >= 1 and max(mine) == got["off_the_cad_mm"] < 1 < np.linalg.norm(at + half)
    assert min(mine) >= 0.999 * (10 - np.linalg.norm(half)), (mine, half)          # (each has that edge, and its others)


def _bent_apart(pick, by: float = 3.0) -> tuple[int, np.ndarray]:
    """A middle node that `pick` (its place, its entity) takes, thrown `by` times as far from the middle of the part, so that its
    elements fold: (the node, the middle of its straight edge)."""
    kinds = gmsh.model.mesh.getElementsByType(9)[1]
    for row in np.asarray(kinds, dtype=np.int64).reshape(-1, 6).tolist():
        for a, b, node in ((0, 1, 3), (1, 2, 4), (2, 0, 5)):
            x, _p, dim, tag = gmsh.model.mesh.getNode(row[node])
            if pick(np.array(x), int(dim), int(tag)):
                half = 0.5 * (np.array(gmsh.model.mesh.getNode(row[a])[0]) + gmsh.model.mesh.getNode(row[b])[0])
                gmsh.model.mesh.setNode(row[node], (np.array([25.0, 25.0, 5.0]) + by * (half - [25.0, 25.0, 5.0])).tolist(), [])
                return row[node], half
    raise AssertionError("no such node")


def _told_of(half: np.ndarray, got: dict) -> list[dict]:
    return [r for r in got["places"] if np.allclose(r["at_mm"], half, atol=1e-3)]


@pytest.mark.parametrize("hole", [True, False], ids=["rim of a hole", "rim of a boss"])
def test_a_straight_edge_on_a_rim_is_as_far_off_as_the_part_is(model, hole):
    """Beside a hole's rim the middle of the chord hangs over the hole; on a round top it lies on the flat face, which is no
    distance at all, though the rim itself is as far."""
    occ = gmsh.model.occ
    (occ.cut([(3, occ.addBox(0, 0, 0, 50, 50, 10))], [(3, occ.addCylinder(25, 25, -1, 0, 0, 12, 12))]) if hole else
     occ.addCylinder(25, 25, 0, 0, 0, 10, 12))
    _mesh(6.0)
    gmsh.model.mesh.setOrder(2)
    _node, half = _bent_apart(lambda x, dim, _t: dim == 1 and x[2] == 10.0 and abs(np.hypot(*(x[:2] - 25.0)) - 12.0) < 1e-6,
                              by=3.0 if hole else 0.0)
    sag = 12.0 - np.hypot(*(half[:2] - 25.0))
    got = CURVED.Curved(gmsh).finish()
    assert sag > 0.1 and got["places"] and all(np.hypot(*(np.array(r["at_mm"][:2]) - 25.0)) > 11 for r in got["places"]), got
    if hole:
        mine = _told_of(half, got)
        assert mine and all(r["off_the_cad_mm"] == pytest.approx(sag, rel=1e-3) for r in mine), (sag, got["places"])
    else:                                           # (the edges down the wall of these elements stand off it, the rim's does not)
        assert not _told_of(half, got) or _told_of(half, got)[0]["off_the_cad_mm"] < 1e-6, (sag, got["places"])


def test_on_a_part_read_from_triangles_it_is_the_distance_to_them_not_to_a_line_between_two_faces(model, tmp_path):
    """22 Dec, a bracket: 0.386 mm told for a node 0.006 mm off the wall, 0.386 mm along it from the line between two faces; and
    the place told was the element's middle, 0.6 mm inside the part."""
    from meshpipeline.engines import cad_shape as SHAPE
    occ, mesh = gmsh.model.occ, gmsh.model.mesh
    occ.cut([(3, occ.addBox(0, 0, 0, 50, 50, 10))], [(3, occ.addCylinder(25, 25, -1, 0, 0, 12, 12))])
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 2.0)
    mesh.generate(2)
    gmsh.write(str(tmp_path / "part.stl"))
    gmsh.clear()
    gmsh.merge(str(tmp_path / "part.stl"))
    mesh.classifySurfaces(np.radians(40), True, True, np.radians(100))
    mesh.createGeometry()
    X = np.asarray(mesh.getNodes()[1]).reshape(-1, 3)
    tags = np.asarray(mesh.getNodes()[0], dtype=np.int64)
    row = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    row[tags] = np.arange(len(tags))
    part = X[row[np.asarray(mesh.getElementsByType(2)[1], dtype=np.int64).reshape(-1, 3)]]
    gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop([t for _d, t in gmsh.model.getEntities(2)])])
    gmsh.model.geo.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6.0)
    gmsh.option.setNumber("Mesh.MeshSizeMin", 6.0)
    mesh.generate(3)
    mesh.setOrder(2)
    _bent_apart(lambda x, dim, _t: dim == 1 and 1 < x[2] < 9)          # (on a line along the wall of the hole or of the box)
    now = CURVED.Curved(gmsh)
    got = now.finish()
    assert got["places"]
    true, _w, _n = SHAPE.nearest(np.array([r["at_mm"] for r in got["places"]]), part)
    told = np.array([r["off_the_cad_mm"] for r in got["places"]])
    assert np.allclose(told, true, atol=2e-3), (told, true)
    middles = np.array([r["middle_mm"] for r in got["places"]])
    assert SHAPE.nearest(middles, part)[0].min() > told.max()           # (the element's own middle is a place inside the part)
