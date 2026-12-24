# Responsibility: Prove a size is measured where it was asked: by volume in a body and by area on a wall, leaving out the places a finer size was asked or needed and the way back from them - and that leaving them out hides no miss.
# Boundaries: a small cube meshed here, and lattices with sizes given by hand. What stands behind each case: a body asked at one size and built at it, judged by the middle of all its elements, half as big.
# Collaborates with: meshpipeline.engineer.asked_places, .mesh_facts, .size_rows, .acceptance.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import asked_places as AP
from meshpipeline.engineer.mesh_facts import MeshFacts
from meshpipeline.engineer.size_rows import solid_rows

BODY = 4.0
BOX = {"box": [16, 16, 16, 24, 24, 24]}


# --------------------------------------------------------------------------------------------- the zone gmsh builds
def _mesh(controls):
    """A 40 mm cube meshed to these commands: (each tetrahedron's centre, its mean edge, what became of each command)."""
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engineer import gmsh_sizes as GS
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 40, 40, 40)
        gmsh.model.occ.synchronize()
        faces = [t for _d, t in gmsh.model.getEntities(2)]
        scene = {"diag_mm": 40 * 3 ** 0.5, "parts": [{"id": "P1", "tag": 1, "faces": [f"F{t}" for t in faces]}],
                 "faces": [{"id": f"F{t}", "tag": t, "kind": "Plane", "parts": ["P1"]} for t in faces],
                 "edges": [{"id": f"E{t}", "tag": t, "parts": ["P1"]} for _d, t in gmsh.model.getEntities(1)]}
        sizer = GS.Sizer(gmsh, scene)
        GS.set_background(gmsh, sizer.run(controls))
        gmsh.model.mesh.generate(3)
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        at = np.zeros(int(max(tags)) + 1, int)
        at[np.asarray(tags, int)] = np.arange(len(tags))
        T = np.asarray(xyz).reshape(-1, 3)[at[np.asarray(gmsh.model.mesh.getElementsByType(4)[1], int).reshape(-1, 4)]]
    finally:
        gmsh.finalize()
    pairs = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))
    H = np.mean([np.linalg.norm(T[:, i] - T[:, j], axis=1) for i, j in pairs], axis=0)
    W = np.abs(np.einsum("ij,ij->i", T[:, 1] - T[:, 0], np.cross(T[:, 2] - T[:, 0], T[:, 3] - T[:, 0]))) / 6
    return T.mean(axis=1), H, W, sizer.applied, scene


@pytest.fixture(scope="module")
def plain() -> float:
    """The middle size, by volume, of the cube asked at BODY mm and nothing else: gmsh's tetrahedra on so small a box come
    out about 1.3 times the size asked, counted or weighed, so a zone's mesh is held to this and not to the bare number."""
    C, H, W, _a, _s = _mesh([{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY}])
    return AP.Pool("volume", C, H, W, np.ones(len(H))).middle()


# ----------------------------------------------------------------------------------- measured where it was asked
def _facts(C, H, W=None, controls=(), **facts):
    rows = AP.finer(list(controls), {"parts": [{"id": "P1"}], "faces": []}, 0.3)
    arrays = {"C": C, "H": H, "O": np.ones(len(H), int), **({} if W is None else {"W": W})}
    return MeshFacts({"parts": {"P1": {}}, "finer": rows, **facts}, arrays)


def test_the_bodys_size_is_measured_by_volume_without_the_fine_zones_on_a_real_mesh(plain):
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY}, {"id": "C2", "op": "size", "where": [BOX], "size_mm": 0.6}]
    C, H, W, applied, _ = _mesh(ctl)
    m = _facts(C, H, W, ctl)
    got = m.size_where_asked(["all"], BODY)
    # (counted one by one the small ones win: half the elements are in the zone and the way back from it)
    assert np.median(H) < 0.5 * BODY and got["mm"] == pytest.approx(plain, rel=0.05)
    assert got["by"] == "volume" and 5 < got["left_out_pct"] < 60 and got["left_out"][0]["id"] == "C2"
    assert m.size_where_asked([BOX], 0.6)["mm"] == pytest.approx(0.6 * plain / BODY, rel=0.1)
    line = {"id": "A1", "says": "about 4 mm in the body", "measure": {"what": "element_size", "where": ["all"], "stat": "median"},
            "target": plain, "tolerance_pct": 15}
    v = ACC.measure(line, m, "gmsh")
    assert ACC.within(line, v) is True
    row = [{"id": "C1", "op": "size", "done": True, "note": f"every part at {plain:g} mm"}]
    solid_rows([{**ctl[0], "size_mm": plain}, ctl[1]], row, m)
    assert row[0]["done"] and "the middle size by volume" in row[0]["note"] and "0.6 mm at a box" in row[0]["note"]


def test_what_a_build_really_missed_is_still_missed():
    """Leaving the fine zones out hides no miss: a body built finer or coarser than asked away from them measures as built."""
    g = np.arange(0.5, 40, 1.0)
    C = np.array(np.meshgrid(g, g, g, indexing="ij")).reshape(3, -1).T
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY}, {"id": "C2", "op": "size", "where": [BOX], "size_mm": 1.0}]
    asked = np.minimum(1.0 + 0.3 * AP.outside(BOX, C), BODY)
    for built in (2.0, 6.0):
        got = _facts(C, asked * built / BODY, None, ctl).size_where_asked(["all"], BODY)
        assert got["mm"] == pytest.approx(built, rel=0.05) and not got.get("all_finer")
    # all of it asked finer: all of it is measured, and said
    everywhere = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY},
                  {"id": "C2", "op": "size", "where": [{"box": [0, 0, 0, 40, 40, 40]}], "size_mm": 1.0}]
    got = _facts(C, np.full(len(C), 1.0), None, everywhere).size_where_asked(["all"], BODY)
    assert got["mm"] == 1.0 and got["all_finer"]


def test_a_size_command_is_missed_only_where_it_is_too_coarse_by_volume_and_one_by_one():
    """A plate with holes at 2 mm (22 Dec): 2.21 mm by volume, 2.16 counted, the usual spread of an even mesh. Not a miss;
    a place really built coarser is one both ways, and fine elements beside it do not hide it."""
    from meshpipeline.engineer.size_rows import words
    assert words("every part", 2.21, 2.0, one_by_one=2.16)[1] is True and "10% coarser" in words("every part", 2.21, 2.0, one_by_one=2.16)[0]
    assert words("every part", 2.6, 2.0, one_by_one=2.5)[1] is False
    g = np.arange(0.5, 40, 1.0)
    C = np.array(np.meshgrid(g, g, g, indexing="ij")).reshape(3, -1).T
    inside, W = AP.outside(BOX, C) <= 0, np.ones(len(C))
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 2}, {"id": "C2", "op": "size", "where": [BOX], "size_mm": 0.5}]
    n = np.where(inside, 1000, 1)                   # (many fine elements in the box: counted all together, the middle is 0.5)
    m = _facts(np.repeat(C, n, axis=0), np.repeat(np.where(inside, 0.5, 3.0), n), np.repeat(W / n, n), ctl)
    row = [{"id": "C1", "op": "size", "done": True, "note": "every part at 2 mm"}]
    solid_rows(ctl[:1], row, m)
    assert np.median(m.H) == 0.5 and row[0]["done"] is False and "50% coarser" in row[0]["note"]


def _cube_of_faces(sizes):
    """The facts of a 40 mm cube whose middle has the size asked, with two faces of triangles of these sizes: (mesh facts)."""
    X, T, F, faces, n = [], [], [], {}, 0
    for k, (f, h) in enumerate(sizes.items()):
        c = max(1, round(40 / h))
        g = np.linspace(0, 40, c + 1)
        x, y = np.meshgrid(g, g, indexing="ij")
        X.append(np.stack([x.ravel(), y.ravel(), np.full(x.size, 40.0 * k)], axis=1))
        i = (np.arange(c)[:, None] * (c + 1) + np.arange(c)).ravel() + n
        T += [np.stack([i, i + 1, i + c + 1], axis=1), np.stack([i + 1, i + c + 2, i + c + 1], axis=1)]
        F.append(np.full(2 * c * c, int(f[1:])))
        faces[f] = {"count": 2 * c * c, "median": 40 / c * (2 + 2 ** 0.5) / 3}
        n += x.size
    g = np.arange(2.5, 40, 5.0)
    C = np.array(np.meshgrid(g, g, g, indexing="ij")).reshape(3, -1).T
    arrays = {"C": C, "H": np.full(len(C), 5.0), "W": np.ones(len(C)), "O": np.ones(len(C), int),
              "MX": np.concatenate(X), "MT": np.concatenate(T), "MF": np.concatenate(F)}
    return MeshFacts({"parts": {"P1": {}}, "faces": faces, "part_faces": {"P1": list(sizes)}, "finer": []}, arrays)


@pytest.mark.parametrize("more, told", [
    ([], True),
    ([{"id": "C2", "op": "size", "where": ["F2"], "size_mm": 20.0}], False),                                    # (its own row says it)
    ([{"id": "C2", "op": "size", "where": [{"box": [0, 0, 30, 40, 40, 50]}], "size_mm": 20.0}], False),
    ([{"id": "C2", "op": "rework", "tool": "remesh_size", "where": {"faces": ["F2"]}, "args": {"factor": 4.0}}], False),
    ([{"id": "C2", "op": "fix_spot", "how": "remesh", "faces": ["F2"], "size_mm": 2.0}], True),
    ([{"id": "C2", "op": "graded_size", "from": ["F1"], "near_mm": 5, "far_mm": 20, "over_mm": 40, "within": ["P1"]}], False)])
@pytest.mark.parametrize("ref", ["all", "P1"])
def test_a_face_far_coarser_than_its_part_was_asked_at_is_told(ref, more, told):
    """Three faces of a plate came out with edges of 50 mm where 10 mm were asked; the plate measured 11.5 mm, and nothing was said."""
    m = _cube_of_faces({"F1": 5.0, "F2": 20.0})
    row = [{"id": "C1", "op": "size", "done": True, "note": ""}]
    solid_rows([{"id": "C1", "op": "size", "where": [ref], "size_mm": 5.0}, *more], row, m)
    off = [x for x in row[0].get("missed") or [] if x["what"].startswith("size on faces of the part")]
    assert row[0]["done"] is not told and bool(off) is told, row
    if told:
        assert off[0]["at"] == ["F2"] and "on F2" in off[0]["built"] and off[0]["built"] in row[0]["note"] and off[0]["asked"] == "5 mm"


def test_a_place_reworked_or_fixed_finer_is_a_finer_place_too():
    """Two faces were meshed at 5 mm to get past a crossing, and a box at half its size."""
    ctl = [{"id": "C4", "op": "fix_wall", "how": "remesh", "faces": ["F8", "W3"], "size_mm": 5},
           {"id": "C6", "op": "rework", "tool": "remesh_size", "where": BOX, "args": {"factor": 0.5}},
           {"id": "C7", "op": "rework", "tool": "remesh_size", "where": {"faces": ["F9"]}, "args": {"factor": 2.0}},
           {"id": "C8", "op": "rework", "tool": "improve_quality", "where": BOX},
           {"id": "C9", "op": "fix_wall", "how": "wrap", "size_mm": 5}]
    rows = AP.finer(ctl, {"parts": [], "faces": []}, 0.3, wall=True)
    assert [(r["id"], r["near"], r["refs"]) for r in rows] == [("C4", 5.0, ["F8", "W3"]), ("C6", 0.0, [BOX])]
    g = np.arange(0.5, 40, 1.0)
    C = np.array(np.meshgrid(g, g, g, indexing="ij")).reshape(3, -1).T
    inside = AP.outside(BOX, C) <= 0
    got = _facts(C, np.where(inside, 2.0, 4.0), np.ones(len(C)), ctl[1:2]).size_where_asked(["all"], BODY)
    assert got["mm"] == 4.0 and got["left_out_pct"] == pytest.approx(100 * inside.mean(), abs=0.1)


def test_a_flow_wall_is_measured_by_area_with_its_own_rules_left_out():
    """A flow wall of 8 mm asked, small faces at its edges and thin blades by the wall stage's rules."""
    x = np.arange(0.5, 200, 1.0)
    C = np.array(np.meshgrid(x, x, [0.0], indexing="ij")).reshape(3, -1).T
    edge = C[:, 0] < 60
    H = np.where(edge, 2.0, 7.9)
    n = np.where(edge, 8, 1)                        # (many small faces to one big one: the count's median is 2)
    arrays = {"C": np.repeat(C, n, axis=0), "H": np.repeat(H, n), "O": np.ones(n.sum(), int), "W": np.repeat(1.0 / n, n),
              "RC": C, "RW": np.where(edge, 2.0, 8.0), "RI": np.where(edge, 0, 1)}
    m = MeshFacts({"cfd": {}, "parts": {"P1": {}}, "part_faces": {"P1": ["F1"]}, "finer": [],
                   "wall_rules": ["the sharp edges", ""]}, arrays)
    got = m.size_where_asked(["P1"], 8.0)
    assert np.median(arrays["H"]) == 2.0 and got["mm"] == 7.9 and got["by"] == "area"
    assert got["left_out"] == [{"id": None, "said": "the sharp edges", "pct": 30.0}]


@pytest.mark.parametrize("who, built", [(None, 2.0), ("C2", 7.9)])
def test_a_place_mostly_made_finer_by_a_rule_nobody_asked_for_is_measured_whole(who, built):
    """A wall at 7.9 mm on a fifth of it and at 2 mm on the rest by the wall stage's edge rule. That is
    not the wall of 8 mm cells the card said. Asked by a command, the same finer cells are what was wanted."""
    x = np.arange(0.5, 200, 1.0)
    C = np.array(np.meshgrid(x, x, [0.0], indexing="ij")).reshape(3, -1).T
    edge = C[:, 0] < 160
    zone = {"box": [0, 0, -1, 160, 200, 1]}
    arrays = {"C": C, "H": np.where(edge, 2.0, 7.9), "O": np.ones(len(C), int), "W": np.ones(len(C)),
              "RC": C, "RW": np.where(edge, 2.0, 8.0), "RI": np.where(edge, 0, 1)}
    rows = AP.finer([{"id": who, "op": "size", "where": [zone], "size_mm": 2.0}] if who else [], {"parts": [], "faces": []}, 1e9, wall=True)
    m = MeshFacts({"cfd": {}, "parts": {}, "finer": rows, "wall_rules": ["the sharp edges", ""]}, arrays)
    got = m.size_where_asked(["all"], 8.0)
    assert got["mm"] == built and got["left_out_pct"] == 80.0
    assert ("7.9 mm on the 20% without a finer size" in AP.words(got)) is (who is None)


# ---------------------------------------------------------------------------- the wall of a flow mesh as a route reads it
def _wall_case(tmp_path, xs):
    """A flat 40 by 40 mm wall of rectangles, 4 mm across and split at `xs` along, as the OpenFOAM mesh a flow route built
    (m) and the scene of its part (mm): face F1, E1 the edge at x = 0, E2 the one along y = 0."""
    ys = np.arange(0.0, 41.0, 4.0)
    P = np.array([[x, y, 0.0] for y in ys for x in xs]) * 1e-3
    n = len(xs)
    quads = [(j * n + i, j * n + i + 1, (j + 1) * n + i + 1, (j + 1) * n + i) for j in range(len(ys) - 1) for i in range(n - 1)]
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    head = "FoamFile { version 2.0; format ascii; class %s; object %s; }\n"
    (pm / "points").write_text(head % ("vectorField", "points") + f"{len(P)}\n(\n" + "\n".join(
        f"({x:.9g} {y:.9g} {z:.9g})" for x, y, z in P) + "\n)\n")
    (pm / "faces").write_text(head % ("faceList", "faces") + f"{len(quads)}\n(\n" + "\n".join(
        f"4({a} {b} {c} {d})" for a, b, c, d in quads) + "\n)\n")
    (pm / "boundary").write_text(head % ("polyBoundaryMesh", "boundary") + "1\n(\n    wall\n    {\n        type wall;\n"
                                 f"        nFaces {len(quads)};\n        startFace 0;\n    }}\n)\n")
    np.savez(tmp_path / "scene.npz", X=np.array([[0, 0, 0], [40, 0, 0], [40, 40, 0], [0, 40, 0.0]]),
             T=np.array([[0, 1, 2], [0, 2, 3]]), F=np.array([1, 1]),
             L=np.array([[0, 0, 0], [0, 40, 0], [0, 0, 0], [40, 0, 0.0]]), Lc=np.array([1, 1, 2, 2]))
    return {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}], "edges": [{"id": "E1"}, {"id": "E2"}]}


def test_the_facts_a_flow_route_writes_are_read_back_with_the_size_along_an_edge(tmp_path):
    """Train L, 22 Dec: the routes wrote the edges' points without a size, the reader wanted one, and every flow build with
    an edge in its CAD ended as "KeyError: 'LH'" after its mesh was made."""
    from meshpipeline.engineer.routes.hexcore import _wall_facts
    xs = np.concatenate([np.arange(0.0, 10.0, 1.0), np.arange(10.0, 41.0, 6.0)])       # 1 mm cells up to 10, then 6 mm
    facts, arrays = _wall_facts(tmp_path, _wall_case(tmp_path, xs), tmp_path / "scene.npz", "wall")
    mesh = MeshFacts({**facts, "cfd": {}}, arrays)
    fine, coarse = (1.0 + 4.0) / 2, (6.0 + 4.0) / 2                                    # (a cell's mean edge)
    assert mesh.size_where_asked(["all"])["mm"] == pytest.approx(coarse)               # (three quarters of the area)
    assert mesh.size_where_asked(["E1"])["mm"] == pytest.approx(fine)
    along = mesh.size_where_asked(["E2"])
    assert along["by"] == "length" and along["mm"] == pytest.approx(coarse)            # by length, not by cells counted
    assert along["mean"] == pytest.approx((10 * fine + 30 * coarse) / 40, rel=0.1)
    assert len(mesh.points_of({"E1"}, mesh._pools["surface"])) >= 40 / fine
    # and through the row the hex core's result writes of it
    from meshpipeline.engineer.routes.built_sizes import _where_asked
    assert _where_asked({"asked_mm": coarse}, facts, arrays)["built_mm"] == pytest.approx(coarse)


def test_a_flow_wall_whose_cad_has_no_edge_is_read_too(tmp_path):
    from meshpipeline.engineer.routes.hexcore import _wall_facts
    scene = {**_wall_case(tmp_path, np.arange(0.0, 41.0, 4.0)), "edges": []}
    z = dict(np.load(tmp_path / "scene.npz"))
    np.savez(tmp_path / "scene.npz", **{**z, "L": np.zeros((0, 3)), "Lc": np.zeros(0, int)})
    facts, arrays = _wall_facts(tmp_path, scene, tmp_path / "scene.npz", "wall")
    assert MeshFacts({**facts, "cfd": {}}, arrays).size_where_asked(["all"])["mm"] == pytest.approx(4.0)


# ------------------------------------------------------------------------------ a region holds cells and the wall in it
def _pipe(wall, fluid, controls=(), **facts):
    """A straight 100 mm pipe of 10 mm radius along x: its wall's faces of `wall` mm and its cells of `fluid` mm (each a number or a
    function of x), on a lattice."""
    x, turn = np.meshgrid(np.arange(0.5, 100, 1.0), np.linspace(0, 2 * np.pi, 24, endpoint=False), indexing="ij")
    C = np.stack([x.ravel(), 10 * np.cos(turn.ravel()), 10 * np.sin(turn.ravel())], axis=1)
    g = np.stack(np.meshgrid(np.arange(0.5, 100, 1.0), np.arange(-9, 10, 2.0), np.arange(-9, 10, 2.0), indexing="ij"), axis=-1).reshape(-1, 3)
    V = g[np.hypot(g[:, 1], g[:, 2]) < 10]
    size = lambda h, P: np.array([h(v) if callable(h) else h for v in P[:, 0]], float)       # noqa: E731
    arrays = {"C": C, "H": size(wall, C), "W": np.ones(len(C)), "O": np.ones(len(C), int), "VC": V, "VH": size(fluid, V), "VW": np.ones(len(V))}
    rows = AP.finer(list(controls), {"parts": [], "faces": []}, 0.2, wall=True)
    return MeshFacts({"cfd": {}, "parts": {"P1": {}}, "faces": {"F1": {}}, "finer": rows, "grows": 0.2, **facts}, arrays)


FIRST_HALF = {"cylinder": [0, 0, 0, 50, 0, 0, 10.5]}


def test_a_size_asked_in_a_region_is_held_to_both_its_cells_and_the_wall_in_it():
    """A size asked in a pipe was judged by its wall while the fluid in it was coarser; a box was judged by its cells, over a wall
    twice as coarse."""
    line = {"id": "A1", "says": "2 mm in the first half", "kind": "asked", "measure": {"what": "element_size", "where": [FIRST_HALF]},
            "target": 2.0, "tolerance_pct": 15}
    ctl = [{"id": "C1", "op": "size", "where": [FIRST_HALF], "size_mm": 2.0}]
    for wall, fluid, told in ((2.0, 2.6, 2.6), (2.8, 2.0, 2.8), (2.0, 2.1, 2.1)):
        m = _pipe(lambda x, w=wall: w if x < 50 else 6.0, lambda x, f=fluid: f if x < 50 else 6.0, ctl)
        assert ACC.measure(line, m, "") == pytest.approx(told) and ACC.within(line, told) is (told == 2.1)
        assert m.size_where_asked([FIRST_HALF], 2.0)["sides"] == {"fluid": pytest.approx(fluid), "wall": pytest.approx(wall)}
        said = ACC.measured_where(line, m)
        assert f"the wall there {wall:g} mm" in said and f"the cells there {fluid:g} mm" in said
    m = _pipe(1.0, 2.0)
    assert ACC.measure({**line, "target": None, "at_most": 1.5}, m, "") == pytest.approx(2.0)           # (the side past the bar)
    assert ACC.measure({**line, "target": None, "at_least": 1.5}, m, "") == pytest.approx(1.0)
    assert ACC.measure({**line, "measure": {"what": "element_size", "where": ["wall", "fluid"]}}, m, "") == pytest.approx(1.0)
    assert ACC.measure({**line, "measure": {"what": "element_size", "where": ["fluid"]}}, m, "") == pytest.approx(2.0)


def test_a_wall_with_a_finer_size_of_its_own_is_no_miss_of_a_region_over_it():
    """1 mm asked on the whole wall and 3 mm in the pipe's first half: the wall keeps the size asked of it."""
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 1.0}, {"id": "C2", "op": "size", "where": [FIRST_HALF], "size_mm": 3.0}]
    m = _pipe(1.0, 3.0, ctl)
    assert [g["of"] for g in m.sides_where_asked([FIRST_HALF], 3.0)] == ["fluid"]
    assert m.size_where_asked(["wall"], 1.0)["mm"] == pytest.approx(1.0)


def test_a_region_with_no_wall_in_it_is_its_cells_and_a_mesh_without_cells_its_wall():
    core = {"cylinder": [0, 0, 0, 100, 0, 0, 5]}
    m = _pipe(1.0, 2.0)
    assert [(g["of"], g["mm"]) for g in m.sides_where_asked([core], 2.0)] == [("fluid", pytest.approx(2.0))]
    m._pools.pop("volume")
    assert [(g["of"], g["mm"]) for g in m.sides_where_asked([FIRST_HALF], 1.0)] == [("wall", pytest.approx(1.0))]


def test_a_regions_row_on_cfmesh_and_snappy_says_both_and_is_done_when_both_are():
    """Merged 22 Dec: the row was read before the cells were measured, and gave the wall's size as the region's."""
    from meshpipeline.engineer.routes.foam_cfd import _places_built
    ctl = [{"id": "C1", "op": "size", "where": [FIRST_HALF], "size_mm": 2.5}]
    for fluid, done in ((2.5, True), (4.0, False)):
        m = _pipe(2.5, fluid, ctl)
        rows = [{"id": "C1", "op": "size", "done": True, "note": "cells of 2.5 mm in the cylinder"}]
        arrays = {k: getattr(m, k) for k in ("C", "H", "O")}
        arrays.update(W=m._pools["surface"].W, VC=m._pools["volume"].C, VH=m._pools["volume"].H, VW=m._pools["volume"].W)
        _places_built(m.facts, arrays, rows, ctl, {"parts": [{"id": "P1"}], "faces": [{"id": "F1"}]})
        assert rows[0]["done"] is done and "the wall there measured 2.5 mm" in rows[0]["note"] and f"the cells there measured {fluid:g} mm" in rows[0]["note"]
        assert rows[0]["built"]["size_mm"] == pytest.approx(fluid)
