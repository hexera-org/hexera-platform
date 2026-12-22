# Responsibility: Say where gmsh's own extrusion (routes A, A2 and iA) puts every column of wall layers: a direction out of all the faces round its wall node, a height with room for it, and no cell inside out, settled before gmsh is started.
# Owns: the columns handed to gmsh as a vector view, and the stop with every place where no column can stand.
# Boundaries: numpy only (vtk for the gap rays, in prism_layers); no mesher runs here. Millimetres.
# Collaborates with: engines/bodyfit/prism_layers.py (the directions, gaps and crossings of the columns we build ourselves), bodyfit_mesh.volume (outside a body), internal_mesh.route_a (inside a part).
"""THE LAYERS GMSH GROWS, SETTLED BEFORE IT GROWS THEM.

Left alone, gmsh grows each wall node along the mean of its faces' normals. Where a blade's edge runs into a hub that mean
can point away from one of the faces: the lowest cell there is inside out whatever the stack's height is (22 Dec, the live
fan: 12 nodes, two at each blade root, 66 broken cells in six builds, unchanged at 0.6, 0.5 and 0.25 of the height; each was
found by checkMesh after minutes of filling). gmsh takes the direction from a view, so it gets the one the columns we build
ourselves have; and as the columns are then known, every cell of them is checked here."""
from __future__ import annotations

from collections.abc import Callable, Iterable

import numpy as np

from meshpipeline.engines.bodyfit import prism_layers as PL

#: a triangle of the layers' top turned further than this from the wall under it, or left with less than this share of its
#: area, is lowered
TOP_FACING_COS = 0.5
TOP_AREA_SHARE = 0.2
#: ...so the top climbs from a lower column to its neighbours at most this steeply over the wall (a twentieth under what
#: TOP_FACING_COS allows, for columns that lean)
CLIMB = 0.95 * float(np.tan(np.arccos(TOP_FACING_COS)))
#: what level columns are lowered to, a pass
CUT = 0.7
#: a column's top stops at this share of the way to where its neighbour's would meet it
CONVERGE_SHARE = 0.4
SMOOTH_PASSES = 5
#: the walk to the middle direction: its error falls as one over the steps
BALL_STEPS = 400


def cells_inside_out(A: np.ndarray, B: np.ndarray, shares: np.ndarray) -> np.ndarray:
    """Which columns of prisms have a cell that is inside out or has no volume: A, B (m, 3, 3) the corners on the wall and
    on the layers' top, `shares` how far up each layer ends. Judged as checkMesh does: every face of a cell seen from the
    cell's middle."""
    bad = np.zeros(len(A), bool)
    n0 = np.cross(A[:, 1] - A[:, 0], A[:, 2] - A[:, 0])
    for f0, f1 in zip(shares[:-1], shares[1:], strict=True):
        P, Q = A + f0 * (B - A), A + f1 * (B - A)
        mid = (P.mean(axis=1) + Q.mean(axis=1)) / 2.0
        sides = [np.stack([P[:, k], P[:, (k + 1) % 3], Q[:, (k + 1) % 3], Q[:, k]], axis=1) for k in range(3)]
        for F in (P[:, ::-1], Q, *sides):
            c = F.mean(axis=1)
            n = sum(np.cross(F[:, k] - c, F[:, (k + 1) % F.shape[1]] - c) for k in range(F.shape[1]))
            bad |= np.einsum("ij,ij->i", n, c - mid) <= 0
    return bad | (np.einsum("ij,ij->i", n0, (B - A).mean(axis=1)) <= 0)


def middle(nodes: np.ndarray, T: np.ndarray, fh: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the direction that leads away from every face of each of `nodes` as squarely as any can; how squarely from the
    worst of them, its cosine): the middle of the smallest ball round the faces' normals (Badoiu and Clarkson's walk to
    it). The mean leans to the side with more triangles, and on an edge too sharp for prism_layers.directions it ends up
    behind the other side."""
    at = np.full(int(T.max()) + 1, -1)
    at[nodes] = np.arange(len(nodes))
    n, f = at[T.ravel()], np.repeat(np.arange(len(T)), 3)
    n, f = n[at[T.ravel()] >= 0], f[at[T.ravel()] >= 0]
    o = np.argsort(n, kind="stable")
    n, f = n[o], f[o]
    lo = np.flatnonzero(np.r_[True, n[1:] != n[:-1]])
    F = fh[f]
    c = np.add.reduceat(F, lo) / np.diff(np.r_[lo, len(n)])[:, None]
    for i in range(1, BALL_STEPS):
        off = np.einsum("ij,ij->i", F - c[n], F - c[n])
        far = np.lexsort((off, n))[np.r_[lo[1:], len(n)] - 1]
        c += (F[far] - c) / (i + 1)
    c /= np.maximum(np.linalg.norm(c, axis=1)[:, None], 1e-300)
    return c, np.minimum.reduceat(np.einsum("ij,ij->i", F, c[n]), lo)


def _over(A, C, fh, area, shares) -> np.ndarray:
    """Which triangles `A` of the wall have layers that cannot stand with the columns `C` (mm) on their corners."""
    B = A + C
    n = np.cross(B[:, 1] - B[:, 0], B[:, 2] - B[:, 0])
    a = 0.5 * np.linalg.norm(n, axis=1)
    facing = np.einsum("ij,ij->i", n, fh) / np.maximum(2 * a, 1e-300)
    return (facing < TOP_FACING_COS) | (a < TOP_AREA_SHARE * area) | cells_inside_out(A, B, shares)


def _lower(A, full, st, fh, area, shares) -> np.ndarray:
    """What the three columns (their shares `st` of `full`, mm) of triangles `A` come down to where their cells cannot stand.
    Where they would at the height of the lowest, only what the others have over it, until the layers' top climbs no steeper
    than CLIMB over the wall (cut below that, each ring of columns pulled the next one down: on the fan the full stack was
    lost over whole blades); else all three."""
    low = st.min(axis=1)[:, None]
    # (within a twentieth of level, or of CLIMB, the exact cut is next to nothing: the next one is by CUT)
    fine = (st.max(axis=1) > 1.05 * low[:, 0]) & ~_over(A, full * low[:, :, None], fh, area, shares)
    e1, e2 = A[:, 1] - A[:, 0], A[:, 2] - A[:, 0]
    a, b, c = (np.einsum("ij,ij->i", x, y) for x, y in ((e1, e1), (e1, e2), (e2, e2)))
    h = np.linalg.norm(full, axis=2) * st
    h1, h2 = h[:, 1] - h[:, 0], h[:, 2] - h[:, 0]
    climb = np.sqrt(np.maximum((c * h1 * h1 - 2 * b * h1 * h2 + a * h2 * h2) / np.maximum(a * c - b * b, 1e-300), 0.0))
    keep = np.where(climb > 1.05 * CLIMB, CLIMB / np.maximum(climb, 1e-300), CUT)
    return np.where(fine[:, None], low + (st - low) * keep[:, None], st * CUT)


def columns(V: np.ndarray, T: np.ndarray, heights: np.ndarray, rec: dict, *, gap_share: float, floor: float,
            lowered: Callable[[np.ndarray], np.ndarray] | None = None,
            rims: Iterable[tuple[np.ndarray, np.ndarray]] = (),
            outer: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """LAD-cfd-tmp97 (each wall node's column as gmsh takes it: its direction, as long as its share of the stack; that share; the
    triangles over which no layers can stand). The full stack wherever it has room; lower where two columns run together (a
    corner), where a wall faces it (`gap_share` of the gap), where `lowered` says so, and where a cell or the layers' top
    would fold or run into another part of it. A column is never lowered under the first layer's own height: what is
    still wrong there is not the height's fault. `rims`: (nodes, normal) of each opening, whose columns stay in its plane.
    `outer`: the surface (points, triangles) the outer cells begin at; the fill needs room for a cell under it."""
    H = np.asarray(heights, dtype=float)
    total, shares = float(H[-1]), np.concatenate([[0.0], H / H[-1]])
    fn, area = PL._face_normals(V, T)
    fh = fn / np.maximum(np.linalg.norm(fn, axis=1)[:, None], 1e-300)
    D, sees = PL.directions(V, T, rec)
    sees = sees.copy()
    if len(edge := np.flatnonzero(~sees)):
        D[edge], worst = middle(edge, T, fh)
        sees[edge] = worst > 0
    held = np.zeros(len(V), bool)
    for nodes, normal in rims:
        nn = np.asarray(normal, float) / max(float(np.linalg.norm(normal)), 1e-300)
        flat = D[nodes] - (D[nodes] @ nn)[:, None] * nn
        long = np.linalg.norm(flat, axis=1)
        # (a wall that meets the opening along it has no direction in its plane: that column keeps its own)
        there = long > np.cos(np.radians(PL.CELL_ANGLE_MAX))
        D[nodes[there]], held[nodes[there]] = flat[there] / long[there, None], True
    # (the turn at an edge spread over the stack's height, and each column as long as makes a height stand off the wall)
    U = PL.settle_directions(V, T, D, np.tile(np.r_[0.0, H[:2]], (len(V), 1)), total, hold=held, rec=rec)
    D = U / np.maximum(np.linalg.norm(U, axis=1)[:, None], 1e-300)
    E = PL._edges(T)
    d, du = V[E[:, 1]] - V[E[:, 0]], U[E[:, 1]] - U[E[:, 0]]
    dd, l2 = np.einsum("ij,ij->i", d, du), np.einsum("ij,ij->i", d, d)
    s = np.ones(len(V))
    room = np.where(dd < 0, CONVERGE_SHARE * -l2 / np.where(dd < 0, dd, -1.0) / total, np.inf)
    for k in (0, 1):
        np.minimum.at(s, E[:, k], room)
    rec["bl_share_corner_limited"] = float(np.mean(s < 0.999))
    gap = PL._gap_limits(V, T, D, total / gap_share)
    rec["bl_gap_limited_nodes"] = int(np.isfinite(gap).sum())
    s = np.minimum(s, gap_share * gap / total)
    long = np.linalg.norm(U, axis=1) * total
    Vo, To = (np.zeros((0, 3)), np.zeros((0, 3), np.int64)) if outer is None else outer
    if len(To):
        # (the column at a corner is longer than the stack is high, and the outer cells stand off by the stack's height:
        # what is left between them holds a cell as high as the last layer)
        last = total * (shares[-1] - shares[-2])
        room = PL._gap_limits(V, T, D, float(long.max()) + last, (Vo, To)) - last
        s = np.minimum(s, np.maximum(room, 0.0) / long)
        rec["bl_outer_limited_nodes"] = int((room < long).sum())
    if lowered is not None:
        s = lowered(s)
    for _ in range(SMOOTH_PASSES):
        nb = np.full(len(V), 2.0)
        np.minimum.at(nb, E[:, 0], s[E[:, 1]])
        np.minimum.at(nb, E[:, 1], s[E[:, 0]])
        s = np.minimum(s, 0.5 * (s + nb))
    s = np.maximum(s, floor)
    least, full = min(float(H[0]) / total, floor), U * total
    look, wrong, passes = np.arange(len(T)), np.zeros(len(T), bool), 0
    while True:
        while len(look):
            t = T[look]
            wrong[look] = _over(V[t], full[t] * s[t][:, :, None], fh[look], area[look], shares)
            bad = np.flatnonzero(wrong)
            to = np.full(len(V), np.inf)
            np.minimum.at(to, T[bad], _lower(V[T[bad]], full[T[bad]], s[T[bad]], fh[bad], area[bad], shares))
            cut = np.flatnonzero((to < s) & (s > least))
            if not len(cut):
                break
            s[cut] = np.maximum(to[cut], least)
            moved = np.zeros(len(V), bool)
            moved[cut] = True
            look = np.flatnonzero(moved[T].any(axis=1))
            passes += 1
        # (against the outer cells' surface too: a triangle of the top can cross it between three columns that do not)
        cross = PL.crossing_triangles(np.vstack([V + full * s[:, None], Vo]), np.vstack([T, To + len(V)]))
        cross = cross[cross < len(T)]
        cut = np.unique(T[cross])
        cut = cut[s[cut] > least]
        if not len(cut):
            wrong[cross] = True
            break
        s[cut] = np.maximum(s[cut] * CUT, least)
        look = np.flatnonzero(np.isin(T, cut).any(axis=1))
    rec["bl_settle_passes"] = passes
    rec["bl_nodes_no_direction"] = int((~sees).sum())
    rec["bl_untangle_bad_left"] = int(wrong.sum())
    rec["bl_scale_share_reduced"], rec["bl_scale_min"] = float(np.mean(s < 0.999)), float(s.min())
    # the wall by area: the full stack, a thinner one, and a stack collapsed to (nearly) nothing
    s_face, tot = s[T].min(axis=1), float(area.sum()) or 1.0
    rec["wall_full_stack_share"] = float(area[s_face >= 0.999].sum() / tot)
    rec["wall_collapsed_share"] = float(area[s_face <= 2.5 * floor].sum() / tot)
    rec["wall_reduced_share"] = max(0.0, 1.0 - rec["wall_full_stack_share"] - rec["wall_collapsed_share"])
    return U * s[:, None], s, np.flatnonzero(wrong)


def view(gmsh, tags, model: str, U: np.ndarray) -> int:
    """The columns as gmsh reads them (the index of a vector view on the wall's nodes)."""
    vt = gmsh.view.add("columns")
    gmsh.view.addModelData(vt, 0, model, "NodeData", list(tags), U.tolist())
    return gmsh.view.getIndex(vt)


__all__ = ["cells_inside_out", "columns", "middle", "view"]
