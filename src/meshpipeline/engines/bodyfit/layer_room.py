# Responsibility: Whether wall layers grown again at a place of a finished flow mesh fit there, measured before anything is filled: where their outside passes through what is round it or folds over, or two of their own cells stand past the quality limit to each other, the two things that meet there, and how high a stack would still fit at that place.
# Boundaries: geometry only. It builds no cell, changes no height and tries no second way: engines/bodyfit/local_rework.rework_layers asks it once, and Opus is told what it found.
# Collaborates with: engines/bodyfit/local_rework.py (new_columns, fill_surface), cad/crossings.py (the pairs of triangles that cross).
from __future__ import annotations

from typing import Any

import numpy as np

#: the shares of the asked height at which it is measured whether the stack is clear, from the highest down. A place is said to
#: hold the highest of them at which nothing is wrong there
SHARES = tuple(round(0.05 * k, 2) for k in range(19, 0, -1))
#: what stands on one side of a crossing: the new layers themselves
NEW = "the new layers"
FOLDED = "their own columns, which run together and fold the layers over"
CELL = "a new layer cell"
#: more than any two cells can stand out of square to each other (degrees)
CROSSES = 1e3


def _at(NC: dict, P_mm: np.ndarray, share: float) -> np.ndarray:
    """Every point (mm) with the asked stack at `share` of its height: a column's points go straight out."""
    return np.vstack([P_mm, NC["low_mm"] + share * (NC["points_mm"] - NC["low_mm"])])


def _folds(NC: dict, X: np.ndarray) -> np.ndarray:
    """The wall triangles (rows of NC["T"]) whose layers' top looks the other way than the wall under it."""
    T, top = NC["T"], NC["top"]
    n0, n1 = (np.cross(X[t[:, 1]] - X[t[:, 0]], X[t[:, 2]] - X[t[:, 0]]) for t in (T, top))
    return np.flatnonzero((np.einsum("ij,ij->i", n0, n1) <= 0) & NC["free"][NC["tri"]].any(axis=1))


def _where(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """A point where the triangles A and B pass through each other: a side of one through the other's plane, inside it."""
    for P, Q in ((A, B), (B, A)):
        n = np.cross(Q[1] - Q[0], Q[2] - Q[0])
        for i in range(3):
            a, b = P[i - 1], P[i]
            da, db = float(np.dot(n, a - Q[0])), float(np.dot(n, b - Q[0]))
            if da * db < 0:
                x = a + (b - a) * da / (da - db)
                if all(np.dot(n, np.cross(Q[(k + 1) % 3] - Q[k], x - Q[k])) >= 0 for k in range(3)):
                    return x
    return 0.5 * (A.mean(axis=0) + B.mean(axis=0))


def _layers(lay_cells: list, m: dict, area: np.ndarray, X: np.ndarray, cc: np.ndarray, kinds: dict[int, str],
            kind: np.ndarray) -> dict[str, Any]:
    """The new layer cells as a mesh of their own (the same at every height), and for each of its outside faces that is a
    face of a cell that stays, that cell's centre (mm) and what it is."""
    of: dict[tuple, int] = {}
    ni = len(m["neighbour"])
    o, nb = m["owner"][:ni], m["neighbour"]
    for f in np.flatnonzero(area[o] ^ area[nb]).tolist():
        v = m["verts"][m["start"][f]:m["start"][f] + m["size"][f]]
        of[tuple(sorted(v.tolist()))] = int(nb[f] if area[o[f]] else o[f])
    first: dict[tuple, tuple[int, np.ndarray]] = {}
    inner: list[tuple[int, int, np.ndarray]] = []
    for c, faces in enumerate(lay_cells):
        for f in faces:
            k = tuple(sorted(f.tolist()))
            if k in first:
                a, fa = first.pop(k)
                inner.append((a, c, fa))
            else:
                first[k] = (c, f)
    outer = [(c, f, of.get(k, -1)) for k, (c, f) in first.items()]
    F = [f for _a, _b, f in inner] + [f for _c, f, _k in outer]
    size = np.array([len(f) for f in F], np.int64)
    stays = np.array([k for _c, _f, k in outer], np.int64)
    return {"verts": np.concatenate(F), "size": size, "start": np.r_[0, np.cumsum(size)[:-1]].astype(np.int64),
            "owner": np.array([a for a, _b, _f in inner] + [c for c, _f, _k in outer], np.int64),
            "neighbour": np.array([b for _a, b, _f in inner], np.int64), "n_cells": len(lay_cells),
            "stays": stays, "stays_mm": cc[stays] * 1000.0,
            "side": [kinds.get(int(kind[k]), "a cell between layers and hexahedra") + " that stays" if k >= 0 else "" for k in stays.tolist()]}


def _steep(NC: dict, L: dict, X: np.ndarray, bar: float) -> list[tuple[np.ndarray, Any]]:
    """The faces between two new layer cells, or one and a cell that stays, past `bar` degrees, and the cells turned inside
    out: [(the columns in it, {"at", "what", "degrees"})]. Known before anything is filled: these cells hang on the columns only."""
    from meshpipeline.engines import cfd_cell_measures as CM
    vol, c = CM.volumes_and_centres({**L, "points": X / 1000.0})
    c = c * 1000.0
    x, st, sz, ni = X[L["verts"]], L["start"], L["size"], len(L["neighbour"])
    nxt = np.arange(len(L["verts"])) + 1
    nxt[st + sz - 1] = st
    S = 0.5 * np.add.reduceat(np.cross(x, x[nxt]), st, axis=0)
    to = np.vstack([c[L["neighbour"]], L["stays_mm"]])
    d = to - c[L["owner"]]
    cos = np.einsum("ij,ij->i", S, d) / np.maximum(np.linalg.norm(S, axis=1) * np.linalg.norm(d, axis=1), 1e-300)
    deg = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
    known = np.r_[np.ones(ni, bool), L["stays"] >= 0]
    out: list[tuple[np.ndarray, Any]] = []
    for f in np.flatnonzero(known & (deg > bar)).tolist():
        v = L["verts"][st[f]:st[f] + sz[f]]
        n = NC["node_of"][v]
        out.append((np.unique(n[n >= 0]), {"at": X[v].mean(axis=0), "degrees": round(float(deg[f]), 1),
                                           "what": [CELL, CELL if f < ni else L["side"][f - ni]]}))
    for k in np.flatnonzero(vol <= 0).tolist():
        v = np.concatenate([L["verts"][st[f]:st[f] + sz[f]] for f in np.flatnonzero(L["owner"] == k).tolist()]
                           or [np.zeros(0, np.int64)])
        n = NC["node_of"][v]
        if len(n := np.unique(n[n >= 0])):
            out.append((n, {"at": c[k], "what": [NEW, FOLDED]}))
    # a face on columns that stay on every side is as it was: no height changes it
    return [(n, w) for n, w in out if NC["free"][n].any()]


def _how_bad(what: Any) -> float:
    """How many degrees out of square; CROSSES for what passes through, folds over or is inside out."""
    return float(what.get("degrees", CROSSES)) if isinstance(what, dict) else CROSSES


def _met(NC: dict, L: dict, X: np.ndarray, S: np.ndarray, used: np.ndarray, rows: np.ndarray, bar: float) -> list[tuple[np.ndarray, Any]]:
    """What is wrong: [(the columns in it, (row, row) of the surface that cross, the wall triangle that folds over, or a steep
    face of the new layers)]."""
    from meshpipeline.cad.crossings import find_crossings
    of = NC["node_of"]

    def columns(points: np.ndarray) -> np.ndarray:
        n = of[points.ravel()]
        return np.unique(n[n >= 0])
    pairs = find_crossings(X[used], rows).pairs
    return [*((columns(S[[i, j]]), (int(i), int(j))) for i, j in pairs.tolist()),
            *((columns(NC["top"][t]), int(t)) for t in _folds(NC, X).tolist()), *_steep(NC, L, X, bar)]


def _told(NC: dict, X: np.ndarray, S: np.ndarray, sides: list[str], cols: np.ndarray, what: Any) -> dict[str, Any]:
    """One thing that is wrong as its place: at_mm and the two things there (and how far out of square, for two cells)."""
    if isinstance(what, dict):
        return {"at_mm": [round(float(x), 3) for x in what["at"]], **{k: what[k] for k in ("what", "degrees") if k in what}}
    if not isinstance(what, tuple):
        return {"at_mm": [round(float(x), 3) for x in X[NC["top"][what]].mean(axis=0)], "what": [NEW, FOLDED]}
    i, j = what
    if (sides[i] == NEW) != (sides[j] == NEW):
        i, j = (i, j) if sides[i] == NEW else (j, i)
        two = [NEW, sides[j]]
    else:                                                           # both the new layers': the wall the second stands on
        n = NC["node_of"][S[j]]
        foot = X[[NC["ids"][NC["nodes"][k]][0] for k in n[n >= 0].tolist()]]
        two = [sides[i], sides[j] + (" over the wall at (" + ", ".join(f"{x:.3f}" for x in foot.mean(axis=0)) + ") mm" if len(foot) else "")]
    return {"at_mm": [round(float(x), 3) for x in _where(X[S[i]], X[S[j]])], "what": two}


def places(NC: dict, S: np.ndarray, sides: list[str], P_m: np.ndarray, heights_mm: np.ndarray, lay_cells: list, m: dict,
           area: np.ndarray, cc: np.ndarray, kind: np.ndarray, kinds: dict[int, str], bar: float) -> dict[str, Any]:
    """The asked stack (NC, heights_mm its levels, `lay_cells` its cells) against `S`, the closed surface the fill gets round
    it (its triangles, and `sides`: what each one belongs to), and against the cells of `m` outside `area`; `bar`: the
    non-orthogonality (degrees) its own cells may have. {"places": []} when nothing is wrong. Else each place: at_mm, what
    meets there, the height asked, the height that still fits (0: none of those measured), as how many of its layers, and the
    height of the layers there now (and where no height fits, `least_wrong`: the height at which the least is wrong there); and
    `fits_everywhere`, the highest share of the height at which nothing is wrong anywhere."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    P_mm, n = P_m * 1000.0, len(NC["free"])
    used, inv = np.unique(S, return_inverse=True)
    rows = inv.reshape(-1, 3)
    X = _at(NC, P_mm, 1.0)
    L = _layers(lay_cells, m, area, X, cc, kinds, kind)
    met = [(c, w) for c, w in _met(NC, L, X, S, used, rows, bar) if len(c)]
    if not met:
        return {"places": []}
    # one place: the columns that meet in one crossing, fold or steep face, and those beside each other on the wall
    hit = np.unique(np.concatenate([c for c, _w in met]))
    a = np.concatenate([np.full(len(c), c[0]) for c, _w in met])
    b = np.concatenate([c for c, _w in met])
    E = np.vstack([NC["tri"][:, [0, 1]], NC["tri"][:, [1, 2]], NC["tri"][:, [2, 0]]])
    E = E[np.isin(E, hit).all(axis=1)]
    a, b = np.r_[a, E[:, 0]], np.r_[b, E[:, 1]]
    _k, group = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n)), directed=False)
    fits = {int(g): 0.0 for g in np.unique(group[hit])}
    least: dict[int, tuple[float, float, list[str]]] = {}           # where no height is clear: the least that is wrong, and at which
    everywhere = 0.0
    for share in SHARES:
        now = _met(NC, L, _at(NC, P_mm, share), S, used, rows, bar)
        bad: dict[int, tuple[float, list[str]]] = {}
        for c, w in now:
            for g in {int(x) for x in group[c]}:
                bad[g] = max(bad.get(g, (0.0, [])), (_how_bad(w), w["what"] if isinstance(w, dict) else []))
        for g, had in fits.items():
            fits[g] = share if not had and g not in bad else had
            if g in bad and bad[g][0] < min(CROSSES, least.get(g, (CROSSES,))[0]):
                least[g] = (bad[g][0], share, bad[g][1])
        if not now:
            everywhere = share
            break
    full = float(heights_mm[-1])
    best: dict[int, tuple[float, Any, np.ndarray]] = {}
    for cols, what in met:                                          # a place is told by its worst: what crosses, then the steepest
        g, bad_by = int(group[cols[0]]), _how_bad(what)
        if g not in best or bad_by > best[g][0]:
            best[g] = (bad_by, what, cols)
    out = []
    for g, (_b, what, cols) in sorted(best.items(), key=lambda kv: (fits[kv[0]], -kv[1][0])):
        h = fits[g] * full
        out.append({**_told(NC, X, S, sides, cols, what), "asked_height_mm": round(full, 4), "fits_height_mm": round(h, 4),
                    "has_height_mm": round(float(NC["old_mm"][cols].min()), 4),
                    "fits_layers": int((heights_mm[1:] <= h + 1e-9).sum()),
                    **({"least_wrong": {"height_mm": round(least[g][1] * full, 4), "degrees": least[g][0], "what": least[g][2]}}
                       if not h and g in least else {})})
    return {"places": out, "fits_everywhere": everywhere}


__all__ = ["CELL", "FOLDED", "NEW", "SHARES", "places"]
