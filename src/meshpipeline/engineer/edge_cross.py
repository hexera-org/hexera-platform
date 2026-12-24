# Responsibility: Why gmsh cannot mesh a face: where the mesh of its edges crosses itself. An arc's segments stand off it,
#                 and two edges closer together than that cross as segments though the CAD's own never do: gmsh then says
#                 "impossible to mesh surface 142" or "to recover the edge 19 20", which names neither edge nor cause
#                 (22 Dec: two rings 0.06 mm apart on one flat face of an 86-part assembly, twelve faces said to be it).
# Boundaries: it measures and changes nothing; what to do there is Opus's (engineer/spot.py tells it).
# Collaborates with: engines/gmsh/flat_face.py (a round face unrolled flat), engineer/spot.py.
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import numpy as np

from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engines.gmsh import flat_face as FLAT

#: the places along a segment its distance to the other edge is measured at
ALONG = 33


def _segments(gmsh, f: int) -> tuple[np.ndarray, ...] | None:
    """The face's edge mesh on the face's own plane: each segment's two places, its nodes, its edge and its parameters on
    it. None when gmsh gives no place for it."""
    model = gmsh.model
    round_ = [abs(int(c)) for _d, c in model.getBoundary([(2, f)], combined=False, oriented=True)]
    P, N, C, W = [], [], [], []
    for c in sorted(set(round_)):
        tags, _x, t = model.mesh.getNodes(1, c, False, True)
        order = np.argsort(t)
        ends = FLAT.steps(gmsh, c).reshape(-1, 2)
        lo, hi = (float(b[0]) for b in model.getParametrizationBounds(1, c))
        if not len(ends):
            continue
        t = np.concatenate([[lo], np.asarray(t, float)[order], [hi]])
        tips = np.setdiff1d(ends, tags)
        if len(ends) != len(t) - 1 or not len(tips):
            continue                        # (its nodes are another edge's in part: a cusp closed there)
        x = np.array([model.mesh.getNode(int(n))[0] for n in tips])
        a, b = (int(tips[np.linalg.norm(x - np.asarray(model.getValue(1, c, [w])), axis=1).argmin()]) for w in (lo, hi))
        n = np.concatenate([[a], np.asarray(tags, np.int64)[order], [b]])
        for side in range(round_.count(c)):
            uv, mid = (np.reshape(model.reparametrizeOnSurface(1, c, w, f, side), (-1, 2)) for w in (t, 0.5 * (t[1:] + t[:-1])))
            # (a step across the seam of a face that closes on itself is no step on its plane)
            fits = np.linalg.norm(mid - 0.5 * (uv[1:] + uv[:-1]), axis=1) <= np.linalg.norm(uv[1:] - uv[:-1], axis=1)
            P.append(np.stack([uv[:-1], uv[1:]], axis=1)[fits])
            N.append(np.column_stack([n[:-1], n[1:]])[fits])
            C.append(np.full(int(fits.sum()), c))
            W.append(np.column_stack([t[:-1], t[1:]])[fits])
    if not P:
        return None
    p = np.concatenate(P)
    if model.getType(2, f) in FLAT.ROUND and (roll := FLAT.rolled(gmsh, f, p.reshape(-1, 2))) is not None:
        p = roll.flat(p.reshape(-1, 2)).reshape(-1, 2, 2)
    return p, np.concatenate(N), np.concatenate(C), np.concatenate(W)


def crossed(gmsh, f: int) -> list[dict[str, Any]]:
    """The pairs of this face's edges whose segments cross: how many times, where, how far apart the two edges are there,
    how long the segments are and how far they stand off their edges."""
    got = _segments(gmsh, f)
    if got is None:
        return []
    p, n, c, w = got
    value = gmsh.model.getValue
    rows: dict[tuple[int, int], dict[str, Any]] = {}
    for i, j in FLAT.crossing(p, n).tolist():
        i, j = (i, j) if c[i] <= c[j] else (j, i)
        long, off = [], []
        for k in (i, j):
            a, b = (np.asarray(value(1, int(c[k]), [float(u)])) for u in w[k])
            x = np.reshape(value(1, int(c[k]), np.linspace(w[k][0], w[k][1], ALONG)), (-1, 3))
            d = (b - a) / max(float(np.linalg.norm(b - a)), 1e-300)
            long.append(float(np.linalg.norm(b - a)))
            off.append(float(np.linalg.norm(x - a - ((x - a) @ d)[:, None] * d, axis=1).max()))
        x = np.reshape(value(1, int(c[i]), np.linspace(w[i][0], w[i][1], ALONG)), (-1, 3))
        gap = np.linalg.norm(np.reshape(gmsh.model.getClosestPoint(1, int(c[j]), x.ravel())[0], (-1, 3)) - x, axis=1)
        k = int(gap.argmin())
        r = rows.setdefault((int(c[i]), int(c[j])), {"edges": [f"E{c[i]}", f"E{c[j]}"], "face": f"F{f}", "crossings": 0, "apart_mm": np.inf})
        r["crossings"] += 1
        if gap[k] < r["apart_mm"]:
            r |= {"apart_mm": float(gap[k]), "segments_mm": max(long), "off_their_edges_mm": max(off), "at_mm": x[k].tolist()}
    for r in rows.values():
        r |= {k: float(f"{r[k]:.3g}") for k in ("apart_mm", "segments_mm", "off_their_edges_mm")}
        r["at_mm"] = [round(v, 3) for v in r["at_mm"]]
    return sorted(rows.values(), key=lambda r: r["apart_mm"])


def words(rows: list[dict[str, Any]]) -> str:
    most = len(rows) if len(rows) <= 2 * PLACES.few(len(rows)) else PLACES.few(len(rows))
    said = [f"{r['edges'][0]} and {r['edges'][1]} of {r['face']} ({r['apart_mm']:g} mm apart, segments of {r['segments_mm']:g} mm that "
            f"stand up to {r['off_their_edges_mm']:g} mm off them)" for r in rows[:most]]
    return ("the mesh of the edges crosses itself before any triangle is made: " + "; ".join(said)
            + (f"; and {len(rows) - most} more" if len(rows) > most else "")) if rows else ""


def narrowest(gmsh, faces: Iterable[int]) -> list[dict[str, Any]]:
    """The narrowest things the CAD draws at these faces, for whoever names the size: the shortest edges round them, and
    of them and the faces beside them the narrowest (the area over half the way round)."""
    model = gmsh.model
    round_ = {f: {abs(int(c)) for _d, c in model.getBoundary([(2, f)], combined=False, oriented=False)} for f in faces}
    long = {c: float(model.occ.getMass(1, c)) for c in set().union(*round_.values())} if round_ else {}
    beside = {c: [int(f) for f in model.getAdjacencies(1, c)[0]] for c in long}
    rows: list[dict[str, Any]] = [{"edge": f"E{c}", "mm": v, "faces": [f"F{f}" for f in beside[c]]} for c, v in long.items() if v > 0]
    for f in {f for fs in beside.values() for f in fs}:
        way = sum(float(model.occ.getMass(1, abs(int(c)))) for _d, c in model.getBoundary([(2, f)], combined=False, oriented=False))
        if way > 0:
            rows.append({"face": f"F{f}", "mm": 2.0 * abs(float(model.occ.getMass(2, f))) / way})
    return [{**r, "mm": float(f"{r['mm']:.3g}")} for r in sorted(rows, key=lambda r: r["mm"])]
