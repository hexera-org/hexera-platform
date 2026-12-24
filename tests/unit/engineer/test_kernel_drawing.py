"""The part is drawn for its facts, pictures and picks by the CAD kernel, under gmsh's numbers. A surface mesh made for it
had to be as fine as the smallest rounding over the whole part: it grew with the square of size over rounding, and a large
part with small roundings was still being read after a quarter of an hour."""
from __future__ import annotations

import math
from collections import Counter

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import kernel_drawing as KD  # noqa: E402


@pytest.fixture
def occ(monkeypatch):
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    monkeypatch.setattr(gmsh.model.mesh, "generate", lambda *_a: pytest.fail("the reading made a mesh"))
    yield gmsh.model.occ
    gmsh.finalize()


def _diag():
    gmsh.model.occ.synchronize()
    b = gmsh.model.getBoundingBox(-1, -1)
    return math.dist(b[:3], b[3:])


def _areas(d):
    a = 0.5 * np.linalg.norm(np.cross(d.X[d.T[:, 1]] - d.X[d.T[:, 0]], d.X[d.T[:, 2]] - d.X[d.T[:, 0]]), axis=1)
    return {s: float(a[rows].sum()) for s, rows in KD.rows_of(d.F).items()}


def _sides(T):
    return Counter(map(tuple, np.sort(T[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1).tolist()))


def _rounded_block(occ, r):
    v = occ.addBox(0, 0, 0, 100, 100, 100)
    occ.synchronize()
    return occ.fillet([v], [c for _d, c in gmsh.model.getEntities(1)], [r]) if r else v


def test_a_small_rounding_does_not_make_the_drawing_of_a_large_part_fine(occ):
    _rounded_block(occ, 0.0)
    plain = len(KD.draw(gmsh, _diag()).T)
    occ.remove([(3, 1)], recursive=True)
    _rounded_block(occ, 0.05)
    drawn = KD.draw(gmsh, _diag())
    assert len(drawn.T) < 4 * plain
    assert set(np.unique(drawn.F)) == {s for _d, s in gmsh.model.getEntities(2)}


def test_every_face_is_drawn_under_its_own_number_and_faces_meet(occ):
    plate, hole = occ.addBox(0, 0, 0, 40, 30, 10), occ.addCylinder(20, 15, -1, 0, 0, 12, 4)
    occ.cut([(3, plate)], [(3, hole)])
    occ.addTorus(100, 0, 0, 10, 3)
    occ.addSphere(150, 0, 0, 7)
    occ.addCone(200, 0, 0, 0, 0, 9, 5, 0)
    diag = _diag()
    drawn = KD.draw(gmsh, diag)
    areas = _areas(drawn)
    for _d, s in gmsh.model.getEntities(2):
        assert areas[s] == pytest.approx(occ.getMass(2, s), rel=0.05), s
        near = np.asarray(gmsh.model.getClosestPoint(2, s, drawn.X[np.unique(drawn.T[drawn.F == s])].ravel())[0]).reshape(-1, 3)
        assert np.linalg.norm(near - drawn.X[np.unique(drawn.T[drawn.F == s])], axis=1).max() <= 2 * KD.SAG * diag
    assert set(_sides(drawn.T).values()) == {2}
    long = np.linalg.norm(drawn.X[drawn.T[:, [1, 2, 0]]] - drawn.X[drawn.T], axis=2).max()
    assert long <= math.sqrt(2.0) * KD.LONG * diag * (1 + 1e-9)


def test_each_faces_triangle_at_an_edge_is_at_the_edges_middle_and_its_nodes_at_the_ends(occ):
    plate, hole = occ.addBox(0, 0, 0, 40, 30, 10), occ.addCylinder(20, 15, -1, 0, 0, 12, 4)
    occ.cut([(3, plate)], [(3, hole)])
    diag = _diag()
    drawn = KD.draw(gmsh, diag)
    pairs = {(c, s) for _d, s in gmsh.model.getEntities(2) for c in gmsh.model.getAdjacencies(2, s)[1]}
    assert set(drawn.beside) == set(drawn.ends) == pairs
    for (c, s), (t, i, j) in drawn.beside.items():
        lo, hi = gmsh.model.getParametrizationBounds(1, c)
        first, middle, last = np.asarray(gmsh.model.getValue(1, c, [lo[0], 0.5 * (lo[0] + hi[0]), hi[0]])).reshape(-1, 3)
        assert drawn.F[t] == s
        side = drawn.X[[i, j]]
        assert {i, j} < set(drawn.T[t]) and np.linalg.norm(side.mean(axis=0) - middle) <= np.linalg.norm(side[1] - side[0])
        a, b = drawn.ends[c, s]
        assert drawn.X[a] == pytest.approx(first, abs=1e-6 * diag) and drawn.X[b] == pytest.approx(last, abs=1e-6 * diag)


def _looks_out(drawn, v, s, middle):
    rows = drawn.T[drawn.F == s]
    a, b, c = (drawn.X[rows[:, i]] for i in range(3))
    return drawn.out[v, s] * np.einsum("ij,ij->i", np.cross(b - a, c - a), (a + b + c) / 3 - middle)


def test_a_face_two_parts_share_looks_out_of_both(occ):
    occ.fragment([(3, occ.addBox(0, 0, 0, 10, 10, 10))], [(3, occ.addBox(10, 0, 0, 5, 10, 10))])
    drawn = KD.draw(gmsh, _diag())
    seen = Counter()
    for _d, v in gmsh.model.getEntities(3):
        for s in gmsh.model.getAdjacencies(3, v)[1]:
            assert (_looks_out(drawn, v, s, np.array(occ.getCenterOfMass(3, v))) > 0).all()
            seen[s] += 1
    assert sorted(seen.values()) == [1] * 10 + [2]


def test_two_parts_left_apart_keep_their_own_faces_where_they_touch(occ):
    occ.addBox(0, 0, 0, 10, 10, 10)
    occ.addBox(10, 0, 0, 5, 10, 10)
    drawn = KD.draw(gmsh, _diag())
    assert set(np.unique(drawn.F)) == {s for _d, s in gmsh.model.getEntities(2)} and len(np.unique(drawn.F)) == 12
    for _d, v in gmsh.model.getEntities(3):
        for s in gmsh.model.getAdjacencies(3, v)[1]:
            assert (_looks_out(drawn, v, s, np.array(occ.getCenterOfMass(3, v))) > 0).all()


def test_a_surface_with_no_solid_is_drawn_too(occ):
    occ.addRectangle(0, 0, 0, 10, 5)
    occ.addDisk(30, 0, 0, 4, 4)
    drawn = KD.draw(gmsh, _diag())
    assert _areas(drawn) == {1: pytest.approx(50.0), 2: pytest.approx(16 * math.pi, rel=0.05)} and not drawn.out


def test_a_face_the_kernel_leaves_out_costs_no_other_face_and_is_logged(occ, monkeypatch, caplog):
    from meshpipeline.engines import true_drawing as TD
    occ.addBox(0, 0, 0, 4, 5, 6)
    real, seen = TD.on_face, []

    def one_missing(face, sag):
        seen.append(face)
        return None if len(seen) == 3 else real(face, sag)
    monkeypatch.setattr(TD, "on_face", one_missing)
    drawn = KD.draw(gmsh, _diag())
    assert len(np.unique(drawn.F)) == 5 and "1 of 6 faces were not drawn: F3" in caplog.text


def test_the_facts_of_a_part_come_without_a_mesh_and_with_its_lengths(occ):
    plate, hole = occ.addBox(0, 0, 0, 40, 30, 10), occ.addCylinder(20, 15, -1, 0, 0, 12, 4)
    occ.cut([(3, plate)], [(3, hole)])
    occ.synchronize()
    facts, arrays = GF.scene_facts(gmsh)
    top = next(f for f in facts["faces"] if f["outward_normal"] == [0.0, 0.0, 1.0])
    assert top["thickness_mm"] == pytest.approx(10.0)
    assert all(e["thickness_beside_mm"] for e in facts["edges"]) and len(arrays["T"]) == len(arrays["F"])
    assert not len(gmsh.model.mesh.getNodes()[0])


def test_the_sides_halved_are_told_round_by_round():
    from meshpipeline.engines import true_drawing as TD
    P, T = np.array([[0.0, 0, 0], [8, 0, 0], [8, 1, 0], [0, 1, 0]]), np.array([[0, 1, 2], [0, 2, 3]])
    X, t, came, rounds = TD.evened(P, T, 2.0)
    assert np.linalg.norm(X[t[:, [1, 2, 0]]] - X[t], axis=2).max() <= 2.0 and len(rounds) == 3
    assert set(came) == {0, 1} and np.allclose(X[rounds[0][1]][np.argsort(rounds[0][0])][:, 0], 4.0)
    beside = KD.beside_of([((5, 7), np.array([0, 1]))], t, np.full(len(t), 7), rounds)
    corners = X[t[beside[5, 7][0]]]
    assert corners[:, 1].min() == 0.0 and 2.0 <= corners[:, 0].mean() <= 5.0
    assert [r.tolist() for r in KD.rows_of(np.array([3, 1, 3])).values()] == [[1], [0, 2]] and KD.rows_of(np.zeros(0, int)) == {}


def test_a_body_thinner_than_the_part_is_drawn_to_keeps_its_thickness(occ):
    """Shims a hundredth of a millimetre thick beside a part of hundreds: drawn to within a share of the whole, both their
    sides were one, and nothing was measured under their faces."""
    occ.addBox(0, 0, 0, 800, 100, 100)
    ball, cut = occ.addSphere(900, 0, 0, 40), occ.addSphere(900, 0, 0.02, 40)
    occ.intersect([(3, occ.cut([(3, ball)], [(3, cut)])[0][0][1])], [(3, occ.addBox(895, -5, -50, 10, 10, 50))])
    occ.synchronize()
    facts, _arrays = GF.scene_facts(gmsh)
    shim = min(facts["parts"], key=lambda p: p["volume_mm3"])
    lens = [f for f in facts["faces"] if shim["id"] in f["parts"] and f["kind"] == "Sphere"]
    assert len(lens) == 2 and shim["volume_mm3"] == pytest.approx(2.0, rel=0.02)
    assert all(f["thickness_mm"] == pytest.approx(0.02, rel=0.15) for f in lens)


@pytest.mark.parametrize("deg", [1.5, 30.0, 90.0, 178.0])
@pytest.mark.parametrize("groove", [False, True])
def test_a_corner_and_a_groove_keep_their_angle_whatever_the_triangles(occ, deg, groove):
    """A bar with a corner of `deg` along a curved edge, or a block with a groove of it."""
    a = math.radians(deg)
    p = [occ.addPoint(20, 0, 0), occ.addPoint(20 + 5, 0, 0), occ.addPoint(20 + 5 * math.cos(a), 0, 5 * math.sin(a))]
    ring = occ.addPlaneSurface([occ.addCurveLoop([occ.addLine(p[0], p[1]), occ.addLine(p[1], p[2]), occ.addLine(p[2], p[0])])])
    solid = next(t for d, t in occ.revolve([(2, ring)], 0, 0, 0, 0, 0, 1, math.pi) if d == 3)
    if groove:
        block = occ.addCylinder(0, 0, -20, 0, 0, 40, 23, angle=math.pi)
        occ.cut([(3, block)], [(3, solid)])
    occ.synchronize()
    edges = [e for e in GF.scene_facts(gmsh)[0]["edges"]
             if e["kind"] == "Circle" and e["radius_mm"] == pytest.approx(20.0) and abs(e["middle_mm"][2]) < 1e-6]
    assert [(e["wedge_deg"], bool(e.get("groove"))) for e in edges] == [(pytest.approx(deg, abs=0.05), groove)]


def test_a_corner_far_narrower_than_the_drawing_is_told_as_one(occ):
    """A moon left of a round bar 0.02 mm out of its hole, in a part of 1700: its two walls meet in knife corners, whose triangles
    stand off by many times its width."""
    occ.addBox(0, 500, 0, 1700, 100, 100)
    bar, hole = occ.addCylinder(0, 0, 0, 0, 0, 30, 60), occ.addCone(0.02, 0, -1, 0.002, 0, 32, 60, 60.01)
    moon = occ.cut([(3, bar)], [(3, hole)])[0]
    occ.synchronize()
    facts, _arrays = GF.scene_facts(gmsh)
    faces = {f["id"]: f for f in facts["faces"]}
    walls = [e for e in facts["edges"] if e["parts"] == [f"P{moon[0][1]}"] and len(e["faces"]) == 2
             and all(faces[f]["kind"] != "Plane" for f in e["faces"])]
    assert len(walls) == 2 and all(e["wedge_deg"] < 1 and not e.get("groove") for e in walls)


def test_a_face_drawn_over_itself_is_no_thin_place(occ, monkeypatch):
    """The kernel draws some faces with triangles lying over one another, a hair apart: a face with 24 mm of part behind it was
    told as 0.004 mm thick."""
    occ.addBox(0, 0, 0, 60, 40, 10)
    occ.synchronize()
    draw = KD.draw

    def twice(gm, diag, *found):
        d = draw(gm, diag, *found)
        for s in list(d.room):
            rows, inward = d.T[d.F == s], np.array([30.0, 20.0, 5.0]) - d.X[d.T[d.F == s]].mean(axis=(0, 1))
            step = 0.3 * d.room[s] * np.round(inward / np.abs(inward).max())
            d.T = np.vstack([d.T, rows - rows.min() + len(d.X)])
            d.X, d.F = np.vstack([d.X, d.X[rows.min():rows.max() + 1] + step]), np.append(d.F, np.full(len(rows), s))
            d.of = np.append(d.of, d.of[d.F[:len(d.of)] == s])
        return d
    monkeypatch.setattr(KD, "draw", twice)
    faces = GF.scene_facts(gmsh)[0]["faces"]
    assert sorted(f["thinnest_mm"] for f in faces) == [pytest.approx(v, rel=0.02) for v in (10, 10, 40, 40, 60, 60)]


def test_a_thin_place_nearer_than_the_drawing_is_told_by_the_faces_themselves(occ):
    """A slit of 0.02 mm in a block of 300, drawn to 0.3: the block between its walls is measured, and so is the slit."""
    block = occ.addBox(0, 0, 0, 300, 100, 100)
    occ.cut([(3, block)], [(3, occ.addBox(150, 20, -1, 0.02, 60, 102))])
    occ.synchronize()
    walls = [f for f in GF.scene_facts(gmsh)[0]["faces"] if f["area_mm2"] == pytest.approx(6000)]
    assert len(walls) == 2
    assert sorted(f["thickness_mm"] for f in walls) == [pytest.approx(149.98, rel=1e-3), pytest.approx(150, rel=1e-3)]


def test_a_face_narrower_than_it_is_drawn_to_looks_the_way_the_cad_says(occ, monkeypatch):
    """Its triangles' own directions are noise as soon as a node is off by what the kernel allows."""
    occ.addBox(0, 0, 0, 300, 100, 100)
    occ.fragment([(3, 1)], [])
    occ.chamfer([1], [1], [3], [0.004])
    occ.synchronize()
    draw, rng = KD.draw, np.random.default_rng(3)

    def off(gm, diag, *found):
        d = draw(gm, diag, *found)
        d.X = d.X + rng.uniform(-0.003, 0.003, d.X.shape)
        return d
    monkeypatch.setattr(KD, "draw", off)
    faces = GF.scene_facts(gmsh)[0]["faces"]
    narrow = min(faces, key=lambda f: f["area_mm2"])
    assert narrow["area_mm2"] < 2
    assert sorted(abs(x) for x in narrow["outward_normal"]) == [0, pytest.approx(0.707, abs=1e-3), pytest.approx(0.707, abs=1e-3)]


def test_a_part_is_drawn_once_however_many_bodies_it_has(occ, monkeypatch):
    """Each body drawn for itself, as fine as its own thickness asks, took eighty times the whole part on a real assembly."""
    from meshpipeline.cad import occ_box
    for x in range(6):
        occ.addBox(30 * x, 0, 0, 20, 20, 0.05 if x % 2 else 20)
    occ.synchronize()
    real, asked = occ_box.incremental_mesh, []
    monkeypatch.setattr(occ_box, "incremental_mesh", lambda *a, **k: asked.append(a) or real(*a, **k))
    faces = GF.scene_facts(gmsh)[0]["faces"]
    assert len(asked) == 1
    assert sum(f["thickness_mm"] == pytest.approx(0.05, rel=1e-3) for f in faces) == 6


def test_a_wall_between_round_faces_is_told_to_a_hundredth(occ):
    """A pipe of 1 mm wall in a part of 400: its two sides are each drawn up to 0.4 mm off."""
    occ.addBox(0, 0, 0, 400, 10, 10)
    pipe, bore = occ.addCylinder(200, 60, 0, 0, 0, 50, 20), occ.addCylinder(200, 60, 0, 0, 0, 50, 19)
    occ.cut([(3, pipe)], [(3, bore)])
    occ.synchronize()
    round_ = [f for f in GF.scene_facts(gmsh)[0]["faces"] if f["kind"] == "Cylinder"]
    assert len(round_) == 2
    assert all(f[k] == pytest.approx(1.0, rel=0.01) for f in round_ for k in ("thickness_mm", "thinnest_mm"))


def test_bodies_and_faces_are_known_by_their_order_or_else_by_their_place(occ, monkeypatch):
    """Two blocks that share a face, one with a hole, one apart from them, and a loose sheet: the same faces both ways."""
    a, b = occ.addBox(0, 0, 0, 10, 10, 10), occ.addBox(10, 0, 0, 10, 10, 10)
    a = occ.cut([(3, a)], [(3, occ.addCylinder(5, 5, -1, 0, 0, 12, 2))])[0][0][1]
    occ.fragment([(3, a)], [(3, b)])
    occ.addSphere(40, 0, 0, 5)
    occ.addDisk(0, 40, 0, 5, 3)
    diag = _diag()
    faces = {s for _d, s in gmsh.model.getEntities(2)}
    tried, by_place = [], KD._by_place
    monkeypatch.setattr(KD, "_by_place", lambda gm, got, of, near: tried.append(set(got.faces)) or by_place(gm, got, of, near))
    first = KD.known(gmsh, diag)
    assert len(tried[0]) == len(faces) - 1                       # (only the sheet, which is no body's)
    monkeypatch.setattr(KD, "_face_middle", lambda f, real=KD._face_middle: real(f) if len(tried) > 1 else np.zeros(3))
    second = KD.known(gmsh, diag)
    assert tried[1] == set() and set(first.faces) == set(second.faces) == faces
    assert first.bodies.keys() == second.bodies.keys() == {v for _d, v in gmsh.model.getEntities(3)}
    assert {s: KD._face_middle(f).round(6).tolist() for s, f in first.faces.items()} == \
        {s: KD._face_middle(f).round(6).tolist() for s, f in second.faces.items()}
    for got in (first, second):
        shared = [s for s in faces if sum(s in own for own in got.parts.values()) == 2]
        assert len(shared) == 1 and sorted(own[shared[0]] for own in got.parts.values() if shared[0] in own) == [-1.0, 1.0]


def test_a_sliver_thinner_than_the_drawing_is_off_is_not_turned_inside_out(occ):
    """Both sides of a sliver drawn on the same corners hold nothing, and rounding said which way it looks: its walls were
    told as gaps, and it had no thickness at all."""
    occ.addBox(0, 100, 0, 800, 100, 100)
    shim = occ.addBox(0, 0, 0, 10, 10, 0.01)
    diag = _diag()
    found, d = KD.known(gmsh, diag), KD.draw(gmsh, diag)
    crossed = d.X.copy()
    crossed[np.abs(d.X[:, 2]) < 0.02, 2] *= -1.0                  # (its two sides drawn the wrong way round)
    assert KD._outward(found, crossed, d.T, d.F, KD.SAG * diag) == KD._outward(found, d.X, d.T, d.F, KD.SAG * diag) == d.out
    assert sum(way == 1.0 for (v, _s), way in d.out.items() if v == shim) == 6


def test_a_place_past_a_curved_edge_is_not_measured(occ):
    """A ring 0.02 mm wide round a pin in a part of 800, drawn wider than it is: from beside it a line meets other walls."""
    base = occ.addBox(0, 0, 0, 800, 100, 20)
    step, pin = occ.addCylinder(400, 50, 20, 0, 0, 5, 30.02), occ.addCylinder(400, 50, 20, 0, 0, 40, 30)
    occ.fuse([(3, base)], [(3, step), (3, pin)])
    occ.synchronize()
    d = KD.draw(gmsh, _diag())
    ring = min((s for _d, s in gmsh.model.getEntities(2) if occ.getMass(2, s) < 10), key=lambda s: occ.getMass(2, s))
    rows = np.flatnonzero(d.F == ring)
    place, normal = d.on(rows, d.X[d.T[rows]].mean(axis=1))
    out = np.hypot(place[:, 0] - 400, place[:, 1] - 50)
    assert len(rows) and out.min() >= 30 - 1e-6 and out.max() <= 30.02 + 1e-6 and np.abs(normal[:, 2]).min() == pytest.approx(1)
    face = next(f for f in GF.scene_facts(gmsh)[0]["faces"] if f["id"] == f"F{ring}")
    assert face["thickness_mm"] == face["thinnest_mm"] == pytest.approx(25)


@pytest.mark.parametrize("wider", [0.0, 0.1, 0.4])
def test_a_line_along_a_thin_round_wall_goes_to_its_far_end(occ, wider):
    """The end of a pipe with a wall of 0.004 mm, drawn standing off by far more than that: the lines from it run along the wall
    and leave the drawing by its side, or never meet it at all."""
    occ.addBox(0, 500, 0, 800, 200, 12)
    outside = occ.addCone(400, 100, 0, 0, 0, 12, 30.004, 30.004 + wider) if wider else occ.addCylinder(400, 100, 0, 0, 0, 12, 30.004)
    pipe = occ.cut([(3, outside)], [(3, occ.addCylinder(400, 100, -1, 0, 0, 14, 30))])[0]
    occ.synchronize()
    ends = [f for f in GF.scene_facts(gmsh)[0]["faces"] if f["parts"] == [f"P{pipe[0][1]}"] and f["kind"] == "Plane"]
    end = min(ends, key=lambda f: f["area_mm2"])
    assert len(ends) == 2 and end["thickness_mm"] == end["thinnest_mm"] == pytest.approx(12)


def test_a_face_the_kernel_cannot_follow_a_line_to_leaves_the_walls_of_all_faces_measured(monkeypatch):
    """One face of a nozzle's 2,584 made the kernel give up on every line to it, and no wall of the part was measured at all."""
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer import kernel_drawing as KD
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        outer, inner = gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 50, 10), gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 50, 8)
        gmsh.model.occ.cut([(3, outer)], [(3, inner)])
        gmsh.model.occ.synchronize()
        round_ = [t for _d, t in gmsh.model.getEntities(2) if gmsh.model.getType(2, t) == "Cylinder"]

        class Gone:
            def Perform(self, *_a):
                raise RuntimeError("Standard_NullObject")

        def draw(*a, **k):
            got = drawn(*a, **k)
            got._lines[round_[0]] = Gone()
            return got
        drawn = KD.draw
        monkeypatch.setattr(KD, "draw", draw)
        facts, _arrays = GF.scene_facts(gmsh)
    finally:
        gmsh.finalize()
    walls = {f["tag"]: f["thickness_mm"] for f in facts["faces"]}
    assert walls[round_[0]] == pytest.approx(2.0, abs=0.1) and walls[round_[1]] == pytest.approx(2.0, abs=0.1)
