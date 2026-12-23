# Responsibility: test the layers gmsh grows (routes A, A2, iA): a direction out of every face of a wall node, no cell inside out, gmsh doing what was settled, and a stop with places where no layers can stand.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import grown_layers as GL
from meshpipeline.engines.bodyfit import prism_layers as PL

#: eight layers, 2 mm in all
H = np.cumsum(0.0829 * 1.3 ** np.arange(8))


def _facing_out(X, T):
    """The triangles of a closed surface turned to face out, each like its neighbours."""
    by: dict = {}
    for i, t in enumerate(T):
        for k in range(3):
            by.setdefault(frozenset((t[k], t[(k + 1) % 3])), []).append(i)
    T, seen, todo = T.copy(), {0}, [0]
    while todo:
        i = todo.pop()
        for k in range(3):
            a, b = T[i][k], T[i][(k + 1) % 3]
            for j in by[frozenset((a, b))]:
                if j not in seen:
                    if any((T[j][m], T[j][(m + 1) % 3]) == (a, b) for m in range(3)):
                        T[j] = T[j][::-1]
                    seen.add(j)
                    todo.append(j)
    return T if np.einsum("ij,ij->i", X[T[:, 0]], np.cross(X[T[:, 1]], X[T[:, 2]])).sum() > 0 else T[:, ::-1]


@pytest.fixture(scope="module")
def blade_on_a_hub():
    """(V, T) of a plate that leans over the block it stands on, as triangles facing out: at the corners of its foot
    its under side, its end and the block meet in one node."""
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize(["-v", "0"])
    try:
        occ = gmsh.model.occ
        hub = occ.addBox(-15, -15, -10, 30, 30, 10)
        foot = [occ.addPoint(*p) for p in ((-6, -1, -1), (6, -1, -1), (6, 1, -1), (-6, 1, -1))]
        blade = occ.extrude([(2, occ.addPlaneSurface([occ.addCurveLoop(
            [occ.addLine(a, b) for a, b in zip(foot, foot[1:] + foot[:1], strict=True)])]))], 0, -7, 12)
        occ.fuse([(3, hub)], [e for e in blade if e[0] == 3])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 1.5)
        gmsh.model.mesh.generate(2)
        tags, X, _ = gmsh.model.mesh.getNodes()
        at = {int(t): i for i, t in enumerate(tags)}
        T = np.array([at[int(n)] for n in gmsh.model.mesh.getElementsByType(2)[1]]).reshape(-1, 3)
        X, T = X.reshape(-1, 3), _facing_out(X.reshape(-1, 3), T)
        used = np.unique(T)
        return X[used], np.searchsorted(used, T)
    finally:
        gmsh.finalize()


def _mean_direction(V, T):
    """What gmsh does left alone: the mean of the faces' normals."""
    fn, _a = PL._face_normals(V, T)
    N = np.zeros_like(V)
    for k in range(3):
        np.add.at(N, T[:, k], fn / np.linalg.norm(fn, axis=1)[:, None])
    return N / np.linalg.norm(N, axis=1)[:, None], fn


def test_an_edge_too_sharp_for_our_own_directions_grows_along_its_middle():
    # a wedge of 20 degrees: nothing leads 65 degrees or less off both its faces, the direction between them is sound (the
    # mean is not, at the ends: two triangles on one side against one on the other)
    a = np.radians(10.0)
    y = np.linspace(0, 40, 11)
    V = np.vstack([np.stack([np.full(11, x), y, np.full(11, z)], 1) for x, z in
                   ((0, 0), (-8 * np.cos(a), 8 * np.sin(a)), (-8 * np.cos(a), -8 * np.sin(a)))])
    T = np.array([t for i in range(10) for t in ((i, i + 1, i + 12), (i, i + 12, i + 11), (i + 1, i, i + 22), (i + 1, i + 22, i + 23))])
    rec: dict = {}
    U, _s, bad = GL.columns(V, T, H, rec, gap_share=0.45, floor=BM.MIN_SCALE)
    assert np.allclose(U[:11] / np.linalg.norm(U[:11], axis=1)[:, None], [1, 0, 0], atol=0.02)
    assert rec["nodes_without_direction"] == 11 and rec["bl_nodes_no_direction"] == 0 and not len(bad)


def _away(V, T, D):
    """How many nodes' directions lead away from one of their own faces."""
    fn = PL._face_normals(V, T)[0]
    return len(np.unique(T[np.einsum("tkj,tj->tk", D[T], fn) <= 0]))


def test_every_column_leads_away_from_all_the_faces_of_its_node(blade_on_a_hub):
    V, T = blade_on_a_hub
    assert _away(V, T, _mean_direction(V, T)[0]) > 0                    # (gmsh's own: the fault this is about)
    rec: dict = {}
    U, s, bad = GL.columns(V, T, H, rec, gap_share=0.45, floor=BM.MIN_SCALE)
    assert _away(V, T, U) == 0 and not len(bad) and rec["bl_nodes_no_direction"] == 0
    assert not GL.cells_inside_out(V[T], (V + U * H[-1])[T], np.r_[0.0, H / H[-1]]).any()
    assert not len(PL.crossing_triangles(V + U * H[-1], T))
    # a corner lowers its own columns, not the wall round it
    assert s.min() >= H[0] / H[-1] and np.median(s) == 1.0
    far = np.linalg.norm(V[:, :2], axis=1) > 14
    assert (s[far & (V[:, 2] < -3)] == 1.0).all()


def test_gmsh_grows_the_columns_that_were_settled(blade_on_a_hub):
    import gmsh
    V, T = blade_on_a_hub
    U, _s, _bad = GL.columns(V, T, H, {}, gap_share=0.45, floor=BM.MIN_SCALE)
    gmsh.initialize(["-v", "0"])
    try:
        gmsh.model.add("w")
        w = gmsh.model.addDiscreteEntity(2)
        gmsh.model.mesh.addNodes(2, w, np.arange(1, len(V) + 1), V.ravel())
        gmsh.model.mesh.addElementsByType(w, 2, [], (T + 1).ravel())
        gmsh.model.mesh.createTopology()
        walls = gmsh.model.getEntities(2)
        gmsh.model.geo.extrudeBoundaryLayer(walls, [1] * len(H), H.tolist(), True, False,
                                            GL.view(gmsh, range(1, len(V) + 1), "w", U))
        gmsh.model.geo.synchronize()
        gmsh.model.mesh.generate(3)
        cells = gmsh.model.mesh.getElementsByType(6)[1].reshape(-1, 6)
        tags, X, _ = gmsh.model.mesh.getNodes()
        P = np.zeros((int(tags.max()) + 1, 3))
        P[tags.astype(int)] = X.reshape(-1, 3)
        assert len(cells) == len(T) * len(H)
        from scipy.spatial import cKDTree
        want = np.vstack([V + U * h for h in np.r_[0.0, H]])
        assert cKDTree(want).query(P[np.unique(cells)])[0].max() < 1e-6
        a, b = P[cells[:, :3]], P[cells[:, 3:]]                          # (every cell gmsh made, by itself)
        assert not GL.cells_inside_out(a, b, np.array([0.0, 1.0])).any()
    finally:
        gmsh.finalize()


def test_columns_with_no_room_come_down_until_their_cells_are_sound():
    # the inside of a box 10 mm wide with a stack of 6 mm asked: its corners' columns run into each other
    g = np.linspace(0, 10, 9)
    quads = []
    for ax in range(3):
        for at in (0.0, 10.0):
            for i in range(8):
                for j in range(8):
                    q = np.zeros((4, 3))
                    q[:, ax], q[:, (ax + 1) % 3] = at, [g[i], g[i + 1], g[i + 1], g[i]]
                    q[:, (ax + 2) % 3] = [g[j], g[j], g[j + 1], g[j + 1]]
                    quads.append(q if at == 0 else q[::-1])                 # (facing in)
    tri = np.array([q[k] for q in quads for k in ([0, 1, 2], [0, 2, 3])])
    V, inv = np.unique(tri.reshape(-1, 3).round(9), axis=0, return_inverse=True)
    T, h = inv.reshape(-1, 3), H * 6.0 / H[-1]
    U, s, bad = GL.columns(V, T, h, {}, gap_share=0.45, floor=BM.MIN_SCALE)
    top, shares = V + U * h[-1], np.r_[0.0, h / h[-1]]
    assert GL.cells_inside_out(V[T], (V + U / s[:, None] * h[-1])[T], shares).any()       # (as asked they would not stand)
    assert not len(bad) and not GL.cells_inside_out(V[T], top[T], shares).any()
    assert not len(PL.crossing_triangles(top, T))


def test_a_low_column_lowers_only_the_ones_the_slope_needs():
    # fine cells under a tall stack, one column made low: the top climbs back within a few rows and stays up
    n = 41
    V = np.array([[x, y, 0.0] for x in range(n) for y in range(n)], dtype=float) * 0.4
    T = np.array([t for x in range(n - 1) for y in range(n - 1) for t in
                  ([n * x + y, n * x + y + n, n * x + y + n + 1], [n * x + y, n * x + y + n + 1, n * x + y + 1])])
    mid = n * (n // 2) + n // 2

    def low(s):
        s = s.copy()
        s[mid] = 0.05
        return s
    h = H * 6.0 / H[-1]
    rec: dict = {}
    U, s, bad = GL.columns(V, T, h, rec, gap_share=0.45, floor=BM.MIN_SCALE, lowered=low)
    assert not len(bad) and s[mid] <= 0.05 + 1e-9
    away = np.linalg.norm(V - V[mid], axis=1)
    # (the slope alone needs the 0.95 of 6 mm it lost over CLIMB; the smoothing eases the way in and out of it)
    assert (s[away > 2 * 0.95 * 6.0 / GL.CLIMB] == 1.0).all(), away[s < 1].max()
    assert not GL.cells_inside_out(V[T], (V + U * h[-1])[T], np.r_[0.0, h / h[-1]]).any()


def test_an_openings_rim_keeps_its_columns_in_the_openings_plane():
    # a pipe cut at 60 degrees: the wall's own direction at the cut leads out of the opening's plane
    n, m = 24, 8
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ring = np.stack([10 * np.cos(a), 10 * np.sin(a)], 1)
    V = np.vstack([np.c_[ring, (np.tan(np.radians(30)) * ring[:, 0] + 20) * k / m] for k in range(m + 1)])
    T = np.array([t for k in range(m) for i in range(n) for t in
                  ((n * k + i, n * (k + 1) + i, n * k + (i + 1) % n), (n * k + (i + 1) % n, n * (k + 1) + i, n * (k + 1) + (i + 1) % n))])
    rim, out = np.arange(n * m, n * (m + 1)), np.array([-np.tan(np.radians(30)), 0.0, 1.0])
    free = GL.columns(V, T, H, {}, gap_share=0.25, floor=0.05)[0]
    U, _s, bad = GL.columns(V, T, H, {}, gap_share=0.25, floor=0.05, rims=[(rim, out)])
    assert np.abs(free[rim] @ out).max() > 0.3 and np.abs(U[rim] @ out).max() < 1e-9 and not len(bad)


def test_a_corners_column_leaves_the_outer_cells_room():
    # a box: the stack stands 1.73 times its height off the box's corners, where the outer cells may begin nearer than that
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy
    def box(half, n):
        c = vtk.vtkTessellatedBoxSource()
        c.SetBounds(*([-half, half] * 3))
        c.SetLevel(n)
        c.QuadsOff()
        w = vtk.vtkCleanPolyData()
        w.SetInputConnection(c.GetOutputPort())
        w.Update()
        o = w.GetOutput()
        V, T = vtk_to_numpy(o.GetPoints().GetData()).astype(float), vtk_to_numpy(o.GetPolys().GetData()).reshape(-1, 4)[:, 1:]
        out = np.einsum("ij,ij->i", np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), V[T].mean(axis=1))
        return V, np.where((out > 0)[:, None], T, T[:, ::-1]).astype(np.int64)
    V, T = box(10.0, 8)
    outer = box(10.0 + 1.05 * H[-1], 12)
    free = GL.columns(V, T, H, {}, gap_share=0.45, floor=0.02)[0]
    U, s, bad = GL.columns(V, T, H, {}, gap_share=0.45, floor=0.02, outer=outer)
    edge = 10.0 + 1.05 * H[-1]
    assert np.abs(V + free * H[-1]).max() > edge and not len(bad)
    from meshpipeline.engines.bodyfit import prism_layers as PL
    assert not len(PL.crossing_triangles(np.vstack([V + U * H[-1], outer[0]]), np.vstack([T, outer[1] + len(V)])))
    assert (edge - np.abs(V + U * H[-1]).max()) > 0.9 * (H[-1] - H[-2]) * 0.5 and s.min() > 0.02


def test_layers_that_cannot_stand_stop_before_the_fill_with_every_place(tmp_path):
    # four triangles of a fan folded flat on itself: no direction leads away from a face and from its own back
    V = np.array([[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0.0]])
    T = np.array([[0, 1, 2], [0, 2, 3], [0, 2, 1], [0, 3, 2]])
    rec: dict = {}
    U, s, bad = GL.columns(V, T, H, rec, gap_share=0.45, floor=BM.MIN_SCALE)
    assert len(bad) and rec["bl_nodes_no_direction"] == 4
    with pytest.raises(RuntimeError, match="no direction leads away from all of its faces"):
        BM.stop_where_no_layers_stand(tmp_path, {"spots": True}, V, T, U, s, H, bad, rec)
    assert rec[BM.LAYERS_FOLD] == len(bad) == len(rec["fill_points_mm"])
    # ...and the stop says how high the layers stand at its places
    from meshpipeline.engines.bodyfit import spot_fill as SF
    assert len(SF._heights_at(tmp_path, rec["fill_points_mm"], 10.0)) == len(bad)


def test_a_wall_with_room_keeps_the_whole_stack():
    V = np.array([[x, y, 0.0] for x in range(6) for y in range(6)], dtype=float) * 4
    T = np.array([t for x in range(5) for y in range(5) for t in
                  ([6 * x + y, 6 * x + y + 6, 6 * x + y + 7], [6 * x + y, 6 * x + y + 7, 6 * x + y + 1])])
    U, s, bad = GL.columns(V, T, H, {}, gap_share=0.45, floor=BM.MIN_SCALE)
    assert not len(bad) and (s == 1.0).all() and np.allclose(U, [0, 0, 1])


def _grown_on(V, T, heights, s):
    """Columns straight up from a flat wall, `s` of the stack each."""
    return GL.Grown(np.arange(1, len(V) + 1), V, T, np.outer(s, [0.0, 0.0, 1.0]), np.asarray(s, float), heights)


def _sheet(n=12, h=1.0):
    g = np.arange(n + 1) * h
    V = np.array([[x, y, 0.0] for y in g for x in g])
    at = lambda i, j: j * (n + 1) + i  # noqa: E731
    T = np.array([t for j in range(n) for i in range(n) for t in ((at(i, j), at(i + 1, j), at(i + 1, j + 1)),
                                                                  (at(i, j), at(i + 1, j + 1), at(i, j + 1)))])
    return V, T


def test_a_lowered_column_keeps_the_first_layer_that_was_asked():
    # 22 Dec, the fan: 0.029 mm asked, 0.0046 built where the stack came down, for every layer came down with it
    V, T = _sheet()
    s = np.ones(len(V))
    s[V[:, 0] < 5] = 0.6
    levels, moved = GL.first_kept(_grown_on(V, T, H, s))
    first = levels[:, 1] * s * H[-1]
    assert np.allclose(first, H[0], rtol=1e-3) and moved[s < 1].all() and not moved[s == 1].any()
    assert np.allclose(levels[:, -1], 1.0) and (np.diff(levels, axis=1) > 0).all()
    # a column with no room for that many first layers has even ones, thinner
    thin, _m = GL.first_kept(_grown_on(V, T, H, np.full(len(V), 0.1)))
    assert np.allclose(np.diff(thin, axis=1), 1.0 / len(H))


def test_gmsh_s_own_cells_get_the_first_layer(tmp_path):
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit.heard import heard  # noqa: F401 - (the same gmsh the mesher starts)
    V, T = _sheet(6)
    s = np.where(V[:, 0] < 3, 0.6, 1.0)
    g = _grown_on(V, T, H, s)
    gmsh.initialize(["-v", "0"])
    try:
        gmsh.model.add("w")
        w = gmsh.model.addDiscreteEntity(2)
        gmsh.model.mesh.addNodes(2, w, g.tags, V.ravel())
        gmsh.model.mesh.addElementsByType(w, 2, [], (T + 1).ravel())
        gmsh.model.mesh.createTopology()
        gmsh.model.geo.extrudeBoundaryLayer(gmsh.model.getEntities(2), [1] * len(H), H.tolist(), True, False,
                                            GL.view(gmsh, g.tags, "w", g.U))
        gmsh.model.geo.synchronize()
        gmsh.model.mesh.generate(3)

        def firsts():
            z = np.sort(np.unique(np.round(gmsh.model.mesh.getNodes()[1].reshape(-1, 3), 6), axis=0)[:, 2])
            return z[z > 1e-9].min(), z.max()
        low, top = firsts()
        assert np.isclose(low, 0.6 * H[0], rtol=1e-3)
        rec: dict = {}
        GL.keep_first(gmsh, g, rec)
        assert np.allclose(firsts(), (H[0], top), rtol=1e-3) and rec["bl_first_layer_kept_columns"] == int((s < 1).sum())
    finally:
        gmsh.finalize()


def test_layers_do_not_lean_past_the_solvers_limit_where_columns_differ():
    # 22 Dec, a propeller: 12,508 of its 12,630 faces past 70 degrees were in the layers, beside lowered columns that lean
    V, T = _sheet(20)
    lean = np.tile([1.2, 0.0, 1.0], (len(V), 1))
    s = np.clip((V[:, 0] - 4.0) / 6.0, 0.2, 1.0)
    C = lean * (s * 6.0)[:, None]
    shares = np.r_[0.0, H / H[-1]]
    two = GL.pairs(T)
    between, across = GL.leaning(V, T, C, shares, two)
    assert between.sum() > 0 and sum(x.sum() for x in GL.leaning(V, T, lean * 1.2, shares, two)) == 0
    # looked at in part, the same answer there
    t, e = np.arange(0, len(T), 7), np.arange(0, len(two[0]), 5)
    some = GL.leaning(V, T, C, shares, two, (t, e))
    assert np.array_equal(some[0], between[t]) and np.array_equal(some[1], across[e])


def test_a_first_layer_taller_than_the_walls_own_cells_comes_down(tmp_path):
    # 22 Dec, a finned block: nothing could stand in the corners between fins, for no column went under the first layer
    V, T = _sheet(10, 0.05)
    V = np.vstack([V, [[x, 0.0, y] for x, y, _z in V if y > 0]])
    n = 11
    up = lambda i, j: i if j == 0 else 121 + (j - 1) * n + i  # noqa: E731
    W = np.array([t for j in range(10) for i in range(10) for t in ((up(i, j), up(i + 1, j + 1), up(i + 1, j)),
                                                                    (up(i, j), up(i, j + 1), up(i + 1, j + 1)))])
    T = np.vstack([T, W])
    heights = np.cumsum(np.full(4, 0.3))
    rec: dict = {}
    _U, s, bad = GL.columns(V, T, heights, rec, gap_share=0.45, floor=0.05)
    assert not len(bad) and 0 < s.min() * heights[-1] < 0.3
