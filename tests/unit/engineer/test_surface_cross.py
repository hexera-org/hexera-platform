"""A surface mesh that crosses itself is found and mended before the volume (engineer/surface_cross). Synthetic shapes."""
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_sizes as SIZES  # noqa: E402
from meshpipeline.engineer import surface_cross as CROSS  # noqa: E402


@pytest.fixture
def model():
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    SIZES.set_background(gmsh, None)
    yield gmsh
    gmsh.finalize()


def _remesh(what=None):
    CROSS.again(gmsh, what)


def test_two_triangles_on_each_other_across_an_edge_are_found_and_a_fold_open_by_a_degree_is_not():
    a = np.radians(1.0)
    X = np.array([[0, 0, 0], [1, 0, 0], [0.5, 1, 0], [0.4, 0.8, 0], [0.5, np.cos(a), np.sin(a)]], float)
    assert CROSS.folded(X, np.array([[0, 1, 2], [0, 1, 3]])).tolist() == [[0, 1]]
    assert not len(CROSS.folded(X, np.array([[0, 1, 2], [0, 1, 4]])))


def test_a_crossing_through_a_shared_corner_is_found():
    X = np.array([[0, 0, 0], [2, 1, 0], [2, -1, 0], [1, 0, 1], [1, 0, -1], [1, 5, 1], [1, 5, -1]], float)
    assert CROSS.through_a_corner(X, np.array([[0, 1, 2], [0, 3, 4]])).tolist() == [[0, 1]]
    assert not len(CROSS.through_a_corner(X, np.array([[0, 1, 2], [0, 5, 6]])))


def test_a_sound_surface_is_left_exactly_as_it_was(model):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
    gmsh.model.mesh.generate(2)
    before = gmsh.model.mesh.getNodes()[1].copy()
    assert CROSS.mend(gmsh, lambda _what: pytest.fail("meshed again")) is None
    assert np.array_equal(before, gmsh.model.mesh.getNodes()[1])


def test_a_thin_tube_meshed_too_coarsely_is_mended_and_fills(model):
    outer = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 20, 10)
    inner = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 20, 9.9)
    gmsh.model.occ.cut([(3, outer)], [(3, inner)])
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    gmsh.model.mesh.generate(2)
    assert CROSS.find(gmsh)["count"] > 0
    got = CROSS.mend(gmsh, _remesh, SIZES.background_now())
    assert got["left"] == 0 and 1 <= got["rounds"] <= CROSS.MAX_ROUNDS
    assert "no longer crosses" in got["words"]
    gmsh.model.mesh.generate(3)
    assert len(gmsh.model.mesh.getElementsByType(4)[0]) > 0


def test_only_the_faces_that_cross_are_meshed_again_and_the_volumes_still_close(model):
    """21 Dec: two big faces with no crossing took two minutes of every round. A box beside a thin tube keeps its own
    triangles; the tube is mended; both fill."""
    outer = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 20, 10)
    inner = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 20, 9.9)
    gmsh.model.occ.cut([(3, outer)], [(3, inner)])
    box = gmsh.model.occ.addBox(200, 0, 0, 60, 60, 60)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    gmsh.model.mesh.generate(2)
    mine = [abs(s) for _d, s in gmsh.model.getBoundary([(3, box)], oriented=False)]

    def places():
        X, T, own = CROSS.surface(gmsh)
        return {s: np.round(X[T[own == s]], 9).tolist() for s in mine}
    before = places()
    asked = []

    def again(what):
        asked.append(what)
        CROSS.again(gmsh, what)
    got = CROSS.mend(gmsh, again, SIZES.background_now())
    assert got["left"] == 0 and asked and all(w for w in asked)
    assert not {s for w in asked for d, s in w if d == 2} & set(mine)
    assert places() == before
    gmsh.model.mesh.generate(3)
    assert all(len(gmsh.model.mesh.getElementsByType(4, v)[0]) for _d, v in gmsh.model.getEntities(3))


def test_twin_triangles_go_in_pairs_with_the_segments_they_leave_bare(model):
    # a lens: a round wall cut by a flat one; at a size as long as its width both walls make the same end triangles
    c = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 10, 10)
    b = gmsh.model.occ.addBox(9.0, -20, -1, 20, 40, 12)
    gmsh.model.occ.intersect([(3, c)], [(3, b)])
    gmsh.model.occ.synchronize()
    gmsh.model.mesh.generate(2)
    f = [s for _d, s in gmsh.model.getEntities(2)][:2]
    tag, nodes = gmsh.model.mesh.getMaxElementTag(), gmsh.model.mesh.getElements(2, f[0])[2][0][:3]
    n0 = sum(len(e) for s in f for e in gmsh.model.mesh.getElements(2, s)[1])
    for i, s in enumerate(f):          # the same free triangle on both faces
        new = gmsh.model.mesh.getMaxNodeTag()
        if i == 0:
            gmsh.model.mesh.addNodes(2, s, [new + 1, new + 2, new + 3], [50, 0, 0, 51, 0, 0, 50, 1, 0])
            nodes = [new + 1, new + 2, new + 3]
        gmsh.model.mesh.addElementsByType(s, 2, [tag + 1 + i], nodes)
    assert CROSS.drop_twins(gmsh) == 1
    assert sum(len(e) for s in f for e in gmsh.model.mesh.getElements(2, s)[1]) == n0


def test_surface_with_no_element_under_it_is_taken_out_after_the_fill(model):
    # (22 Dec: films of 0.2 mm between a tube and its blades were left empty; 232 triangles stood in the delivery with
    # nothing under them, and writing it stopped on the first)
    o = gmsh.model.occ
    o.addBox(0, 0, 0, 10, 10, 10)
    o.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3.0)
    gmsh.model.mesh.generate(3)
    assert CROSS.drop_bare(gmsh) == (0, 0.0, [])
    els, nodes = gmsh.model.mesh.getElementsByType(4)
    tets = np.asarray(nodes, dtype=np.int64).reshape(-1, 4)
    f = 1
    tri_tags, tri = gmsh.model.mesh.getElementsByType(2, f)
    tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
    gone = {tuple(t) for t in np.sort(tri[:2], axis=1).tolist()}
    behind = [int(e) for e, t in zip(els, tets.tolist(), strict=True)
              if any(tuple(sorted(t[:k] + t[k + 1:])) in gone for k in range(4))]
    gmsh.model.mesh.removeElements(3, 1, behind)
    total = len(gmsh.model.mesh.getElementsByType(2)[0])
    n, area, faces = CROSS.drop_bare(gmsh)
    assert n >= 2 and f in faces and area > 0
    assert len(gmsh.model.mesh.getElementsByType(2)[0]) == total - n
    kept = {int(e) for e in gmsh.model.mesh.getElementsByType(2, f)[0]}
    assert not kept & {int(e) for e in tri_tags[:2]}
    assert CROSS.drop_bare(gmsh) == (0, 0.0, [])


def test_faces_that_no_size_separates_are_said_with_the_place_and_the_rounds_are_bounded(model):
    # two boxes that overlap in the CAD, never fragmented: they cross at any size
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
    gmsh.model.mesh.generate(2)
    calls = []

    def again(what):
        calls.append(1)
        _remesh(what)

    got = CROSS.mend(gmsh, again)
    assert got["left"] > 0 and len(calls) <= CROSS.MAX_ROUNDS
    assert "still crosses itself at faces" in got["words"]


def test_the_balls_are_few_and_hold_every_spot():
    s = CROSS.Spots(1e-6, 0.3)
    at = np.random.default_rng(0).random((2000, 3)) * 100
    s.add(at, np.full(2000, 0.5))
    balls = s.balls()
    assert len(balls) <= CROSS.MAX_BALLS
    assert all(any(np.linalg.norm(p - c) <= r + 1e-9 for c, r, _h in balls) for p in at[::50])


def test_the_volume_step_keeps_the_surface_it_was_given(model):
    # gmsh rebuilds the surface whenever dimension 2 is asked for again: what was done to it must survive the volume
    from meshpipeline.engineer.routes.gmsh_fea import _volume

    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
    gmsh.model.mesh.generate(2)
    tag, xyz, _ = gmsh.model.mesh.getNodes(2, 1)
    gmsh.model.mesh.setNode(int(tag[0]), [-0.3, xyz[1], xyz[2]], [])
    _volume(gmsh, 0.7)
    assert gmsh.model.mesh.getNodes(2, 1)[1].reshape(-1, 3)[:, 0].min() == -0.3
    assert len(gmsh.model.mesh.getElementsByType(4)[0]) > 0


SPLIT = ("Info    : Meshing 2D...\nInfo    : [100%] :-( There are 4 intersections in the 1D mesh (curves 7 15)\n"
         "Info    : [100%] 8-| Splitting those edges and trying again - level 6\n")


def test_a_mend_that_made_more_crossings_is_undone(model):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
    gmsh.model.occ.synchronize()
    base = gmsh.model.mesh.field.add("Constant")
    gmsh.model.mesh.field.setNumber(base, "VIn", 5)
    gmsh.model.mesh.field.setNumber(base, "VOut", 5)
    gmsh.model.mesh.field.setAsBackgroundMesh(base)
    gmsh.model.mesh.generate(2)
    before = len(gmsh.model.mesh.getNodes()[0])
    first = CROSS.find(gmsh)["count"]
    got = CROSS.mend(gmsh, _remesh, base)
    assert got["left"] <= first
    assert len(gmsh.model.mesh.getNodes()[0]) == before


def test_a_finished_surface_is_not_a_split_race(tmp_path):
    from meshpipeline.engineer.routes.gmsh_fea import split_race

    (tmp_path / "build.log").write_text(SPLIT + "Info    : Done meshing 2D (Wall 1s, CPU 1s)\n")
    assert not split_race(tmp_path / "build.log")
    assert not split_race(tmp_path / "none.log")


def test_the_triangles_ahead_are_counted_before_the_surface_is_made(model):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 2)
    gmsh.model.mesh.generate(2)
    X, T, _own = CROSS.surface(gmsh)
    spots = CROSS.Spots(1e-3, 0.3)
    assert spots.add(np.array([[5.0, 5.0, 10.0]]), np.array([1.0]))
    ahead = spots.triangles(X, T, np.zeros(len(T)), CROSS.Walls(0.0))
    spots.ask(gmsh, None, 20.0, CROSS.Walls(0.0))
    _remesh()
    made = len(CROSS.surface(gmsh)[1])
    assert len(T) < ahead and 0.5 * made < ahead < 2.0 * made


def test_a_mend_that_would_need_too_many_triangles_is_not_begun(model, monkeypatch):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
    gmsh.model.mesh.generate(2)
    monkeypatch.setattr(CROSS, "FREE_TRIANGLES", 0)
    monkeypatch.setattr(CROSS.Spots, "triangles", lambda self, X, T, own, walls: 1e9)
    calls = []
    got = CROSS.mend(gmsh, lambda _what: calls.append(1))
    assert not calls and got["left"] > 0 and got["rounds"] == 0


def test_crossings_that_multiply_end_the_mend_and_it_is_undone(model, monkeypatch):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
    gmsh.model.occ.synchronize()
    base = gmsh.model.mesh.field.add("Constant")
    gmsh.model.mesh.field.setNumber(base, "VIn", 5)
    gmsh.model.mesh.field.setNumber(base, "VOut", 5)
    gmsh.model.mesh.field.setAsBackgroundMesh(base)
    gmsh.model.mesh.generate(2)
    one = CROSS.find(gmsh)
    counts = iter([10, 100, 10])
    monkeypatch.setattr(CROSS, "find", lambda g, leave=frozenset(): {**one, "count": next(counts)})
    monkeypatch.setattr(CROSS, "drop_twins", lambda g, tips=True: 0)
    calls = []
    got = CROSS.mend(gmsh, lambda _what: calls.append(1), base)
    assert len(calls) == 2 and got["left"] == 10 and got["rounds"] == 0     # one finer round, then as it was


def test_no_finer_round_when_told_so(model):
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(5, 5, 5, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.model.mesh.generate(2)
    calls = []
    got = CROSS.mend(gmsh, lambda _what: calls.append(1), finer=False)
    assert not calls and got["left"] > 0


def test_a_sharp_tip_meshed_flat_is_not_cut_off(model):
    from meshpipeline.engineer.surface_tips import make_tips

    gmsh.model.occ.addCone(0, 0, 0, 0, 0, 100, 5, 0)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 12)
    gmsh.model.mesh.generate(2)
    X, T, _own = CROSS.surface(gmsh)
    pairs = CROSS.folded(X, T)
    if not len(pairs):
        pytest.skip("this gmsh does not mesh the tip flat")
    # (as the route does it: the tip first, then whatever still crosses; finer sizes alone lost 2 to 7 mm of it)
    assert make_tips(gmsh) == 1
    got = CROSS.mend(gmsh, _remesh)
    X, T, _own = CROSS.surface(gmsh)
    assert (got is None or got["left"] == 0) and X[np.unique(T)][:, 2].max() > 99.99
    gmsh.model.mesh.generate(3)
    assert len(gmsh.model.mesh.getElementsByType(4)[0]) > 0


def test_a_sharp_tip_meshed_flat_is_meshed_finer_not_cut_off(model, monkeypatch):
    # (over many cones about one in five comes free with its tip on, at any curve precision - 25 of 111 at gmsh's
    # own 1e-9, 23 of 113 at 1e-3, 22 Dec - and the others are said as left crossing: so a range of cones, never one)
    monkeypatch.setattr(CROSS, "FREE_TRIANGLES", 4000)          # (a cone that does not come free is given up sooner)
    flat, free = 0, []
    for height in range(60, 142, 2):
        gmsh.clear()
        gmsh.model.occ.addCone(0, 0, 0, 0, 0, height, 5, 0)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 12)
        gmsh.model.mesh.generate(2)
        X, T, _own = CROSS.surface(gmsh)
        if not len(CROSS.folded(X, T)):
            continue
        flat += 1
        got = CROSS.mend(gmsh, _remesh)
        X, T, _own = CROSS.surface(gmsh)
        if got["left"] == 0 and X[np.unique(T)][:, 2].max() > height - 2.0:
            free.append(height)
            gmsh.model.mesh.generate(3)
            assert len(gmsh.model.mesh.getElementsByType(4)[0]) > 0
        if free:
            break
    if not flat:
        pytest.skip("this gmsh does not mesh the tip flat")
    print("cones", flat, "free", free)
    assert free


def test_bodies_that_overlap_are_not_mended_when_each_is_meshed_on_its_own(model):
    from meshpipeline.engineer import gmsh_prep as PREP

    outer = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 20, 10)
    inner = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 20, 9.9)
    gmsh.model.occ.cut([(3, outer)], [(3, inner)])                    # crosses itself while its wall is meshed coarsely
    gmsh.model.occ.addBox(5, 5, 5, 20, 20, 5)                         # and a box drawn through its wall
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 6)
    gmsh.model.mesh.generate(2)
    together = CROSS.find(gmsh)
    assert 0 < together["between"] < together["count"]
    PREP.mark_each(gmsh)
    alone = CROSS.find(gmsh)
    assert alone["between"] == 0 and alone["count"] == together["count"] - together["between"]
    got = CROSS.mend(gmsh, _remesh, SIZES.background_now())
    assert got["left"] == 0
    PREP.generate_volumes(gmsh)
    for _d, v in gmsh.model.getEntities(3):
        assert len(gmsh.model.mesh.getElementsByType(4, v)[0]) > 0


def test_a_pipe_wall_is_sized_from_its_thickness_and_bend(model):
    outer = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 400, 10)
    inner = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 400, 9.8)
    gmsh.model.occ.cut([(3, outer)], [(3, inner)])
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 8)
    gmsh.model.mesh.generate(2)
    got = CROSS.find(gmsh)
    walls = CROSS.Walls(1e-3)
    assert walls.add(gmsh, got).all()
    want = np.sqrt(8 * CROSS.SAG_SHARE * 0.2 / (1 / 9.8))
    assert sorted(walls.size.values()) == pytest.approx([want, want], rel=0.05)
    assert not walls.add(gmsh, got).any()                        # sized once; what still crosses is for the spots
    done = CROSS.mend(gmsh, _remesh, SIZES.background_now())
    assert done["left"] == 0 and done["rounds"] == 1


def test_a_spot_one_body_still_crosses_is_cut_out_and_closed_and_the_volume_fills():
    import gmsh as G

    from meshpipeline.engineer import surface_cross as CROSS

    G.initialize(interruptible=False)
    try:
        G.option.setNumber("General.Terminal", 0)
        G.model.add("plate")
        G.model.occ.addBox(0, 0, 0, 60, 40, 2)
        G.model.occ.synchronize()
        G.option.setNumber("Mesh.MeshSizeMax", 3)
        G.option.setNumber("Mesh.MeshSizeMin", 3)
        G.model.mesh.generate(2)
        top = max((t for _d, t in G.model.getEntities(2)), key=lambda t: G.model.occ.getCenterOfMass(2, t)[2])
        tags, xyz, _uv = G.model.mesh.getNodes(2, top)
        k = int(np.argmin(np.linalg.norm(np.reshape(xyz, (-1, 3)) - [30, 20, 2], axis=1)))
        x, y, _z = np.reshape(xyz, (-1, 3))[k]
        G.model.mesh.setNode(int(tags[k]), [x, y, -1.0], [])          # one point of the top, through the bottom
        assert CROSS.find(G)["count"] > 0
        did = CROSS.refill(G)
        assert did["bodies"] == 1 and did["spots"] >= 1
        assert CROSS.find(G)["count"] == 0
        G.option.setNumber("Mesh.Algorithm3D", 10)
        G.model.mesh.generate(3)
        assert len(G.model.mesh.getElementsByType(4)[0]) > 100
    finally:
        G.finalize()


def test_a_spot_grows_at_the_builds_own_growth(model):
    assert CROSS.growth_rate(gmsh) == pytest.approx(SIZES.DEFAULT_GROWTH - 1.0)
    gmsh.model.setAttribute(CROSS.GROWTH_ATTRIBUTE, ["1.12"])
    assert CROSS.growth_rate(gmsh) == pytest.approx(0.12)


def test_a_part_whose_face_lost_its_mesh_is_told_with_that_face(model):
    # (22 Dec: four parts of an assembly came out empty after a mend, and nothing said so)
    from meshpipeline.engineer import gmsh_prep as PREP
    from meshpipeline.engineer import spot as SPOT
    from meshpipeline.engineer.routes import gmsh_fea as FEA
    gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
    gmsh.model.occ.addBox(5, 0, 0, 1, 1, 1)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 0.6)
    gmsh.model.mesh.generate(3)
    assert PREP.unfilled(gmsh) == []
    gmsh.model.mesh.clear([(3, 2)])
    assert PREP.unfilled(gmsh) == [(2, [])]
    lost = abs(gmsh.model.getBoundary([(3, 2)], oriented=False)[0][1])
    gmsh.model.mesh.clear([(2, lost)])
    assert PREP.unfilled(gmsh) == [(2, [lost])]
    held = [len(e) for _t, e in ((f, gmsh.model.mesh.getElementsByType(2, abs(f))[0]) for _d, f in gmsh.model.getBoundary([(3, 2)]))]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(PREP, "generate_volumes", lambda _g: None)     # (the fill leaves it so)
        patch.setattr(PREP, "surface_once", lambda _g: None)
        with pytest.raises(SPOT.Stopped, match="P2 was left empty"):
            FEA._volume(gmsh, 1.0, [], as_is=True)
    assert held == [len(gmsh.model.mesh.getElementsByType(2, abs(f))[0]) for _d, f in gmsh.model.getBoundary([(3, 2)])], "its surface is still there to mend"


def test_a_finer_size_opus_asked_for_cuts_nothing_out(model, monkeypatch):
    """Cutting a crossing out is a way of its own (engineer/spot, cut_out): never added to the one Opus chose."""
    gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
    gmsh.model.occ.synchronize()
    pairs = {(1, 1): (3, [0.0, 0.0, 0.0])}
    monkeypatch.setattr(CROSS, "find", lambda g, leave=frozenset(): {
        "count": 3, "pairs": pairs, "between": 0, "edge": np.array([1.0]), "at": np.zeros((3, 3))})
    monkeypatch.setattr(CROSS, "drop_twins", lambda g, tips=True: 0)
    monkeypatch.setattr(CROSS, "words", lambda *a: "")
    cut = []
    monkeypatch.setattr(CROSS, "refill", lambda g: cut.append(1))
    CROSS.mend(model, lambda what: None, finer=False, undo=lambda: None)
    assert not cut
    CROSS.mend(model, lambda what: None, finer=False)
    assert cut


def test_a_kept_face_gmsh_empties_while_it_makes_another_is_made_again(model, monkeypatch):
    """gmsh refines the edges of a face it cannot mesh, and takes the mesh of every face on them, the hidden ones too."""
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
    gmsh.model.mesh.generate(2)
    real, runs = gmsh.model.mesh.generate, []

    def as_gmsh_does(dim=3):
        real(dim)
        if dim == 2:
            runs.append(1)
            if len(runs) == 1:                      # (what its "refining all its bounding edges" leaves)
                gmsh.model.mesh.clear([(2, 3), (2, 5)])
    monkeypatch.setattr(gmsh.model.mesh, "generate", as_gmsh_does)
    CROSS.again(gmsh, [(2, 1)])
    monkeypatch.undo()
    assert len(runs) == 2 and all(n for n in CROSS._faces_now(gmsh).values())
    X, T, _own = CROSS.surface(gmsh)
    e = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    assert (np.unique(e, axis=0, return_counts=True)[1] == 2).all()
    gmsh.model.mesh.generate(3)
    assert len(gmsh.model.mesh.getElementsByType(4)[0]) > 0
