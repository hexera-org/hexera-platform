# Responsibility: OPUS'S OWN SCRIPT ON THE ELEMENTS OF A FINISHED SOLID MESH (the pipeline's step 9): the tetrahedra round a bad
#   spot as engines/spot_cells gives them, what the script leaves put in the mesh, and the route's own limits on it.
# Owns: a tetrahedral mesh as cells by their faces and back (each CAD face a wall, a face two bonded bodies share stays
#   between them, the middle nodes of a second-order mesh made anew where an element is new).
# Boundaries: never changes an element the script did not name; how wide the cut is and what goes back in the file is
#   gmsh/local_window's, how a new mesh is joined and measured fea_region_tools' own.
# Collaborates with: engines/spot_cells.py (what fits and what does not), engines/gmsh/local_window.py (a rework).
from __future__ import annotations

from typing import Any

import numpy as np

from meshpipeline.engines import spot_cells as SC
from meshpipeline.engines.gmsh import fea_region_tools as RT

TOOL = "script"


def cells_of(ix: RT._Ix, fixed: np.ndarray) -> tuple[SC.Cells, np.ndarray]:
    """(the tetrahedra as cells, mm: a wall is a CAD face by its name; the mesh's row of each of their nodes). `fixed`: node tags
    elements outside hold."""
    n, C = len(ix.X), ix.C
    F, opposite = C[:, RT.TET_FACES].reshape(-1, 3), C.reshape(-1)           # (face k is opposite corner k)
    a = ix.X[F[:, 0]]
    inward = np.einsum("ij,ij->i", np.cross(ix.X[F[:, 1]] - a, ix.X[F[:, 2]] - a), ix.X[opposite] - a) > 0
    F[inward] = F[inward][:, [0, 2, 1]]
    key = RT._key3(F, n)
    order = np.argsort(key, kind="stable")
    first = np.flatnonzero(np.r_[True, np.diff(key[order]) != 0])
    held = np.diff(np.r_[first, len(order)])
    if (held > 2).any():
        k = order[first[held > 2][0]]
        raise SC.NotTaken(f"the mesh itself has a face on three elements or more there, at {SC._at(ix.X[F[k]].mean(axis=0) * 1e3)} mm")
    one, other = order[first], order[np.minimum(first + 1, len(order) - 1)]
    tk = RT._key3(ix.T, n)
    by = np.argsort(tk, kind="stable")
    at = np.minimum(np.searchsorted(tk[by], key[one]), max(len(tk) - 1, 0))
    label = np.where(tk[by][at] == key[one], ix.tag[by][at], -1) if len(tk) else np.full(len(one), -1)
    rows = np.unique(C)
    to = np.full(n, -1, np.int64)
    to[rows] = np.arange(len(rows))
    return SC.Cells(P=ix.X[rows] * 1e3, verts=to[F[one]].ravel(), start=np.arange(len(one)) * 3, size=np.full(len(one), 3), owner=one // 4,
                    neighbour=np.where(held == 2, other // 4, -1), label=label.astype(np.int64), n=len(C),
                    names={int(t): f"F{int(t)}" for t in np.unique(label[label >= 0])},
                    fixed=np.flatnonzero(np.isin(ix.ids[rows], fixed))), rows


def _wall(S: SC.Cells, cad: Any):
    """How far new triangles stand off the part, and which CAD face each is on: the one whose old triangles are nearest."""
    from meshpipeline.cad.nearest_triangle import nearest
    walls = np.flatnonzero(S.label >= 0)

    def off(P: np.ndarray, faces: list[np.ndarray], labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        mine = walls[np.isin(S.label[walls], labels)]
        X = P[np.array([f[:3] for f in faces], np.int64)]
        on = S.label[mine][nearest(X.mean(axis=1), S.P[S.verts[S.start[mine][:, None] + np.arange(3)]])[1]]
        Q = np.concatenate([X, X.mean(axis=1, keepdims=True)], axis=1)
        far = np.zeros(len(X))
        for t in np.unique(on).tolist():
            at = Q[on == t].reshape(-1, 3)
            far[on == t] = np.linalg.norm(cad.project(t, at * 1e-3) * 1e3 - at, axis=1).reshape(-1, 4).max(axis=1)
        return on, far
    return off


def _told(ix: RT._Ix, rows: np.ndarray, args: dict[str, Any]) -> dict[str, Any]:
    """What the script reads of the elements at the spot: the shape of each, which limits it is past, its volume."""
    from meshpipeline.engines.fea_quality import element_measures, limits_for
    order = 2 if ix.M is not None else 1
    m = element_measures(RT._el_X(ix.X, ix.C[rows], ix.M[rows] if ix.M is not None else None))
    bits, lims = RT.past_bits(m, order), limits_for(order)
    X = ix.X[ix.C[rows]]
    vol = np.abs(np.einsum("ij,ij->i", np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), X[:, 3] - X[:, 0])) / 6 * 1e9
    return {"shape": np.round(m["scaled_jacobian_curved"], 4).tolist(), "volume_mm3": [float(f"{v:.4g}") for v in vol],
            "past": [[k for j, (k, *_r) in enumerate(lims) if b >> j & 1] for b in bits.tolist()],
            "limits": {k: f"{op} {v:g}" for k, _l, op, v, _s in lims}, "part_to_mm": float((args.get("with") or {}).get("to_mm") or 1.0)}


def _tets(t: SC.Taken) -> tuple[np.ndarray, np.ndarray]:
    """(the new cells by their corners, one face of each that is seen from outside it first)."""
    order = np.argsort(t.cell, kind="stable")
    if not t.n_new:
        return np.zeros((0, 4), np.int64), order
    if (t.size != 3).any() or (np.bincount(t.cell, minlength=t.n_new) != 4).any():
        k = int(t.cell[np.flatnonzero(t.size != 3)[0]]) if (t.size != 3).any() else int(np.flatnonzero(np.bincount(t.cell) != 4)[0])
        raise SC.NotTaken(f"new cell {k} is no tetrahedron, and this mesh holds tetrahedra only")
    every = np.concatenate([t.verts[t.start[order] + j][:, None] for j in range(3)], axis=1).reshape(-1, 12)
    left = (every[:, 3:, None] != every[:, None, :3]).all(axis=2)
    return np.column_stack([every[:, [0, 2, 1]], every[np.arange(t.n_new), 3 + np.argmax(left, axis=1)]]), order


def _bodies(S: SC.Cells, t: SC.Taken, vol: np.ndarray, X: np.ndarray, tets: np.ndarray, centre: np.ndarray) -> np.ndarray:
    """The body each new element is of: new cells joined through a face that no two bodies share are of one, the one their
    kept neighbours have there; with none, the one of the nearest element taken out."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    gone = np.flatnonzero(t.gone)
    if len(np.unique(vol)) < 2 or not t.n_new:
        return np.full(t.n_new, vol[0] if len(vol) else 0)
    between = np.flatnonzero((S.label >= 0) & (S.neighbour >= 0))
    n = len(t.P)
    shared = RT._key3(S.verts[S.start[between][:, None] + np.arange(3)], n)
    a, b = t.inner[:, 0], t.inner[:, 1]
    free = ~np.isin(RT._key3(t.verts[t.start[a][:, None] + np.arange(3)], n), shared)
    a, b = t.cell[a[free]], t.cell[b[free]]
    group = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(t.n_new, t.n_new)), directed=False)[1]
    own = vol[gone[cKDTree(centre[gone]).query(X[tets].mean(axis=1))[1]]]
    meets = t.meets[S.label[t.meets[:, 2]] < 0]
    votes = np.concatenate([np.column_stack([group, own, np.ones(len(group), np.int64)]),
                            np.column_stack([group[t.cell[meets[:, 0]]], vol[meets[:, 1]], np.full(len(meets), t.n_new + 1)])])
    out = np.zeros(int(group.max()) + 1, np.int64)
    most = np.zeros(len(out), np.int64)
    for v in np.unique(vol).tolist():
        got = np.bincount(votes[votes[:, 1] == v, 0], weights=votes[votes[:, 1] == v, 2], minlength=len(out)).astype(np.int64)
        out[got > most], most = v, np.maximum(most, got)
    return out[group]


def _new_mesh(mesh: Any, cad: Any, ix: RT._Ix, S: SC.Cells, rows: np.ndarray, t: SC.Taken) -> tuple[Any, dict[str, Any]]:
    """The mesh with the change in it (fea_region_tools.put_in), and what its checks read."""
    n, n0 = len(ix.X), len(S.P)
    X = np.concatenate([ix.X, t.P[n0:] * 1e-3])
    moved = np.flatnonzero(t.moved[:n0])
    X[rows[moved]] = t.P[moved] * 1e-3
    to = np.concatenate([rows, n + np.arange(len(t.P) - n0)])
    corners, _order = _tets(t)
    tets = to[corners]
    centre = ix.X[ix.C].mean(axis=1)
    vols = _bodies(S, t, ix.vol, X, tets, centre)
    P = X[tets]
    turn = np.einsum("ij,ij->i", np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), P[:, 3] - P[:, 0]) < 0
    tets[turn] = tets[turn][:, [0, 2, 1, 3]]
    # the surface there: the CAD faces' triangles on elements that went, and those the new ones have
    go_o, go_n = t.gone[S.owner], (S.neighbour >= 0) & t.gone[np.maximum(S.neighbour, 0)]
    was = np.flatnonzero((S.label >= 0) & np.where(S.neighbour >= 0, go_o & go_n, go_o))
    both = was[S.neighbour[was] >= 0]
    tri = lambda f: S.verts[S.start[f][:, None] + np.arange(3)]     # noqa: E731
    new_tri = np.concatenate([to[t.verts[t.start[t.wall[:, 0]][:, None] + np.arange(3)]], rows[tri(both)]]).reshape(-1, 3)
    tag = np.concatenate([t.wall[:, 1], S.label[both]]).astype(np.int64)
    patch = np.isin(RT._key3(ix.T, n), RT._key3(rows[tri(was)], n)) if len(was) else np.zeros(len(ix.T), bool)
    # a CAD face whose triangles look the other way keeps doing so
    walls = np.flatnonzero(S.label >= 0)
    key = RT._key3(rows[tri(walls)], n)
    by = np.argsort(key, kind="stable")
    at = by[np.minimum(np.searchsorted(key[by], RT._key3(ix.T, n)), max(len(key) - 1, 0))] if len(key) else np.zeros(0, np.int64)
    turned = np.zeros(int(ix.tag.max(initial=0)) + 1, bool)
    if len(at):
        same = np.einsum("ij,ij->i", RT._normals(ix.X[ix.T]), RT._normals(ix.X[rows[tri(walls)][at]])) > 0
        turned = np.bincount(ix.tag, weights=np.where(same, -1.0, 1.0), minlength=len(turned)) > 0
    return RT.put_in(mesh, cad, ix, X, t.gone, tets, new_tri, tag, np.flatnonzero(patch), turned, vols)


def run_one(mesh: Any, cad: Any, spot: np.ndarray, args: dict[str, Any]) -> RT.ToolResult:
    """The script on the elements in the rows `spot` of this (cut of a) mesh, the result as every region tool gives one. An
    element taken out at the cut's edge asks for a wider cut (PastTheRim). `mesh` is never changed."""
    more = args.get("with") or {}
    printed = ""

    def no(why: str, **facts: Any) -> RT.ToolResult:
        return RT.ToolResult(False, mesh, note=why + (f"; it printed: {printed}" if printed else ""), **facts)
    try:
        ix, rim = RT._Ix(mesh), RT._RIM.get()
        S, rows = cells_of(ix, rim.nodes if rim is not None else np.zeros(0, np.int64))
        here = np.zeros(S.n, bool)
        here[spot] = True
        got, printed = SC.run(str(args.get("code") or ""), S, here, _told(ix, np.flatnonzero(here), args), cad=more.get("cad") or "",
                              cores=int(more.get("cores") or 1))
        t = SC.taken(S, got, split=False, wall=_wall(S, cad))
        RT._within_rim(mesh, np.flatnonzero(t.gone))
        new, facts = _new_mesh(mesh, cad, ix, S, rows, t)
        ch = RT._checks(mesh, new, facts, cad, None, None)
    except SC.NotTaken as why:
        return RT.ToolResult(False, mesh, note=SC.told(str(why), printed, why.looked))
    except Exception as exc:  # noqa: BLE001 - one bad spot never ends a run: the mesh as it was, said
        return no(f"what the script left could not be put in the mesh ({type(exc).__name__}: {str(exc)[:300]})")
    lb, la, (w0, w1) = ch["limits_before"], ch["limits_after"], ch["worst_shape"]
    seen = {"limits_before": lb, "limits_after": la, "frozen_ok": ch["frozen_ok"], "on_cad_gap_mm": None if ch["gap_m"] is None else ch["gap_m"] * 1e3,
            "measured": {"worst_shape": [w0, w1], "elements": ch["elements"], "jump": ch["jump"], "jump_max": ch["jump_max"]}}
    if not ch["frozen_ok"]:
        return no("an element the script did not name would have changed", **seen)
    if not ch["conforming"]:
        return no("the new elements do not meet the kept ones node to node", **seen)
    worse = {k: v - lb["by_check"].get(k, 0) for k, v in la["by_check"].items() if v > lb["by_check"].get(k, 0)}
    if la["inverted"] > lb["inverted"] or la["past"] > lb["past"]:
        return no(f"it would leave {la['past']} elements past a limit where there were {lb['past']}"
                  + (" (" + ", ".join(f"{k} +{v}" for k, v in worse.items()) + ")" if worse else "")
                  + (f", {la['inverted']} of them inside out" if la["inverted"] else ""), **seen)
    out, put = ch["elements"]
    return RT.ToolResult(True, new, status="done", touched=list(range(facts["n_old_el"], len(new.elements))),
                         note=f"{out} elements taken out, {put} put in, every other as it was; worst shape there "
                              + " -> ".join("none" if w is None else f"{w:.3g}" for w in (w0, w1)) + f" (1 is perfect); elements past a limit "
                              f"{lb['past']} -> {la['past']}" + (f"; the new surface stands up to {t.off_mm:.3g} mm off the CAD" if t.off_mm is not None else "")
                              + (f"; it printed: {printed}" if printed else ""), **seen)


__all__ = ["TOOL", "cells_of", "run_one"]
