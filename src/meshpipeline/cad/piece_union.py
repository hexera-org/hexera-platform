# Responsibility: a triangle file drawn as closed pieces pushed into each other (a bus made of 124 boxes, a wire mesh of
#   669 rods) made into the one skin round them all, exactly: no mesher can fill pieces whose walls pass through each
#   other. Only pieces that overlap are joined; every other piece stays as it was drawn. Holes are closed and open
#   pieces left out only when the caller was told to (`fill`, `leave_out`: Opus's choice).
# Boundaries: geometry only, no model call; manifold3d does the joining (its result is always closed). None whenever
#   there is nothing to join or it cannot be done: the caller goes on as before.
# Collaborates with: cad/triangle_solid.py (the caller, and its pieces / outward / mend_holes).
from __future__ import annotations

import logging
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: overlapping pieces lose at least this share of their volumes' sum when joined; less is only touching
OVERLAP_SHARE = 1e-6
#: this many of the pieces that do not close are named, the largest first
NAMED = 6
#: a piece's holes are closed when what closes them is at most this share of the piece's own area
CAP_SHARE = 0.25
#: skins that only touch are drawn back from each other by this share of the diagonal
APART_SHARE = 2e-5


def _pieces(xyz: np.ndarray, f: np.ndarray) -> np.ndarray:
    """The piece of each triangle. Pieces hang together over their edges; at an edge more than two triangles share (two
    pieces that touch along it), each triangle goes on into the one next to it round the edge with the material between
    them, so two boxes standing edge to edge are two pieces."""
    from meshpipeline.cad import fea_features as ff

    he = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    apex = np.concatenate([f[:, 2], f[:, 0], f[:, 1]])
    tri = np.tile(np.arange(len(f)), 3)
    ahead = he[:, 0] < he[:, 1]
    _u, inv, count = np.unique(np.sort(he, axis=1), axis=0, return_inverse=True, return_counts=True)
    inv = np.asarray(inv).ravel()
    order = np.argsort(inv, kind="stable")
    two = count[inv[order]] == 2
    t = tri[order][two]
    a, b = [t[0::2]], [t[1::2]]
    start = np.concatenate([[0], np.cumsum(count)])
    for k in np.flatnonzero(count > 2).tolist():
        rows = order[start[k]:start[k + 1]]
        p, q = np.sort(he[rows[0]])
        u = xyz[q] - xyz[p]
        u = u / max(float(np.linalg.norm(u)), 1e-300)
        w = xyz[apex[rows]] - xyz[p]
        w = w - (w @ u)[:, None] * u
        x = w[0] / max(float(np.linalg.norm(w[0])), 1e-300)
        angle = np.arctan2(w @ np.cross(u, x), w @ x)
        turn = np.argsort(angle, kind="stable")
        ring, fwd = rows[turn], ahead[rows[turn]]
        # going round the edge from a triangle that runs along it, the material is behind it: its partner is the one
        # before it that runs back
        for i in np.flatnonzero(fwd).tolist():
            j = (i - 1) % len(ring)
            if not fwd[j]:
                a.append(tri[ring[i:i + 1]])
                b.append(tri[ring[j:j + 1]])
    return np.asarray(ff.components(len(f), np.concatenate(a), np.concatenate(b)))


def _capped(p: np.ndarray, t: np.ndarray, area: float) -> tuple[np.ndarray, int, float] | None:
    """The piece with its holes closed, each between its own edge points; the holes; the largest one's width. None when
    the closing would be more than CAP_SHARE of the piece (it is a sheet, not a solid with a hole in it)."""
    from meshpipeline.engineer import surface_refill as FILL

    rim = FILL.open_edges(t)
    if not len(rim):
        return t, 0, 0.0
    add, _own = FILL.close_rims(p, rim)
    if add is None:
        return None
    new = np.vstack([t, add])
    size = float(FILL._areas(p, add).sum()) if len(add) else 0.0
    if len(FILL.open_edges(new)) or size > CAP_SHARE * area:
        return None
    ends = p[np.unique(rim)]
    return new, FILL.count_loops(rim), float(np.linalg.norm(np.ptp(ends, axis=0)))


def _volume(p: np.ndarray, t: np.ndarray) -> float:
    q = p[t]
    return float(np.einsum("ij,ij->i", q[:, 0], np.cross(q[:, 1], q[:, 2])).sum() / 6.0)


def _clusters(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """The pieces in groups whose boxes overlap one another."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(lo)
    from_, to = [np.zeros(0, int)], [np.zeros(0, int)]
    for i in range(n - 1):
        j = i + 1 + np.flatnonzero((lo[i + 1:] <= hi[i]).all(axis=1) & (hi[i + 1:] >= lo[i]).all(axis=1))
        from_.append(np.full(len(j), i))
        to.append(j)
    a, b = np.concatenate(from_), np.concatenate(to)
    return connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n)), directed=False)[1]


def _apart(p: np.ndarray, t: np.ndarray, diag: float) -> tuple[np.ndarray, np.ndarray, int]:
    """Skins that only touch, along an edge or at a point, drawn back from each other there by APART_SHARE of the
    diagonal: written as one triangle file they would share that edge, and nothing can fill a volume whose edge four
    triangles meet at. (points, triangles, points moved)."""
    moved = 0
    for _ in range(3):
        _u, same, copies = np.unique(p.astype(np.float32), axis=0, return_inverse=True, return_counts=True)
        w = np.asarray(same).ravel()[t]
        e = np.sort(np.concatenate([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]]), axis=1)
        u, count = np.unique(e, axis=0, return_counts=True)
        at = np.isin(np.asarray(same).ravel(), u[count > 2]) & (copies[np.asarray(same).ravel()] > 1)
        if not at.any():
            break
        q = p[t]
        n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
        n = n / np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
        # (each corner weighs a face by its angle there: a face cut into many triangles counts once)
        away = np.zeros_like(p)
        for i in range(3):
            a, b = q[:, (i + 1) % 3] - q[:, i], q[:, (i + 2) % 3] - q[:, i]
            c = np.einsum("ij,ij->i", a, b) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-300)
            np.add.at(away, t[:, i], n * np.arccos(np.clip(c, -1, 1))[:, None])
        away = away / np.maximum(np.linalg.norm(away, axis=1), 1e-300)[:, None]
        p = np.where(at[:, None], p - APART_SHARE * diag * away, p)
        moved += int(at.sum())
    return p, t, moved


def join(xyz: np.ndarray, f: np.ndarray, *, diag: float, fill: bool = False, leave_out: bool = False,
         why: list[str] | None = None) -> tuple[np.ndarray, np.ndarray, dict[str, Any]] | None:
    """(points, triangles, {pieces, joined, holes, largest_mm, left_out, apart_mm, overlap_share}) with every group of
    overlapping pieces made one skin; with `fill` every piece's holes closed first, with `leave_out` pieces that still do
    not close left out. None when there is nothing to do, a piece does not close, or it could not be done (`why` says it)."""
    why = [] if why is None else why
    try:
        import manifold3d as M
    except ImportError:
        logger.warning("piece union: manifold3d is not installed; overlapping pieces are left as drawn")
        why.append("the library that joins pieces is not installed here")
        return None
    from meshpipeline.engineer import surface_refill as FILL

    rim = FILL.open_edges(f)
    if len(rim) and not fill:
        return None
    rings, across = 0, 0.0
    if len(rim):                                            # (a pipe's wall drawn as two skins, open at its ends)
        band, _own = FILL.close_rims(xyz, rim, only_rings=True)
        if len(band):
            across = float(np.linalg.norm(np.ptp(xyz[np.unique(band[:200])], axis=0)))
            f, rings = np.vstack([f, band]), FILL.count_loops(rim)
            rim = FILL.open_edges(f)
            rings -= FILL.count_loops(rim)
    comp = _pieces(xyz, f)
    n = int(comp.max()) + 1 if len(comp) else 0
    if n < 2 and not len(rim) and not rings:
        return None
    area = 0.5 * np.linalg.norm(np.cross(xyz[f[:, 1]] - xyz[f[:, 0]], xyz[f[:, 2]] - xyz[f[:, 0]]), axis=1)
    order = np.argsort(comp, kind="stable")
    cuts = np.split(order, np.flatnonzero(np.diff(comp[order])) + 1)
    scraps: list[tuple[float, int, np.ndarray, str]] = []
    solids, holes, widest = [], rings, across
    for rows in cuts:
        used, t = np.unique(f[rows], return_inverse=True)
        p, t = xyz[used], np.asarray(t).reshape(-1, 3)
        mine = float(area[rows].sum())
        got = _capped(p, t, mine)
        if got is not None and got[1] and not fill:
            return None
        try:
            if got is None:
                raise ValueError(f"nothing closes it that is at most {100 * CAP_SHARE:g}% of its own area")
            t = got[0]
            inward = _volume(p, t) < 0
            if inward:
                t = t[:, [0, 2, 1]]
            m = M.Manifold(M.Mesh64(p, t.astype(np.uint64)))
            if m.status() != M.Error.NoError:
                raise ValueError(f"it is no closed solid ({str(m.status()).split('.')[-1]})")
        except Exception as exc:  # noqa: BLE001 - open past closing, or it cannot be wound one way
            scraps.append((mine, len(t), p.mean(axis=0), str(exc)))
            continue
        if m.volume() <= 0:                                 # (closed and flat: it encloses nothing, so nothing is lost with it)
            continue
        holes, widest = holes + got[1], max(widest, got[2])
        got = m.to_mesh64()                                 # (a point where the piece touches itself is several points)
        solids.append((m, inward, np.asarray(got.vert_properties)[:, :3], np.asarray(got.tri_verts).astype(np.int64)))
    if scraps and (not solids or not leave_out):
        scraps.sort(key=lambda x: -x[0])
        why.append(f"{len(scraps)} of {n} piece(s) do not close, {100 * sum(x[0] for x in scraps) / float(area.sum()):.3g}% of "
                   "the surface's area: " + "; ".join(
                       f"one of {k} triangles at ({', '.join(f'{v * 1000:.4g}' for v in at_)}) mm, {said}"
                       for _a, k, at_, said in scraps[:NAMED]))
        logger.info("piece union: %s", why[-1])
        return None
    if not solids:
        why.append("its pieces enclose nothing")
        return None
    lo, hi = (np.array([getattr(p, g)(axis=0) for _m, _i, p, _t in solids]) for g in ("min", "max"))
    vol = np.array([m.volume() for m, *_ in solids])
    drawn_in = np.array([i for _m, i, *_ in solids])
    # drawn facing inwards inside another piece: the wall of a hollow. Facing inwards on its own: a solid drawn inside out
    eps = 1e-9 * diag
    hollow = np.array([bool(drawn_in[i]) and bool((~drawn_in & (vol > vol[i]) & (lo <= lo[i] + eps).all(axis=1)
                                                   & (hi >= hi[i] - eps).all(axis=1)).any()) for i in range(len(solids))])
    group = _clusters(lo, hi)
    out_p, out_t, at, joined, lost, total = [], [], 0, 0, 0.0, 0.0
    for g in np.unique(group):
        here = np.flatnonzero(group == g)
        add, cut = ([solids[i][0] for i in here if hollow[i] == h] for h in (False, True))
        parts = [(solids[i][2], solids[i][3][:, [0, 2, 1]] if hollow[i] else solids[i][3]) for i in here]
        if len(add) > 1:
            whole = M.Manifold.batch_boolean(add, M.OpType.Add)
            before = sum(m.volume() for m in add)
            if whole.status() == M.Error.NoError and before - whole.volume() > OVERLAP_SHARE * before:
                lost, total, joined = lost + before - whole.volume(), total + before, joined + len(add)
                for c in cut:
                    whole = whole - c
                got = whole.to_mesh64()
                parts = [(np.asarray(got.vert_properties)[:, :3], np.asarray(got.tri_verts).astype(np.int64))]
        for p, t in parts:
            out_p.append(p)
            out_t.append(t + at)
            at += len(p)
    p, t, moved = _apart(np.vstack(out_p), np.vstack(out_t), diag)
    if not joined and not holes and not moved and not scraps:
        return None
    return p, t, {
        "pieces": n, "joined": joined, "holes": holes, "largest_mm": round(widest * 1000.0, 3),
        "left_out": n - len(solids), "apart_mm": round(APART_SHARE * diag * 1000.0, 6) if moved else 0.0,
        "overlap_share": round(lost / total, 6) if total else 0.0}


__all__ = ["CAP_SHARE", "OVERLAP_SHARE", "join"]
