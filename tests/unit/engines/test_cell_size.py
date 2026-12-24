# Responsibility: ONE MEASURE OF SIZE (cells asked and built at one size were told as finer ones, "not met"): every kind of cell built at a known spacing measures that spacing, in every place the number is said.
from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from tests.cell_shapes import BOX, SIDES, Points, of_faces, write_case

from meshpipeline.engines import cell_size as CS
from meshpipeline.engines import cfd_cell_measures as CM

H = 3.0
_T = np.array([[0, 0, 0], [1, 0, 0], [0.5, math.sqrt(3) / 2, 0]])


def _prism(high: float) -> np.ndarray:
    return np.vstack([_T * H, _T * H + [0, 0, high]])


CELLS = {
    # each: its corners, made at a spacing of H
    "a tetrahedron": np.vstack([_T, [0.5, math.sqrt(3) / 6, math.sqrt(2 / 3)]]) * H,
    "a pyramid": np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0.5, 0.5, math.sqrt(0.5)]]) * H,
    "a prism": _prism(H),
    "a cube": BOX * H,
    # what stands across the spacing is a number of its own: a layer's height, a sweep's step
    "a layer's prism": _prism(0.05),
    "a swept prism": _prism(5 * H),
    "a layer's hexahedron": BOX * [H, H, 0.05],
    "a swept hexahedron": BOX * [H, 5 * H, H],
}
def _sizes(mesh) -> np.ndarray:
    return CS.of_cells(mesh, CM.volumes_and_centres(mesh)[0], CM.kind_of_cells(mesh))


@pytest.mark.parametrize("name", CELLS)
def test_every_kind_measures_the_spacing_it_was_made_at_however_it_lies_and_however_it_is_kept(name):
    turn = np.linalg.qr(np.random.default_rng(3).normal(size=(3, 3)))[0]
    if np.linalg.det(turn) < 0:
        turn = -turn
    for P in (CELLS[name], CELLS[name] @ turn + [7.0, -2.0, 1.0]):
        n = len(P)
        assert CS.of_solids(P, np.arange(n)[None])[0] == pytest.approx(H, rel=1e-9)
        assert CS.of_corners(P[None])[0] == pytest.approx(H, rel=1e-9)
        assert _sizes(of_faces(P, [SIDES[n]]))[0] == pytest.approx(H, rel=1e-9)


def test_a_cube_beside_finer_cubes_is_still_its_own_size():
    """Its side is cut in four and its edges in two by theirs: a polyhedron in the file, and no smaller for it."""
    p = Points()

    def cube(x, y, z, h):
        return p.box((x, y, z), h)
    fine = [cube(H, y * H / 2, z * H / 2, H / 2) for y, z in itertools.product((0, 1), repeat=2)]
    mid = {frozenset((a, b)): p(*(np.add(p.P[a], p.P[b]) / 2)) for f in cube(0, 0, 0, H) for a, b in zip(f, [*f[1:], f[0]], strict=True)
           if p.P[a][0] == H == p.P[b][0]}
    big = []
    for f in cube(0, 0, 0, H):
        if all(p.P[v][0] == H for v in f):
            big += [tuple(reversed(g)) for c in fine for g in c if all(p.P[v][0] == H for v in g)]
        else:
            big.append(tuple(v for a, b in zip(f, [*f[1:], f[0]], strict=True) for v in (a, *([mid[frozenset((a, b))]] if frozenset((a, b)) in mid else []))))
    mesh = of_faces(p.P, [big, *fine])
    assert CM.kind_of_cells(mesh).tolist() == [CS.POLY, CS.HEX, CS.HEX, CS.HEX, CS.HEX]
    assert _sizes(mesh) == pytest.approx([H, H / 2, H / 2, H / 2, H / 2], rel=1e-9)


def _delaunay(h: float, order: int = 1, body: str = "box"):
    """An even mesh of a body as the FEA route has gmsh make it (its inside asked finer by the measured factor)."""
    from meshpipeline.engines.region_size import field_for
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 30, 30, 30) if body == "box" else gmsh.model.occ.addSphere(0, 0, 0, 15)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", h)
        gmsh.model.mesh.setSizeCallback(lambda dim, *_a: field_for(h, 1) if dim == 3 else h)
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.setOrder(order)
        from meshpipeline.engineer.gmsh_facts import mesh_facts
        facts, arrays = mesh_facts(gmsh, 1.0)
        tags, xyz, _p = gmsh.model.mesh.getNodes()
        at = np.zeros(int(tags.max()) + 1, np.int64)
        at[tags.astype(np.int64)] = np.arange(len(tags))
        kind, nodes = {1: (4, 4), 2: (11, 10)}[order]
        conn = at[np.asarray(gmsh.model.mesh.getElementsByType(kind)[1], np.int64)].reshape(-1, nodes)[:, :4]
        return facts, arrays, xyz.reshape(-1, 3), conn
    finally:
        gmsh.finalize()


def test_an_even_mesh_asked_at_a_size_measures_it_as_a_solid_and_as_the_same_cells_in_a_flow_mesh():
    from meshpipeline.engineer.mesh_facts import MeshFacts
    facts, arrays, X, conn = _delaunay(H)
    solid = MeshFacts(facts, arrays)
    got = solid.size_where_asked(["P1"], H)["mm"]
    assert got == pytest.approx(H, rel=0.06)                        # (its larger tetrahedra weigh more: some 3% over)
    a, b, c, d = (X[conn[:, k]] for k in range(4))
    turned = np.where(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a)[:, None] > 0, conn, conn[:, [1, 0, 2, 3]])
    mesh = of_faces(X, [[tuple(t[i] for i in f) for f in SIDES[4]] for t in turned.tolist()])
    V, _C = CM.volumes_and_centres(mesh)
    size = _sizes(mesh)
    assert CS.middle(size, V) == pytest.approx(got, rel=1e-6)
    assert CS.middle(np.cbrt(np.abs(V)), V) < 0.55 * H              # (what it was told as before)
    # every place the number is said reads the same one
    assert facts["parts"]["P1"]["median"] == pytest.approx(got, rel=1e-3) == solid.size_of("all")["median"]
    assert CM._measure(mesh)["cell_size_m"] == pytest.approx(size, rel=1e-12)


def test_a_curved_mesh_measures_as_the_straight_one_on_its_corners():
    straight, curved = (_delaunay(4.0, order, "ball")[0] for order in (1, 2))
    for kind, name in (("parts", "P1"), ("faces", "F1")):
        a, b = ({k: v for k, v in m[kind][name].items() if k != "min_quality"} for m in (straight, curved))
        assert a == b and a["median"] == pytest.approx(4.0, rel=0.08)


def test_the_size_of_a_place_is_by_how_much_of_it_each_element_is():
    size, area = np.r_[np.ones(900), np.full(100, 3.0)], np.r_[np.ones(900), np.full(100, 9.1)]
    assert CS.spread(size)["median"] == 1.0 and CS.spread(size, area)["median"] == 3.0
    assert CS.spread(np.zeros(0)) == {"count": 0}


def _duct() -> dict:
    """Cubes of H, 4 x 8 x 4 of them, over one layer 0.2 high."""
    p, cells = Points(), []
    zs = [0.0, 0.2, *(0.2 + H * np.arange(1, 5)).tolist()]
    for i, j, k in itertools.product(range(4), range(8), range(5)):
        cells.append(p.box((H * i, H * j, zs[k]), (H, H, zs[k + 1] - zs[k])))
    return of_faces(p.P, cells)


def test_a_flow_mesh_says_one_size_to_opus_on_the_checklist_in_the_picture_and_on_the_page(tmp_path):
    from meshpipeline.engineer import acceptance as ACC
    from meshpipeline.engineer import cfd_cut, fluid_cells
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.render import face_quality as FQ
    ws = write_case(tmp_path, _duct(), 32)
    facts: dict = {"cfd": {}, "parts": {}, "faces": {}, "edges": {}}
    held = {"C": np.zeros((1, 3)), "H": np.array([99.0]), "O": np.array([1])}
    fluid_cells.onto(facts, held, ws)
    its = MeshFacts(facts, held)
    line = {"id": "A1", "says": "3 mm cells in the fluid", "measure": {"what": "element_size", "where": ["fluid"], "stat": "median"},
            "target": H, "tolerance_pct": 20}
    assert ACC.measure(line, its, "bodyfit") == pytest.approx(H, rel=1e-4)
    assert facts["fluid"]["median"] == its.size_of("fluid")["median"] == pytest.approx(H, rel=1e-4)
    # (the layer's own cells: 3 mm along the wall, however thin)
    assert its.size_of({"box": [0.0, 0.0, 0.0, 12.0, 24.0, 0.2]})["median"] == pytest.approx(H, rel=1e-4)
    assert np.median(cfd_cut.read(ws / "constant" / "polyMesh").size) == pytest.approx(H, rel=1e-4)
    extras: dict = {}
    assert FQ.quality_fields(ws / "constant" / "polyMesh", non_ortho_limit=65.0, extras=extras)
    assert np.median(extras["cell_sizes"]) * 1e3 == pytest.approx(H, rel=1e-4)


def test_on_a_flow_mesh_a_size_says_whether_it_is_the_walls_or_the_fluids():
    """A size asked of the fluid, written on "all", was measured on the wall's faces: met, over cells twice as big that only
    the pictures showed."""
    from meshpipeline.engineer import acceptance as ACC
    from meshpipeline.engineer.mesh_facts import MeshFacts

    def line(where, what="element_size"):
        return {"id": "A1", "says": "10 mm", "measure": {"what": what, "where": [where], "to": ["F1"]}, "target": 10.0, "tolerance_pct": 25}
    known = {"all", "P1", "F1"}.__contains__
    assert "'fluid'" in ACC.check_line(line("all"), known, flow=True)
    assert not ACC.check_line(line("all", "layer_count"), known, flow=True)
    for ok in ("wall", "fluid", "P1", {"box": [0, 0, 0, 1, 1, 1]}):
        assert not ACC.check_line(line(ok), known, flow=True)
    assert ACC.check_line(line("fluid"), known) and not ACC.check_line(line("all"), known)
    at = np.random.default_rng(1).uniform(0, 300, (400, 3))
    cells = np.r_[np.full(100, 12.0), np.full(300, 24.0)]
    held = {"C": at[:50], "H": np.full(50, 12.2), "O": np.ones(50, int), "VC": at, "VH": cells, "VW": cells**3}
    its = MeshFacts({"cfd": {}, "finer": []}, held)
    assert ACC.measure(line("wall"), its, "bodyfit") == pytest.approx(12.2)
    assert ACC.measure(line("fluid"), its, "bodyfit") == pytest.approx(24.0)
    assert its.at_points([at[200].tolist()])[0]["of"] == "fluid" and its.summary()["size_everywhere_mm"]["of"] == "wall"
    # a build measured the old way kept no volumes: its cells are not measured, never measured wrongly
    del held["VW"]
    assert ACC.measure(line("fluid"), MeshFacts({"cfd": {}, "finer": []}, held), "bodyfit") is None


def test_the_fluid_beside_a_finer_wall_is_measured_past_the_way_back_from_it():
    from meshpipeline.engineer import asked_places as AP
    from meshpipeline.engineer.mesh_facts import MeshFacts
    z = np.linspace(0.5, 199.5, 200)
    wall = np.array([[-50.0, -50, 0], [50, -50, 0], [0, 80, 0]])
    held = {"C": wall.mean(axis=0)[None], "H": np.array([2.0]), "O": np.array([1]), "MX": wall, "MT": np.array([[0, 1, 2]]), "MF": np.array([1]),
            "VC": np.c_[np.zeros((200, 2)), z], "VH": np.minimum(2.0 + 0.3 * z, 12.0), "VW": np.ones(200)}
    controls = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 2.0}]
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}]}
    its = MeshFacts({"cfd": {}, "finer": AP.finer(controls, scene, 0.3, wall=True), "grows": 0.3}, held)
    got = its.size_where_asked(["fluid"], 12.0)
    assert got["mm"] == pytest.approx(12.0) and got["left_out"][0]["said"] == "2 mm on the wall"
    assert not its.size_where_asked(["wall"], 2.0)["left_out"]


def _drawn(X, quads, trias):
    """A sheet's or a section's mesh as its route writes it (routes/sheet_fea, routes/plane_fea): every element drawn as
    triangles, a quadrilateral as two."""
    X, Q, T = np.asarray(X, float), np.asarray(quads, np.int64).reshape(-1, 4), np.asarray(trias, np.int64).reshape(-1, 3)
    size = np.concatenate([CS.of_plane(X, Q), CS.of_plane(X, T)])
    area = np.concatenate([CS.plane_area(X, Q), CS.plane_area(X, T)])
    mid = np.vstack([X[Q].mean(axis=1), X[T].mean(axis=1)])
    n = len(Q)
    return size, area, mid, {"C": mid, "H": size, "W": area, "O": np.ones(len(size), int), "MX": X, "MT": np.vstack([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]], T]),
                             "ME": np.r_[np.arange(n), np.arange(n), n + np.arange(len(T))]}


def test_a_quadrilateral_is_measured_by_its_four_sides_on_a_face_as_on_its_part():
    """22 Dec, a bend of six rows 1.3 mm round it by 2.9 along: 2.08 mm in the build's own note and 2.44 in the size line, which
    took the line between the two triangles a quadrilateral is drawn as for a side of it."""
    from meshpipeline.engineer.mesh_facts import MeshFacts
    x, y = np.arange(7) * 1.31, np.arange(13) * 2.86
    X = [(a, b, 0.0) for a in x for b in y]
    Q = [(i * 13 + j, (i + 1) * 13 + j, (i + 1) * 13 + j + 1, i * 13 + j + 1) for i in range(6) for j in range(12)]
    # (a row of triangles beside it, and the elements on two CAD faces at once: a sheet stands for both sides of its wall)
    X += [(-2.0, b, 0.0) for b in y]
    T = [t for j in range(12) for t in ((91 + j, j, j + 1), (91 + j, j + 1, 92 + j))]
    size, area, mid, a = _drawn(X, Q, T)
    a = {**a, "MT": np.vstack([a["MT"], a["MT"]]), "ME": np.r_[a["ME"], a["ME"]], "MF": np.repeat([1, 2], len(a["MT"]))}
    m = MeshFacts({"parts": {}, "faces": {}, "edges": {}}, a)
    its = m._pools["surface"]
    assert len(its.H) == 2 * len(size)
    for f in (1, 2):
        on = its.O == f
        assert np.allclose(its.H[on], size) and np.allclose(its.W[on], 2 * area) and np.allclose(its.C[on], mid)
        assert m.size_where_asked([f"F{f}"], 1.5)["mm"] == pytest.approx(CS.middle(size, area))
    assert its.H[:len(Q)] == pytest.approx((1.31 + 2.86) / 2)


def test_a_mesh_of_triangles_reads_as_it_did():
    from meshpipeline.engineer.mesh_facts import MeshFacts
    rng = np.random.default_rng(1)
    X, T = np.c_[rng.random((60, 2)) * 20, np.zeros(60)], rng.permuted(np.tile(np.arange(60), (90, 1)), axis=1)[:, :3]
    size, area, mid, a = _drawn(X, np.zeros((0, 4)), T)
    face = rng.integers(1, 4, len(T))
    for of in (True, False):                                    # (a build kept before each triangle's element was: its own)
        its = MeshFacts({}, {k: v for k, v in {**a, "MF": face}.items() if of or k != "ME"})._pools["surface"]
        assert np.allclose(its.H, size) and np.allclose(its.W, 2 * area) and np.allclose(its.C, mid) and (its.O == face).all()
