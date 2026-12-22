# Responsibility: Say where gmsh's own extrusion (routes A, A2 and iA) puts every column of wall layers: a direction out of all the faces round its wall node, a height with room for it, and no cell inside out, settled before gmsh is started.
# Owns: the columns handed to gmsh as a vector view, and the stop with every place where no column can stand.
# Boundaries: numpy only (vtk for the gap rays, in prism_layers); no mesher runs here. Millimetres.
# Collaborates with: engines/bodyfit/prism_layers.py (the directions, gaps and crossings of the columns we build ourselves), bodyfit_mesh.volume (outside a body), internal_mesh.route_a (inside a part).
"""LAD-cfd-tmp97, THE LAYERS GMSH GROWS, SETTLED BEFORE IT GROWS THEM.

Left alone, gmsh grows each wall node along the mean of its faces' normals. Where a blade's edge runs into a hub that mean
can point away from one of the faces: the lowest cell there is inside out whatever the stack's height is (22 Dec, the live
fan: 12 nodes, two at each blade root, 66 broken cells in six builds, unchanged at 0.6, 0.5 and 0.25 of the height; each was
found by checkMesh after minutes of filling). gmsh takes the direction from a view, so it gets the one the columns we build
ourselves have; and as the columns are then known, every cell of them is checked here."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import NamedTuple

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
#: two cells of the layers whose shared face leans further than this from the line between their middles: the solver's own
#: limit (checkMesh counts such faces)
LEAN_COS = float(np.cos(np.radians(70.0)))
#: a column's top stops at this share of the way to where its neighbour's would meet it
CONVERGE_SHARE = 0.4
SMOOTH_PASSES = 5
#: a column this much shorter than the wall's shortest edge at it that still cannot stand: not its height is at fault
NO_HEIGHT = 0.01
#: the walk to the middle direction: its error falls as one over the steps
BALL_STEPS = 400


def cells_inside_out(A: np.ndarray, B: np.ndarray, shares: np.ndarray) -> np.ndarray:
    """Which columns of prisms have a cell that is inside out or has no volume: A, B (m, 3, 3) the corners on the wall and
    on the layers' top, `shares` how far up each layer ends (one for all, or one a corner: levels, m, 3). Judged as
    checkMesh does: every face of a cell seen from the cell's middle."""
    bad = np.zeros(len(A), bool)
    n0 = np.cross(A[:, 1] - A[:, 0], A[:, 2] - A[:, 0])
    shares = np.asarray(shares, float)
    shares = shares[..., None] if shares.ndim == 3 else shares[:, None, None, None]
    for f0, f1 in zip(shares[:-1], shares[1:], strict=True):
        P, Q = A + f0 * (B - A), A + f1 * (B - A)
        mid = (P.mean(axis=1) + Q.mean(axis=1)) / 2.0
        sides = [np.stack([P[:, k], P[:, (k + 1) % 3], Q[:, (k + 1) % 3], Q[:, k]], axis=1) for k in range(3)]
        for F in (P[:, ::-1], Q, *sides):
            c = F.mean(axis=1)
            n = sum(np.cross(F[:, k] - c, F[:, (k + 1) % F.shape[1]] - c) for k in range(F.shape[1]))
            bad |= np.einsum("ij,ij->i", n, c - mid) <= 0
    return bad | (np.einsum("ij,ij->i", n0, (B - A).mean(axis=1)) <= 0)


def _cos(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.einsum("ij,ij->i", a, b) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-300)


def pairs(T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the edges two triangles share, those two triangles)."""
    E = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    own = np.tile(np.arange(len(T)), 3)
    o = np.lexsort((E[:, 1], E[:, 0]))
    E, own = E[o], own[o]
    m = np.flatnonzero((E[1:] == E[:-1]).all(axis=1))
    return E[m], np.stack([own[m], own[m + 1]], axis=1)


def leaning(V: np.ndarray, T: np.ndarray, C: np.ndarray, levels: np.ndarray, two: tuple[np.ndarray, np.ndarray],
            look: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """How many faces of the layers lean past LEAN_COS: over each triangle between one layer and the next, and across each
    edge two triangles share between the layers of the one and of the other (`two`: pairs(T)). `C`: the columns (mm),
    `levels`: how far up them each layer ends (levels,) or (nodes, levels); `look`: only these triangles and edges."""
    E, own = two
    t, e = (np.arange(len(T)), np.arange(len(E))) if look is None else look
    levels = np.asarray(levels, float)
    # (the nodes and triangles in play, numbered by themselves)
    at, tri = np.zeros(len(V), np.int64), np.unique(np.concatenate([t, own[e].ravel()]))
    n = np.unique(T[tri])
    at[n] = np.arange(len(n))
    A, U, Q3 = V[n], C[n], at[T[tri]]
    up = levels[n] if levels.ndim == 2 else np.broadcast_to(levels, (len(n), len(levels)))
    t_, own_, E_ = np.searchsorted(tri, t), np.searchsorted(tri, own[e]), at[E[e]]
    between, across, was = np.zeros(len(t), int), np.zeros(len(e), int), None
    P = A + U * up[:, :1]
    for k in range(1, up.shape[1]):
        Q = A + U * up[:, k:k + 1]
        mid = (P[Q3].mean(axis=1) + Q[Q3].mean(axis=1)) / 2.0
        if was is not None:
            f = Q3[t_]
            between += _cos(np.cross(P[f[:, 1]] - P[f[:, 0]], P[f[:, 2]] - P[f[:, 0]]), mid[t_] - was[t_]) < LEAN_COS
        side = np.cross(Q[E_[:, 1]] - P[E_[:, 0]], Q[E_[:, 0]] - P[E_[:, 1]])
        across += np.abs(_cos(side, mid[own_[:, 1]] - mid[own_[:, 0]])) < LEAN_COS
        P, was = Q, mid
    return between, across


def _touching(T: np.ndarray, two: tuple[np.ndarray, np.ndarray], moved: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the triangles with a moved column, the shared edges of any of those)."""
    t = moved[T].any(axis=1)
    return np.flatnonzero(t), np.flatnonzero(t[two[1]].any(axis=1))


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


def _over(A, C, fh, area, shares, *, every: bool = False) -> np.ndarray:
    """Which triangles `A` of the wall have layers that cannot stand with the columns `C` (mm) on their corners. The cells
    of the lowest and the highest layer are looked at, or of `every` one."""
    B = A + C
    n = np.cross(B[:, 1] - B[:, 0], B[:, 2] - B[:, 0])
    a = 0.5 * np.linalg.norm(n, axis=1)
    facing = np.einsum("ij,ij->i", n, fh) / np.maximum(2 * a, 1e-300)
    ends = (shares,) if every or len(shares) < 4 else (shares[:2], shares[-2:])
    return (facing < TOP_FACING_COS) | (a < TOP_AREA_SHARE * area) | np.any([cells_inside_out(A, B, e) for e in ends], axis=0)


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


def _level(st: np.ndarray) -> np.ndarray:
    """What the columns `st` of triangles whose layers lean come down to: nearer the lowest of the three, never all three
    (layers that lean on level columns do for the wall's sake, whatever their height)."""
    low = st.min(axis=1)[:, None]
    return np.where(st > 1.05 * low, low + (st - low) * CUT, st)


def columns(V: np.ndarray, T: np.ndarray, heights: np.ndarray, rec: dict, *, gap_share: float, floor: float,
            lowered: Callable[[np.ndarray], np.ndarray] | None = None,
            rims: Iterable[tuple[np.ndarray, np.ndarray]] = (),
            outer: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """LAD-cfd-tmp97 (each wall node's column as gmsh takes it: its direction, as long as its share of the stack; that share; the
    triangles over which no layers can stand). The full stack wherever it has room; lower where two columns run together (a
    corner), where a wall faces it (`gap_share` of the gap), where `lowered` says so, where a cell or the layers' top
    would fold or run into another part of it, and where the layers would lean past LEAN_COS climbing to a taller
    neighbour. What still cannot stand at NO_HEIGHT of the wall's own cells is not the height's fault. `rims`: (nodes, normal) of each opening, whose columns stay in its plane.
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
    full, two = U * total, pairs(T)
    short = np.full(len(V), np.inf)
    for k in (0, 1):
        np.minimum.at(short, E[:, k], np.sqrt(l2))
    least = np.minimum(min(float(H[0]) / total, floor), NO_HEIGHT * short / total)
    look, wrong, passes = np.arange(len(T)), np.zeros(len(T), bool), 0
    # (looked at again only where a column has moved since)
    stale, between, across = np.ones(len(V), bool), np.zeros(len(T), int), np.zeros(len(two[0]), int)
    edge = np.sqrt(np.maximum(2.0 * area, 1e-300))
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
            s[cut] = np.maximum(to[cut], least[cut])
            stale[cut] = True
            look = np.flatnonzero(np.isin(T, cut).any(axis=1))
            passes += 1
        # (the layers between, once those two stand)
        ti, ei = _touching(T, two, stale)
        wrong[ti] = _over(V[T[ti]], full[T[ti]] * s[T[ti]][:, :, None], fh[ti], area[ti], shares, every=True)
        between[ti], across[ei] = leaning(V, T, full * s[:, None], shares, two, (ti, ei))
        stale[:] = False
        t = T[wrong]
        to = np.full(len(V), np.inf)
        np.minimum.at(to, t, _lower(V[t], full[t], s[t], fh[wrong], area[wrong], shares))
        # (of two triangles whose layers lean on each other's, the one that climbs the more)
        climb, by = np.ptp(np.linalg.norm(full, axis=1)[T] * s[T], axis=1) / edge, two[1][across > 0]
        leans = np.unique(np.concatenate([np.flatnonzero(between), by[np.arange(len(by)), np.argmax(climb[by], axis=1)]]))
        np.minimum.at(to, T[leans], _level(s[T[leans]]))
        if len(cut := np.flatnonzero((to < s * (1.0 - 1e-9)) & (s > least))):
            s[cut] = np.maximum(to[cut], least[cut])
            stale[cut] = True
            look = np.flatnonzero(np.isin(T, cut).any(axis=1))
            passes += 1
            continue
        # (against the outer cells' surface too: a triangle of the top can cross it between three columns that do not)
        cross = PL.crossing_triangles(np.vstack([V + full * s[:, None], Vo]), np.vstack([T, To + len(V)]))
        cross = cross[cross < len(T)]
        cut = np.unique(T[cross])
        cut = cut[s[cut] > least[cut]]
        if not len(cut):
            wrong[cross] = True
            break
        s[cut] = np.maximum(s[cut] * CUT, least[cut])
        stale[cut] = True
        look = np.flatnonzero(np.isin(T, cut).any(axis=1))
    rec["bl_settle_passes"] = passes
    rec["bl_nodes_no_direction"] = int((~sees).sum())
    rec["bl_untangle_bad_left"] = int(wrong.sum())
    rec["bl_leaning_left"] = int(len(leans))
    rec["bl_scale_share_reduced"], rec["bl_scale_min"] = float(np.mean(s < 0.999)), float(s.min())
    # the wall by area: the full stack, a thinner one, and a stack collapsed to (nearly) nothing
    s_face, tot = s[T].min(axis=1), float(area.sum()) or 1.0
    rec["wall_full_stack_share"] = float(area[s_face >= 0.999].sum() / tot)
    rec["wall_collapsed_share"] = float(area[s_face <= 2.5 * floor].sum() / tot)
    rec["wall_reduced_share"] = max(0.0, 1.0 - rec["wall_full_stack_share"] - rec["wall_collapsed_share"])
    return U * s[:, None], s, np.flatnonzero(wrong)


class Grown(NamedTuple):
    """The columns gmsh was given: its nodes' numbers then, the wall (mm), each column and its share of the stack, the levels."""
    tags: np.ndarray
    V: np.ndarray
    T: np.ndarray
    U: np.ndarray
    s: np.ndarray
    H: np.ndarray


def first_kept(g: Grown) -> tuple[np.ndarray, np.ndarray]:
    """(how far up its column each layer ends (nodes, levels); which columns differ from what gmsh grew): a lowered column
    keeps the first layer asked and gives up its growth instead (CFDREQ-904, as the columns we build ourselves); nearer to
    what gmsh grew, and at last exactly that, where a cell would not stand or a face would come to lean."""
    H = np.r_[0.0, np.asarray(g.H, float)]
    plain, table = H / H[-1], PL.profile_table(H)
    levels, C = np.tile(plain, (len(g.V), 1)), g.U * H[-1]
    low = g.s < 1.0 - 1e-9
    if table is None or not low.any():
        return levels, np.zeros(len(g.V), bool)
    want, w, two = levels.copy(), low.astype(float), pairs(g.T)
    want[low] = PL.scaled_heights(H, g.s[low], table) / (g.s[low] * H[-1])[:, None]
    kept = want.copy()
    A, B = g.V[g.T], (g.V + C)[g.T]
    was_between, was_across = leaning(g.V, g.T, C, plain, two)
    levels = want
    ti, ei = _touching(g.T, two, low)
    while len(ti):
        out = cells_inside_out(A[ti], B[ti], levels[g.T[ti]].transpose(2, 0, 1))
        between, across = leaning(g.V, g.T, C, levels, two, (ti, ei))
        bad = np.concatenate([ti[out | (between > was_between[ti])], two[1][ei[across > was_across[ei]]].ravel()])
        cut = np.unique(g.T[bad])
        cut = cut[w[cut] > 0]
        w[cut] = np.where(w[cut] > 0.2, w[cut] / 2.0, 0.0)
        levels[cut] = plain + w[cut, None] * (kept[cut] - plain)
        moved = np.zeros(len(g.V), bool)
        moved[cut] = True
        ti, ei = _touching(g.T, two, moved)
    return levels, w > 0


def keep_first(gmsh, g: Grown, rec: dict) -> None:
    """The cells gmsh grew on lowered columns given the first layer asked for (`first_kept`): only nodes inside the columns
    move, neither the wall nor the layers' top the fill stands on."""
    levels, moved = first_kept(g)
    rec["bl_first_layer_kept_columns"] = 0
    prisms = gmsh.model.mesh.getElementsByType(6)[1].astype(np.int64).reshape(-1, 6)
    if not moved.any() or not len(prisms):
        return
    # (gmsh gives its nodes new numbers when it has filled: the wall's are found by where they stand)
    from scipy.spatial import cKDTree
    tags, X, _ = gmsh.model.mesh.getNodes()
    ours = np.isin(tags, prisms)
    tags, X = tags[ours].astype(np.int64), X.reshape(-1, 3)[ours]
    at = tags[cKDTree(X).query(g.V)[1]]
    a, b = prisms[:, :3].ravel(), prisms[:, 3:].ravel()
    up = np.zeros(int(prisms.max()) + 1, np.int64)
    if not np.isin(at, a).all():
        a, b = b, a
    up[a] = b
    C, n = g.U * float(g.H[-1]), 0
    for k in range(1, levels.shape[1] - 1):
        at = up[at]
        go = np.flatnonzero(moved & (at > 0))
        for tag, x in zip(at[go].tolist(), (g.V[go] + C[go] * levels[go, k:k + 1]).tolist(), strict=True):
            gmsh.model.mesh.setNode(tag, x, [])
        n = max(n, len(go))
    rec["bl_first_layer_kept_columns"] = int(n)


def view(gmsh, tags, model: str, U: np.ndarray) -> int:
    """The columns as gmsh reads them (the index of a vector view on the wall's nodes)."""
    vt = gmsh.view.add("columns")
    gmsh.view.addModelData(vt, 0, model, "NodeData", list(tags), U.tolist())
    return gmsh.view.getIndex(vt)


__all__ = ["Grown", "cells_inside_out", "columns", "first_kept", "keep_first", "leaning", "middle", "pairs", "view"]
