# Responsibility: Straighten the few crooked places of a fill of tetrahedra: only the inside points at a face past the bar move, one at a time, while the worst face round each gets better.
# Boundaries: the fill's boundary (the layer top, the caps, the bare wall) never moves and no tetrahedron is added or taken away, so the stitch to the prisms holds; how good is good enough is the caller's bar.
# Collaborates with: engines/bodyfit/internal_mesh.py (the inside fill's quality pass), bodyfit_mesh.py and hexcore_band.py (the fills round a body).
"""LAD-cfd-tmp98, A STEEP FACE LEFT IN THE FILL IS PUT RIGHT WHERE IT IS, BEFORE THE MESH IS WRITTEN. gmsh leaves a few
thin tetrahedra lying on the layers' top (a few steep faces, and other
ones in the next build). Each was a complaint, a turn of Opus and a build of two minutes, one place at a time, and the
mesh was lost over the last two cells."""
from __future__ import annotations

import logging
import time

import numpy as np

from meshpipeline.engines.bodyfit.flat_mend import TET, around
from meshpipeline.engines.in_order import row_order

logger = logging.getLogger(__name__)
#: the points of each round: along the axes and the corners of a cube, at these shares of the point's mean edge
_DIRS = np.array([[x, y, z] for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1) if x or y or z], float)
_DIRS /= np.linalg.norm(_DIRS, axis=1)[:, None]
_STEPS = (0.4, 0.2, 0.1, 0.05, 0.02)
#: of a face of the fill's boundary the prism behind it is not known here: its angle is taken from the face's own middle
_FACES = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]], np.int64)         # (face i lies across from node i)


def neighbours(tets: np.ndarray) -> np.ndarray:
    """(m, 4): the tetrahedron across each face (face i across from node i), -1 on the boundary."""
    m = len(tets)
    f = np.sort(tets[:, _FACES].reshape(-1, 3).astype(np.int32 if not m or tets.max() < 2**31 else np.int64), axis=1)
    order = row_order(f)
    s = f[order]
    same = np.flatnonzero((s[1:] == s[:-1]).all(axis=1))
    out = np.full(4 * m, -1, np.int64)
    a, b = order[same], order[same + 1]
    out[a], out[b] = b // 4, a // 4
    return out.reshape(m, 4)


def _cos(A, B, C, d):
    n = np.cross(B - A, C - A)
    return np.abs((n * d).sum(-1)) / np.maximum(np.linalg.norm(n, axis=-1) * np.linalg.norm(d, axis=-1), 1e-300)


def face_cosines(X: np.ndarray, tets: np.ndarray, nb: np.ndarray) -> np.ndarray:
    """(m, 4) cosine of the non-orthogonality of each tetrahedron's faces (1.0 on the boundary)."""
    cen = X[tets].mean(axis=1)
    out = np.ones(tets.shape)
    for i in range(4):
        on = np.flatnonzero(nb[:, i] >= 0)
        t = tets[on][:, _FACES[i]]
        out[on, i] = _cos(X[t[:, 0]], X[t[:, 1]], X[t[:, 2]], cen[nb[on, i]] - cen[on])
    return out


def _volumes(P: np.ndarray) -> np.ndarray:
    return ((P[..., 1, :] - P[..., 0, :]) * np.cross(P[..., 2, :] - P[..., 0, :], P[..., 3, :] - P[..., 0, :])).sum(-1)


def _shape(P: np.ndarray) -> np.ndarray:
    """Volume against the edges' length (1 for a regular tetrahedron)."""
    e = sum(((P[..., i, :] - P[..., j, :]) ** 2).sum(-1) for i, j in ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)))
    return np.abs(_volumes(P)) * 6.0 * np.sqrt(2.0) / np.maximum((e / 6.0) ** 1.5, 1e-300) / 6.0


#: the rows of cells taken round a steep face: its own two, the cells round their points (the ones that change), theirs
#: (the ones they are judged against), and one held
ROWS = 4


def _degrees(c: np.ndarray) -> float:
    return round(float(np.degrees(np.arccos(np.clip(c.min(), 0, 1)))), 2) if c.size else 0.0


def straighten(X: np.ndarray, tets: np.ndarray, *, bar_deg: float) -> tuple[np.ndarray, dict]:
    """(the points, those at a face past the bar moved; {before, after, bad_before, bad_after, moved}) of a fill: X (n, 3),
    tets (m, 4) of its rows. Only the cells round those faces are worked on. Ends when no face is past the bar, or a round
    makes neither the worst nor their number better. A MEND NEVER COSTS THE MESH: where it breaks, or leaves more faces past the
    bar or a worse one than it found, the points are the ones it was given, and the record says why ("put_back")."""
    try:
        return _spots_straightened(X, tets, bar_deg)
    except Exception as exc:  # noqa: BLE001 - the fill stands as it was made; said
        logger.warning("the steep faces of the fill were not worked on", exc_info=True)
        return np.array(X, float), {"moved": 0, "put_back": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _spots_straightened(X: np.ndarray, tets: np.ndarray, bar_deg: float) -> tuple[np.ndarray, dict]:
    X = np.array(X, float)
    tets = np.asarray(tets, np.int64)
    nb = neighbours(tets)
    c = face_cosines(X, tets, nb)
    steep = (c < np.cos(np.radians(bar_deg))).any(axis=1)
    if not steep.any():
        return X, {"before": _degrees(c), "after": _degrees(c), "bad_before": 0, "bad_after": 0, "moved": 0}
    at = around(tets, steep, ROWS)
    rows, T = np.unique(tets[at], return_inverse=True)
    was = X[rows]
    X[rows], rec = _straighten(was.copy(), T.reshape(-1, 4), bar_deg)
    if rec["bad_after"] > rec["bad_before"] or rec["after"] > rec["before"]:
        why = f"{rec['bad_after']} faces past {bar_deg:g} degrees, the worst {rec['after']:g}, from {rec['bad_before']} and {rec['before']:g}"
        X[rows] = was
        rec.update(after=rec["before"], bad_after=rec["bad_before"], moved=0, put_back=why)
    rest = _degrees(c[~at])
    rec.update(before=max(rec["before"], rest), after=max(rec["after"], rest))
    return X, rec


def straighten_in(gmsh, volumes: list[int], bar_deg: float) -> dict:
    """The same on the tetrahedra gmsh holds in `volumes`, their points moved there; {before, after, ...} of them all."""
    t = time.monotonic()
    out: dict = {}
    for v in volumes:
        conn = gmsh.model.mesh.getElementsByType(TET, v)[1].astype(np.int64).reshape(-1, 4)
        if not len(conn):
            continue
        tags, xyz, _p = gmsh.model.mesh.getNodes(3, v, includeBoundary=True)
        X = np.zeros((int(tags.max()) + 1, 3))
        X[tags.astype(np.int64)] = xyz.reshape(-1, 3)
        new, rec = straighten(X, conn, bar_deg=bar_deg)
        at = np.flatnonzero((new != X).any(axis=1)).tolist()
        try:
            for n in at:
                gmsh.model.mesh.setNode(n, new[n].tolist(), [])
        except Exception as exc:  # noqa: BLE001 - every point back where the fill had it
            for n in at:
                gmsh.model.mesh.setNode(n, X[n].tolist(), [])
            rec = {"moved": 0, "put_back": f"{type(exc).__name__}: {str(exc)[:200]}"}
        for k, x in rec.items():
            out[k] = x if k not in out else max(out[k], x) if k in ("before", "after") else f"{out[k]}; {x}" if k == "put_back" else out[k] + x
    return {**out, "s": round(time.monotonic() - t, 1)}


def _straighten(X: np.ndarray, tets: np.ndarray, bar_deg: float) -> tuple[np.ndarray, dict]:
    nb = neighbours(tets)
    free = np.ones(len(X), bool)
    for i in range(4):
        free[tets[nb[:, i] < 0][:, _FACES[i]].ravel()] = False
    bar = np.cos(np.radians(bar_deg))
    order = np.argsort(tets.ravel(), kind="stable")
    start = np.searchsorted(tets.ravel()[order], np.arange(len(X) + 1))
    sign = np.sign(np.median(_volumes(X[tets[:: max(1, len(tets) // 5000)]])))
    c = face_cosines(X, tets, nb)
    rec = {"before": _degrees(c), "bad_before": int((c < bar).sum() // 2)}
    moved: set[int] = set()
    was = None
    while True:
        bad = np.flatnonzero((c < bar).any(axis=1))
        now = (int((c < bar).sum()), -float(c.min()))
        if not len(bad) or (was is not None and now[0] >= was[0] and now[1] >= was[1] - 1e-3):
            break
        was = now
        near = np.concatenate([bad, nb[bad][c[bad] < bar]])
        nodes, worst = np.unique(tets[near].ravel()), np.ones(len(X))
        np.minimum.at(worst, tets[bad].ravel(), np.repeat(c[bad].min(axis=1), 4))
        nodes = nodes[free[nodes]]
        nodes = nodes[np.argsort(worst[nodes], kind="stable")]
        for v in nodes:
            at = order[start[v]:start[v + 1]]
            star, k = at // 4, at % 4
            T = tets[star]
            P0 = X[T]
            others = np.unique(T[T != v])
            size = float(np.linalg.norm(X[others] - X[v], axis=1).mean())
            cand = np.vstack([X[v][None], X[others].mean(axis=0)[None], *[X[v] + s * size * _DIRS for s in _STEPS]])
            P = np.repeat(P0[None], len(cand), axis=0)                              # (candidate, tet, 4, 3)
            P[:, np.arange(len(star)), k] = cand[:, None]
            shape = _shape(P).min(axis=1)
            ok = (sign * _volumes(P) > 0).all(axis=1) & (shape >= min(shape[0], 0.1))
            cen = P.mean(axis=2)
            pos = {int(t): i for i, t in enumerate(star)}
            low = np.ones(len(cand))
            for i in range(4):
                f = P[:, :, _FACES[i]]
                nbr = nb[star, i]
                ins = np.array([pos.get(int(t), -1) for t in nbr])
                other = np.where((ins >= 0)[None, :, None], cen[:, np.maximum(ins, 0)], X[tets[np.maximum(nbr, 0)]].mean(axis=1)[None])
                other = np.where((nbr < 0)[None, :, None], f.mean(axis=2), other)
                q = _cos(f[:, :, 0], f[:, :, 1], f[:, :, 2], other - cen)
                # a boundary face counts only once it is past the bar itself
                q = np.where((nbr < 0)[None], np.where(q < np.minimum(q[:1], bar), q, 1.0), q)
                low = np.minimum(low, q.min(axis=1))
            low[~ok] = -1.0
            b = int(np.argmax(low))
            if b and low[b] > low[0] + 1e-4:
                X[v] = cand[b]
                moved.add(int(v))
        c = face_cosines(X, tets, nb)
    rec.update(after=_degrees(c), bad_after=int((c < bar).sum() // 2), moved=len(moved))
    return X, rec


__all__ = ["face_cosines", "neighbours", "straighten", "straighten_in"]
