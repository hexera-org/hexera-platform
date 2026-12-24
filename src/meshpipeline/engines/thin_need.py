# Responsibility: Where the size of the wall was ASKED, say how many halvings of it each place of the part really needs: none where a cell of that size fits into the part, none where only a detail that such cells hardly tell would be lost, and elsewhere the fewest that keep the part there.
# Owns: that rule (levels) and the measures under it - the bodies it is asked of one by one (parts), the thickness through the part (read_through), the balls that fit into the part (_fits) and what lies too far out of all of them, through the part (_lost).
# Boundaries: numpy, scipy and vtk's closest-point search on the wall's triangles; it writes no case, prices nothing and knows no part names. Its caller (engines/thin_body) owns the thickness readings, the budget and the words.
# Collaborates with: engines/thin_body.plan (the only caller), engines/cad_fidelity (the points a triangle is sampled at), cad/fork_map (the searches on all cores).
"""THE SIZE ASKED WINS, EXCEPT WHERE THE PART WOULD BE LOST.

A mesher that cuts cubes at the wall drops what is thinner than a cube: a 1.2 mm sheet between 2.8 mm cells is simply not
there. So thin parts need cells of their own even where the user gave a size. How fine, and where, is asked of the shape:

  * the size asked is halved until CELLS_ACROSS cells across the part is the nearest halving there is. One halving more
    would be past the target by more than this one falls short of it, at eight times the cells. That holds a flat sheet;
    a bead, a wire or a round-bottomed groove, as round as it is thin, gets the first halving at which its wall turns by
    less than ROUND_DEG from one cell to the next: past that a mesher takes the round for an edge, and a can's 2.1 mm rim
    came out as spikes at two cells across (4.2 mm asked, 22 Dec);
  * a crest of a screw's thread, a burr or the last bit of a wedge is thin too, but nothing the size asked would show is
    lost with it. What a mesh of cells of a size keeps is the part opened by a ball that such a cell fits into. A place
    needs the next halving only where the part reaches more than a TENTH OF A CELL OF THE SIZE ASKED out of what is kept, over
    as much wall as one face of such a cell: the wall is off the part by that much then, and ragged there. The last
    bit of a trailing edge never does; a 1.2 mm sheet does at 2.8 mm; a thin washer does, however near another part lies:
    what is kept of one part says nothing about the next;
  * a groove or a hole is lost as a rim is: the same is asked of the air (the triangles turned over), of each body alone.
    The gap between two parts that nearly touch is no shape of either, and the size asked may close it.
"""
from __future__ import annotations

import math

import numpy as np

#: how far the part may reach out of what cells of the size asked keep of it, as a share of such a cell
TELL = 0.1
#: two faces that turn by more than this against each other meet in an edge, not in a round
ROUND_DEG = 45.0
#: how much of its radius a ball may be short of by and still fit (a round wall's facets cut that much off)
GRAZE = 0.1
#: the triangles drawn at once when the balls are set (their points are thinned out at once: memory)
DRAWN = 200_000
#: how many balls round a place are looked at before it is taken as lost
LOOKS = 8


def _normals(T: np.ndarray) -> np.ndarray:
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]


def surface(T: np.ndarray):
    """The triangles (n, 3, 3) as vtk searches them."""
    import pyvista as pv
    return pv.PolyData(T.reshape(-1, 3), np.column_stack([np.full(len(T), 3), np.arange(3 * len(T)).reshape(-1, 3)]).ravel())


def _finder(wall):
    """A search for the first triangle of the wall a line meets: (from, to) -> how far along it, or None."""
    from vtkmodules.vtkCommonCore import reference
    from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
    find = vtkStaticCellLocator()
    find.SetDataSet(wall)
    find.BuildLocator()
    s, x, pc, sub, cid = reference(0.0), [0.0] * 3, [0.0] * 3, reference(0), reference(0)
    close = 1e-7 * wall.length               # (a line through the very edge two triangles share meets them)

    def meets(a: np.ndarray, b: np.ndarray) -> float | None:
        return float(s) if find.IntersectWithLine(a, b, close, s, x, pc, sub, cid) else None
    return meets


def read_through(T: np.ndarray, reach: float) -> np.ndarray:
    """How thick the part is under each triangle of its wall T, by a ray straight through it; inf from `reach` on. Through the
    part, never across a gap: two parts that nearly touch are not thin there. A face of the wall that touches this one is no
    far side either: the ray starts past what the facets of the two can be apart by."""
    from meshpipeline.cad.fork_map import fork_map
    from meshpipeline.cad.thin_features import ZERO_THICKNESS_REL, _surface_diagonal, _tessellation_sag
    T = np.asarray(T, dtype=float)
    wall, n, middle = surface(T), _normals(T), T.mean(axis=1)
    skip = ZERO_THICKNESS_REL * _surface_diagonal(T) + 2.0 * _tessellation_sag(T)

    def piece(rows: np.ndarray) -> np.ndarray:
        meets, out = _finder(wall), np.full(len(rows), np.inf)
        for k, i in enumerate(rows):
            if skip[i] < reach and (s := meets(middle[i] - skip[i] * n[i], middle[i] - reach * n[i])) is not None:
                out[k] = skip[i] + s * (reach - skip[i])
        return out
    return np.concatenate(fork_map(piece, np.array_split(np.arange(len(T)), max(1, len(T) // 1_000)), what="rays through the part"))


def _boxes(p: np.ndarray, size: float) -> np.ndarray:
    """The name of the cube of `size` each point lies in."""
    k = np.floor(p / size).astype(np.int64)
    return (k[:, 0] << 42) + (k[:, 1] << 21) + k[:, 2]


def _far(points: np.ndarray, wall) -> np.ndarray:
    """How far each point is from the wall, on all cores where they are many."""
    from meshpipeline.cad.fork_map import fork_map

    def piece(at: slice) -> np.ndarray:
        import pyvista as pv
        return np.abs(np.asarray(pv.PolyData(points[at]).compute_implicit_distance(wall).point_data["implicit_distance"]))
    step = 5_000
    cuts = [slice(i, i + step) for i in range(0, len(points), step)]
    return np.concatenate(fork_map(piece, cuts, what="balls in the part")) if cuts else np.zeros(0)


def _fits(T: np.ndarray, n: np.ndarray, near: np.ndarray, r: float, reach: float, wall) -> np.ndarray:
    """The centres of balls of radius `r` that fit into the part and touch its wall on the triangles T (normals n, out of
    the part), at points half a `reach` apart; only those that could lie within `reach` of a point of `near`."""
    from meshpipeline.engines.cad_fidelity import _raster_points, _raster_rows
    size = 2.0 * r + reach
    steps = np.stack(np.meshgrid(*[[-1, 0, 1]] * 3, indexing="ij"), -1).reshape(-1, 3) * size
    seen = np.unique(_boxes((near[:, None, :] + steps[None]).reshape(-1, 3), size))
    out = [np.zeros((0, 3))]
    for s in range(0, len(T), DRAWN):
        A, along, over, foot, n_al, n_ac, _total = _raster_rows(T[s:s + DRAWN], reach)
        p, of = _raster_points(A, along, over, foot, n_al, n_ac, whose=True)
        # (and its middle: a triangle smaller than the step has only its corners else, where its neighbours stand)
        p = np.concatenate([p, T[s:s + DRAWN].mean(axis=1)])
        of = np.concatenate([of, np.arange(len(T[s:s + DRAWN]))])
        k = np.isin(_boxes(p, size), seen)
        out.append(p[k] - r * n[s:s + DRAWN][of[k]])
    c = np.concatenate(out)
    return c[_far(c, wall) >= (1.0 - GRAZE) * r]


def _lost(near: np.ndarray, balls: np.ndarray, r: float, reach: float, wall) -> np.ndarray:
    """Whether each point inside the part lies more than `reach` out of every ball: the balls it is told of are those
    it sees through the part, not one across a gap or in another part."""
    lost = np.ones(len(near), dtype=bool)
    if not len(balls):
        return lost
    from scipy.spatial import cKDTree

    from meshpipeline.cad.fork_map import fork_map
    # (one ball for each small cube: the nearest few are then different ways into the part)
    balls = balls[np.unique(_boxes(balls, 0.5 * reach), return_index=True)[1]]
    d, at = cKDTree(balls).query(near, k=min(LOOKS, len(balls)), distance_upper_bound=r + reach, workers=-1)
    d, at = d.reshape(len(near), -1), at.reshape(len(near), -1)

    def piece(rows: np.ndarray) -> np.ndarray:
        meets = _finder(wall)
        return np.array([not any(np.isfinite(far) and meets(near[i], balls[j]) is None
                                 for far, j in zip(d[i], at[i], strict=True)) for i in rows], dtype=bool)
    ask = np.flatnonzero(np.isfinite(d[:, 0]))
    if len(ask):
        lost[ask] = np.concatenate(fork_map(piece, np.array_split(ask, max(1, len(ask) // 1_000)), what="ways into the part"))
    return lost


def _corners(T: np.ndarray) -> np.ndarray:
    """The triangles by the numbers of their corners, one number for one place."""
    P = T.reshape(-1, 3)
    grid = max(float(np.ptp(P, axis=0).max()) * 1e-7, 1e-15)
    k = np.round((P - P.min(axis=0)) / grid).astype(np.int64)
    return np.unique((k[:, 0] << 42) + (k[:, 1] << 21) + k[:, 2], return_inverse=True)[1].reshape(-1, 3)


def _round(T: np.ndarray, F: np.ndarray, n: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Whether the wall bulges out at each triangle as round as the part is thin there, its radius half the thickness (down
    to half of that: an oval): a bead, a wire, a round groove. The blend of a sheet's edge is far tighter, and where a sheet
    is bent the outer side is wider and the inner one curves in. The radius: how wide the facet is over how much it turns
    against the next one."""
    E = np.sort(F[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    order = np.argsort(E[:, 0] * (int(F.max()) + 1) + E[:, 1], kind="stable")
    E = E[order]
    i = np.flatnonzero((E[1:] == E[:-1]).all(axis=1))
    side = np.linalg.norm(T - np.roll(T, -1, axis=1), axis=2).ravel()[order[i]]
    a, b = order[i] // 3, order[i + 1] // 3
    twice = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    wide = 0.5 * (twice[a] + twice[b]) / np.maximum(side, 1e-300)
    turn = np.arccos(np.clip((n[a] * n[b]).sum(axis=1), -1.0, 1.0))
    middle = T.mean(axis=1)
    out = ((middle[b] - middle[a]) * n[a]).sum(axis=1) < 0.0
    bends = out & (turn > 0) & (turn < math.radians(ROUND_DEG))
    radius = np.full(len(T), np.inf)
    for at in (a, b):
        np.minimum.at(radius, at[bends], (wide / np.maximum(turn, 1e-300))[bends])
    with np.errstate(invalid="ignore"):
        return (radius >= 0.25 * t) & (radius <= 0.5 * (1.0 + GRAZE) * t)


def _pieces(F: np.ndarray) -> np.ndarray:
    """The connected piece of wall each triangle belongs to (by the corners they share)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = int(F.max()) + 1
    a, b = F[:, [0, 1]].ravel(), F[:, [1, 2]].ravel()
    return connected_components(coo_matrix((np.ones(len(a), np.int8), (a, b)), shape=(n, n)), directed=False)[1][F[:, 0]]


def parts(T: np.ndarray) -> list[tuple[np.ndarray, bool]]:
    """The triangles of each body of the wall that is closed in itself, and those of all others together; and whether they
    are one body, so that a gap between two of them is a groove of its own shape. Bodies are judged one by one: where they
    touch or run into each other, the wall of one says nothing about how thick the other is."""
    F = _corners(np.asarray(T, dtype=float))
    piece = np.unique(_pieces(F), return_inverse=True)[1]
    E = np.sort(F[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    key = E[:, 0] * (int(F.max()) + 1) + E[:, 1]
    _names, at, many = np.unique(key, return_inverse=True, return_counts=True)
    is_open = np.zeros(int(piece.max()) + 1, dtype=bool)
    is_open[np.repeat(piece, 3)[many[at] % 2 == 1]] = True
    body = np.where(is_open[piece], -1, piece)
    order = np.argsort(body, kind="stable")
    alone = int(is_open.sum()) < 2
    return [(b, alone or body[b[0]] >= 0) for b in np.split(order, np.flatnonzero(np.diff(body[order])) + 1)]


def levels(T: np.ndarray, thickness: np.ndarray, cell: float, *, across: float, most: int) -> np.ndarray:
    """How many halvings of `cell`, the size asked, each triangle of a body's wall T (n, 3, 3) needs: 0 to `most`.
    `thickness`: the part's under each triangle (inf where it was not read); `across`: the cells across it aimed at."""
    T, t = np.asarray(T, dtype=float), np.asarray(thickness, dtype=float)
    turning = max(across, 2.0 / math.radians(ROUND_DEG))       # (cells across a round bar that turns by so much a cell)
    with np.errstate(divide="ignore", invalid="ignore"):
        halvings = np.nan_to_num(np.log2(np.maximum(turning * cell / np.maximum(t, 1e-300), 1.0)), nan=0.0)
    if not (halvings > 0).any():
        return np.zeros(len(T), dtype=int)
    n, wall, reach, F = _normals(T), surface(T), TELL * cell, _corners(T)
    area = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    bent = _round(T, F, n, t)
    flat = np.rint(np.maximum(halvings - math.log2(turning / across), 0.0))
    need = np.clip(np.where(bent, np.ceil(halvings - 1e-9), flat), 0, most).astype(int)
    for k in range(1, most + 1):
        lost = np.zeros(len(T))
        thin = np.flatnonzero(need >= k)
        if not len(thin):
            break
        # the thinnest place that is the size before this halving's: the ball a cell of that size stands for
        for its, wide in ((~bent, across / math.sqrt(2.0)), (bent, turning)):
            at = thin[its[thin]]
            if not len(at):
                continue
            r = 0.5 * wide * cell / 2.0 ** (k - 1)
            middle = T[at].mean(axis=1)
            near = np.concatenate([middle, *(0.5 * (middle + T[at][:, c]) for c in range(3))])
            # (just under the wall: half way through a groove a ball still reaches that never gets into its corner)
            near -= np.tile(np.minimum(0.5 * t[at], 0.5 * reach)[:, None] * n[at], (4, 1))
            rest = np.flatnonzero(t >= 2.0 * r)
            lost[at] = _lost(near, _fits(T[rest], n[rest], near, r, reach, wall), r, reach, wall).reshape(4, -1).mean(axis=0)
        # (a corner's last bit is out of every ball, on a thick part too: less wall than one face of a cell is no loss)
        piece = _pieces(_corners(T[thin]))
        need[thin[np.bincount(piece, area[thin] * lost[thin])[piece] < cell * cell]] = k - 1
    return need


__all__ = ["DRAWN", "GRAZE", "LOOKS", "TELL", "levels", "parts", "read_through", "surface"]
