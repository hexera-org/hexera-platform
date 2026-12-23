# Responsibility: Whether the meshes of two parts go through each other in the finished mesh, how deep, where and on which faces, beside
#   what the CAD itself has there. An overlap the CAD has too is a fact; one it does not have, or a deeper one, stops the build.
# Boundaries: it measures the skins of the finished mesh against each other and the CAD's own fine triangles the same way; it moves,
#   joins and repairs nothing. Two parts that share their nodes are one mesh there, and never cross for sharing them.
# Collaborates with: engineer/routes/gmsh_fea.py (the build and the rework), engineer/spot.py (the stop), engineer/cad_gap.py (the CAD
#   as fine triangles, each with how far it may be off), engines/fea_joined.py (the words for Opus and the user).
"""Why: parts filled each on its own never see each other, so nothing said that a lid and its pin went through each other in the finished
mesh, and it went out (22 Dec 2026)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import spot as SPOT

#: the key the rows are kept under in the build's joints
ROWS = "through"
#: triangles that cross looked at between their corners too, the largest first (a small one is as deep as the corners beside it say)
LOOKED = 2_000
#: a triangle of 3, 6, 4, 8 or 9 nodes as flat ones through all of its nodes (gmsh's element numbers)
_FLAT = {2: [[0, 1, 2]], 9: [[0, 3, 5], [3, 1, 4], [5, 4, 2], [3, 4, 5]], 3: [[0, 1, 2], [0, 2, 3]],
         16: [[0, 4, 7], [4, 1, 5], [5, 2, 6], [6, 3, 7], [4, 5, 7], [5, 6, 7]],
         10: [[8, 0, 4], [8, 4, 1], [8, 1, 5], [8, 5, 2], [8, 2, 6], [8, 6, 3], [8, 3, 7], [8, 7, 0]]}
_NODES = {2: 3, 9: 6, 3: 4, 16: 8, 10: 9}


# ------------------------------------------------------------------------------------------------- two closed skins
def _inside(p: np.ndarray, B: np.ndarray) -> np.ndarray:
    from meshpipeline.engineer.gmsh_facts import _PARITY_DIR, ray_hits
    if not len(p):
        return np.zeros(0, bool)
    way = np.repeat(np.asarray(_PARITY_DIR, float)[None], len(p), axis=0)
    return ray_hits(p, way, B[:, 0], B[:, 1], B[:, 2], eps=0.0)[1] % 2 == 1


def _cuts(P: np.ndarray, Q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where the edges of each triangle P[k] go through Q[k]: (k, place)."""
    a, d = P, np.roll(P, -1, axis=1) - P
    o, r, s = Q[:, None, 0], (Q[:, 1] - Q[:, 0])[:, None], (Q[:, 2] - Q[:, 0])[:, None]
    h = np.cross(d, s)
    det = np.einsum("nkj,nkj->nk", np.broadcast_to(r, d.shape), h)
    inv = np.where(det != 0, 1.0 / np.where(det != 0, det, 1.0), 0.0)
    f = a - o
    g = np.cross(f, r)
    u, v, t = (np.einsum("nkj,nkj->nk", x, y) * inv for x, y in ((f, h), (d, g), (np.broadcast_to(s, d.shape), g)))
    k, e = np.nonzero((det != 0) & (u >= 0) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1))
    return k, a[k, e] + t[k, e][:, None] * d[k, e]


def _on_triangles(P: np.ndarray, rows: np.ndarray, at: np.ndarray, cuts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Places on the crossing triangles `rows` of P: their middles, their edges' middles, and the middle of the stretch the other skin
    cuts out of each (`at`, `cuts`: the triangle and the place of every cut). (places, their triangle)"""
    T = P[rows]
    pts, own = [T.mean(axis=1), *(0.5 * (T[:, i] + T[:, j]) for i, j in ((0, 1), (1, 2), (2, 0)))], [rows] * 4
    keep = np.isin(at, rows)
    order = np.argsort(at[keep], kind="stable")
    k, x = at[keep][order], cuts[keep][order]
    which, first = np.unique(k, return_index=True)
    more = []
    for c in np.split(x, first[1:]) if len(which) else []:
        a = c[np.argmax(np.linalg.norm(c - c.mean(axis=0), axis=1))]
        more += [c.mean(axis=0), 0.5 * (a + c[np.argmax(np.linalg.norm(c - a, axis=1))])]
    if more:
        pts.append(np.array(more))
        own.append(np.repeat(which, 2))
    return np.vstack(pts), np.concatenate(own)


def _depths(X: np.ndarray, A: np.ndarray, B: np.ndarray, near: np.ndarray, hit: np.ndarray, at: np.ndarray, cuts: np.ndarray,
            beside: np.ndarray, lo: np.ndarray, hi: np.ndarray, tol: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The places of skin A that lie inside B: (places, how deep, the triangle of A each is on). `near`: A's triangles where the two
    boxes overlap, `beside`: B's there, `hit`: those of A that cross B's skin.

    WHAT DOES NOT CROSS THE OTHER SKIN IS WHOLE ON ONE SIDE OF IT: with the crossing triangles taken away, each piece left of A is
    inside or outside as its place farthest from B's skin is, so one look for a piece, and one that reaches out of B's box is outside."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    from meshpipeline.cad.nearest_triangle import nearest
    none = np.zeros((0, 3)), np.zeros(0), np.zeros(0, np.int64)
    if not len(near):
        return none
    ids, t = np.unique(A[near], return_inverse=True)
    t = t.reshape(-1, 3)
    free = t[~np.isin(near, hit)]
    e = np.vstack([free[:, [0, 1]], free[:, [1, 2]]]) if len(free) else np.zeros((0, 2), np.int64)
    n, piece = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(ids), len(ids))), directed=False)
    p = X[ids]
    out = ((p < lo - tol) | (p > hi + tol)).any(axis=1)
    whole = np.bincount(piece, weights=out, minlength=n) == 0
    ask = np.flatnonzero(whole[piece])
    pts, deep, own = [], [], []
    # (two parts of one mesh share those very places: seen on B's triangles beside them, without the rest of a large skin)
    if len(ask) and len(beside) and nearest(p[ask], X[B[beside]])[0].max() <= tol:
        ask = ask[:0]
    skin = X[B if len(ask) or len(hit) else B[:0]]
    if len(ask):
        d = nearest(p[ask], skin)[0]
        order = np.lexsort((-d, piece[ask]))
        _w, first = np.unique(piece[ask][order], return_index=True)
        far = order[first]                                   # (each piece's place farthest from the other skin)
        far = far[d[far] > tol]
        inside = piece[ask[far]][_inside(p[ask[far]], skin)]
        on = np.isin(piece[ask], inside)
        tri = np.zeros(len(ids), np.int64)
        tri[t.ravel()] = np.repeat(near, 3)
        pts, deep, own = [p[ask[on]]], [d[on]], [tri[ask[on]]]
    if len(hit):
        size = np.linalg.norm(np.cross(X[A[hit, 1]] - X[A[hit, 0]], X[A[hit, 2]] - X[A[hit, 0]]), axis=1)
        q, of = _on_triangles(X[A], hit[np.argsort(-size, kind="stable")[:LOOKED]], at, cuts)
        on = ((q >= lo) & (q <= hi)).all(axis=1)
        q, of = q[on], of[on]
        on = _inside(q, skin)
        q, of = q[on], of[on]
        pts.append(q)
        deep.append(nearest(q, skin)[0] if len(q) else np.zeros(0))
        own.append(of)
    return (np.vstack(pts), np.concatenate(deep), np.concatenate(own)) if pts else none


def _reach(X: np.ndarray, T: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    P = X[T]
    return P.min(axis=1), P.max(axis=1)


def through(X: np.ndarray, A: np.ndarray, B: np.ndarray, tol: float, reach: Any = None) -> dict[str, Any] | None:
    """How deep two closed skins (triangles A and B on the points X) go into each other: {"depth", "at", "cross" (n, 2) the triangles of
    A and of B that cross, "deep" [(place, depth, which skin, its triangle)]}; None when they do not, by more than `tol`. `reach`: each
    skin's triangles' own boxes, when they are at hand."""
    from meshpipeline.cad.crossings import find_crossings
    if not len(A) or not len(B):
        return None
    (la, ha), (lb, hb) = reach or (_reach(X, A), _reach(X, B))
    lo, hi = np.maximum(la.min(axis=0), lb.min(axis=0)), np.minimum(ha.max(axis=0), hb.max(axis=0))
    if (hi - lo).min() <= tol:
        return None
    a, b = (np.flatnonzero((low <= hi).all(axis=1) & (high >= lo).all(axis=1)) for low, high in ((la, ha), (lb, hb)))
    cross = np.zeros((0, 2), np.int64)
    if len(a) and len(b):
        got = find_crossings(X, np.vstack([A[a], B[b]]), tolerance=tol).pairs
        got = got[(got[:, 0] < len(a)) & (got[:, 1] >= len(a))]
        cross = np.column_stack([a[got[:, 0]], b[got[:, 1] - len(a)]])
    P, Q = X[A[cross[:, 0]]], X[B[cross[:, 1]]]
    k1, x1 = _cuts(P, Q)
    k2, x2 = _cuts(Q, P)
    k, x = np.concatenate([k1, k2]), np.vstack([x1, x2])
    deep = [(p, d, side, t) for side, (S, O, near) in enumerate(((A, B, a), (B, A, b)))
            for p, d, t in zip(*_depths(X, S, O, near, np.unique(cross[:, side]), cross[k, side], x, (b, a)[side], lo, hi, tol), strict=True)]
    if not deep:
        return None
    p, d, _s, _t = max(deep, key=lambda r: r[1])
    return {"depth": float(d), "at": p, "cross": cross, "deep": deep} if d > tol else None


# ------------------------------------------------------------------------------------------------- the finished mesh
def skins(gmsh) -> tuple[np.ndarray, dict[int, tuple[np.ndarray, np.ndarray]]]:
    """(points, {part: (its skin's triangles through every node of the mesh there, the face each is on)}). `gmsh`: the program, or a mesh
    file read as it reads one (gmsh/msh_file)."""
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    row = np.zeros(int(np.max(tags)) + 1 if len(tags) else 1, np.int64)
    row[np.asarray(tags, np.int64)] = np.arange(len(tags))
    on: dict[int, np.ndarray] = {}
    out = {}
    for _d, v in gmsh.model.getEntities(3):
        faces = [abs(int(s)) for _k, s in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)]
        for s in faces:
            if s in on:
                continue
            kinds, _e, nodes = gmsh.model.mesh.getElements(2, s)
            flat = [row[np.asarray(n, np.int64).reshape(-1, _NODES[int(t)])][:, _FLAT[int(t)]].reshape(-1, 3)
                    for t, n in zip(kinds, nodes, strict=True) if int(t) in _FLAT]
            on[s] = np.vstack(flat) if flat else np.zeros((0, 3), np.int64)
        faces = list(dict.fromkeys(faces))
        out[int(v)] = (np.vstack([on[s] for s in faces]) if faces else np.zeros((0, 3), np.int64),
                       np.repeat(np.asarray(faces, np.int64), [len(on[s]) for s in faces]))
    return np.asarray(xyz, float).reshape(-1, 3), out


def _faces(X: np.ndarray, got: dict[str, Any], A: tuple[np.ndarray, np.ndarray], B: tuple[np.ndarray, np.ndarray]) -> list[dict[str, Any]]:
    """Every pair of faces that cross, the deepest first: how many triangles, where, and how deep there."""
    by: dict[tuple[int, int], list[int]] = {}
    for k, (i, j) in enumerate(got["cross"].tolist()):
        by.setdefault((int(A[1][i]), int(B[1][j])), []).append(k)
    best: dict[tuple[int, int], tuple[np.ndarray, float]] = {}
    for p, d, side, t in got["deep"]:
        if (side, int(t)) not in best or d > best[side, int(t)][1]:
            best[side, int(t)] = p, float(d)
    rows = []
    for (f, g), ks in by.items():
        c = got["cross"][ks]
        there = [best[side, int(t)] for side in (0, 1) for t in np.unique(c[:, side]) if (side, int(t)) in best]
        p, d = max(there, key=lambda r: r[1]) if there else (X[A[0][c[0, 0]]].mean(axis=0), 0.0)
        rows.append({"faces": [f, g], "crossings": len(ks), "at_mm": _mm(p), **({"depth_mm": _d(d)} if d else {})})
    return sorted(rows, key=lambda r: -r.get("depth_mm", 0.0))


def _mm(p: Any) -> list[float]:
    return [round(float(v), 4) + 0.0 for v in p]


def _d(v: float) -> float:
    return float(f"{v:.3g}")


def _apart(gmsh, parts: tuple[int, int], at: np.ndarray) -> float | None:
    """How far apart the CAD kernel says two parts stand (0: they touch); None: no kernel has them (a mesh file, a part of triangles)."""
    from meshpipeline.engineer.gmsh_prep import _between
    try:
        return _between(gmsh, *parts, [float(v) for v in at])["apart_mm"]
    except Exception:  # noqa: BLE001 - said as not known
        return None


def _in_the_cad(gmsh, cad: Any, X: np.ndarray, got: dict[str, Any], parts: tuple[int, int], tris: tuple[np.ndarray, np.ndarray],
                tol: float) -> dict[str, Any]:
    """What the CAD has where two meshes go through each other: "in_the_cad_mm" how deep its two parts do (0: not at all; None: its
    triangles are not known), "known_to_mm" how exactly, "apart_in_the_cad_mm" how far they stand apart when they do not (0: they
    touch), "off_the_cad_mm" how far each mesh stands off its own part there, and "mesh_only": the CAD does not have it, or not as deep.

    THE SAME AMOUNT, WHERE THE CAD OVERLAPS OR TOUCHES (a press fit, a roller on its race): elements stand off a curved face, so the
    mesh is never exactly as deep, and two round faces that touch cross at every size. What the two stand off is allowed there, no
    more of it than the elements' size explains (cad_gap.GAP_SHARE). Where the CAD keeps the two apart nothing is allowed."""
    from meshpipeline.cad.nearest_triangle import nearest
    from meshpipeline.engineer.cad_gap import GAP_SHARE
    own = [on for t in parts if cad is not None and (on := cad.parts.get(f"P{t}")) is not None]
    if len(own) < 2:
        return {"in_the_cad_mm": None, "mesh_only": True}
    C = np.asarray(cad.X, float)
    known = tol if cad.off is None else tol + sum([float(np.max(cad.off[rows], initial=0.0)) for _t, rows in own])
    there = through(C, own[0][0], own[1][0], tol)
    was, off = there["depth"] if there else 0.0, []
    deepest = sorted(got["deep"], key=lambda r: -r[1])[:LOOKED // 10]
    # (the triangles that stand off: those that cross, the ones the deepest places are on, and the ones beside those places)
    look = [set(np.unique(got["cross"][:, side])[:LOOKED].tolist()) | {int(r[3]) for r in deepest if r[2] == side} for side in (0, 1)]
    for side in (0, 1):
        if beside := [r[0] for r in deepest if r[2] != side]:
            look[side] |= set(nearest(np.array(beside), X[tris[side]])[1].tolist())
    for side in (0, 1):
        mine, other = C[own[side][0]], C[own[1 - side][0]]
        on = X[tris[side][sorted(look[side])]]
        off.append(float(nearest(np.vstack([on.reshape(-1, 3), on.mean(axis=1)]), mine)[0].max()) if len(on) else 0.0)
        # (and at the mesh's own deepest places: a flat face is drawn in a few large triangles)
        p = np.array([r[0] for r in deepest if r[2] == side]).reshape(-1, 3)
        p = p[_inside(p, other)]
        if len(p):
            was = max(was, float((nearest(p, other)[0] - nearest(p, mine)[0]).max()))
    was = was if was > known else 0.0
    edge = [np.linalg.norm(X[t[:, 0]] - X[t[:, 1]], axis=1) for t in (tris[k][got["cross"][:, k]] for k in (0, 1))]
    size = float(np.median(np.concatenate(edge))) if len(got["cross"]) else 0.0
    apart = None if was else _apart(gmsh, parts, got["at"])
    more = min(sum(off), GAP_SHARE * size) if was or apart is not None and apart <= tol else 0.0
    return {"in_the_cad_mm": _d(was), "known_to_mm": _d(known), **({"apart_in_the_cad_mm": _d(apart)} if apart is not None else {}),
            "off_the_cad_mm": [_d(v) for v in off],
            "mesh_only": got["depth"] - was > known + more}


def measured(gmsh, scene_path: str | Path) -> list[dict[str, Any]]:
    """Every pair of parts whose meshes go through each other in the mesh that stands, the ones the CAD does not have first: {"parts",
    "depth_mm", "at_mm" the deepest place, "on" its pairs of faces, and what the CAD has there (_in_the_cad)}."""
    X, skin = skins(gmsh)
    if len(skin) < 2:
        return []
    reach = {v: _reach(X, t) for v, (t, _f) in skin.items() if len(t)}
    held = {v: (low.min(axis=0), high.max(axis=0)) for v, (low, high) in reach.items()}
    size = float(np.linalg.norm(np.max([b for _a, b in held.values()], axis=0) - np.min([a for a, _b in held.values()], axis=0)))
    tol = SPOT.SAME * (size or 1.0)
    rows, cad, read = [], None, False
    for i, p in enumerate(sorted(held)):
        for q in sorted(held)[i + 1:]:
            if (np.minimum(held[p][1], held[q][1]) - np.maximum(held[p][0], held[q][0])).min() <= tol:
                continue
            got = through(X, skin[p][0], skin[q][0], tol, (reach[p], reach[q]))
            if got is None:
                continue
            if not read:
                cad, read = _cad(scene_path), True
            rows.append({"parts": [f"P{p}", f"P{q}"], "depth_mm": _d(got["depth"]), "at_mm": _mm(got["at"]),
                         "on": _faces(X, got, skin[p], skin[q]), **_in_the_cad(gmsh, cad, X, got, (p, q), (skin[p][0], skin[q][0]), tol)})
    return sorted(rows, key=lambda r: (not r["mesh_only"], -r["depth_mm"]))


def _cad(scene_path: str | Path) -> Any:
    from meshpipeline.engineer.cad_gap import reference
    from meshpipeline.engineer.scene import Scene
    try:
        return reference(Scene(Path(scene_path)))
    except Exception as exc:  # noqa: BLE001 - told as not known in the CAD
        print(f"parts through each other: the CAD's own triangles were not read ({type(exc).__name__}: {exc})", flush=True)
        return None


# ------------------------------------------------------------------------------------------------- the build and the rework
def accepted(job: dict[str, Any], controls: list[dict[str, Any]]) -> bool:
    """Whether Opus was told of these very crossings and asked for the volume in this same surface: they stay then, and are told."""
    fixes, base = SPOT.of(controls), job.get("spot_base")
    return bool(base and fixes and fixes[-1].get("how") == "fill_with" and (SPOT.read(Path(base)) or {}).get("between_parts"))


def check(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], facts: dict[str, Any], result: dict[str, Any]) -> None:
    """The finished mesh's parts that go through each other, in its facts. Raises spot.Stopped with every place when the CAD does not
    have it, or not as deep; Opus says what is done there."""
    rows = _measured(gmsh, job, facts, result)
    ours = [r for r in rows if r["mesh_only"]]
    if ours and not accepted(job, controls):
        raise stop(gmsh, ours)
    for r in ours:
        r["left_as_is"] = True
    if ours:
        result["notes"].append(f"{words(ours)}. Left as it is, as asked")


def _measured(gmsh, job: dict[str, Any], facts: dict[str, Any], result: dict[str, Any]) -> list[dict[str, Any]]:
    if len(gmsh.model.getEntities(3)) < 2:
        return []
    try:
        rows = measured(gmsh, job["scene"])
    except Exception as exc:  # noqa: BLE001 - the mesh stands; unmeasured is told, never taken as clear
        result["notes"].append(f"whether the parts go through each other in the mesh was not measured ({type(exc).__name__}: {str(exc)[:160]})")
        facts.setdefault("joints", {})[ROWS] = None
        return []
    facts.setdefault("joints", {})[ROWS] = rows
    return rows


def rework(gmsh, job: dict[str, Any], facts: dict[str, Any], result: dict[str, Any], was: dict[str, Any], changed: bool) -> str:
    """The same of a reworked mesh (`was`: its base's facts; `changed`: whether a face of it moved): "" or why it cannot stand. What the
    base already had is told, not held against the rework."""
    before = (was.get("joints") or {}).get(ROWS)
    if not changed and before is not None:
        facts.setdefault("joints", {})[ROWS] = before
        return ""
    had = {tuple(r["parts"]): r for r in before or []}
    new = []
    for r in _measured(gmsh, job, facts, result):
        old = had.get(tuple(r["parts"]))
        if old:         # (a mesh file has no CAD kernel: what it said of these two in the base stands)
            r.update({k: old[k] for k in ("left_as_is", "apart_in_the_cad_mm") if k in old}, mesh_only=r["mesh_only"] and old["mesh_only"])
        if r["mesh_only"] and (old is None or r["depth_mm"] > old["depth_mm"] + r.get("known_to_mm", 0.0)):
            new.append(r)
    return words(new) if new else ""


def _cad_says(r: dict[str, Any]) -> str:
    d = r["in_the_cad_mm"]
    return "how it is in the CAD could not be measured" if d is None else f"in the CAD they overlap {d:g} mm" if d else \
        "in the CAD they only touch" if r.get("apart_in_the_cad_mm") == 0 else "in the CAD they do not" + (
            f", they are {r['apart_in_the_cad_mm']:g} mm apart" if r.get("apart_in_the_cad_mm") else "")


def words(rows: list[dict[str, Any]]) -> str:
    said = [f"the meshes of {' and '.join(r['parts'])} go through each other, {r['depth_mm']:g} mm at the deepest, near "
            f"({', '.join(f'{v:.4g}' for v in r['at_mm'])}) mm ({_cad_says(r)})" for r in rows]
    return "; ".join(said[:6]) + (f"; and {len(said) - 6} more pairs" if len(said) > 6 else "")


def stop(gmsh, rows: list[dict[str, Any]]) -> SPOT.Stopped:
    """One stop, every pair of parts and every place in it."""
    keys = list(dict.fromkeys(tuple(sorted(x["faces"])) for r in rows for x in r["on"]))
    try:
        touch = SPOT.touching(gmsh, keys)
    except Exception:  # noqa: BLE001 - faces with no CAD behind them: not known
        touch = {}
    pairs = [{"faces": [f"F{f}" for f in x["faces"]], "parts": r["parts"], "crossings": x["crossings"], "at_mm": x["at_mm"],
              **({"depth_mm": x["depth_mm"]} if "depth_mm" in x else {}), "touch_in_the_cad": touch.get(tuple(sorted(x["faces"])))}
             for r in rows for x in r["on"]]
    told = [{k: v for k, v in r.items() if k not in ("on", "mesh_only")} for r in rows]
    faces = sorted({f for r in rows for x in r["on"] for f in x["faces"]})
    return SPOT.Stopped(words(rows), faces, sorted({int(p[1:]) for r in rows for p in r["parts"]}),
                        [p["at_mm"] for p in pairs] or [r["at_mm"] for r in rows], bool(pairs) and all(p["touch_in_the_cad"] for p in pairs),
                        kind="crossing", count=len(rows), pairs=pairs, more={"between_parts": True, "parts_through_each_other": told})


__all__ = ["ROWS", "accepted", "check", "measured", "rework", "skins", "stop", "through", "words"]


if __name__ == "__main__":      # (a mesh on disk and its scene: what goes through what, for looking at a build by hand)
    import sys

    from meshpipeline.engines.gmsh.msh_file import MshFile
    print(json.dumps(measured(MshFile.read(sys.argv[1]), sys.argv[2]), indent=1))
