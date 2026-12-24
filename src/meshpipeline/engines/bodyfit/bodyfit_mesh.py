# Responsibility: Mesh a closed CAD body in external flow with gmsh where the mesh is built (the mesh image): the closed-solid test and the wall surface on the CAD's own faces, then route A (gmsh prism layers + tetrahedra) or route B (plain tetrahedra, for snappyHexMesh to add the layers).
# Owns: the gmsh steps of the body-fitted route and their record (bodyfit_<stage>.json).
# Boundaries: one stage per process, so a gmsh crash costs only its stage; it reads the plan (bodyfit_spec.json) and decides nothing the plan did not. Numbers are millimetres inside gmsh (the lab's proven scale) and metres in every file it writes.
# Collaborates with: engines/bodyfit/runner.py (runs it, converts and checks the result), engines/bodyfit/plan.py (the plan it reads).
"""usage: python -m meshpipeline.engines.bodyfit.bodyfit_mesh <workspace> <surface|wrap|A|A2|P|B> [threads]

surface  import the CAD, test that it is closed solids, mesh the wall on its faces (sizes from the plan),
         every face's triangles turned outward -> bodyfit_surface.stl (mm); exit 3 when it is not closed
A        the wall surface + prism layers (gmsh boundary-layer extrusion, its height cut where the layer
         tops would meet) + tetrahedra to the far-field box -> bodyfit_A.msh (metres)
A2       route A with the layers thinned towards nothing near the places listed in bodyfit_collapse.json
         (where the last pass broke), the full stack everywhere else -> bodyfit_A2.msh (metres)
P        the hex core's own prism layers (engines/bodyfit/prism_layers: a stair-step where a node has no direction or no room)
         + tetrahedra filled from the stack's closed surface, stitched -> constant/polyMesh (metres)
B        the wall surface + tetrahedra, no layers -> bodyfit_B.msh (metres)
wrap     a file that is not one clean closed solid wrapped into one (cad/alpha_wrap, LAD-cfd-30) -> bodyfit_surface.stl
         (mm); exit 6 when no clean wall can be made
"""
from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from meshpipeline.engines.bodyfit import heard as heard_by
from meshpipeline.engines.bodyfit import wall_spot as WS
from meshpipeline.engines.bodyfit.crossings import box_pairs, crossing_triangles
from meshpipeline.engines.bodyfit.heard import heard
from meshpipeline.engines.mesher_stage import note as note_stage
from meshpipeline.engines.signs_of_life import leave_marks
from meshpipeline.engines.vec3 import dot

SURFACE_STL = "bodyfit_surface.stl"
NOT_CLOSED = 3
FAILED = 4
MM = 1000.0


#: the wall cannot be a tetrahedral mesh's boundary: an edge where two of its faces lie flat on each other (a zero-angle
#: edge), or an edge shared by more than two of its triangles (pieces of the body touching along a line or a face)
FOLDED = 5
#: LAD-cfd-30: the wrap stage could not make a clean wall of the file (its words in the stage record)
WRAP_REFUSED = 6
#: the wrap stage's work folder and the record it leaves
WRAP_DIR = "_wrap"
#: a fold: two wall triangles on one edge whose solid angle there is under this (degrees) - the faces lie on each other.
#: The lab's folded rocket (00043928) read 0.000 on all 131 such edges, the sharpest real edge on the board parts (a
#: turbine blade's trailing edge, 00021166) 0.997; HXT refuses only the exact zero ("exactly self-intersecting facets")
FOLD_DEG = 0.01
#: the mesher corrects its own size for the cell count once, and says so: the wall is meshed again with its smallest curved
#: details coarser when its triangles make the measured mesh bigger than the plan and its budget allowed (a 9 MB road
#: vehicle, 00097247: 4.06 M wall triangles from a 2.7 M-cell plan - 343 s for the wall alone)
WALL_REFITS = 1
#: a refit coarsens from the wall's small edges as meshed (this percentile of its triangles' edge lengths) when they are
#: above the MeshSizeMin asked: the curves' own sizes, not MeshSizeMin, set the smallest triangles then, and raising a
#: MeshSizeMin that does not bind changes nothing (heat sink 00025560: 703,298 wall triangles at 0.022, 0.045 and 0.090 mm
#: alike; 0.18 mm cut them, to 559,106)
SMALL_EDGE_PCT = 5.0


def small_edge(X: np.ndarray, T: np.ndarray) -> float:
    """The wall's small edge length: the SMALL_EDGE_PCT percentile of its triangles' edge lengths (model units);
    0.0 for no triangles."""
    if not len(T):
        return 0.0
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    return float(np.percentile(np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1), SMALL_EDGE_PCT))


def bodies(F: np.ndarray) -> np.ndarray:
    """For each triangle the closed body it is on (0, 1, ...): across every edge two triangles share. Bodies that only
    touch, at an edge or a corner, stay apart."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    F = np.asarray(F, np.int64).reshape(-1, 3)
    if not len(F):
        return np.zeros(0, np.int64)
    E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
    who = np.tile(np.arange(len(F)), 3)
    key = E[:, 0] * (int(F.max()) + 1) + E[:, 1]
    o = np.argsort(key, kind="stable")
    key, who = key[o], who[o]
    first = np.flatnonzero(np.concatenate([[True], key[1:] != key[:-1]]))
    two = first[np.diff(np.append(first, len(key))) == 2]
    return connected_components(coo_matrix((np.ones(len(two)), (who[two], who[two + 1])), shape=(len(F), len(F))),
                                directed=False)[1].astype(np.int64)


def add_bodies(gmsh, P: np.ndarray, F: np.ndarray) -> list[int]:
    """The surface (points P, triangles F; gmsh's node numbers are P's rows + 1) as one gmsh surface per closed body.
    HXT tells the spaces apart by the surfaces round them: with two bodies on one surface their insides read as the same
    space twice and it stops, naming no place (22 Dec, the jet engine b002_010: three bodies, 'duplicate volume 0 and 1';
    each on its own surface, the same triangles filled in 33 s)."""
    F = np.asarray(F, np.int64)
    at = bodies(F)
    tags, given = [], np.zeros(len(P), bool)
    for b in range(int(at.max()) + 1 if len(at) else 0):
        T = F[at == b]
        used = np.unique(T)
        new = used[~given[used]]
        given[new] = True
        tag = gmsh.model.addDiscreteEntity(2)
        gmsh.model.mesh.addNodes(2, tag, (new + 1).tolist(), P[new].ravel().tolist())
        gmsh.model.mesh.addElementsByType(tag, 2, [], (T + 1).ravel().tolist())
        tags.append(tag)
    return tags


def _wall_mesh(gmsh, wall: list[int] | None) -> tuple[np.ndarray, np.ndarray]:
    """(points indexed by node tag, triangles as node tags) of the 2D mesh on `wall` (None = every surface)."""
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    X = np.zeros((int(tags.max()) + 1 if len(tags) else 1, 3))
    X[tags.astype(np.int64)] = xyz.reshape(-1, 3)
    tris = [np.asarray(gmsh.model.mesh.getElementsByType(2, s)[1], dtype=np.int64).reshape(-1, 3)
            for s in ([s for _, s in gmsh.model.getEntities(2)] if wall is None else wall)]
    return X, (np.vstack(tris) if tris else np.zeros((0, 3), np.int64))


#: PLAN-cfd-9 amended: the wall as meshed is refitted once its cells pass the plan's estimate and this many (the
#: old fixed aim) - or the plan's budget when that is smaller (a typed count). The 20 M cell aim sizes the PLAN;
#: a wall that overshoots a small plan is held near it, its sharp-edge bands kept (the refit stops at the finest
#: edge cell)
REFIT_AT = 4_000_000


def wall_cells(spec: dict, triangles: int) -> int:
    """The plan's cell estimate with the wall as meshed: each wall triangle over the plan's count adds at least its
    prisms and the tetrahedron standing on its top (a lower bound - the finer fill round it is left out)."""
    from meshpipeline.engines.bodyfit import plan as P
    est = int(spec.get("estimated_cells") or 0)
    h, area = float(spec.get("wall_m") or 0.0), float(spec.get("wall_area_m2") or 0.0)
    if h <= 0 or area <= 0:
        return est
    # PLAN-cfd-10 + PLAN-cfd-902: the sharp edges' bands and the curved faces' finer cells are in the plan's count
    # (and its estimate) already; each triangle past them brings its prisms and the fill over it as the plan prices it
    fine = spec.get("fine_triangles")
    planned = area / (P.TRI_AREA_PER_H2 * h * h) + float(fine if fine is not None else spec.get("edge_triangles") or 0.0)
    each = int(spec.get("layers") or 0) + (P.FILL_PER_FINE_TRIANGLE if fine is not None else 1)
    return int(est + max(0.0, triangles - planned) * each)


#: WALL-tmp28: gmsh's verbosity while it meshes the wall: its information lines, one per curve and face meshed, are the
#: stage's progress ticks
SURFACE_VERBOSITY = 4


def _mesh_wall(gmsh, spec: dict, rec: dict, wall: list[int] | None) -> None:
    """The 2D mesh, fitted to the plan: when the wall's triangles (on `wall`, None = every surface) make the
    measured mesh (wall_cells) bigger than both the plan's estimate and its budget, the smallest size the curves may
    ask (MeshSizeMin) is made coarser - from that ask or the wall's small edges as meshed (small_edge), whichever is
    larger, by the overshoot's square root, between 2 and plan.MAX_COARSEN times, never past the wall cell - and the
    wall meshed again, WALL_REFITS times. The record says so."""
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    from meshpipeline.engines.bodyfit import plan as P
    h = float(spec["wall_m"]) * MM
    # PLAN-cfd-10: a refit coarsens the small curved details no further than the finest edge cell (never the edges)
    edge = ES.finest_edge(rec.get("edges"))
    top = min(h, edge) if edge else h
    hmin = float(gmsh.option.getNumber("Mesh.MeshSizeMin"))
    # PLAN-cfd-9 amended: held to the plan - its estimate, or REFIT_AT when the plan is smaller - never to the 20 M
    # aim itself (a marine propeller planned at 0.68 M cells meshed a wall of 0.2 mm curvature cells unrefitted
    # and came out at 54 M)
    allowed = max(int(spec.get("estimated_cells") or 0), min(int(spec.get("budget") or P.cell_aim()), REFIT_AT))

    from meshpipeline.engines import determinism as det

    def generate() -> None:
        # every pass from the same seed (repeatable: engines/determinism.py), the first wall and each re-mesh alike
        gmsh.option.setNumber("Mesh.RandomSeed", int(det.GMSH_RANDOM_SEED))
        # WALL-tmp28: each curve and face gmsh meshes is a line on the stage's output ("[ 40%] Meshing surface 12 ...",
        # N of M as a share) - the stage's watcher reads them as progress; output only, the mesh is the same
        said = gmsh.option.getNumber("General.Verbosity")
        gmsh.option.setNumber("General.Verbosity", max(said, SURFACE_VERBOSITY))
        print(f"[surface] wall mesh pass {len(rec.get('wall_min_steps_mm') or []) + 1}", flush=True)
        try:
            gmsh.model.mesh.generate(2)
        finally:
            gmsh.option.setNumber("General.Verbosity", said)

    def count() -> int:
        if wall is None:
            return len(gmsh.model.mesh.getElementsByType(2)[0])
        return sum(len(gmsh.model.mesh.getElementsByType(2, s)[0]) for s in wall)

    for k in range(WALL_REFITS + 1):
        generate()
        n = count()
        est = wall_cells(spec, n)
        rec.update(wall_estimated_cells=est, wall_refits=k)
        if est <= allowed or k == WALL_REFITS or hmin >= top * 0.999:
            break
        Xw, Tw = _wall_mesh(gmsh, wall)
        q = small_edge(Xw, Tw)
        rec.setdefault("wall_small_edges_mm", []).append(round(q, 6))
        new = min(top, max(hmin, q) * min(float(P.MAX_COARSEN), max(2.0, (est / allowed) ** 0.5)))
        rec.setdefault("wall_min_steps_mm", []).append([round(hmin, 6), round(new, 6), int(n)])
        hmin = new
        gmsh.option.setNumber("Mesh.MeshSizeMin", hmin)
        gmsh.model.mesh.clear()
    if rec.get("wall_refits"):
        rec["wall_refit_words"] = (
            f"the small curved details of your part were meshed coarser (no wall cell under {hmin / MM * 1000:.3g} mm) "
            f"to keep the mesh near {P._cells(allowed)} cells")


def wall_crossings(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """Indices of the wall triangles (points X, triangles T) that cross another triangle they share no corner with, or
    one they share a single corner with whose far edge goes through the other (LAD-cfd-tmp8) - the wall crosses
    itself there and no tetrahedral fill can have it as its boundary (gmsh's HXT: "PLC Error: A segment and a facet
    intersect"). Without the second, a fold of three triangles round one corner passed the wrap's every check, and the
    wrapped wall stopped the fill on every route and round with nothing the layers could change (lab 4 Dec: a 17-piece
    vehicle, 3 triangles of 752,898, at most 1 mm across)."""
    return crossing_triangles(X, T)


#: LAD-cfd-tmp79: two wall triangles lying in one plane (normals within FOLD_DEG of each other or of opposite, each one's
#: corners within FLAT_TOL_SHARE x the median edge of the other's plane) that overlap there - an edge of one across an
#: edge of the other, or a corner of one inside the other - cross each other with no segment through a facet: gmsh's
#: "Two segments intersect at point" (b001_070 on its ground plane, at z = 0, in every route, the bare wall's too)
FLAT_TOL_SHARE = 1e-3


def flat_overlaps(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """LAD-cfd-tmp79: indices of the triangles that overlap another triangle lying in the same plane (see
    LAD-cfd-tmp79 above); pairs sharing an edge are the fold finder's (wall_spot_mend), not counted here."""
    from meshpipeline.engines.bodyfit import wall_spot_mend as WM

    T = np.asarray(T, dtype=np.int64)
    if len(T) < 2:
        return np.zeros(0, dtype=np.int64)
    P = X[T]
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1)
    n = n / np.where(ln > 0, ln, 1.0)[:, None]
    tol = FLAT_TOL_SHARE * WM.median_edge(X, T)
    lying = [np.zeros(0, dtype=np.int64)]
    for a, b in box_pairs(P.min(axis=1), P.max(axis=1)):
        k = (np.abs(dot(n[a], n[b])) >= np.cos(np.radians(WM.FOLD_DEG))) & (ln[a] > 0) & (ln[b] > 0)
        a, b = a[k], b[k]
        k = (T[a][:, :, None] == T[b][:, None, :]).sum(axis=(1, 2)) <= 1
        lying.append(_overlap(P, T, n, a[k], b[k], tol))
    return np.unique(np.concatenate(lying))


def _overlap(P: np.ndarray, T: np.ndarray, n: np.ndarray, a: np.ndarray, b: np.ndarray, tol: float) -> np.ndarray:
    """Of the pairs (a, b) of triangles (corners P, unit normals n) facing one way, the triangles of those that lie in one
    plane to `tol` and overlap there."""
    d = np.abs(np.einsum("ijk,ik->ij", P[b] - P[a][:, :1, :], n[a])).max(axis=1)
    a, b = a[d <= tol], b[d <= tol]
    if not len(a):
        return np.zeros(0, dtype=np.int64)
    # both into a's plane: 2-D coordinates on two axes of it
    u = P[a][:, 1] - P[a][:, 0]
    u = u / np.linalg.norm(u, axis=1)[:, None]
    v = np.cross(n[a], u)
    o = P[a][:, 0]

    def flat(Q):
        return np.stack(
            [np.einsum("ijk,ik->ij", Q - o[:, None, :], u), np.einsum("ijk,ik->ij", Q - o[:, None, :], v)], axis=2
        )

    A2, B2 = flat(P[a]), flat(P[b])
    shared = T[a][:, :, None] == T[b][:, None, :]
    eps = 1e-9 * np.maximum(np.abs(A2).max(axis=(1, 2)), 1.0) ** 2

    def orient(p, q, r):
        return (q[:, 0] - p[:, 0]) * (r[:, 1] - p[:, 1]) - (q[:, 1] - p[:, 1]) * (r[:, 0] - p[:, 0])

    hit = np.zeros(len(a), bool)
    for i in range(3):
        p1, p2 = A2[:, i], A2[:, (i + 1) % 3]
        for j in range(3):
            q1, q2 = B2[:, j], B2[:, (j + 1) % 3]
            o1, o2 = orient(p1, p2, q1), orient(p1, p2, q2)
            o3, o4 = orient(q1, q2, p1), orient(q1, q2, p2)
            hit |= (o1 * o2 < -eps) & (o3 * o4 < -eps)
    for S, R, own in ((B2, A2, shared.any(axis=1)), (A2, B2, shared.any(axis=2))):
        # a corner of one strictly inside the other (a corner both share is not inside)
        for i in range(3):
            q = S[:, i]
            w = [orient(R[:, j], R[:, (j + 1) % 3], q) for j in range(3)]
            sgn = np.sign(orient(R[:, 0], R[:, 1], R[:, 2]))[:, None]
            inside = (np.stack(w, axis=1) * sgn > eps[:, None]).all(axis=1)
            hit |= inside & ~own[:, i]
    return np.unique(np.concatenate([a[hit], b[hit]])).astype(np.int64)


#: LAD-cfd-tmp79: a fill's stop is always placed - gmsh's words, the nodes it recorded, the surface's flat folds and
#: slivers, its crossings (through a facet, or flat on each other); when none of them finds a spot that is said too
RULE_STOP_PLACE = "LAD-cfd-tmp79"


def crossing_spots(X: np.ndarray, T: np.ndarray, rec: dict) -> list[list[float]]:
    """LAD-cfd-tmp79: the centres (mm) of the surface's crossing triangles - through a facet (wall_crossings) and flat
    on each other (flat_overlaps) - recorded as how many of each."""
    c = crossing_rows(X, T, rec)
    return X[np.asarray(T, np.int64)[c]].mean(axis=1).tolist() if len(c) else []


def crossing_rows(X: np.ndarray, T: np.ndarray, rec: dict) -> np.ndarray:
    """The rows of `T` that go through a facet (wall_crossings) or lie flat on each other (flat_overlaps), recorded as how
    many of each."""
    T = np.asarray(T, np.int64)
    c1 = wall_crossings(X, T)
    c2 = flat_overlaps(X, T)
    rec["stop_crossings"] = {"through": int(len(c1)), "flat_on_each_other": int(len(c2))}
    return np.unique(np.concatenate([c2, c1])).astype(np.int64)


def place_stop(rec: dict, pts: list, found_by: str, X: np.ndarray | None = None, T: np.ndarray | None = None) -> list:
    """LAD-cfd-tmp79: rec["fill_points_mm"] and rec["fill_place"] for a stopped fill: `pts` when given, else the
    crossings of the surface (X, T) it was given, else 'no spot found' said."""
    if not pts and X is not None and T is not None and len(T):
        try:
            pts, found_by = crossing_spots(X, T, rec), "crossings"
        except Exception as exc:  # noqa: BLE001 - a look that fails names nothing; the stop stands as it was
            rec["stop_crossings_why"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    rec["fill_points_mm"] = [[round(float(x), 6) for x in p] for p in pts or []]
    rec["fill_place"] = (
        {"rule": RULE_STOP_PLACE, "found_by": found_by, "points": len(pts), "every_fault": found_by in LOOKED_THROUGH}
        if pts
        else {
            "rule": RULE_STOP_PLACE,
            "found_by": None,
            "words": "the fill stopped and no fold, sliver or crossing was found on the surface it was given",
        }
    )
    return pts or []


def _crosses(gmsh, rec: dict, wall: list[int] | None) -> bool:
    """Whether the wall (the 2D mesh on `wall`, None = every surface) crosses itself (wall_crossings). Recorded with
    where, and only what was measured: why it crosses is not known here (every route's fill stops on such a wall: lab
    00021166, A/P/P1/B in 21 minutes, all "a segment and a facet intersect")."""
    X, T = _wall_mesh(gmsh, wall)
    c = wall_crossings(X, T)
    rec["crossing_triangles"] = int(len(c))
    if not len(c):
        return False
    rec["crossing_at_mm"] = X[T[c]].mean(axis=1).round(3).tolist()
    rec["why"] = f"the wall meshed on the part's faces crosses itself at {len(c)} triangles"
    return True


#: the wall's needles and caps mended before any cell stands on them (engines/bodyfit/wall_clean)
#: ...mended again with the nodes where it folded or crossed itself frozen, at most this many times in all
WALL_CLEAN_TRIES = 3


def _clean_wall(X: np.ndarray, T: np.ndarray, spec: dict, rec: dict, fixed: np.ndarray | None = None
                ) -> np.ndarray | None:
    """The wall's triangles with its thin triangles collapsed and its pairs flipped (wall_clean.clean, the wall cell
    from the plan), or None to keep the wall as meshed. A cleanup never hands on a worse wall: where the mended wall
    folds or crosses itself, the nodes there are frozen (no step touches them) and the wall is mended again from the
    meshed one, at most WALL_CLEAN_TRIES times in all; a wall still folding or crossing, or open where the meshed one
    is not, is kept as meshed. The record says what was done (wall_clean)."""
    if not len(T):
        return None
    from meshpipeline.engines.bodyfit import wall_clean as WC
    from meshpipeline.engines.bodyfit.hexcore_band import boundary_edges
    t = time.monotonic()
    frozen = np.zeros(len(X), bool)
    used = np.unique(T)
    at = {tuple(p): int(i) for i, p in zip(used.tolist(), X[used].tolist(), strict=True)}
    out: dict = {}
    Tc: np.ndarray | None = None
    h = float(spec["wall_m"]) * MM
    thick = WC.Thickness(X, T, h)
    for k in range(WALL_CLEAN_TRIES):
        out = {"tries": k + 1}
        Tc, _lab = WC.clean(X, T, h, fixed, out, frozen, thick=thick)
        if not out.get("wall_thin_collapsed") and not out.get("wall_edges_flipped"):
            return None
        folds = fold_edges(X, Tc)
        cross = wall_crossings(X, Tc) if not len(folds) else np.zeros(0, np.int64)
        if not len(folds) and not len(cross):
            break
        out["left"] = {"folds": int(len(folds)), "crossing_triangles": int(len(cross))}
        frozen[np.unique(Tc[cross])] = True
        for p in folds.tolist():
            if tuple(p) in at:
                frozen[at[tuple(p)]] = True
        Tc = None
    out["seconds"] = round(time.monotonic() - t, 2)
    out["frozen_nodes"] = int(frozen.sum())
    # the delivered record's line (ENG-14): how much was mended, the largest move of the wall's shape in mm and as a
    # share of the wall cell
    out["wall_cell_mm"] = round(h, 6)
    out["moved_max_mm"] = out.get("wall_clean_off_max", 0.0)
    out["moved_max_share_of_cell"] = round(float(out["moved_max_mm"]) / h, 4) if h > 0 else None
    out["triangles_removed"] = 2 * int(out.get("wall_thin_collapsed", 0))
    out["edges_flipped"] = int(out.get("wall_edges_flipped", 0))
    why = ("folds or crosses itself" if Tc is None else
           "opens" if len(boundary_edges(Tc)) != len(boundary_edges(T)) else "")
    rec["wall_clean"] = out
    if why or Tc is None:
        out["undone"] = f"the mended wall {why}: the wall is kept as meshed"
        return None
    rec["triangles_meshed"] = int(len(T))
    rec["triangles"] = int(len(Tc))
    return Tc


def _shared_edges_words(n: int, of: str = "wall") -> str:
    """What was measured on a wall whose edges are shared by more than two of its faces or triangles: HXT stops on it
    ("duplicated facets", lab 00115811: 27 such edges)."""
    return f"{int(n)} edges of the {of} are shared by more than two of its faces"


def fold_edges(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    """The first point of every edge where two triangles of T (rows into X) lie on each other: the angle between them
    round the edge (from one's third corner to the other's, seen along the edge) under FOLD_DEG. Read from the corners,
    not the triangles' normals, so it holds whichever way each face was turned: _orient turns every CAD face out of
    the body on its own, and two faces lying flat on each other then face the same way - a normals test read 0 folds
    on the lab's rocket 00043928 (111 such edges) and gmsh's HXT stopped on them ("exactly self-intersecting
    facets", the board: "overlapping facets")."""
    T = np.asarray(T, np.int64)
    if not len(T):
        return np.zeros((0, 3))
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    third = np.concatenate([T[:, 2], T[:, 0], T[:, 1]])
    key = np.sort(E, axis=1)
    o = np.lexsort((key[:, 1], key[:, 0]))
    ks, cs = key[o], third[o]
    i = np.where(np.all(ks[1:] == ks[:-1], axis=1))[0]
    A, B = X[ks[i, 0]], X[ks[i, 1]]
    ax = (B - A) / np.maximum(np.linalg.norm(B - A, axis=1)[:, None], 1e-300)

    def across(c):
        w = X[c] - A
        return w - np.einsum("ij,ij->i", w, ax)[:, None] * ax
    p, q = across(cs[i]), across(cs[i + 1])
    cos = np.einsum("ij,ij->i", p, q) / np.maximum(np.linalg.norm(p, axis=1) * np.linalg.norm(q, axis=1), 1e-300)
    fold = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0))) < FOLD_DEG
    return A[fold]


def _folded(gmsh, rec: dict, wall: list[int] | None) -> bool:
    """Whether the wall (the oriented 2D mesh on `wall`, None = every surface) folds: two triangles on one edge lying
    on each other (FOLD_DEG). Recorded with where; such a wall is no tetrahedral mesh's boundary."""
    tris = []
    for _, s in gmsh.model.getEntities(2):
        if wall is not None and s not in wall:
            continue
        _t, en = gmsh.model.mesh.getElementsByType(2, s)
        tris.append(np.asarray(en, dtype=np.int64).reshape(-1, 3))
    if not tris:
        return False
    T = np.vstack(tris)
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    X = np.zeros((int(tags.max()) + 1, 3))
    X[tags.astype(np.int64)] = xyz.reshape(-1, 3)
    at = fold_edges(X, T)
    rec["folded_edges"] = int(len(at))
    if not len(at):
        return False
    rec["folded_at_mm"] = at.round(3).tolist()
    rec["why"] = f"triangles of the wall lie flat on each other along {len(at)} of its edges"
    return True


def _record(ws: Path, stage: str, rec: dict) -> None:
    (ws / f"bodyfit_{stage}.json").write_text(json.dumps(rec, indent=1, default=float))


#: the threads gmsh meshes on: the runner passes its cores (the third argument), else this process's own
THREADS = [0]
#: LAD-cfd-23: the volume stages close on the hex core's join (argument "hexcore") instead of the far-field box
HEXCORE = [False]


#: LAD-cfd-tmp28 amended (Areen, 21 Dec: a run's speed over the same mesh twice): the volume fill runs on the job's
#: cores. The mesh differs by a few cells from run to run and is as good: the first assembly's band, 1 / 8 threads on an
#: idle machine: 22.5 / 8.2 s, 305,550 / 305,114 tetrahedra, faces past 70 degrees 2,546 / 2,552, the worst the same.
#: One thread to a core, not to a vCPU (two of those share a core): the jet engine b002_010's band of 4.7 M, on 8 cores of
#: 16 vCPUs, 1 / 8 / 16 threads: 114 / 64 / 88 s.
#: One thread where MESH_GMSH_THREADS says so, and for a fill too small to gain (determinism.fill_threads).
RULE_FILL_THREADS = "LAD-cfd-tmp28"


def _volume_threads(spec: dict | None = None) -> int:
    """The volume stages' gmsh threads (HXT, the band, the optimisers): determinism.fill_threads for `spec`'s estimated
    cells."""
    from meshpipeline.engines import determinism as det
    n = det.fill_threads(int((spec or {}).get("estimated_cells") or 0) or None)
    from meshpipeline.engines.mesher_cores import cores
    return n if det._GMSH_THREADS else min(n, cores("hexcore_fill", det.job_cpus()))


def _wall_threads() -> int:
    """The wall's stage stays on determinism.GMSH_THREADS (one): with gmsh's loops on every core one part's wall re-mesh
    failed in one run and meshed in the next, the wall before it the same to the node (147264, feat/cfd-bodyfit-internal
    2172179f0), and the wall is a small share of a run's time."""
    from meshpipeline.engines import determinism as det
    return int(det.GMSH_THREADS)


def _start(gmsh, threads: int | None = None) -> None:
    """gmsh started for a stage: on `threads` (None: _volume_threads), its curves and surfaces always on one thread
    (the walls, the box's faces), quiet but for its terminal, from the fixed seed."""
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 1)
    gmsh.option.setNumber("General.Verbosity", 3)
    gmsh.option.setNumber("General.NumThreads", _volume_threads() if threads is None else int(threads))
    gmsh.option.setNumber("Mesh.MaxNumThreads1D", 1)
    gmsh.option.setNumber("Mesh.MaxNumThreads2D", 1)
    from meshpipeline.engines import determinism as det
    gmsh.option.setNumber("Mesh.RandomSeed", int(det.GMSH_RANDOM_SEED))
    # (the wall's edges placed in seconds: the same nodes, engineer/gmsh_sizes.set_background)
    from meshpipeline.engineer.gmsh_sizes import CURVE_PRECISION
    gmsh.option.setNumber("Mesh.LcIntegrationPrecision", CURVE_PRECISION)


#: LAD-cfd-tmp6, THE JOIN KEEPS THE PART: the CAD kernel's join of a file's solids into one body is kept only when the
#: body it gives spans the solids' own box (to FUSE_BOX_SHARE of the part's size) and holds at least the largest
#: solid's volume (FUSE_KEEP_SHARE of it); with none kept the wall stage stops there, and what is left of the part is
#: never meshed. Lab, a 30-solid hull with 368 defective faces: the join kept one 6 mm screw head (63 mm3 of the hull's
#: 1.14e6, 18 of its 1,301 faces) and the wall stage stopped on that screw's faces ("the 1D mesh seems not to be
#: forming a closed loop")
RULE_JOIN = "LAD-cfd-tmp6"
FUSE_BOX_SHARE = 1e-3
FUSE_KEEP_SHARE = 0.999
#: the wrap's reasons the surface stage gives (wrapped_run.reason_of; cad/alpha_wrap/words.why_wrapped)
WRAP_JOIN = "join"
WRAP_FACES = "faces"
#: the sentence naming the faces that could not be meshed as drawn, kept for the wrap stage's words
FACES_WHY_FILE = "bodyfit_faces_why.json"


def _on_solid(gmsh, v: int) -> np.ndarray:
    """Points that lie on a solid's own curves and faces."""
    g = gmsh.model
    faces = [abs(s) for _d, s in g.getBoundary([(3, int(v))], combined=False, oriented=False)]
    curves = {abs(c) for _d, c in g.getBoundary([(2, s) for s in faces], combined=False, oriented=False)}
    out = []
    for c in curves:
        try:
            lo, hi = (b[0] for b in g.getParametrizationBounds(1, c))
            out.append(np.asarray(g.getValue(1, c, np.linspace(lo, hi, 9).tolist()), float).reshape(-1, 3))
        except Exception:  # noqa: BLE001, S112 - a curve gmsh cannot read says nothing
            continue
    out += [WS._face_points(gmsh, s, 2) for s in faces]
    P = np.vstack(out) if out else np.zeros((0, 3))
    return P[np.isfinite(P).all(axis=1)]


def solids_extent(gmsh, vols: list[int]) -> dict:
    """The solids' box (lo, hi), points on them, their largest and summed volumes and their faces (the model
    synchronized). The kernel's box is the solid's own widened by the file's tolerance: it holds the solid, no more."""
    occ = gmsh.model.occ
    bbs = np.array([gmsh.model.getBoundingBox(3, int(v)) for v in vols], float).reshape(-1, 6)
    mass = [float(occ.getMass(3, int(v))) for v in vols]
    return {"lo": bbs[:, :3].min(axis=0).tolist() if len(bbs) else [0.0] * 3,
            "hi": bbs[:, 3:].max(axis=0).tolist() if len(bbs) else [0.0] * 3,
            "largest": max(mass) if mass else 0.0, "volume": float(sum(mass)), "solids": len(vols),
            "points": np.vstack([_on_solid(gmsh, v) for v in vols] or [np.zeros((0, 3))]),
            "faces": len(gmsh.model.getEntities(2))}


def _out_of(P: np.ndarray, lo: list[float], hi: list[float]) -> float:
    """How far the points reach outside the box (lo, hi); 0 when none does."""
    P = np.asarray(P, float)
    if not len(P):
        return 0.0
    return max(0.0, float((np.asarray(lo, float) - P).max()), float((P - np.asarray(hi, float)).max()))


def solids_outside(gmsh, lo: list[float], hi: list[float], tol: float) -> list[dict]:
    """The model's solids that reach outside the box (lo, hi) by more than `tol`: each one's middle, the points on it
    that say which faces are its own, and how far out it reaches, the farthest first."""
    out = []
    for _d, v in gmsh.model.getEntities(3):
        P = _on_solid(gmsh, v)
        off = _out_of(P, lo, hi)
        if off <= tol:
            continue
        on = [WS._face_points(gmsh, abs(s))[0].round(4).tolist()
              for _k, s in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)]
        out.append({"at_mm": list(np.round(gmsh.model.occ.getCenterOfMass(3, v), 3)), "on_mm": on,
                    "across_mm": round(float(np.linalg.norm(np.ptp(P, axis=0))), 3), "reaches_out_mm": round(off, 4)})
    return sorted(out, key=lambda r: -r["reaches_out_mm"])


def join_lost(ref: dict, got: dict) -> str:
    """'' when the joined body `got` keeps the part `ref` (both solids_extent), else what it lost, in plain words."""
    lo, hi = np.asarray(ref["lo"], float), np.asarray(ref["hi"], float)
    span = float((hi - lo).max()) or 1.0
    if len(ref.get("points", ())) and len(got.get("points", ())):
        # (each one's own points against the other's box: a box widened by the file's tolerance loses nothing by it)
        off = max(_out_of(ref["points"], got["lo"], got["hi"]), _out_of(got["points"], lo, hi))
    else:
        off = max(float(np.abs(np.asarray(got["lo"], float) - lo).max()),
                  float(np.abs(np.asarray(got["hi"], float) - hi).max()))
    if off > FUSE_BOX_SHARE * span:
        return (f"the joined body no longer spans the part (its box is off by {off:.3g} mm on a part "
                f"{span:.4g} mm across)")
    if float(got["volume"]) < FUSE_KEEP_SHARE * float(ref["largest"]):
        return (f"the joined body holds {float(got['volume']):.4g} mm3, less than the part's largest solid alone "
                f"({float(ref['largest']):.4g} mm3)")
    return ""


def _import_cad(gmsh, ws: Path, cad: dict) -> None:
    from meshpipeline.cad.iges_read import gmsh_import_path
    from meshpipeline.engineer.gmsh_facts import close_faces

    def once() -> None:
        gmsh.option.setNumber("Geometry.OCCScaling", float(cad["to_metres"]) * MM)
        try:
            with gmsh_import_path(ws / cad["file"]) as imported:
                gmsh.model.occ.importShapes(str(imported))
        finally:
            gmsh.option.setNumber("Geometry.OCCScaling", 1.0)
        gmsh.model.occ.synchronize()
    once()
    # A FILE OF FACES THAT CLOSE (17 Dec, MESH-1 as the FEA run reads it): most IGES writers write trimmed faces with
    # no solid, and the hex core called such a wing "not closed" and went to the wrap; its faces are sewn into the
    # solid they bound first (engineer/gmsh_facts.close_faces); faces that do not close stay as drawn
    made = close_faces(gmsh, once, str(cad.get("file") or ""))
    if made:
        print(f"[surface] the file holds faces only: {made} solid(s) made from the faces that close", flush=True)
    prepare_read(gmsh)


#: WALL-tmp43, THE WALL IS READ THE WAY THE FEA LOAD READS IT (meshhunt, 21 Dec): edges shorter than their own vertex
#: tolerance (a CAD writer's split a few microns from a seam) hang gmsh's surface mesher on their face - ASM9's tube,
#: 23 such edges: the wall stage sat in MeshAdapt on one cylinder for 25+ minutes with no word, under a silence window
#: of 12,120 s; with them dropped the wall meshed in about a minute. The drop is engineer/gmsh_prep's (the FEA load's
#: preparation, fix/sim1-overlap-builds): measured per part, kept only when the solid stays valid with its volume,
#: never fatal
RULE_READ_PREP = "WALL-tmp43"
#: what the read's preparation did to the file this process read (surface() puts it in its record)
READ_PREP: dict = {}


def prepare_read(gmsh) -> dict | None:
    """WALL-tmp43 on the model just read: engineer/gmsh_prep's drop of degenerate edges.
    Returns what it did (None: nothing). Never raises."""
    from meshpipeline.engineer import gmsh_prep as PREP
    try:
        done = PREP.prepare_solids(gmsh, skins=False)
    except Exception as exc:  # noqa: BLE001 - the wall is read as before
        print(f"[surface] the read's preparation stopped: {str(exc)[:160]}", flush=True)
        return None
    if done:
        READ_PREP.clear()
        READ_PREP.update({"rule": RULE_READ_PREP, **done})
        print(f"[surface] edges shorter than their own tolerance dropped: {done}", flush=True)
    return done or None


def read_prep_words(rec: dict | None) -> str:
    """WALL-tmp43's sentence ('' when nothing was dropped)."""
    rp = (rec or {}).get("read_prep") if isinstance(rec, dict) else None
    if not isinstance(rp, dict) or not rp.get("edges"):
        return ""
    n, k = int(rp["edges"]), int(rp.get("parts") or 1)
    return (f"{n} edge{'s' if n != 1 else ''} shorter than {'their' if n != 1 else 'its'} own CAD tolerance on {k} "
            f"part{'s' if k != 1 else ''} {'were' if n != 1 else 'was'} merged into {'their' if n != 1 else 'its'} "
            "neighbours before the wall was meshed: an edge that short hangs the surface mesher.")


#: WALL-tmp40, A SKIN MISLEADS THE JOIN, SO SKINS GO FIRST (meshhunt, 21 Dec): a solid with a zero-thickness skin (a face
#: lying on another face of the same solid, the other side out: a pocket cut exactly to a wall, its floor left on that
#: wall; cad/zero_skins) is valid to the CAD kernel, but the kernel's join then reads its neighbours as inside it. ASM9, a
#: 9-solid bolted tube: every join "kept" one body 1.58 mm short of the part's box, 76,550 of 90,384 mm3 (the tube
#: swallowed a boss and a bolt whole). So the solids' skins are left out before they are joined (zero_skins.open_skins:
#: kept only when the opened solid is closed, valid and of the same volume - a skin holds none). A file with no skin is
#: joined as it was read
RULE_JOIN_SKINS = "WALL-tmp40"


def join_skins_words(rec: dict | None) -> str:
    """WALL-tmp40's sentence ('' when no skin was left out of a kept join)."""
    sk = (rec or {}).get("skins") if isinstance(rec, dict) else None
    if not isinstance(sk, dict) or not sk.get("kept") or not sk.get("faces"):
        return ""
    n, s = int(sk["faces"]), int(sk.get("solids") or 1)
    return (f"{n} zero-thickness skin{'s' if n != 1 else ''} (a face lying on another face of the same solid, with "
            f"no material between) on {s} solid{'s' if s != 1 else ''} {'were' if n != 1 else 'was'} left out "
            "before the part's solids were joined: a skin holds no volume, and the CAD kernel can read the part next to it "
            "as inside it.")


def open_model_skins(gmsh) -> tuple[int, int]:
    """WALL-tmp40: every solid of the model (synchronized, mm) with its zero-thickness skins left out, the model read
    again from the opened solids; (skins left out, solids opened). (0, 0) and the model untouched when no solid has a
    skin that opens soundly. Never raises."""
    import tempfile

    try:
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

        from meshpipeline.cad import zero_skins as ZS
    except ImportError:
        return 0, 0
    try:
        with tempfile.TemporaryDirectory(prefix="bodyfit_skins_") as d:
            src, dst = Path(d) / "read.brep", Path(d) / "opened.brep"
            gmsh.write(str(src))
            shape = TopoDS_Shape()
            if not BRepTools.Read_s(shape, str(src), BRep_Builder()):
                return 0, 0
            comp = TopoDS_Compound()
            b = BRep_Builder()
            b.MakeCompound(comp)
            skins = opened = solids = 0
            ex = TopExp_Explorer(shape, TopAbs_SOLID)
            while ex.More():
                o = ZS.open_skins(TopoDS.Solid_s(ex.Current()))
                b.Add(comp, o.solid)
                skins += len(o.skins)
                opened += bool(o.skins)
                solids += 1
                ex.Next()
            if not skins or solids != len(gmsh.model.getEntities(3)):
                return 0, 0
            BRepTools.Write_s(comp, str(dst))
            gmsh.clear()
            gmsh.model.add("surf")
            gmsh.model.occ.importShapes(str(dst))      # a BREP is read as written: millimetres, no unit
            gmsh.model.occ.synchronize()
        return skins, opened
    except Exception as exc:  # noqa: BLE001 - the join goes on as before
        print(f"[surface] skins not opened: {str(exc)[:160]}", flush=True)
        return 0, 0


def join_solids(gmsh, rec: dict) -> bool:
    """LAD-cfd-tmp6: the file's solids, their zero-thickness skins left out (WALL-tmp40), joined into one body, once. True
    when it keeps the part (join_lost); else False, the record saying what was lost and where."""
    import tempfile

    occ = gmsh.model.occ
    vols = [v for _, v in gmsh.model.getEntities(3)]
    ref = solids_extent(gmsh, vols)
    span = float(np.max(np.subtract(ref["hi"], ref["lo"]))) or 1.0
    out: dict = {"rule": RULE_JOIN, "solids": len(vols), "volume_mm3": round(ref["volume"], 6),
                 "largest_mm3": round(ref["largest"], 6)}
    rec["join"] = out
    skins, opened = open_model_skins(gmsh)
    if skins:
        out["skins"] = {"rule": RULE_JOIN_SKINS, "faces": skins, "solids": opened}
        print(f"[surface] {skins} zero-thickness skin(s) on {opened} solid(s) left out before the join", flush=True)
    with tempfile.TemporaryDirectory(prefix="bodyfit_join_") as d:
        read = Path(d) / "read.brep"
        gmsh.write(str(read))
        t = time.monotonic()
        print(f"[surface] joining {len(vols)} solids into one body", flush=True)
        vols = [v for _, v in gmsh.model.getEntities(3)]
        got: dict = {}
        try:
            occ.fuse([(3, vols[0])], [(3, v) for v in vols[1:]])
            occ.removeAllDuplicates()
            occ.synchronize()
            got = solids_extent(gmsh, [v for _, v in gmsh.model.getEntities(3)])
            lost = join_lost(ref, got)
        except Exception as exc:  # noqa: BLE001 - a join the kernel refuses is a join not kept
            got, lost = {}, f"the join stopped ({str(exc)[:120]})"
        out["joined"] = {"solids": got.get("solids"), "faces": got.get("faces"),
                         "volume_mm3": round(float(got.get("volume") or 0.0), 6), "seconds": round(time.monotonic() - t, 1)}
        out["kept"] = not lost
        if not lost:
            if skins:
                out["skins"]["kept"] = True
                out["words"] = join_skins_words(out)
            return True
        out["why"] = lost
        if got:
            # WHERE: the solids the joined body does not reach, on the file's own solids
            gmsh.clear()
            gmsh.model.add("surf")
            occ.importShapes(str(read))
            occ.synchronize()
            out["lost_places"] = solids_outside(gmsh, got["lo"], got["hi"], FUSE_BOX_SHARE * span)
    return False


def brep_shared_curves(gmsh) -> list[int]:
    """LAD-cfd-tmp6: the CAD curves bordered by more than two faces (pieces of the body touching along a line or a
    face, left as separate solids by the join). Every wall meshed on them has triangle edges shared by more than two
    triangles, so the wall is no tetrahedral mesh's boundary whatever its sizes: the file is wrapped before the wall is
    meshed (a 17-piece vehicle, 301 such triangle edges, meshed three times in 38 minutes first)."""
    out = []
    for _d, c in gmsh.model.getEntities(1):
        up = {abs(int(s)) for s in gmsh.model.getAdjacencies(1, c)[0]}
        if len(up) > 2:
            out.append(int(c))
    return out


def unmeshed_faces(gmsh) -> list[int]:
    """The surfaces of the model with no triangle (a face gmsh's 2D mesh stopped on); a face meshed as one with
    another (a compound) holds none of its own and is not bare."""
    from meshpipeline.engines.bodyfit.mark_sizing import BEFORE, JOINED
    return [int(s) for _, s in gmsh.model.getEntities(2)
            if int(s) not in JOINED and not (JOINED and int(s) not in BEFORE)
            and not len(gmsh.model.mesh.getElementsByType(2, s)[0])]


#: WALL-tmp27, ONE BAD FACE NEVER COSTS THE OTHERS: the wall's 2D mesh goes on past a face it cannot mesh (gmsh's stop on
#: the first such face left every face bare - b001_049: 102 bare faces, of which 10 really failed), and bare faces that
#: make up pieces of their own (no curve shared with a meshed face) smaller than SPECK_SHARE of the wall cell across are
#: left out of the wall: specks that hold no cell (049: four pairs of faces 0.01-0.4 mm across, the wall cell 9.2 mm). A
#: bare face joined to the meshed wall stops the wall there, the rest of it kept
RULE_FACE_MEND = "WALL-tmp27"
SPECK_SHARE = 0.25


def _face_curves(gmsh, s: int) -> set[int]:
    return {abs(int(t)) for _d, t in gmsh.model.getBoundary([(2, s)], combined=False, oriented=False)}


def _face_pieces(gmsh, faces: list[int]) -> list[tuple[list[int], bool]]:
    """The faces grouped into pieces joined by shared curves, each with whether it shares a curve with a face not in
    `faces` (sorted, deterministic)."""
    inside = set(faces)
    seen: set[int] = set()
    out = []
    for s0 in sorted(faces):
        if s0 in seen:
            continue
        piece, stack, touches = [], [s0], False
        seen.add(s0)
        while stack:
            s = stack.pop()
            piece.append(s)
            for c in _face_curves(gmsh, s):
                for f in (abs(int(x)) for x in gmsh.model.getAdjacencies(1, c)[0]):
                    if f not in inside:
                        touches = True
                    elif f not in seen:
                        seen.add(f)
                        stack.append(f)
        out.append((sorted(piece), touches))
    return out


def bare_specks(gmsh, bare: list[int], size_mm: float) -> tuple[list[int], list[int], list[float]]:
    """(faces left out, faces kept bare, each left-out piece's size in mm) of the bare faces `bare`: the pieces made of
    bare faces only (none shares a curve with a meshed face) whose box is under `size_mm` across (WALL-tmp27)."""
    out: list[int] = []
    kept: list[int] = []
    sizes: list[float] = []
    for piece, touches in _face_pieces(gmsh, bare):
        bb = np.array([gmsh.model.getBoundingBox(2, s) for s in piece], float).reshape(-1, 6)
        across = float(np.linalg.norm(bb[:, 3:].max(axis=0) - bb[:, :3].min(axis=0)))
        if not touches and across < size_mm:
            out += piece
            sizes.append(across)
        else:
            kept += piece
    return sorted(out), sorted(kept), sizes


def specks_words(rec: dict | None) -> str:
    """WALL-tmp27's sentence ('' when no speck was left out)."""
    sp = ((rec or {}).get("bare_faces") or {}).get("specks") if isinstance(rec, dict) else None
    if not isinstance(sp, dict) or not sp.get("faces"):
        return ""
    n = int(sp.get("pieces") or 0)
    what = "tiny loose piece" if n == 1 else "tiny loose pieces"
    return (f"{n} {what} of the drawing, at most {float(sp['largest_mm']):.2g} mm across, could not be meshed and "
            "were left out of the wall: each is far smaller than a wall cell.")


def _mesh_whole_wall(gmsh, spec: dict, rec: dict, wall: list[int] | None = None) -> bool:
    """The wall's 2D mesh (_mesh_wall; `wall`, None = every surface), going on past a face gmsh cannot mesh as drawn (its curves' cells do not close
    a loop, a face with no room, a periodic face it cannot open), the specks of bare faces left out (WALL-tmp27). True
    when every face kept has its triangles, False with the record saying which faces stayed bare and where. Any other
    stop is raised as before."""
    abort, first = gmsh.option.getNumber("General.AbortOnError"), ""
    gmsh.option.setNumber("General.AbortOnError", 0)
    try:
        _mesh_wall(gmsh, spec, rec, wall)
    except Exception as exc:  # noqa: BLE001 - judged by what is left bare
        if not unmeshed_faces(gmsh):
            raise
        first = str(exc)[:160]
    finally:
        gmsh.option.setNumber("General.AbortOnError", abort)
    bare = unmeshed_faces(gmsh)
    if not bare:
        return True
    specks, kept, sizes = bare_specks(gmsh, bare, SPECK_SHARE * float(spec["wall_m"]) * MM)
    out: dict = {"rule": RULE_JOIN, "speck_rule": RULE_FACE_MEND, "faces": bare, "count": len(bare),
                 "why": first or "the 2D mesh left them bare", "left": len(kept),
                 "at_mm": [[round(x, 3) for x in gmsh.model.getBoundingBox(2, s)] for s in kept or bare]}
    rec["bare_faces"] = out
    if specks:
        out["specks"] = {"rule": RULE_FACE_MEND, "faces": specks, "count": len(specks), "pieces": len(sizes),
                         "largest_mm": round(max(sizes), 4)}
        out["words"] = specks_words(rec)
    if not kept:
        return True
    out["kept_bare"] = kept
    rec["why"] = kept_bare_words(gmsh, kept)
    return False


def kept_bare_words(gmsh, kept: list[int]) -> str:
    """The faces that could not be meshed, said with their count, size and where: the user can find them in the
    drawing."""
    boxes = [gmsh.model.getBoundingBox(2, s) for s in kept]
    spans = [float(np.linalg.norm(np.subtract(b[3:], b[:3]))) for b in boxes]
    where = []
    for b in boxes[:3]:
        c = [0.5 * (b[i] + b[i + 3]) for i in range(3)]
        where.append(f"({c[0]:.0f}, {c[1]:.0f}, {c[2]:.0f}) mm")
    n = len(kept)
    size = f"{spans[0]:.3g} mm across" if n == 1 else f"{min(spans):.3g} to {max(spans):.3g} mm across"
    at = " and ".join(where) + (f" and {n - 3} more" if n > 3 else "")
    return f"{n} {'face' if n == 1 else 'faces'} of the drawing ({size}, centred at {at}) could not be meshed as drawn"


def _mark_sizes(gmsh, spec: dict, per: dict, h: float, rec: dict, rows: list[dict], floor: float) -> tuple[list[dict], list[dict]]:
    """The sizes asked by name put on the wall (mark_sizing.apply), and the sharp curves left to the wall's own rule."""
    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    points = spec.get("curvature_points")
    own = MKS.Own(h_mm=h, rows=rows, points=24 if points is None else int(points), floor=floor, scale=float(spec.get("edge_scale") or 1.0))
    marked = MKS.apply(gmsh, spec, per, own, rec)
    return marked, own.rows


def surface(ws: Path, spec: dict, cad: dict, rec: dict) -> int:
    import gmsh

    (ws / FACES_WHY_FILE).unlink(missing_ok=True)       # only this run's faces are ever named
    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    MKS.ACTIVE[0] = None                                # (nor another wall's named sizes, made in this process before)
    # the wall's stage on one thread (_wall_threads)
    _start(gmsh, _wall_threads())
    try:
        gmsh.model.add("surf")
        resumed = bool(spec.get(WS.RESUMED)) and (ws / WS.JOINED).exists()
        if resumed:
            # the body the build before had joined, read as it was: its surface is put back, the spot alone changes
            gmsh.model.occ.importShapes(str(ws / WS.JOINED))
            gmsh.model.occ.synchronize()
        else:
            _import_cad(gmsh, ws, cad)
        if READ_PREP:
            rec["read_prep"] = dict(READ_PREP)
        vols = gmsh.model.getEntities(3)
        loose = [s for _, s in gmsh.model.getEntities(2) if not len(gmsh.model.getAdjacencies(2, s)[0])]
        rec.update(volumes=len(vols), loose_faces=len(loose))
        if not vols or loose:
            rec.update(closed=False, open_edges=0, why="no closed solid" if not vols else "loose faces")
            places, n = WS.file_places(ws)
            rec["spot"] = WS.spot("not_closed", f"the CAD is not one closed solid: {n:,} open rim(s) or hole(s) in "
                                  f"it, {len(loose):,} loose face(s)", places, open_rims=n)
            return NOT_CLOSED
        if len(vols) > 1 and not resumed and not join_solids(gmsh, rec):
            # LAD-cfd-tmp6: no join kept the part
            rec.update(closed=False, open_edges=0, wrap_reason=WRAP_JOIN,
                       why=f"the part's {len(vols)} solids could not be joined into one body as drawn "
                           f"({rec['join'].get('why')})")
            lost = rec["join"].get("lost_places") or []
            rec["spot"] = WS.spot("join", str(rec["why"]), lost, solids=len(vols), solids_lost=len(lost))
            return NOT_CLOSED
        shared = brep_shared_curves(gmsh)
        if shared and not spec.get("ground"):
            # LAD-cfd-tmp6: pieces touching along a line - no wall on them can be filled; wrapped before any meshing
            rec.update(closed=True, open_edges=0, brep_shared_curves=len(shared), non_manifold_edges=len(shared),
                       why=_shared_edges_words(len(shared), of="part"))
            rec["spot"] = WS.spot("touching", str(rec["why"]), WS.of_curves(gmsh, shared), lines=len(shared))
            return FOLDED
        if spec.get("ground"):
            return _surface_grounded(gmsh, ws, spec, rec)
        if not resumed:
            WS.keep(gmsh, ws, mesh=False)       # (a step that dies leaves its body: the next build starts from it)
        h, hmin = spec["wall_m"] * MM, spec["min_m"] * MM
        # PLAN-cfd-901: the curved faces' cells stop at a sixteenth of the wall cell, as the sharp edges' do
        from meshpipeline.engines.bodyfit import edge_sizing as ES
        hmin = ES.curve_floor(h, hmin, float(spec.get("edge_scale") or 1.0))   # ENG-tmp2: an edge ask lowers it
        rec["curve_floor_mm"] = round(hmin, 6)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", int(spec.get("curvature_points", 24)))
        gmsh.option.setNumber("Mesh.MeshSizeMax", h)
        gmsh.option.setNumber("Mesh.MeshSizeMin", hmin)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.option.setNumber("Mesh.Algorithm", 6)
        # repeatable: the curves meshed on one thread. In parallel the same part gave a different wall from run to
        # run (rotor 00008237: 46,988 / 46,982 / 46,988 triangles, three different files); with the curves on one
        # thread three runs gave the same file, the surfaces still meshed in parallel (lab, 30 Nov)
        gmsh.option.setNumber("Mesh.MaxNumThreads1D", 1)
        # ...and the surfaces too: meshed twice in one process on 2 threads, the same plate gave 580,932 and 580,928
        # triangles (the wall refit's undo test, 30 Nov) - a wall re-mesh must give the same wall for the same input
        gmsh.option.setNumber("Mesh.MaxNumThreads2D", 1)
        gmsh.option.setNumber("Mesh.MinimumCirclePoints", 12)
        gmsh.option.setNumber("Mesh.MinimumCurvePoints", 3)
        # PLAN-cfd-10: finer at the body's sharp edges (trailing edges, tips, corners), growing back to the wall cell
        from meshpipeline.engines.bodyfit import edge_sizing as ES
        edge_rows = ES.switched(ES.sharp_curves(gmsh, None), spec)
        from meshpipeline.engines.bodyfit import plan as P
        rate = float(spec.get("growth_rate") or P.GROWTH_RATE)
        rows = edge_rows
        from meshpipeline.engines.bodyfit import bend_sizing as BNS
        from meshpipeline.engines.bodyfit import mark_sizing as MKS
        marked = None
        joined = None
        size_min = MKS.finest_mm(spec, hmin)
        kept_on = resumed and (ws / WS.KEPT).exists()
        bare_left: list[int] = []
        bends = _bends(gmsh, spec, rec, h=h, floor=hmin)      # (on a kept wall too: a face meshed again there follows its bend)
        if kept_on:
            if not WS.restore(gmsh, ws):
                raise RuntimeError("the surface kept from the build before does not fit the body read now")
            rec["resumed"] = True
            if spec.get(MKS.PLAN_KEY):          # (what was sized by name stays so where a fix meshes it again)
                marked, rows = _mark_sizes(gmsh, spec, _faces_triangles(gmsh), h, rec, rows, hmin)
        while True:
            e_ids, rec["edges"] = ES.edge_fields(gmsh, rows, h=h, floor=hmin, rate=rate,
                                                 scale=float(spec.get("edge_scale") or 1.0))
            gmsh.option.setNumber("Mesh.MeshSizeMin", size_min)
            gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
            # PLAN-cfd-10: the edge cells stay at the edges - gmsh's spreading of curve sizes across each face is
            # off (a car panel bordered by sharp edges took the edge cell all over it: 0.96 -> 0.26 mm, 4x the
            # cells), and the short curves keep the size that spreading gave them by fields of their own
            s_ids, s_rec = ES.short_fields(gmsh, ES.short_curve_rows(gmsh, h=h, floor=hmin), h=h, rate=rate)
            rec["edges"].update(s_rec)
            e_ids += s_ids
            gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
            # PLAN-cfd-901: every face's cells grow from its curves' cells at the edge rate, never a jump
            e_ids.append(ES.grade_field(gmsh, h=h, floor=hmin))
            e_ids += region_fields(gmsh.model.mesh.field, spec, h)
            e_ids += BNS.field(gmsh, bends)
            if not kept_on:
                e_ids += WS.before(gmsh, spec.get(WS.FIXES) or [], rec, growth=rate)
            ES.set_background(gmsh, e_ids)
            if kept_on:
                break
            if not _mesh_whole_wall(gmsh, spec, rec):
                # LAD-cfd-tmp6: faces the wall mesh cannot cover as drawn - the file is wrapped, the record says which
                rec.update(closed=False, open_edges=0, wrap_reason=WRAP_FACES)
                try:
                    # the wrap's sentence names those faces (count, size, where)
                    (ws / FACES_WHY_FILE).write_text(json.dumps({"words": str(rec.get("why") or "")}))
                except OSError:
                    pass
                bare_left = _still_bare(gmsh, spec)
                break
            rec["edges"].update(ES.edge_cells_on(gmsh, rows))
            per = _faces_triangles(gmsh)
            if spec.get(MKS.PLAN_KEY) and joined is None:
                # the engineer's faces meshed as one: set as gmsh compounds on this wall, and the wall again
                joined = MKS.compound(gmsh, spec, per, h, rec)
                if joined:
                    print("[surface] faces set to mesh as one: meshing the wall again", flush=True)
                    ES.clear_fields(gmsh)
                    continue
            if spec.get(MKS.PLAN_KEY) and marked is None:
                # VER-mark7: the picked faces found on this wall, and the wall meshed again with their sizes
                marked, rows = _mark_sizes(gmsh, spec, per, h, rec, rows, hmin)
                if marked:
                    print("[surface] the marked faces sized as asked: meshing the wall again", flush=True)
                    ES.clear_fields(gmsh)
                    continue
            break
        if not rec.get("resumed"):
            WS.after(gmsh, spec.get(WS.FIXES), rec)
        fixes = [{**f, "growth": rate} for f in spec.get(WS.FIXES) or []]
        if rec.get("resumed"):
            _fix_faces(gmsh, fixes, rec)        # (the build before stopped here: its last fix first, then the checks)
            bare_left = _still_bare(gmsh, spec)
        while True:
            rc = _checked_wall(gmsh, ws, spec, rec, marked, bare_left)
            if rc == 0:                             # (a stop after the wall can go back to it: runner drops it once the mesh stands)
                WS.keep(gmsh, ws)
                return rc
            if fixes:
                rec["stopped_first"] = str(rec.get("why") or "")
                _fix_faces(gmsh, fixes, rec)
                bare_left = _still_bare(gmsh, spec)
                continue
            rec["spot"] = _wall_stop(gmsh, rec, bare_left)
            rec["spot"]["surface_kept"] = WS.keep(gmsh, ws)
            if rec.get("fixes"):
                rec["spot"]["after_your_fix"] = [f.get("note") for f in rec["fixes"]]
            return rc
    finally:
        gmsh.finalize()


def _still_bare(gmsh, spec: dict) -> list[int]:
    """The faces with no triangles, less the specks the wall step leaves out (bare_specks)."""
    return bare_specks(gmsh, unmeshed_faces(gmsh), SPECK_SHARE * float(spec["wall_m"]) * MM)[1]


def _faces_triangles(gmsh) -> dict[int, np.ndarray]:
    per = {}
    for _, s in gmsh.model.getEntities(2):
        et, _t, en = gmsh.model.mesh.getElements(2, s)
        tt = [en[i].reshape(-1, 3) for i, t in enumerate(et) if t == 2]
        per[s] = np.vstack(tt).astype(np.int64) if tt else np.zeros((0, 3), np.int64)
    return per


def _fix_faces(gmsh, fixes: list[dict], rec: dict) -> None:
    """The next of Opus's face fixes on the surface as it stands (wall_spot.apply); each is used once."""
    from meshpipeline.engineer.surface_cross import again
    if fixes:
        f = fixes.pop(0)
        print(f"[surface] meshing again the faces Opus named ({', '.join(map(str, f.get('faces') or []))})", flush=True)
        fields = gmsh.model.mesh.field.list()
        abort, before = gmsh.option.getNumber("General.AbortOnError"), WS.arrays(gmsh)
        # (a face that cannot be meshed again stays bare and is said, the rest go on)
        gmsh.option.setNumber("General.AbortOnError", 0)
        said = gmsh.option.getNumber("General.Verbosity")
        gmsh.option.setNumber("General.Verbosity", max(said, SURFACE_VERBOSITY))     # (each face it is on, a line)
        try:
            WS.apply(gmsh, {**f, "base_field": max((int(x) for x in fields), default=0) or None}, rec, again=again)
        except Exception as exc:  # noqa: BLE001 - the wall as it was before this fix, and what gmsh said
            print(f"[surface] the fix stopped: {exc}", flush=True)
            rec["fixes"][-1].update(done=False, note=f"gmsh stopped on it: {str(exc)[:300]}; the wall is as it was")
            gmsh.model.mesh.clear()
            WS.put(gmsh, before)
        finally:
            gmsh.option.setNumber("General.Verbosity", said)
            gmsh.option.setNumber("General.AbortOnError", abort)


def _wall_stop(gmsh, rec: dict, bare: list[int], wall: list[int] | None = None) -> dict:
    """Where the wall (the faces `wall`, None = every surface) failed, and how, for Opus (wall_spot)."""
    why = str(rec.get("why") or "")
    if bare:
        n = len(bare)
        return WS.spot("faces", f"{n} face(s) could not be meshed as drawn: gmsh made no triangles on them",
                       WS.of_faces(gmsh, bare), count=n)
    if rec.get("open_edges"):
        edges = int(rec["open_edges"])
        short, rims = WS.open_at(gmsh)
        if short:
            return WS.spot("open_edges", f"{len(short)} face(s) were meshed only in part, so the wall is open along "
                           f"{edges:,} of their edges", WS.of_faces(gmsh, short), open_edges=edges, count=len(short))
        X, T = _wall_mesh(gmsh, wall)
        places, n = WS.open_places(X, T)
        out = WS.spot("open_edges", f"the wall's mesh is open at {n:,} place(s)", places, open_edges=edges)
        if 2 * rims > edges:
            out.update(why=f"the body itself is open at {n:,} place(s): no face of the CAD is there to mesh")
        return out
    if rec.get("crossing_triangles"):
        return WS.spot("crossing", why, WS.of_points(rec.get("crossing_at_mm") or []), triangles=int(rec["crossing_triangles"]))
    if rec.get("folded_edges"):
        return WS.spot("folded", why, WS.of_points(rec.get("folded_at_mm") or []), edges=int(rec["folded_edges"]))
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    _n, curves = ES.shared_edge_curves(gmsh, _wall_mesh(gmsh, wall)[1])
    return WS.spot("folded", why, WS.of_curves(gmsh, sorted(int(c) for c in curves)),
                   edges=int(rec.get("non_manifold_edges") or 0))


def _bends(gmsh, spec: dict, rec: dict, *, h: float, floor: float, wall: set[int] | None = None) -> dict | None:
    """The bends inside the wall's faces (bend_sizing), told on the record."""
    from meshpipeline.engines.bodyfit import bend_sizing as BNS
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    got = BNS.read(gmsh, h=h, floor=floor, points=int(spec.get("curvature_points", 24)), rate=ES.EDGE_RATE, wall=wall)
    if got:
        rec["bends"] = BNS.told(got)
    return got


def _sizes_read(gmsh, spec: dict, rec: dict, per: dict, X: np.ndarray, marked, *, floor: float, case: Path | None = None) -> None:
    """Which rule set the wall's cells where, and each face's cells, on the record (size_rules)."""
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    from meshpipeline.engines.bodyfit import size_rules as SR
    points = spec.get("curvature_points")
    SR.record(gmsh, per, X, rec, h_mm=float(spec["wall_m"]) * MM, points=24 if points is None else int(points), floor=floor,
              rate=max(float((rec.get("edges") or {}).get("band_rate") or 0.0), ES.EDGE_RATE), marked=marked or None, case=case,
              held=MKS.ACTIVE[0])


def wall_fault(gmsh, rec: dict, wall: list[int] | None = None, turn: Callable[[np.ndarray], int] | None = None) -> int:
    """THE CHECK OF A WALL MESHED ON CAD FACES, outside a part and inside it: closed, no edge on three triangles, no fold,
    no crossing, read from the mesh of the faces `wall` (None = every surface). `turn` turns its triangles out of the body
    once it is known to be closed, and says how many faces it turned. 0, or the stage's exit code with what was found and
    where on the record; no wall that fails it is written."""
    T = _wall_mesh(gmsh, wall)[1]
    e = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    _u, counts = np.unique(e, axis=0, return_counts=True)
    rec.update(triangles=int(len(T)), open_edges=int((counts == 1).sum()),
               non_manifold_edges=int((counts > 2).sum()))
    if rec["open_edges"]:
        rec.update(closed=False, why="open edges")
        return NOT_CLOSED
    rec["closed"] = True
    if rec["non_manifold_edges"]:
        rec["why"] = _shared_edges_words(rec["non_manifold_edges"])
        return FOLDED
    if turn is not None:
        rec["faces_flipped"] = turn(T)
    print("[surface] checking the wall for folds and crossings", flush=True)
    return FOLDED if _folded(gmsh, rec, wall) or _crosses(gmsh, rec, wall) else 0


def _checked_wall(gmsh, ws: Path, spec: dict, rec: dict, marked, bare: list[int]) -> int:
    """The wall mesh in the model checked (wall_fault), mended and written; the stage's exit code."""
    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    for k in ("why", "wrap_reason", "folded_edges", "crossing_triangles"):
        rec.pop(k, None) if not bare else None
    if bare:
        rec.update(closed=False, open_edges=0, wrap_reason=WRAP_FACES, why=kept_bare_words(gmsh, bare))
        return NOT_CLOSED
    per = _faces_triangles(gmsh)
    ntag, ncoord, _ = gmsh.model.mesh.getNodes()
    X = np.zeros((int(ntag.max()) + 1, 3))
    X[ntag] = ncoord.reshape(-1, 3)
    if marked:
        rec["marks"] = MKS.built(marked, per, X, gmsh)
    if (rc := wall_fault(gmsh, rec, turn=lambda T: _orient(gmsh, X, T, per))) != 0:
        return rc
    _sizes_read(gmsh, spec, rec, per, X, marked, floor=gmsh.option.getNumber("Mesh.MeshSizeMin"), case=ws)
    _closed_cavities_left_out(gmsh, X, rec)
    Xw, Tw = _wall_mesh(gmsh, None)
    note_stage(ws, "wall_mend", "mending the wall")
    print("[surface] mending the wall", flush=True)
    Tc = _clean_wall(Xw, Tw, spec, rec)
    if Tc is not None:
        # the wall with its needles and caps mended (engines/bodyfit/wall_clean), single precision as gmsh writes
        _write_stl(ws / SURFACE_STL, Xw[Tc])
        return 0
    gmsh.option.setNumber("Mesh.StlOneSolidPerSurface", 0)
    gmsh.option.setNumber("Mesh.Binary", 1)
    for v in gmsh.model.getEntities(3):
        gmsh.model.removeEntities([v])
    gmsh.write(str(ws / SURFACE_STL))
    return 0


#: a body on the ground: the box's triangles (ground with the contact cut out of it, far field, inlet, outlet), written
#: by the surface stage beside the wall surface - millimetres, the points rounded as the wall's STL rounds them
BOX_FILE = "bodyfit_box.npz"
BOX_PATCHES = ("ground", "far", "inlet", "outlet")


def _box_face(bb_lo, bb_hi, lo, hi, tol) -> tuple[int, int] | None:
    """(axis, 0 = min side | 1 = max side) of the box plane a face lies in, or None (a face of the body)."""
    for d in range(3):
        for side, plane in ((0, lo[d]), (1, hi[d])):
            if abs(bb_lo[d] - plane) < tol and abs(bb_hi[d] - plane) < tol:
                return d, side
    return None


def box_patch(spec: dict, d: int, side: int) -> str:
    """The patch a box face is (one of BOX_PATCHES): the floor under a body on the ground, the faces the flow enters
    and leaves by when the intake split the far field into an inlet and an outlet, else the far field."""
    g = spec.get("ground") or {}
    if g and d == int(g["axis"]) and side == (0 if g["side"] == "min" else 1):
        return "ground"
    ax, sign = int(spec["flow_axis"]), int(spec.get("flow_sign") or 1)
    if spec.get("inlet_name") and spec.get("outlet_name") and d == ax:
        return "inlet" if side == (0 if sign > 0 else 1) else "outlet"
    return "far"


def _surface_grounded(gmsh, ws: Path, spec: dict, rec: dict) -> int:
    """LAD-cfd-20, THE BODY ON THE GROUND (the floor where the plan put it, engines/ground_contact's height): the fluid is the
    far-field box less the body, cut in the CAD kernel - what lies under the floor goes, and where the body meets the
    floor the floor has the contact cut out of it, its edge the wall's own. The wall, the floor and the box's other
    faces are meshed in one model, so the floor's nodes along the contact are the wall's. The wall (open along the
    contact) -> SURFACE_STL; the box -> BOX_FILE."""
    occ = gmsh.model.occ
    vols = [t for _, t in gmsh.model.getEntities(3)]
    lo = [v * MM for v in spec["domain_min"]]
    hi = [v * MM for v in spec["domain_max"]]
    span = max(h_ - l_ for l_, h_ in zip(lo, hi, strict=True))
    tol = 1e-6 * span
    # LAD-cfd-27: cut with a tolerance of a hundred millionth of the box, so a face of the body lying in the floor is cut
    # out of the floor (without it the kernel kept the whole floor under it as well: 00061861, 00062024)
    gmsh.option.setNumber("Geometry.ToleranceBoolean", CONTACT_FUZZ * span)
    try:
        box = occ.addBox(lo[0], lo[1], lo[2], hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])
        out, _m = occ.cut([(3, box)], [(3, v) for v in vols])
        occ.synchronize()
    finally:
        gmsh.option.setNumber("Geometry.ToleranceBoolean", 0.0)
    fluid = [t for d, t in out if d == 3]
    faces: dict[int, tuple[int, int] | None] = {}
    for _, s in gmsh.model.getBoundary([(3, t) for t in fluid], oriented=False):
        bb = gmsh.model.getBoundingBox(2, abs(s))
        faces[abs(s)] = _box_face(bb[:3], bb[3:], lo, hi, tol)
    fluid, faces = _closed_pockets_left_out(gmsh, spec, rec, fluid, faces)
    rec["fluid_volumes"] = len(fluid)
    if len(fluid) != 1:
        rec["why"] = (f"the box less the body came out as {len(fluid)} separate volumes, each reaching the box's sides" if fluid else
                      "the box less the body left no volume: the body fills the box")
        rec["volumes_at_mm"] = [np.round(occ.getCenterOfMass(3, v), 3).tolist() for v in fluid] or [_middle(spec)]
        rec["volumes_mm3"] = [round(float(occ.getMass(3, v)), 3) for v in fluid]
        return FAILED
    if _floor_overlap(gmsh, faces, spec, lo, hi) > 0:
        rec.update(why=CONTACT_WORDS, floor_twice_mm=_under_the_body(gmsh, faces, spec))
        return FAILED
    wall = [s for s, f in faces.items() if f is None]
    rec["wall_faces"] = len(wall)
    if not wall:
        rec.update(why=f"no part of the body is above the floor, which lies at {float(spec['ground']['at_m']) * MM:.4g} mm",
                   volumes_at_mm=[_middle(spec)])
        return FAILED
    h, hmin, hfar = spec["wall_m"] * MM, spec["min_m"] * MM, spec["far_m"] * MM
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    hmin = ES.curve_floor(h, hmin, float(spec.get("edge_scale") or 1.0))    # PLAN-cfd-901, ENG-tmp2
    rec["curve_floor_mm"] = round(hmin, 6)
    field = gmsh.model.mesh.field

    def fields_for(rows: list[dict]) -> None:
        f1 = field.add("Distance")
        field.setNumbers(f1, "SurfacesList", wall)
        field.setNumber(f1, "Sampling", 40)
        f2 = field.add("MathEval")
        field.setString(f2, "F", f"min({hfar:.9g}, {h:.9g} + {float(spec['growth_rate']):.9g}*F{f1})")
        fields = [f2]
        # PLAN-cfd-10: finer at the body's sharp edges (wall-to-wall curves only: not the contact with the floor)
        e_ids, rec["edges"] = ES.edge_fields(gmsh, rows, h=h, floor=hmin, rate=float(spec["growth_rate"]),
                                             scale=float(spec.get("edge_scale") or 1.0))
        fields += e_ids
        # PLAN-cfd-901: the wall faces' cells grow from their curves' cells (the box's faces keep their own sizes)
        fields.append(ES.grade_field(gmsh, h=h, floor=hmin, surfaces=wall))
        fields += BNS.field(gmsh, bends)
        if spec.get("wake_min") and spec.get("wake_max"):
            wl = [v * MM for v in spec["wake_min"]]
            wh = [v * MM for v in spec["wake_max"]]
            fb = field.add("Box")
            field.setNumber(fb, "VIn", float(spec["wake_m"]) * MM)
            field.setNumber(fb, "VOut", hfar)
            for key, v in zip(("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"), [*wl, *wh], strict=True):
                field.setNumber(fb, key, v)
            field.setNumber(fb, "Thickness", 0.5 * (wh[spec["flow_axis"]] - wl[spec["flow_axis"]]))
            fields.append(fb)
        fields += region_fields(field, spec, hfar)
        fm = field.add("Min")
        field.setNumbers(fm, "FieldsList", fields)
        field.setAsBackgroundMesh(fm)
        gmsh.option.setNumber("Mesh.MeshSizeMin", size_min)

    from meshpipeline.engines.bodyfit import bend_sizing as BNS
    from meshpipeline.engines.bodyfit.mark_sizing import finest_mm
    size_min = finest_mm(spec, hmin)
    edge_rows = ES.switched(ES.sharp_curves(gmsh, set(wall)), spec)
    bends = _bends(gmsh, spec, rec, h=h, floor=hmin, wall=set(wall))
    fields_for(edge_rows)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", int(spec.get("curvature_points", 24)))
    gmsh.option.setNumber("Mesh.MeshSizeMax", hfar)
    gmsh.option.setNumber("Mesh.MeshSizeMin", size_min)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    # repeatable: curves AND surfaces on one thread here - with the distance field the surfaces meshed in parallel
    # gave a different wall run to run (the lab's car on the ground: three runs, three walls; on one thread, one)
    gmsh.option.setNumber("Mesh.MaxNumThreads1D", 1)
    gmsh.option.setNumber("Mesh.MaxNumThreads2D", 1)
    gmsh.option.setNumber("Mesh.MinimumCirclePoints", 12)
    gmsh.option.setNumber("Mesh.MinimumCurvePoints", 3)

    def triangles() -> dict:
        per_ = {}
        for s in faces:
            et, _t, en = gmsh.model.mesh.getElements(2, s)
            tt = [en[i].reshape(-1, 3) for i, t in enumerate(et) if t == 2]
            per_[s] = np.vstack(tt).astype(np.int64) if tt else np.zeros((0, 3), np.int64)
        return per_
    rows = edge_rows
    from meshpipeline.engines.bodyfit import mark_sizing as MKS
    marked = joined = None
    per: dict = {}
    while True:
        if not _mesh_whole_wall(gmsh, spec, rec, wall):
            rec.update(closed=False, open_edges=0, wrap_reason=WRAP_FACES)
            rec["spot"] = {**_wall_stop(gmsh, rec, _still_bare(gmsh, spec)), WS.IN_ONE_GO: True}
            return NOT_CLOSED
        rec["edges"].update(ES.edge_cells_on(gmsh, rows))
        per = triangles()
        on_wall = {s: per[s] for s in wall}
        if spec.get(MKS.PLAN_KEY) and joined is None:
            # the engineer's faces meshed as one, on the grounded wall as in free air
            joined = MKS.compound(gmsh, spec, on_wall, h, rec)
            if joined:
                print("[surface] faces set to mesh as one: meshing the wall again", flush=True)
                ES.clear_fields(gmsh)
                fields_for(rows)
                continue
        if spec.get(MKS.PLAN_KEY) and marked is None:
            # VER-mark7 on the grounded wall: the engineer's sizes on faces, edges and spots
            marked, rows = _mark_sizes(gmsh, spec, on_wall, h, rec, rows, hmin)
            if marked:
                print("[surface] the marked faces sized as asked: meshing the wall again", flush=True)
                ES.clear_fields(gmsh)
                fields_for(rows)
                continue
        break
    ntag, ncoord, _ = gmsh.model.mesh.getNodes()
    X = np.zeros((int(ntag.max()) + 1, 3))
    X[ntag] = ncoord.reshape(-1, 3)
    if marked:
        rec["marks"] = MKS.built(marked, {s: per[s] for s in wall}, X, gmsh)
    T = np.vstack(list(per.values()))
    e = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    _u, counts = np.unique(e, axis=0, return_counts=True)
    rec.update(triangles=int(sum(len(per[s]) for s in wall)), box_triangles=int(len(T) - sum(len(per[s]) for s in wall)),
               open_edges=int((counts == 1).sum()), non_manifold_edges=int((counts > 2).sum()))
    if rec["non_manifold_edges"]:
        rec["why"] = _shared_edges_words(rec["non_manifold_edges"])
        rec["shared_at_mm"] = [p["at_mm"] for p in WS.of_curves(gmsh, sorted(ES.shared_edge_curves(gmsh, T)[1]))]
        return FOLDED
    if rec["open_edges"]:
        rec["why"] = "the wall and the floor did not close on each other"
        rec["open_places"] = WS.open_places(X, T)[0]
        return FAILED
    rec["closed"] = True
    rec["faces_flipped"] = _orient(gmsh, X, T, per, fluid=True)
    if _folded(gmsh, rec, wall) or _crosses(gmsh, rec, wall):
        return FOLDED
    per = triangles()
    _sizes_read(gmsh, spec, rec, {s: per[s] for s in wall}, X, marked, floor=size_min, case=ws)
    # the points as the wall's STL keeps them (single precision), so the box's contact nodes are the wall's exactly
    X32 = X.astype(np.float32).astype(float)
    Tw = np.vstack([per[s] for s in wall])
    # the wall's needles and caps mended (engines/bodyfit/wall_clean); the box's nodes - the contact among them - stay
    box_nodes = np.zeros(len(X), bool)
    for s, f in faces.items():
        if f is not None and len(per[s]):
            box_nodes[per[s].ravel()] = True
    Tc = _clean_wall(X32, Tw, spec, rec, fixed=box_nodes)
    if Tc is not None:
        Tw = Tc
    _write_stl(ws / SURFACE_STL, X32[Tw])
    patch_tris: dict[str, list[np.ndarray]] = {p: [] for p in BOX_PATCHES}
    for s, f in faces.items():
        if f is not None and len(per[s]):
            patch_tris[box_patch(spec, *f)].append(per[s])
    Tb = np.vstack([np.vstack(v) for v in patch_tris.values() if v])
    code = np.concatenate([np.full(sum(len(x) for x in v), k) for k, v in enumerate(patch_tris.values()) if v])
    used, Tl = np.unique(Tb, return_inverse=True)
    np.savez(ws / BOX_FILE, points=X32[used], tris=Tl.reshape(-1, 3).astype(np.int64), patch=code.astype(np.int64))
    rec["ground_triangles"] = int((code == 0).sum())
    # LAD-cfd-27, the guard: the floor as meshed is the box's floor less the body's footprint, no more (a floor sheet
    # under the body is filled with flat cells) and no less
    ax_ = int(spec["ground"]["axis"])
    oth = [d for d in range(3) if d != ax_]
    rect = (hi[oth[0]] - lo[oth[0]]) * (hi[oth[1]] - lo[oth[1]])
    Xs = X32[Tw]
    nw = 0.5 * np.cross(Xs[:, 1] - Xs[:, 0], Xs[:, 2] - Xs[:, 0])
    # the wall faces out of the body: closed with its footprint (facing down into the floor) its area sums to nothing
    foot = float(nw[:, ax_].sum()) * (1.0 if spec["ground"]["side"] == "min" else -1.0)
    Xg = X32[np.vstack(patch_tris["ground"])] if patch_tris["ground"] else np.zeros((0, 3, 3))
    floor_area = float(0.5 * np.linalg.norm(np.cross(Xg[:, 1] - Xg[:, 0], Xg[:, 2] - Xg[:, 0]), axis=1).sum())
    rec["floor"] = {"area_mm2": round(floor_area, 6), "box_floor_mm2": round(rect, 6), "footprint_mm2": round(foot, 6),
                    "rule": RULE_CONTACT}
    if abs(floor_area + foot - rect) > CONTACT_AREA_TOL * rect:
        rec.update(why=CONTACT_WORDS, floor_twice_mm=_under_the_body(gmsh, faces, spec))
        return FAILED
    contact = np.isclose(X32[np.unique(Tw)][:, int(spec["ground"]["axis"])],
                         float(spec["ground"]["at_m"]) * MM, atol=tol, rtol=0.0)
    rec["contact_nodes"] = int(contact.sum())
    return 0


RULE_POCKET = "LAD-cfd-28"


def pocket_words(pockets: list[dict], where: str = "under") -> str:
    """The user's line for the air pockets the body and the floor ("under" the part) or the body alone ("inside" it)
    close off (LAD-cfd-28)."""
    if not pockets:
        return ""
    each = "; ".join(f"{p['volume_mm3']:,.0f} mm3 at ({p['at_mm'][0]:.1f}, {p['at_mm'][1]:.1f}, {p['at_mm'][2]:.1f})"
                     for p in pockets[:3])
    more = f" and {len(pockets) - 3} more" if len(pockets) > 3 else ""
    if len(pockets) == 1:
        return f"a pocket of air {where} the part is closed off from the flow and was left out: {each}"
    return (f"{len(pockets)} pockets of air {where} the part are closed off from the flow and were left out: "
            f"{each}{more}")


def _closed_cavities_left_out(gmsh, X: np.ndarray, rec: dict) -> None:
    """LAD-cfd-28 in the air: a closed shell of the wall facing inward (a void sealed inside the part - its signed
    volume, with the wall facing the fluid, is negative) bounds air no flow reaches; its faces are taken off the
    wall, with any shell inside it, and the record says how much and where. HXT cannot fill round them either: the
    void and the part are two regions bounded by the one wall (00015480: three voids, 'duplicate volume', no fill)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    ents = [s for _, s in gmsh.model.getEntities(2)]
    per: dict[int, np.ndarray] = {}
    for s in ents:
        et, _t, en = gmsh.model.mesh.getElements(2, s)
        tt = [en[i].reshape(-1, 3) for i, t in enumerate(et) if t == 2]
        per[s] = np.vstack(tt).astype(np.int64) if tt else np.zeros((0, 3), np.int64)
    T = np.vstack(list(per.values()))
    owner = np.concatenate([np.full(len(per[s]), s) for s in ents])
    n = len(X)
    g = coo_matrix((np.ones(2 * len(T)), (np.concatenate([T[:, 0], T[:, 1]]), np.concatenate([T[:, 1], T[:, 2]]))),
                   shape=(n, n))
    k, lab = connected_components(g, directed=False)
    if k < 2:
        return
    tl = lab[T[:, 0]]
    tri = X[T]
    six_v = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))
    vol = np.bincount(tl, weights=six_v, minlength=k) / 6.0
    shells = [c for c in range(k) if (tl == c).any()]
    voids = [c for c in shells if vol[c] < 0]
    if not voids:
        return
    drop = set(voids)
    # a shell inside a void (a part within the hollow) is sealed off with it: one of its points inside the void's box
    # and inside the void by a ray's crossings
    for c in shells:
        if c in drop:
            continue
        p = X[T[tl == c][0, 0]]
        for v in voids:
            tv = tri[tl == v]
            lo, hi = tv.reshape(-1, 3).min(axis=0), tv.reshape(-1, 3).max(axis=0)
            if (p > lo).all() and (p < hi).all() and _ray_parity(p, tv):
                drop.add(c)
                break
    pockets = []
    for c in sorted(drop):
        if vol[c] < 0:
            # the void's centroid: the tetrahedra from the origin to each face, weighted by their signed volumes
            w = six_v[tl == c]
            cen = (tri[tl == c].sum(axis=1) / 4.0 * w[:, None]).sum(axis=0) / float(w.sum())
            pockets.append({"volume_mm3": round(float(-vol[c]), 3), "at_mm": [round(float(x), 3) for x in cen]})
    gone = sorted({int(s) for s in owner[np.isin(tl, list(drop))]})
    # gmsh keeps a surface a volume still holds: the volumes go first (the stage writes the surfaces alone anyway)
    for v in gmsh.model.getEntities(3):
        gmsh.model.removeEntities([v])
    gmsh.model.removeEntities([(2, s) for s in gone])
    rec["triangles"] = int((~np.isin(tl, list(drop))).sum())
    rec["closed_pockets"] = {"rule": RULE_POCKET, "pockets": pockets, "faces_left_out": len(gone),
                             "words": pocket_words(pockets, "inside")}


def _ray_parity(p: np.ndarray, tri: np.ndarray) -> bool:
    """Whether point p is inside the closed triangle shell tri (m, 3, 3): odd crossings of a ray from it (a slanted
    direction, off the axes)."""
    d = np.array([0.5773, 0.5774, 0.5775])
    e1, e2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    h = np.cross(d, e2)
    det = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(det) > 1e-300
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = p - tri[:, 0]
    u = inv * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = inv * (q @ d)
    t = inv * np.einsum("ij,ij->i", e2, q)
    return bool((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)).sum() % 2)


def _closed_pockets_left_out(gmsh, spec: dict, rec: dict, fluid: list[int],
                             faces: dict[int, tuple[int, int] | None]) -> tuple[list[int], dict]:
    """LAD-cfd-28, A POCKET THE BODY AND THE FLOOR CLOSE OFF: of the box less the body, the flow is the volume that
    reaches the far field (a face on the inlet, the outlet or the far-field box faces); a volume bounded by the body
    and the floor alone (an upturned cup on the ground) is sealed off from it - no air moves through it - so it is
    left out: its faces go with it (none of them bounds the flow), and the record says how much and where. Two or
    more volumes reaching the far field (the body splits the box) are left as they are: the stage stops on them."""
    if len(fluid) < 2:
        return fluid, faces
    occ = gmsh.model.occ
    reach = []
    for v in fluid:
        bnd = [abs(s) for _, s in gmsh.model.getBoundary([(3, v)], oriented=False)]
        on_box = [f for f in (faces.get(s) for s in bnd) if f is not None]
        reach.append(any(box_patch(spec, *f) != "ground" for f in on_box))
    keep = [v for v, r in zip(fluid, reach, strict=True) if r]
    if len(keep) != 1:
        return fluid, faces
    pockets = []
    for v in fluid:
        if v == keep[0]:
            continue
        pockets.append({"volume_mm3": round(float(occ.getMass(3, v)), 3),
                        "at_mm": [round(float(x), 3) for x in occ.getCenterOfMass(3, v)]})
    occ.remove([(3, v) for v in fluid if v != keep[0]], recursive=True)
    occ.synchronize()
    kept = {abs(s) for _, s in gmsh.model.getBoundary([(3, keep[0])], oriented=False)}
    rec["closed_pockets"] = {"rule": RULE_POCKET, "pockets": pockets, "words": pocket_words(pockets)}
    return keep, {s: f for s, f in faces.items() if s in kept}


RULE_CONTACT = "LAD-cfd-27"
#: LAD-cfd-27: the grounded box is cut with a tolerance of this share of the box (any nonzero value imprinted the contact
#: on the lab's two bodies: 1e-8 .. 1e-5 alike)
CONTACT_FUZZ = 1e-8
#: the floor as meshed against the box's floor less the footprint, as a share of the box's floor
CONTACT_AREA_TOL = 1e-6
CONTACT_WORDS = ("the floor under the body was not cut to the body's footprint: the CAD kernel left the floor whole under "
                 "it, so two faces lie on each other there")


def _floor_overlap(gmsh, faces: dict, spec: dict, lo: list, hi: list) -> float:
    """How much more than the box's floor the floor faces of the cut cover (mm2, 0 when they fit): a cut that kept the
    body's own face lying in the floor as well as the whole floor under it covers the contact twice."""
    ax_ = int(spec["ground"]["axis"])
    oth = [d for d in range(3) if d != ax_]
    rect = (hi[oth[0]] - lo[oth[0]]) * (hi[oth[1]] - lo[oth[1]])
    area = sum(gmsh.model.occ.getMass(2, s) for s, f in faces.items()
               if f is not None and box_patch(spec, *f) == "ground")
    return max(0.0, float(area) - rect * (1.0 + CONTACT_AREA_TOL))


def _middle(spec: dict) -> list[float]:
    """The middle of the body (mm)."""
    return [round(0.5 * MM * (float(a) + float(b)), 3) for a, b in zip(spec["body_min"], spec["body_max"], strict=True)]


def _under_the_body(gmsh, faces: dict, spec: dict) -> list[list[float]]:
    """The middles (mm) of the faces lying in the floor, less the largest (the floor round the body)."""
    fl = [s for s, f in faces.items() if f is not None and box_patch(spec, *f) == "ground"]
    fl.sort(key=lambda s: -float(gmsh.model.occ.getMass(2, s)))
    return [np.round(gmsh.model.occ.getCenterOfMass(2, s), 3).tolist() for s in fl[1:] or fl]


def _write_stl(path: Path, tri: np.ndarray) -> None:
    """A binary STL of triangles (n, 3, 3), as gmsh writes one (single precision)."""
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1)[:, None], 1e-300)
    rows = np.zeros(len(tri), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rows["n"], rows["v"] = n, tri
    path.write_bytes(b"bodyfit".ljust(80, b" ") + np.uint32(len(tri)).tobytes() + rows.tobytes())


def read_box(ws: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(points mm, triangles, patch index into BOX_PATCHES) of a grounded body's box (BOX_FILE)."""
    z = np.load(ws / BOX_FILE)
    return z["points"].astype(float), z["tris"].astype(np.int64), z["patch"].astype(np.int64)


def _hang_together(tris: list[np.ndarray]) -> np.ndarray:
    """The faces of a wall (each its triangles) that hang together over edges only two triangles meet at, twice over: number k is face
    k as it is wound, k + n the same face turned. Two of one number agree, across their common edge, about which side is out."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n, T = len(tris), np.vstack(tris)
    of = np.tile(np.repeat(np.arange(n), [len(t) for t in tris]), 3)
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    _u, k, times = np.unique(np.sort(e, axis=1), axis=0, return_inverse=True, return_counts=True)
    k = np.asarray(k).ravel()
    order = np.argsort(k, kind="stable")
    i, j = order[times[k[order]] == 2].reshape(-1, 2).T
    a, b, one_way = of[i], of[j], n * (e[i, 0] == e[j, 0])
    row, col = np.concatenate([a, a + n]), np.concatenate([b + one_way, b + n - one_way])
    return connected_components(coo_matrix((np.ones(len(row)), (row, col)), shape=(2 * n, 2 * n)), directed=False)[1]


def _orient(gmsh, X, T, per, fluid: bool = False) -> int:
    """Every CAD face's triangles out of the body: a few points just off each face's largest triangles, tested
    inside or outside the closed shell (the lab's test); a face whose points fall inside is turned. `fluid`: the
    shell is the fluid's (box less body), and a face whose points fall OUTSIDE it is turned - every face then faces
    into the fluid. No point goes past the wall across from it, and faces that hang together answer together: in a gap thinner than
    the step the point stood in the other part, and both faces of the gap were turned into their parts (23 Dec: 0.0101 mm between
    two parts, 272 broken cells in the finished mesh)."""
    import pyvista as pv

    from meshpipeline.cad.nearest_triangle import ahead
    shell = pv.PolyData(X, np.hstack([np.full((len(T), 1), 3), T]).ravel())
    diag = float(np.linalg.norm(X[T.ravel()].max(axis=0) - X[T.ravel()].min(axis=0)))
    faces = [s for s, t in per.items() if len(t)]
    middles, ways, steps, of = [], [], [], []
    for i, s in enumerate(faces):
        t = per[s]
        a, b, c = X[t[:, 0]], X[t[:, 1]], X[t[:, 2]]
        n = np.cross(b - a, c - a)
        area = 0.5 * np.linalg.norm(n, axis=1)
        k = np.argsort(-area)[:5]
        nn = n[k] / np.maximum(np.linalg.norm(n[k], axis=1)[:, None], 1e-30)
        middles.append((a[k] + b[k] + c[k]) / 3)
        ways.append(nn)
        steps.append(np.minimum(1e-3 * diag, 0.05 * np.sqrt(area[k])))
        of += [i] * len(k)
    at, way, step, hair = np.vstack(middles), np.vstack(ways), np.concatenate(steps), 1e-7 * diag
    step = np.minimum(step, (hair + ahead(at + hair * way, way, X[T], diag)) / 2)
    sel = pv.PolyData(at + step[:, None] * way).select_enclosed_points(shell, tolerance=1e-9, check_surface=False)
    inside = np.asarray(sel["SelectedPoints"]).astype(bool)
    if fluid:
        inside = ~inside
    n, way = len(faces), _hang_together([per[s] for s in faces])
    own = np.bincount(of, np.where(inside, 1.0, -1.0), n)
    # (each face as all of its piece say; by itself where a piece can't agree)
    says = np.where(way[:n] == way[n:], own, np.bincount(way, np.concatenate([own, -own]), 2 * n)[way[:n]])
    flip = [s for s, k in zip(faces, says, strict=True) if k > 0]
    if flip:
        gmsh.model.mesh.reverse([(2, s) for s in flip])
    return len(flip)


#: route A2 (LAD-cfd-18): the places the layers are given up at, written by the runner (metres)
COLLAPSE_FILE = "bodyfit_collapse.json"
#: the smallest layer height scale: a stack thinner than this is collapsed, not removed (gmsh grows the same count of
#: layers over the whole wall; a node's stack can only be made thinner)
MIN_SCALE = 0.02
#: route P: the optimisers run on the tetrahedra after the fill (inside nodes only)
P_ROUTES = ("P", "P1")
#: ROUTE P'S MEMORY, measured (testlab-7, 30 Nov, after the memory work; seven parts, 0.4 to 21.6 M cells): the
#: stage's peak is about 0.4 GB + 0.33 KB per cell of the mesh it writes (the stitch of every cell's faces is the
#: peak). Before the stage only the wall (triangles x layers: the prisms) and the plan's own cell count are known,
#: and the plan can be far off (00116175: 15 M tetrahedra against 1.1 M planned; 7.4 GB peak against 7.6 M cells
#: estimated, 0.97 KB each), so the first check takes 1.2 KB per estimated cell; once the fill is made the cells are
#: known and the stitch's own share is checked again (P_STITCH_PER_CELL, measured 0.23-0.30 KB a cell).
P_MEM_FLOOR = 0.6e9
P_MEM_PER_CELL = 1200.0
P_STITCH_FLOOR = 0.3e9
P_STITCH_PER_CELL = 400.0


def p_memory_estimate(wall_triangles: int, layers: float, plan_cells: float) -> tuple[float, float]:
    """(bytes, cells) route P is expected to need at most on a wall of `wall_triangles` with `layers` layers (a mean
    over the wall where it is counted per spot)."""
    cells = float(wall_triangles) * max(float(layers), 0.0) + max(float(plan_cells), 0.0)
    return P_MEM_FLOOR + P_MEM_PER_CELL * cells, cells


def _wall_triangles(ws: Path) -> int:
    """The wall's triangle count, read from the binary STL's header."""
    with open(ws / SURFACE_STL, "rb") as fh:
        head = fh.read(84)
    return int(np.frombuffer(head[80:84], dtype="<u4")[0]) if len(head) == 84 else 0


#: WALL-tmp21: the wall's aim is planned from a memory that is a number of the PLAN, never of the box it runs on, less
#: this allowance for the stage itself.
PLAN_SELF_BYTES = 1024.0 ** 3
#: WALL-tmp33: that memory is what the product gives a job of the plan's cells (contracts/mesh_machine: the machine
#: route_cells sends `estimated_cells` to - the standard machine, the speed machine or the ladder's - at its usable
#: share). Before, the slot's own limit was read: the same file gave a different wall on a 14 GB lab slot than on the
#: product's 128 GB machine. A box with less than that is not planned for: its step runs out of memory and says so.


def _memory_plan_room(spec: dict | None = None) -> float | None:
    """WALL-tmp33: the bytes the wall's aim plans by - the usable memory of the machine the product gives a plan of
    spec["estimated_cells"] cells, less PLAN_SELF_BYTES. The same plan gives the same number on any box."""
    from meshpipeline.contracts import mesh_machine as MM
    n = max(float((spec or {}).get("estimated_cells") or 0.0), 0.0)
    if n <= MM.normal_cells() and n < MM.SPEED_CELLS:
        machine = None                                  # the standard machine (route_cells moves nothing)
    else:
        d = MM.for_time(MM.for_cells(n), planned_s=None, wall_s=0.0, cells=n)
        machine = MM._by_name(d.get("machine")) if d.get("where") == "gce" else None
    return MM.usable_gib(machine) * 1024.0 ** 3 - PLAN_SELF_BYTES


#: LAD-cfd-tmp71, THE PLAN'S MACHINE, NEVER THE BOX (the owner: the same input gives the same mesh on any machine):
#: route P plans its layers and its stitch against the memory the PRODUCT gives a job of this planned size
#: (contracts/mesh_machine: the standard machine, or the VM that RUN-9 / RUN-13 send a plan of these cells to) - a
#: number from the plan, never the live memory of the box the job happens to run on. Before, the room was read live
#: (memory_in_use): a 14 GB lab slot and a 40 GB one could plan different layer counts for the same part, and the same
#: box planned differently under load. When the real box has less than its tier, the step is stopped by the memory
#: guard and said as memory, so the product's own step up (RUN-3) runs the SAME plan on the next machine - nothing
#: coarsened; in the lab the run ends "slot too small" instead of giving a different mesh.
RULE_TIER = "LAD-cfd-tmp71"
#: what route P's stage holds besides the stitch once the fill is made, per cell (the stage's measured peak is about
#: 0.4 GB + 0.33 KB a cell, the stitch's own share 0.23-0.30 KB a cell): held = P_MEM_FLOOR + this x cells
P_HELD_PER_CELL = 100.0


def tier_cells(spec: dict) -> int:
    """The planned cells the product routes this job's machine by (bodyfit/driver._route_machine: the plan's estimated
    cells)."""
    try:
        return max(0, int(float(spec.get("estimated_cells") or 0)))
    except (TypeError, ValueError):
        return 0


def tier_decision(spec: dict) -> dict:
    """The machine decision the product makes for a plan of tier_cells (as mesh_machine.route_cells, before the run)."""
    from meshpipeline.contracts import mesh_machine as MM
    cells = tier_cells(spec)
    return MM.for_time(MM.for_cells(cells, why="the planned cells"), planned_s=None, wall_s=0.0, cells=cells)


def tier_cpus(spec: dict) -> int:
    """The threads and ranks a stage of this plan runs on: the measured count (engines/mesher_cores), as many as the
    machine it is on has. It was the count of the machine the PLAN would be sent to, so a small plan ran 8 ranks on a
    32-vCPU machine; that kept the same mesh on every box, a rule Areen ended on 21 Dec."""
    from meshpipeline.engines.determinism import job_cpus
    from meshpipeline.engines.mesher_cores import cores
    return cores("hexcore", job_cpus())


#: LAD-cfd-tmp77, A PLAN TOO BIG FOR ITS MACHINE GOES UP A MACHINE, NEVER DOWN A SIZE: when route P's planned memory
#: is more than the plan's own machine holds, the plan is kept and priced on the product's next machines in order
#: (mesh_machine.step_up, as the product moves a run that ran out of memory) - the run on the smaller machine ends out of
#: memory and the product runs the same plan one machine up. Only when the LARGEST machine cannot hold it are fewer
#: layers built (by count, told with the numbers). Before, the plan's machine was the last word, and route P was cut
#: or skipped there (then the wrap went a size coarser).
RULE_TIER_UP = "LAD-cfd-tmp77"


def _room_of(d: dict) -> tuple[float, float]:
    """(bytes a stage may use, the job's files GiB held in the same memory) on the machine of decision d."""
    from meshpipeline.contracts import mesh_machine as MM
    gib = MM.USABLE_SHARE * float(d.get("memory_gib") or MM.CLOUD_RUN_GIB)
    files = float(d.get("workspace_gib") or 0.0) if d.get("where") != "gce" else 0.0
    return max(gib - files, 0.0) * 2**30, files


def tier_room(spec: dict, need: float | None = None) -> tuple[float, dict]:
    """LAD-cfd-tmp71: (bytes, record) a stage of this plan may use: the usable memory of the machine the product gives a
    plan of tier_cells (mesh_machine.for_cells, then for_time's RUN-13 rule, as route_cells routes it before the run),
    less, on the standard machine, whose memory also holds the job's files, the files a plan of that size writes.
    LAD-cfd-tmp77: with `need` (bytes) more than that, the product's next machines in order (step_up) until one holds
    it - the largest when none does (record "largest": True, "holds": False). Numbers of the plan only: the same on
    every box."""
    from meshpipeline.contracts import mesh_machine as MM
    cells = tier_cells(spec)
    d = tier_decision(spec)
    planned = d.get("machine") or "standard"
    room, files = _room_of(d)
    steps = 0
    while need is not None and room < need:
        up = MM.step_up(d)
        if up is None:
            break
        d, steps = up, steps + 1
        room, files = _room_of(d)
    rec = {"rule": RULE_TIER, "planned_cells": cells, "machine": d.get("machine") or "standard",
           "memory_gib": float(d.get("memory_gib") or 0.0), "files_gib": round(files, 2), "room_gb": round(room / 1e9, 2)}
    if need is not None:
        rec.update(need_gb=round(need / 1e9, 2), holds=bool(room >= need))
        if steps:
            rec.update(up_rule=RULE_TIER_UP, planned_machine=planned, machines_up=steps)
        if room < need:
            rec["largest"] = MM.step_up(d) is None
    return room, rec

P_BAND_PER_TRIANGLE = 3.0


def p_fill_cells(spec: dict, tris: int) -> float:
    """WALL-tmp4: the cells route P's fill is expected to write besides the layers: the plan's, or with the cube fill
    the band round the layers (P_BAND_PER_TRIANGLE a wall triangle) when that is fewer."""
    plan = max(float(spec.get("estimated_cells") or 0.0), 0.0)
    if spec.get("wrapped") and plan > 0:
        # LAD-cfd-tmp65: on a wrapped wall the tetrahedra are graded from the wall's own cells - priced at the wrapped
        # run's own count a wall triangle, never the plan's whole-domain count (a 0.24 M-triangle wrapped wall was
        # priced on 18.6 M planned cells, 24.8 GB, and route P skipped, when its fill makes about 3.6 M)
        from meshpipeline.engines.bodyfit.wrapped_run import TETS_CELLS_PER_WALL_TRIANGLE
        plan = min(plan, TETS_CELLS_PER_WALL_TRIANGLE * float(tris))
    if HEXCORE[0]:
        band = P_BAND_PER_TRIANGLE * float(tris)
        return min(plan, band) if plan > 0 else band
    return plan


def _p_fits(ws: Path, spec: dict, rec: dict) -> bool:
    """Whether route P's memory (p_memory_estimate on p_fill_cells) fits the memory of the machine this plan runs on
    (tier_room, LAD-cfd-tmp71: a number from the plan, never the box). Where it does not the build stops there with the
    numbers, and with how many layers would fit (rec["spot_layers_fit"], 0: not even one). None is taken away here: how many
    layers there are is the engineer's."""
    try:
        tris = _wall_triangles(ws)
    except OSError:
        return True
    layers = int(spec.get("layers") or 0)
    fill = p_fill_cells(spec, tris)
    need, cells = p_memory_estimate(tris, float(layers), fill)
    rec["p_memory_estimate_gb"] = round(need / 1e9, 2)
    rec["p_fill_cells_estimate"] = int(fill)
    room, tier = tier_room(spec, need)
    rec["p_memory_tier"] = tier
    rec["p_memory_room_gb"] = round(room / 1e9, 2)
    if need <= room:
        # (LAD-cfd-tmp77: on a machine above the plan's own, when it takes that: the plan is kept)
        return True
    rec["spot_layers_fit"] = next((n for n in range(layers - 1, 0, -1) if p_memory_estimate(tris, float(n), fill)[0] <= room), 0)
    rec["why"] = (f"the {layers} wall layers on this wall ({tris:,} triangles, about {cells / 1e6:.1f} million cells) need about "
                  f"{need / 1e9:.1f} GB, and the largest machine has {max(room, 0.0) / 1e9:.1f} GB: {rec['spot_layers_fit'] or 'not even one'} would fit")
    return False


#: of the room the stitch has, the share its layers are counted against (the estimate's own spread)
P_STITCH_SAFETY = 0.9


def _stitch_fits(cells: int, rec: dict, *, tets: int | None = None, layer_cells: int | None = None,
                 layers: int | None = None, spec: dict | None = None) -> bool:
    """Whether the stitch of `cells` cells (P_STITCH_*) fits the plan's machine (tier_room, LAD-cfd-tmp71) once the
    fill is made, less what the stage holds by then (P_MEM_FLOOR + P_HELD_PER_CELL a cell: counts, never the box's
    live memory). Where it does not, the build stops here with the numbers (before the machine runs out), and with how
    many layers would fit, counted on the cells that were made (rec["spot_layers_fit"])."""
    need = P_STITCH_FLOOR + P_STITCH_PER_CELL * float(cells)
    rec["p_stitch_estimate_gb"] = round(need / 1e9, 2)
    held = P_MEM_FLOOR + P_HELD_PER_CELL * float(cells)
    tier, _t = tier_room(spec or {}, need + held)            # (LAD-cfd-tmp77: up a machine before fewer layers)
    room = tier - held
    if need <= room:
        return True
    rec["p_stitch_room_gb"] = round(room / 1e9, 2)
    if tets is not None and layer_cells is not None and layers is not None:
        left = room * P_STITCH_SAFETY - P_STITCH_FLOOR - P_STITCH_PER_CELL * float(tets)
        rec["spot_layers_fit"] = max(0, min(int(layers) - 1, int(left / (P_STITCH_PER_CELL * max(1.0, float(layer_cells))))))
        rec["p_stitch_cells"] = {"tets": int(tets), "per_layer": int(layer_cells), "layers": int(layers), "room_bytes": float(room)}
    rec["why"] = (f"the layers and their fill came to {cells / 1e6:.1f} million cells; joining them into one mesh needs about "
                  f"{need / 1e9:.1f} GB, and the largest machine has {max(room, 0.0) / 1e9:.1f} GB to spare"
                  + (f": {rec['spot_layers_fit']} of the {layers} layers would fit" if "spot_layers_fit" in rec else ""))
    return False


def _collapse(ws: Path, Xn: np.ndarray, sc: np.ndarray, rec: dict, Tt: np.ndarray) -> np.ndarray:
    """A2: the stack thinned to the pass's factor over the wall nodes near where the last mesh broke (within the
    runner's radius), before the smoothing tapers it into the full stack around."""
    try:
        c = json.loads((ws / COLLAPSE_FILE).read_text())
    except (OSError, ValueError):
        return sc
    from scipy.spatial import cKDTree
    if c.get("fixes"):                  # (the engineer's own: each place its reach and its height)
        from meshpipeline.engines.bodyfit import spot_fill as SF
        sc = sc.copy()
        rec["spot_layers"] = []
        for f in c["fixes"]:
            to, far = SF.aims(ws / SF.FACES, {}, f, Xn, Tt, np.array([0.0, 1.0]))
            hit = np.isfinite(to) & (sc > to)
            rec["spot_layers"].append({"id": f.get("id"), "columns": int(hit.sum()), "of": len(Xn), "bare_now": 0,
                                       "tapered": 0, "lower_already": int((np.isfinite(to) & ~hit).sum()),
                                       **({"nearest_taken": far} if far else {})})
            sc[hit] = to[hit]
        return sc
    pts = np.asarray(c.get("points_m") or [], dtype=float).reshape(-1, 3) * MM
    if not len(pts):
        return sc
    d, _ = cKDTree(pts).query(Xn, k=1)
    near = d < float(c.get("radius_m") or 0.0) * MM
    sc = sc.copy()
    sc[near] = np.minimum(sc[near], float(c.get("factor") or MIN_SCALE))
    rec["a2_nodes_collapsed"] = int(near.sum())
    rec["a2_factor"] = float(c.get("factor") or MIN_SCALE)
    return sc


def _grow(gmsh, surf_tag: int, heights: np.ndarray, rec: dict, ws: Path, spec: dict, again: bool):
    """The columns gmsh grows the wall's layers in (engines/bodyfit/grown_layers.Grown); a wall where they cannot
    stand stops here, with every place, before anything is filled. `again`: route A2, lowered where it was asked."""
    from meshpipeline.engines.bodyfit import grown_layers as GL
    from meshpipeline.engines.bodyfit import hexcore as HX
    tags, xyz, _ = gmsh.model.mesh.getNodes(2, surf_tag, includeBoundary=True)
    V = xyz.reshape(-1, 3)
    at = np.zeros(int(tags.max()) + 1, np.int64)
    at[tags.astype(np.int64)] = np.arange(len(tags))
    T = at[gmsh.model.mesh.getElementsByType(2, surf_tag)[1].astype(np.int64)].reshape(-1, 3)
    j = np.load(ws / HX.JOIN_FILE) if HEXCORE[0] else None
    U, s, bad = GL.columns(V, T, heights, rec, gap_share=0.45, floor=MIN_SCALE,
                           outer=None if j is None else (np.asarray(j["points"], float), np.asarray(j["tris"], np.int64)),
                           lowered=(lambda s: _collapse(ws, V, s, rec, T)) if again else None)
    stop_where_no_layers_stand(ws, spec, V, T, U, s, heights, bad, rec)
    return GL.Grown(tags.astype(np.int64), V, T, U, s, np.asarray(heights, float))


def _read_wall(ws: Path) -> tuple[np.ndarray, np.ndarray]:
    """(nodes, triangles) of the wall surface the surface stage wrote (millimetres, welded, facing into the fluid)."""
    raw = (ws / SURFACE_STL).read_bytes()
    n = int(np.frombuffer(raw[80:84], dtype="<u4")[0])
    rec = np.frombuffer(raw[84:84 + 50 * n], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    tri = rec["v"].astype(float)
    V, inv = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
    return V, inv.reshape(-1, 3)


#: LAD-cfd-tmp36: a wrapped wall keeps the asked count at every spot (prism_layers.RULE_KEEP_COUNT).
#: tmp25's per-spot whole-layer count (stepped) is no longer chosen by the wall (LAY-tmp3's fewer-layers rebuild and
#: CFDREQ-64's groups still build it).
#: each column's built top (mm, one per wall node of _read_wall) on a wrapped wall: it tells a bad place in the layers from
#: one in the band above them (hexcore_block._fill_stack)
STACK_TOPS_FILE = "bodyfit_stack_tops.npy"


def layer_mode(spec: dict) -> tuple[bool, bool]:
    """(stepped, keep_count) for this spec's wall: LAD-cfd-tmp36's count kept on a wrapped wall, never stepped; neither
    on a wall that was not wrapped (its stack is scaled whole, as always)."""
    return False, bool(spec.get("wrapped"))


def planned_tops(V: np.ndarray, T: np.ndarray, spec: dict, ws: Path | None = None) -> np.ndarray | None:
    """LAD-cfd-tmp37: per wall node (V in mm) the tallest column the layer builder can give it, in mm: the planned stack.
    None on a wall that was not wrapped (the cubes are then cut on the plan's own stack). `ws` is accepted for the
    callers and not read."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    n = int(spec.get("layers") or 0)
    first = float(spec.get("first_m") or 0.0) * MM
    if not spec.get("wrapped") or n <= 0 or first <= 0 or not len(T):
        return None
    H = PL.stack_heights(first, float(spec.get("layer_growth") or 1.2), n)
    return np.full(len(V), float(H[-1]))


def layered_wall(ws: Path, spec: dict, rec: dict):
    """ROUTE P'S SEAM: the prism layer stack grown on the wall surface by the hex core's own rules (engines/bodyfit/prism_layers,
    LAD-cfd-19). `.filler_surface()` is the closed triangle surface (layer top + step sides + bare wall, facing into
    the fluid) the volume filler - the tetrahedra here, or a hex-core band - starts from; `.prisms()` and
    `.split_sides()` are what prism_layers.write_polymesh stitches with the filler's cells."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    from meshpipeline.engines.bodyfit import spot_fill as SF
    kept = SF.kept_stack(ws, spec)
    if kept is not None:
        # (the columns of the build this one goes on from, as they stood before any fix)
        stack = kept[0]
        rec.update({**kept[1], **{k: v for k, v in rec.items() if k not in kept[1]}, "columns_kept": True})
        return _stack_done(ws, spec, rec, stack)
    V, T = _read_wall(ws)
    if (stack := SF.as_extruded(ws, spec, V, T)) is not None:
        rec["as_extruded"] = "gmsh's own columns, each where it stood"
        SF.keep_stack(ws, spec, stack, rec)
        return _stack_done(ws, spec, rec, stack)
    n = int(spec.get("layers") or 0)
    first = float(spec.get("first_m") or 0.0) * MM
    growth = float(spec.get("layer_growth") or 1.2)
    # the gap rays on the stage's cores (each ray's answer is its own: the same on any count)
    PL.GAP_WORKERS = max(1, int(THREADS[0] or 1))
    bare = None
    # LAD-cfd-tmp36: on a wrapped wall each spot keeps every asked layer
    stepped, keep_count = layer_mode(spec)
    plan = counts = None
    # LAY-tmp1: the count asked before a wrapped wall's count lowered this route's
    asked = int(spec.get("layers_asked") or n)
    grouped = group_layers(ws, spec, V, T, first=first, growth=growth, n=n, rec=rec)
    if grouped is not None:
        # LAYERS ON CHOSEN FACES: each spot its own group's count and first layer, bare where 0
        # (each column its group's own stack cut at its count, prism_layers.own_heights)
        g_count, g_own, g_bare, g_tri = grouped
        # CFDREQ-64 amended (22 Dec): the number of layers is what was asked at the face, stepped down a layer at a time
        # beside a face asked for fewer; every height rule lowers heights, never the number. A stack tapers to a bare face
        # by its height over a few wall cells (_ratio_limit), not by a stair of single layers (wing, 0.1 mm at 1.1)
        counts = g_count if len(group_counts(spec, n)) > 1 else None
        bare = g_bare
    if (was := SF.grown_by_gmsh(ws, spec, V)) is not None:
        plan = was if plan is None else np.minimum(plan, was)
    stack = PL.build(V, T, first=first, growth=growth, n=n, rec=rec, floor=floor_mm(spec), bare_nodes=bare,
                     plan_scale=plan, stepped=stepped, keep_count=keep_count, asked=asked,
                     own=g_own if grouped is not None else None,
                     taper_to=g_bare if grouped is not None else None, counts=counts)
    if grouped is not None:
        group_taper(spec, stack, g_bare, g_tri, rec)
    SF.keep_stack(ws, spec, stack, rec)
    return _stack_done(ws, spec, rec, stack)


def _stack_done(ws: Path, spec: dict, rec: dict, stack):
    """The columns as built, with the engineer's fixes at the spots, and what is written of them beside the wall."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    from meshpipeline.engines.bodyfit import spot_fill as SF
    V, n, first = stack.V, int(spec.get("layers") or 0), float(spec.get("first_m") or 0.0) * MM
    SF.shape(ws, stack, spec, rec)
    SF.note_heights(ws, stack, spec)
    if spec.get("wrapped") and n > 0:
        rec["first_cells"] = PL.first_cells(stack, first)
        try:
            np.save(ws / STACK_TOPS_FILE, stack.heights(np.arange(len(V)))[:, -1] * (stack.s > 0))
        except OSError:
            pass
    return stack


#: CFDREQ-64 on the hex core: layers on the faces the engineer chose (engineer/routes/hexcore._layer_groups)
RULE_GROUPS = "CFDREQ-64"


def _ascii_triangles(path: Path) -> np.ndarray | None:
    try:
        v = [list(map(float, ln.split()[1:4])) for ln in path.read_text().splitlines()
             if ln.strip().startswith("vertex")]
    except OSError:
        return None
    return np.asarray(v, dtype=float).reshape(-1, 3, 3) if v and len(v) % 3 == 0 else None


def group_counts(spec: dict, n: int) -> set[int]:
    """CFDREQ-64: the layer counts the groups (and the rest of the wall) ask, over 0 and at most `n`."""
    got = {min(int(g.get("count") or 0), n) for g in spec.get("layer_groups") or [] if g.get("file")}
    got.add(min(int(spec.get("layers_rest") or 0), n))
    got.discard(0)
    return got


def group_layers(ws: Path, spec: dict, V: np.ndarray, T: np.ndarray, *, first: float, growth: float, n: int,
                 rec: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None:
    """CFDREQ-64, LAYERS ON CHOSEN FACES (spec["layer_groups"]: {faces, count, first_m, growth, file};
    spec["layers_rest"] on the rest of the wall): per wall node (V in mm) (its count, (nv, 2) its group's own first
    layer in mm and growth, bare), and per wall triangle its group (the index in
    spec["layer_groups"], -1 for the rest of the wall). A wall triangle takes the group whose faces it
    lies on (cfd_layers_here.on_picked); a node the largest count of its triangles and that triangle's first layer and
    growth, so a chosen face is covered to its edges and the stack steps down on the face beside it. The stack is
    planned from the thickest first layer at the fastest growth asked (`first`, `growth`): each column holds its own
    group's stack cut at its count (prism_layers.own_heights), so every group's count, first layer and growth are the
    ones asked, and a column a step lower keeps its full neighbour's levels. None with no groups."""
    from meshpipeline.engines import cfd_layers_here as LH
    from meshpipeline.engines.bodyfit import prism_layers as PL
    groups = [g for g in spec.get("layer_groups") or [] if g.get("file")]
    if not groups or n <= 0 or not len(T) or first <= 0:
        return None
    T = np.asarray(T, dtype=np.int64)
    tri = np.asarray(V, dtype=float)[T] * 1e-3
    diag = float(np.ptp(tri.reshape(-1, 3), axis=0).max())
    rest_first = float(spec.get("layers_rest_first_m") or 0.0) * MM or first
    cnt = np.full(len(T), int(spec.get("layers_rest") or 0), dtype=np.int64)
    fst = np.full(len(T), rest_first)
    # each group's own growth (the engineer's layers per face group); the wall's where a group gives none
    grw = np.full(len(T), float(spec.get("layers_rest_growth") or growth))
    rows = []
    tri_group = np.full(len(T), -1, dtype=np.int64)
    for gi, g in enumerate(groups):
        P = _ascii_triangles(Path(ws) / str(g["file"]))
        on = LH.on_picked(tri, P, diag=diag) if P is not None else np.zeros(len(T), dtype=bool)
        tri_group[on] = gi
        cnt[on] = int(g.get("count") or 0)
        fst[on] = float(g.get("first_m") or 0.0) * MM or first
        grw[on] = float(g.get("growth") or growth)
        rows.append({"id": g.get("id"), "faces": g.get("faces"), "count": int(g.get("count") or 0),
                     "wall_triangles": int(on.sum())})
    cnt = np.clip(cnt, 0, n)
    node = np.zeros(len(V), dtype=np.int64)
    for k in range(3):
        np.maximum.at(node, T[:, k], cnt)
    # a node's first layer is that of its largest-count triangle (sorted by node, then count: the last of each node)
    node_first = np.full(len(V), first)
    node_growth = np.full(len(V), growth)
    nodes, c3, f3, g3 = T.ravel(), np.repeat(cnt, 3), np.repeat(fst, 3), np.repeat(grw, 3)
    o = np.lexsort((c3, nodes))
    last = np.r_[nodes[o][1:] != nodes[o][:-1], True]
    node_first[nodes[o][last]] = f3[o][last]
    node_growth[nodes[o][last]] = g3[o][last]
    own = np.column_stack([np.where(node > 0, node_first, 0.0), node_growth])
    rec["layer_groups"] = {"rule": RULE_GROUPS, "groups": rows, "rest": int(spec.get("layers_rest") or 0),
                           "bare_nodes": int((node == 0).sum()), "nodes": int(len(V)), "own_stack_rule": PL.RULE_OWN_STACK}
    return node, own, node == 0, tri_group


def group_taper(spec: dict, stack, bare: np.ndarray, tri_group: np.ndarray, rec: dict) -> None:
    """CFDREQ-64 amended, THE TAPER'S FACTS per group (rec["layer_groups"]["groups"] rows, the route reads them):
    taper_mm - the band's width along the wall from the border (its columns beside the bare faces) to where the
    group's full stack stands behind it (the farthest such point); first_min_mm / first_max_mm - the thinnest and thickest
    first layer in that band (the asked first layer when there is no band); border - the groups whose faces it comes
    down to ({"group", "faces", "count"}). Never raises: the stack is as built."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    try:
        lg = rec.get("layer_groups")
        rows = lg.get("groups") if isinstance(lg, dict) else None
        groups = [g for g in spec.get("layer_groups") or [] if g.get("file")]
        if not rows or len(rows) != len(groups):
            return
        V, T = stack.V, np.asarray(stack.T, dtype=np.int64)
        tri_group = np.asarray(tri_group, dtype=np.int64)
        bare = np.asarray(bare, dtype=bool)
        E = PL._edges(T)
        d = PL.wall_distance(V, E, bare)
        live = stack.s > 0
        line = np.zeros(len(V), bool)
        line[E[bare[E[:, 0]] & live[E[:, 1]], 1]] = True
        line[E[bare[E[:, 1]] & live[E[:, 0]], 0]] = True
        d_line = PL.wall_distance(V, E, line)
        hz = stack.heights(np.arange(len(V)))
        counts = [min(int(g.get("count") or 0), stack.n) for g in groups]
        rest = {"group": "rest", "faces": list(spec.get("layers_rest_faces") or []),
                "count": int(spec.get("layers_rest") or 0)}
        # each column's full stack: its group's own (first layer, growth) at its group's count (the largest of its
        # triangles'), whatever lowered it
        tri_cnt = np.where(tri_group >= 0, np.asarray(counts, dtype=np.int64)[np.maximum(tri_group, 0)],
                           min(rest["count"], stack.n))
        node_cnt = np.zeros(len(V), dtype=np.int64)
        for k in range(3):
            np.maximum.at(node_cnt, T[:, k], tri_cnt)
        full = np.zeros(len(V))
        own = np.asarray(stack.own, dtype=float) if stack.own is not None else np.zeros((len(V), 2))
        tops: dict[tuple[float, float, int], float] = {}
        for i in np.flatnonzero((own[:, 0] > 0) & (node_cnt > 0)):
            key = (float(own[i, 0]), max(float(own[i, 1]), 1.0), int(node_cnt[i]))
            if key not in tops:
                tops[key] = float(PL.stack_heights(*key)[-1])
            full[i] = tops[key]
        low = (stack.s > 0) & (hz[:, -1] < full * (1.0 - 1e-3))
        reach = float(stack.record.get("taper_rise") or PL.TAPER_RISE)
        for gi, (g, row) in enumerate(zip(groups, rows, strict=True)):
            mine = np.zeros(len(V), bool)
            mine[T[tri_group == gi].ravel()] = True
            # the bare faces this group meets: its nodes' other triangles, of a group (or the rest) with fewer layers
            near = np.zeros(len(T), bool)
            near[np.flatnonzero((mine[T]).any(axis=1))] = True
            others = sorted({int(x) for x in tri_group[near] if int(x) != gi})
            border = []
            for o in others:
                c = rest["count"] if o < 0 else counts[o]
                if c < counts[gi]:
                    border.append(rest if o < 0 else {"group": groups[o].get("id"), "faces": groups[o].get("faces"),
                                                      "count": c})
            # the band: its columns the taper holds under their full stack (closer to the border than (1 - foot) x
            # full height / rise, prism_layers.taper_caps) - not the columns other rules lowered elsewhere
            band = mine & low & np.isfinite(d) & (PL.STEP_FOOT * full + reach * d_line < full * (1.0 - 1e-3))
            first = float(g.get("first_m") or 0.0) * MM
            if band.any():
                f = hz[band, 1]
                # where the full stack begins behind the band: its full columns next to it, the farthest from the
                # border (the band's own farthest column when none stands full next to it)
                nb = np.zeros(len(V), bool)
                nb[E[band[E[:, 0]], 1]] = True
                nb[E[band[E[:, 1]], 0]] = True
                nb &= mine & live & ~low & ~band & np.isfinite(d_line)
                width = float(d_line[nb].max()) if nb.any() else float(d_line[band].max())
                row.update(taper_mm=round(width, 3), first_min_mm=round(float(f.min()), 4),
                           first_max_mm=round(float(f.max()), 4), taper_nodes=int(band.sum()))
            else:
                row.update(taper_mm=0.0, first_min_mm=round(first, 4), first_max_mm=round(first, 4), taper_nodes=0)
            row["border"] = border
        lg["taper_rule"] = PL.RULE_TAPER
        lg["taper_rise"] = reach
        lg["taper_slope_deg"] = round(float(np.degrees(np.arctan(reach))), 2)
    except Exception as exc:  # noqa: BLE001 - the record only; the stack is as built
        print(f"[layers] the groups' taper was not recorded ({type(exc).__name__}: {exc})", flush=True)


def group_cover(ws: Path, spec: dict) -> dict:
    """CFDREQ-64, THE COVER OF LAYERS ON CHOSEN FACES, measured on the built mesh (cfd_layers_here.measure): per group
    {group, faces, asked, wall_faces, median, full_pct, any_pct}, the rest of the wall the same, and the stack kept
    where it was asked - layer_coverage_pct / layer_area_full_pct / layer_area_any_pct over the groups' own faces, each
    against its own count (a wall asked for none is never counted short of a stack). {} with no groups."""
    import shutil

    from meshpipeline.engines import cfd_layers_here as LH
    from meshpipeline.engines import layer_walls as LW
    groups = [g for g in spec.get("layer_groups") or [] if g.get("file")]
    if not groups:
        return {}
    ws = Path(ws)
    tri = ws / "constant" / "triSurface"
    asks = [(g.get("id"), g.get("faces") or [], int(g.get("count") or 0), g["file"]) for g in groups]
    if spec.get("layers_rest_file"):
        asks.append(("rest", spec.get("layers_rest_faces") or [], int(spec.get("layers_rest") or 0),
                     spec["layers_rest_file"]))
    rows: list[dict] = []
    covers: list[dict] = []
    full = anyl = there = area = 0.0
    for gid, faces, count, name in asks:
        src = ws / str(name)
        if not src.is_file() or not faces:
            continue
        stem = Path(str(name)).stem
        tri.mkdir(parents=True, exist_ok=True)
        if src.resolve() != (tri / f"{stem}.stl").resolve():
            shutil.copy2(src, tri / f"{stem}.stl")
        got = LH.measure(ws, stem, max(count, 1)) or {}
        row = {"group": gid, "faces": list(faces), "asked": count, "wall_faces": got.get("faces")}
        if "median" in got:
            row.update(median=int(got["median"]),
                       full_pct=round(100.0 * float(got["full_share"]), 1) if count else None,
                       any_pct=round(100.0 * float(got["any_share"]), 1))
            if count and got.get("growth") is not None:
                row.update(first_mm=round(float(got.get("first_m") or 0.0) * 1e3, 4),
                           growth=round(float(got["growth"]), 3),
                           stack_mm=round(float(got.get("stack_m") or 0.0) * 1e3, 4))
            if count > 0:
                a = float(got.get("area_m2") or 0.0)
                full += a * float(got["full_share"])
                anyl += a * float(got["any_share"])
                there += a * float(got["mean"]) / count
                area += a
                covers.append(got.get("cover") or {})
        rows.append(row)
    out: dict = {"layer_group_cover": rows, "layer_cover_basis": "the chosen faces, each against its own count"}
    if area > 0:
        out.update(layer_coverage_pct=round(100.0 * there / area, 2), layer_area_full_pct=round(100.0 * full / area, 2),
                   layer_area_any_pct=round(100.0 * anyl / area, 2))
        out["layer_group_walls"] = LW.together(covers)
    return out


def group_thin_words(ws: Path, spec: dict) -> tuple[str, list[dict]]:
    """LAD-cfd-tmp39 on layers on chosen faces: each group's stack judged on its own faces against its own count and
    planned depth (the whole wall against the tallest stack read a 5-on-the-top, 3-on-the-bottom plan as thin):
    (the problem sentence naming the faces, or "", the per-group built records)."""
    from meshpipeline.engines import cfd_layers_here as LH
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.layer_census import built_layers, census
    words: list[str] = []
    rows: list[dict] = []
    growth = float(spec.get("layer_growth") or 1.2)
    for g in spec.get("layer_groups") or []:
        n, first = int(g.get("count") or 0), float(g.get("first_m") or 0.0)
        if n <= 0 or not g.get("file") or first <= 0:
            continue
        stem = Path(str(g["file"])).stem
        got = LH.faces_on(ws, stem)
        if got is None or not len(got[0]):
            continue
        per, _why = census(Path(ws) / "constant" / "polyMesh", n, {"on": got[0]}, planned_first_m=first)
        # (the planned depth at the group own growth, not at the stack fastest)
        bl = built_layers(per, n, planned_stack_m=P.stack_height(first, float(g.get("growth") or growth), n))
        if not bl:
            continue
        faces = ", ".join(str(f) for f in g.get("faces") or [])
        rows.append({"group": g.get("id"), "faces": g.get("faces"), **bl})
        w = P.thin_layers_words(bl)
        if w:
            words.append(w.replace("on this mesh", f"on {faces}").replace("of the wall", f"of {faces}"))
    return " ".join(words), rows


def wrap(ws: Path, spec: dict, rec: dict) -> int:
    """LAD-cfd-30, THE WRAP STAGE: the staged file's triangles (input.stl, metres) wrapped into one clean closed wall
    (cad/alpha_wrap, WRAP-1..6), written as the wall surface every route reads (SURFACE_STL, mm). WRAP_REFUSED with the
    words in the record when no clean wall can be made."""
    import shutil

    from meshpipeline.cad.alpha_wrap.stage import WALL_FILE, run_wrap_wall
    from meshpipeline.cad.alpha_wrap.wrap import WrapRefused
    info: dict = spec["wrap"] if isinstance(spec.get("wrap"), dict) else {}
    from meshpipeline.cad.alpha_wrap import watched as WA
    WA.NOTE_IN[0] = Path(ws)
    try:
        out = run_wrap_wall(ws / "input.stl", ws / WRAP_DIR, hmax_mm=float(spec["wall_m"]) * MM,
                            hmin_mm=float(spec["min_m"]) * MM, timeout_s=float(info.get("seconds") or 2400.0),
                            reason=str(info.get("reason") or ""),
                            # WALL-tmp34: the wall gets what its size field asks; only counts cap it (no time fit)
                            cap=wall_count_cap(spec),
                            # LAD-cfd-tmp14: a body on the ground - the wall cut at the floor, open along the contact
                            floor=floor_mm(spec),
                            # LAD-cfd-tmp15: a triangle file that is one clean closed surface is re-meshed, not wrapped
                            direct=str(info.get("reason") or "") == "stl" and not info.get("chosen"),
                            only_direct=not info.get("chosen"),
                            # WALL-tmp9: the retry one wrap size coarser after a wall that could not be meshed
                            alpha_min_mm=float(info.get("alpha_min_mm") or 0.0) or None,
                            log=lambda line: print(line, flush=True),
                            # ENG-tmp2: the user's "finer at the edges" on the wrapped wall too
                            edge_scale=float(spec.get("edge_scale") or 1.0))
    except WrapRefused as exc:
        rec.update(wrap=exc.record, why=exc.words)
        if not info.get("chosen"):
            places, n = WS.file_places(ws)
            di = exc.record.get("direct") or {}
            places = places + WS.of_points(di.pop("at_mm", None) or [])
            rec["spot"] = WS.spot("triangles", (
                "the wall made from the part's own triangles could not be made clean: "
                + str(di["fell_back"]).removeprefix("the wrapped wall could not be made clean ") if di.get("fell_back") else
                f"the triangle file is not one clean closed surface: {di.get('why') or exc.words}"), places, open_rims=n)
        return WRAP_REFUSED
    shutil.copyfile(ws / WRAP_DIR / WALL_FILE, ws / SURFACE_STL)
    if str(info.get("reason") or "") == WRAP_FACES and (ws / FACES_WHY_FILE).exists():
        try:
            # the faces that sent the part here, said with the delivered wall
            out["reason_words"] = str(json.loads((ws / FACES_WHY_FILE).read_text()).get("words") or "") or None
        except (OSError, ValueError):
            pass
    rec.update(wrap=out, triangles=int(out.get("wall_triangles") or 0), closed=True)
    if spec.get("ground"):
        # ...and the box round it (the floor less the footprint), as the grounded CAD stage writes it
        from meshpipeline.engines.bodyfit.wrap_floor import box_round_wall
        rc = box_round_wall(ws, spec, rec)
        if rc:
            from meshpipeline.cad.alpha_wrap.words import refused_words
            why = str(rec.get("why") or "the floor round the wrapped body could not be laid")
            out.update(refused=why, words=refused_words(why))
            rec["wrap"] = out
            return WRAP_REFUSED
    return 0


#: WALL-tmp2: a memory bound under this many wall triangles is not applied (the plan's own cells already pass the
#: machine; a coarser wall cannot help route P, which says so itself)
MEM_FIT_MIN_TRIANGLES = 100_000


def _memory_fit(spec: dict | None, room: float | None = None) -> int | None:
    """WALL-tmp2 + WALL-tmp33: the most wall triangles whose layers route P holds in the plan machine's memory
    (`room`, _memory_plan_room(spec) when None); None when there are no layers or the bound is under
    MEM_FIT_MIN_TRIANGLES (the plan alone fills the machine; route P says so itself)."""
    layers = int((spec or {}).get("layers") or 0)
    if spec is None or layers <= 0:
        return None
    room = _memory_plan_room(spec) if room is None else room
    if room is None:
        return None
    plan = max(float(spec.get("estimated_cells") or 0.0), 0.0)
    if spec.get("hexcore"):
        # WALL-tmp4: with the cube fill route P writes the band round the layers, P_BAND_PER_TRIANGLE a wall
        # triangle - the plan's tetrahedra-everywhere count (larger as the cell ceiling rises) does not bind
        n = int((float(room) - P_MEM_FLOOR) / (P_MEM_PER_CELL * (layers + P_BAND_PER_TRIANGLE)))
    else:
        n = int((float(room) - P_MEM_FLOOR - P_MEM_PER_CELL * plan) / (P_MEM_PER_CELL * layers))
    return n if n >= MEM_FIT_MIN_TRIANGLES else None


#: WALL-tmp34 (cad/alpha_wrap/remesh.RULE_COUNT): the wall gets the triangles its size field asks for, held only by
#: counts (wall_count_cap); no time fit, no wall target, no step-aside after the first pass (the old time fit's switch
#: was removed in the clean-out, 20 Dec)
RULE_COUNT = "WALL-tmp34"
#: the cubes' share of the ceiling taken before the wall exists: 0. The hex core's octree is built after the wall and
#: its count is not known here (the plan's estimated_cells is tetrahedra everywhere and does not stand for it), so the
#: whole ceiling goes to the layers and the band; the delivered mesh is still checked against the ceiling after it.
CUBES_BEFORE_WALL = 0.0


def wall_ceiling(spec: dict | None) -> int:
    """WALL-tmp34: the cells the whole mesh may have - the plan's budget (the cells built without asking, or the count
    or ceiling the user typed, which wins either way: engines/bodyfit/driver), else plan.cell_ceiling."""
    from meshpipeline.engines.bodyfit import plan as P
    n = int((spec or {}).get("budget") or 0)
    return n if n > 0 else int(P.cell_ceiling(spec))


def wall_count_cap(spec: dict | None, room: float | None = None) -> dict:
    """WALL-tmp34, THE COUNT RULE: the most wall triangles the plan's counts allow - (a) the whole mesh's planned cells
    within the ceiling: (ceiling - cubes) / (layers + P_BAND_PER_TRIANGLE), the layer prisms and the band of
    tetrahedra round them measured per wall triangle; (b) route P's memory on the plan's machine (_memory_fit, never
    the box). Numbers of the plan only: the same spec gives the same cap on any box, at any load."""
    spec = spec or {}
    layers = max(int(spec.get("layers") or 0), 0)
    per = float(layers) + P_BAND_PER_TRIANGLE
    ceiling = wall_ceiling(spec)
    cubes = CUBES_BEFORE_WALL
    by_cells = max(1, int((float(ceiling) - cubes) / per))
    mem = _memory_fit(spec, room)
    allowed, by = (mem, "memory") if mem is not None and mem < by_cells else (by_cells, "cells")
    return {"rule": RULE_COUNT, "allowed": int(allowed), "by": by, "ceiling": int(ceiling), "cubes": cubes,
            "layers": layers, "cells_per_triangle": per, "by_cells": by_cells, "memory": mem}


def floor_mm(spec: dict) -> tuple[int, float, int] | None:
    """A body on the ground: (axis, the floor's place in millimetres, +1 when the fluid is on the floor's + side)."""
    g = spec.get("ground") or {}
    if not g:
        return None
    return int(g["axis"]), float(g["at_m"]) * MM, (1 if g["side"] == "min" else -1)


def _give_back_memory() -> None:
    """Freed memory handed back to the machine (glibc keeps a freed heap for itself otherwise: gmsh's mesh, cleared,
    still counted against the stage through the stitch). Nothing where there is no glibc."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def fill_from_gmsh(gmsh, P: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """(points: the stack's P then gmsh's own nodes, gmsh's tetrahedra into them, how many gmsh nodes are the stack's).
    gmsh may renumber nodes as it meshes: its nodes are matched to the stack's points by position (the surface nodes
    are ours, to the last digit), and the rest are the filler's own."""
    from scipy.spatial import cKDTree
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    xyz = xyz.reshape(-1, 3)
    tags = tags.astype(np.int64)
    span = float(np.ptp(P, axis=0).max()) or 1.0
    # only a match within the tolerance matters: the search stops there (the far field's nodes, nowhere near the
    # wall, took 33 s to place against the stack's points on 00047627; the same matches either way)
    dist, near = cKDTree(P).query(xyz, k=1, distance_upper_bound=2e-9 * span)
    extra = dist > 1e-9 * span
    gidx = np.full(int(tags.max()) + 1, -1, dtype=np.int64)
    gidx[tags[~extra]] = near[~extra]
    gidx[tags[extra]] = len(P) + np.arange(int(extra.sum()))
    Pall = np.vstack([P, xyz[extra]])
    et, _e, en = gmsh.model.mesh.getElements(3)
    tets = np.zeros((0, 4), dtype=np.int64)
    for k, conn in zip(et, en, strict=True):
        if int(k) == 4:
            tets = gidx[conn.astype(np.int64).reshape(-1, 4)]
    return Pall, tets, int((~extra).sum())


#: LAD-cfd-19's quality pass on route P's tetrahedra (the plain fill and the hex core's band): gmsh's own optimiser runs
#: after the fill, the layer top and every other surface held; its result is kept only when it is worse in nothing and
#: better in something - tetrahedra with no height, faces past 85 degrees, faces past 70, the worst face
#: (prism_layers.fill_angles: the fill's own faces and those it stands on the layer top with). Netgen's ran after it
#: until 22 Dec: 41 s a time on one core, kept 3 times in 29 and never for the worst face (76 degrees became 81).
#: On a fill of at most this many tetrahedra (each judge holds the fill's faces, about 0.4 KB a tetrahedron; a bigger
#: fill keeps the stage's memory for the stitch, 00116175: 15 M tetrahedra)
FILL_PASS_MAX_TETS = 4_000_000


#: LAD-cfd-19 amended (2 Dec): the worst face of a kept fill may rise while it stays under this (degrees) - the faces
#: past it are counted on their own. A step with fewer faces past 70 was thrown away when its worst face rose at all:
#: kp505 (lab, 2 Dec) came out with 68 faces past 70 instead of 89 once that rise was allowed, none past 85 either way
FILL_WORST_OK = 85.0


def fill_better(cand: tuple, score: tuple) -> bool:
    """LAD-cfd-19's judge of one optimiser's fill against the best so far, each scored (flat tetrahedra, faces past
    85, faces past 70, the worst face): kept when no count is worse and the fill is better in something - a count, or
    the worst face. The worst face may rise as long as it stays under FILL_WORST_OK."""
    counts, best = tuple(cand[:3]), tuple(score[:3])
    if any(a > b for a, b in zip(counts, best, strict=True)):
        return False
    worst, was = float(cand[3]), float(score[3])
    if worst > was and worst >= FILL_WORST_OK:
        return False
    return counts != best or worst < was


def kept_fill(gmsh, stack, rec: dict, size: float, ws: Path | None = None) -> tuple[np.ndarray, np.ndarray, int]:
    """The fill round the layers we build ourselves: gmsh's own optimiser judged (_optimised_fill), then the steep faces it
    leaves put right where they are (LAD-cfd-tmp98)."""
    from meshpipeline.engines.bodyfit.straighten import straighten
    from meshpipeline.engines.mark_rework import LIMITS
    Pall, tets, matched = _optimised_fill(gmsh, stack, rec, size, ws)
    Pall, rec["fill_straightened"] = straighten(Pall, tets, bar_deg=LIMITS["non_orthogonality"][1])
    return Pall, tets, matched


def _optimised_fill(gmsh, stack, rec: dict, size: float, ws: Path | None = None) -> tuple[np.ndarray, np.ndarray, int]:
    """fill_from_gmsh after gmsh's own optimiser, kept only when better (the judge above) and only when the fill's
    boundary is the same surface as before; `size` the fill's cell on the layer top (a tetrahedron under
    BAND_HEIGHT_FLOOR of it has no height). The record says what it did (fill_quality_pass)."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    from meshpipeline.engines.bodyfit.hexcore_band import boundary_faces_count, flat_tets
    P = stack.points()
    best = fill_from_gmsh(gmsh, P)

    def judge(f):
        a = PL.fill_angles(f[0], f[1], stack)
        return (flat_tets(f[0], f[1], size), int((a > 85).sum()), int((a > 70).sum()),
                round(float(a.max()) if len(a) else 0.0, 3))
    if len(best[1]) > FILL_PASS_MAX_TETS:
        rec["fill_quality_pass"] = [{"skipped": f"{len(best[1])} tetrahedra, over {FILL_PASS_MAX_TETS}"}]
        return best
    score = judge(best)
    out: list = [{"made": list(score)}]
    rec["fill_quality_pass"] = out
    if ws is not None:
        from meshpipeline.engines.bodyfit.spot_fill import note_made
        note_made(ws, len(best[1]), "gmsh's own optimiser")
    t = time.monotonic()
    try:
        with heard(gmsh):
            gmsh.model.mesh.optimize("")
    except Exception as exc:  # noqa: BLE001 - an optimiser that stops leaves the fill as it was
        out.append({"method": "gmsh", "stopped": str(exc)[:80]})
        return best
    cand = fill_from_gmsh(gmsh, P)
    # the fill's boundary must be the same surface, every surface node the stack's own as before
    same = cand[2] == best[2] and boundary_faces_count(cand[1]) == boundary_faces_count(best[1])
    sc = judge(cand) if same else None
    keep = sc is not None and fill_better(sc, score)
    out.append({"method": "gmsh", "score": list(sc) if sc else "boundary moved", "kept": keep,
                "s": round(time.monotonic() - t, 1)})
    return cand if keep else best


def _fill_and_write(gmsh, ws: Path, spec: dict, stack, inner_tag: int, rec: dict) -> bool:
    """Route P after the tetrahedra: prisms + tetrahedra stitched into constant/polyMesh (metres), after the judged
    quality pass (kept_fill). False: the stitch would not fit the machine (_stitch_fits; the reason is in the
    record)."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    Pall, tets, matched = kept_fill(gmsh, stack, rec, float(spec["wall_m"]) * MM, ws)
    rec["filler_nodes_matched"] = matched
    # gmsh's own copy of the mesh is not needed again: it goes before the stitch (on the heat sink 00025560 gmsh
    # held 1.7 GB through the stitch, the stage's peak)
    gmsh.clear()
    _give_back_memory()
    if not _stitch_fits(len(tets) + int(stack.prism_live().sum()), rec, tets=len(tets),
                        layer_cells=int(stack.layered.sum()), layers=int(stack.n), spec=spec):
        return False
    nv = len(stack.V)
    lo = np.asarray(spec["domain_min"], float) * MM
    hi = np.asarray(spec["domain_max"], float) * MM
    tol = 1e-6 * float((hi - lo).max())
    ax, sign = int(spec["flow_axis"]), int(spec.get("flow_sign") or 1)
    split_io = bool(spec.get("inlet_name") and spec.get("outlet_name"))
    names = [spec["wall_name"], *( [spec["inlet_name"], spec["outlet_name"]] if split_io else []), spec["far_name"]]
    types = ["wall"] + ["patch"] * (len(names) - 1)
    far_idx = len(names) - 1
    floor = floor_mm(spec)
    if floor is not None:
        names.append(str(spec["ground"]["name"]))
        types.append("wall")

    def patch_of(rows):
        rows = np.asarray(rows)
        wall = np.where(rows < 0, 0, rows) < nv
        on_wall = (wall | (rows < 0)).all(axis=1)
        F = np.where(rows < 0, rows[:, :1], rows)
        c = Pall[F].mean(axis=1)
        out = np.full(len(rows), far_idx)
        if split_io:
            upf = np.abs(c[:, ax] - (lo[ax] if sign > 0 else hi[ax])) < tol
            dnf = np.abs(c[:, ax] - (hi[ax] if sign > 0 else lo[ax])) < tol
            out[upf] = 1
            out[dnf] = 2
        onbox = (np.abs(c - lo) < tol).any(axis=1) | (np.abs(c - hi) < tol).any(axis=1)
        out[~onbox] = -1
        out[on_wall] = 0
        if floor is not None:
            # every corner on the floor: the ground (a wall face never lies in it - the body was cut there - and a
            # floor triangle whose corners are all on the contact would otherwise read as wall)
            out[(np.abs(Pall[F][:, :, floor[0]] - floor[1]) < tol).all(axis=1)] = len(names) - 1
        return out
    pm = ws / "constant" / "polyMesh"
    import shutil
    shutil.rmtree(pm, ignore_errors=True)
    res = PL.write_polymesh(pm, Pall, tets, stack.prisms(), stack.split_sides(), patch_of, names, types,
                            cells=stack.step_cells())
    rec.update({f"stitch_{k}": v for k, v in res.items()})
    rec["cells"] = res["cells"]
    rec["elements3d"] = {"Tetrahedron 4": res["tets"], "Prism 6": res["prisms"],
                         "layer cells (step bands merged)": res["layer_cells"]}
    return True


def _box_entities(gmsh, ws: Path, pts: np.ndarray, used: np.ndarray) -> dict[str, int]:
    """A grounded body's box (BOX_FILE) as discrete surfaces, one per patch: its nodes on the contact are the wall
    surface's own (`pts[used]`, gmsh tags used + 1, matched by position), the rest numbered after them."""
    from scipy.spatial import cKDTree
    Xb, Tb, code = read_box(ws)
    span = float(np.ptp(Xb, axis=0).max()) or 1.0
    dist, near = cKDTree(pts[used]).query(Xb, k=1)
    hit = dist <= 1e-9 * span
    tag_of = np.empty(len(Xb), dtype=np.int64)
    tag_of[hit] = used[near[hit]] + 1
    first = int(len(pts)) + 1
    tag_of[~hit] = first + np.arange(int((~hit).sum()))
    out: dict[str, int] = {}
    for k, name in enumerate(BOX_PATCHES):
        m = code == k
        if not m.any():
            continue
        tag = gmsh.model.addDiscreteEntity(2)
        if not out:
            gmsh.model.mesh.addNodes(2, tag, tag_of[~hit].tolist(), Xb[~hit].ravel().tolist())
        gmsh.model.mesh.addElementsByType(tag, 2, [], tag_of[Tb[m]].ravel().tolist())
        out[name] = tag
    return out


#: PLAN-cfd-9's growth into the air on route P's plain fill (LAD-cfd-19): from the layer top's OWN size - the size of
#: its nearest triangle - growing by the plan's growth rate per unit of distance, to the far-field size; never coarser
#: than the plan's wall cell grown the same way. gmsh's own extension from the boundary (MeshSizeExtendFromBoundary)
#: interpolates the boundary's sizes across the coarse first tetrahedra of the empty mesh, so on a wrapped wall (its
#: triangles far under the wall cell: board prop12 0.49 mm median against 1.25 mm) the wall's size reached metres into
#: the air: 20.1 M tetrahedra where the plan expected 0.54 M cells, the glider 46.3 M against the cube fill's 3.0 M


def region_fields(field, spec: dict, hfar: float, algorithm: int = 0) -> list[int]:
    """The engineer's refinement regions as gmsh fields (mm), on the wall and in the tetrahedra between the layers and the
    cubes: each its size inside, growing with the distance from it at the plan's own rate to the far size
    (engines/region_size), so no row of cells marks where it ends. `algorithm`: the volume filler they
    size (its tetrahedra come out coarser than its field), 0 a surface."""
    from meshpipeline.engines import region_size as RS
    out = []
    for r in spec.get("regions") or []:
        kind = next((k for k in RS.KINDS if r.get(k)), "")
        size = float(r.get("m") or 0.0) * MM
        if not kind or size <= 0:
            continue
        size = RS.field_for(size, algorithm) if algorithm else size
        try:
            out.append(RS.growing_field(field, {kind: [float(x) * MM for x in r[kind]]}, size, hfar,
                                        float(spec["growth_rate"])))
        except Exception:  # noqa: BLE001 - a region gmsh refuses leaves the fill as planned
            print(f"[fill] a refinement region gmsh would not take was left out: {r}", flush=True)
    return out


def fill_sizes(gmsh, spec: dict, inner: list[int], rec: dict, *, graded: bool, algorithm: int = 10,
               skin: tuple[np.ndarray, np.ndarray] | None = None) -> None:
    """The plain fill's sizes (PLAN-cfd-9): the plan's wall cell growing by its growth rate with the distance from
    `inner`, to the far-field size, finer in the near wake; with `graded` (route P) also from the inner
    surface's own triangles (_graded_from_wall) and nothing else - gmsh's extension from the boundary is off, as it
    would carry the boundary's sizes unchanged across its first, coarse tetrahedra. `skin`: the triangles the fill
    starts from, for HXT to put no point on (skin_side)."""
    h0, hmin, hfar = float(spec["wall_m"]) * MM, float(spec["min_m"]) * MM, float(spec["far_m"]) * MM
    f1 = gmsh.model.mesh.field.add("Distance")
    gmsh.model.mesh.field.setNumbers(f1, "SurfacesList", inner)
    f2 = gmsh.model.mesh.field.add("MathEval")
    gmsh.model.mesh.field.setString(f2, "F", f"min({hfar:.9g}, {h0:.9g} + {float(spec['growth_rate']):.9g}*F{f1})")
    fields = [f2]
    if graded:
        fields.append(_graded_from_wall(gmsh, spec, inner, rec))
    if spec.get("wake_min") and spec.get("wake_max"):
        wl = [v * MM for v in spec["wake_min"]]
        wh = [v * MM for v in spec["wake_max"]]
        fb = gmsh.model.mesh.field.add("Box")
        gmsh.model.mesh.field.setNumber(fb, "VIn", float(spec["wake_m"]) * MM)
        gmsh.model.mesh.field.setNumber(fb, "VOut", hfar)
        for key, v in zip(("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"), [*wl, *wh], strict=True):
            gmsh.model.mesh.field.setNumber(fb, key, v)
        gmsh.model.mesh.field.setNumber(fb, "Thickness", 0.5 * (wh[spec["flow_axis"]] - wl[spec["flow_axis"]]))
        fields.append(fb)
    fields += region_fields(gmsh.model.mesh.field, spec, hfar, algorithm)
    fm = gmsh.model.mesh.field.add("Min")
    gmsh.model.mesh.field.setNumbers(fm, "FieldsList", fields)
    from meshpipeline.engines.bodyfit import skin_side as SK
    if skin is not None and algorithm == SK.HXT:
        fm = SK.keep_off(gmsh, fm, *skin, rec)
    gmsh.model.mesh.field.setAsBackgroundMesh(fm)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
    gmsh.option.setNumber("Mesh.MeshSizeMax", hfar)
    from meshpipeline.engines.region_size import field_for
    gmsh.option.setNumber("Mesh.MeshSizeMin", min([hmin, *(field_for(float(r["m"]) * MM, algorithm) for r in spec.get("regions") or [] if r.get("m"))]))
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0 if graded else 1)


def _graded_from_wall(gmsh, spec: dict, inner: list[int], rec: dict) -> int:
    """The graded field (route P): gmsh's Extend field over `inner` - the nearest boundary triangle's size hb, then
    hb + (far - hb) x distance / reach, reach = (far - wall cell) / growth rate: from the wall cell the plan's own
    grading, from a finer triangle the same growth to within (far - hb) / (far - wall cell). Returns its tag."""
    g = float(spec["growth_rate"])
    h0, hfar = float(spec["wall_m"]) * MM, float(spec["far_m"]) * MM
    reach = max(hfar - h0, 0.0) / g if g > 0 else 0.0
    fe = gmsh.model.mesh.field.add("Extend")
    gmsh.model.mesh.field.setNumbers(fe, "SurfacesList", inner)
    gmsh.model.mesh.field.setNumber(fe, "DistMax", max(reach, h0))
    gmsh.model.mesh.field.setNumber(fe, "SizeMax", hfar)
    gmsh.model.mesh.field.setNumber(fe, "Power", 1.0)
    rec["fill_grading"] = {"rule": "PLAN-cfd-9", "growth": g, "reach_mm": round(reach, 4), "far_mm": round(hfar, 4),
                           "from": "the layer top's own triangles"}
    return fe


_PLC_POINT =re.compile(r"intersect at point \(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)")


def _plc_points(text: str) -> list[list[float]]:
    """The points gmsh's boundary check names in its output ("A segment and a facet intersect at point (x,y,z)",
    "Two facets intersect at point (x,y,z)"), each once."""
    return [list(p) for p in dict.fromkeys(tuple(float(m.group(i)) for i in (1, 2, 3))
                                           for m in _PLC_POINT.finditer(text))]


#: LAD-cfd-tmp22: the stop's place read from the nodes gmsh recorded with it, when its words name no point
RULE_ERROR_NODES = "LAD-cfd-tmp22"


def _error_nodes(gmsh) -> list[list[float]]:
    """LAD-cfd-tmp22: where gmsh's last stop was, from the nodes it recorded with it (getLastNodeError: "Invalid
    boundary mesh (overlapping facets)" names no point in its words), each once."""
    try:
        tags = list(dict.fromkeys(gmsh.model.mesh.getLastNodeError()))
    except Exception:  # noqa: BLE001 - an older gmsh, or nothing recorded
        return []
    out: dict[tuple, None] = {}
    for t in tags:
        try:
            xyz = gmsh.model.mesh.getNode(int(t))[0]
        except Exception:  # noqa: BLE001 - a node gmsh dropped since; the others still say where
            xyz = []
        if len(xyz) >= 3:
            out[tuple(float(x) for x in xyz[:3])] = None
    return [list(p) for p in out]


#: LAD-cfd-tmp60, THE LAST RUNG: the bare wall filled with plain tetrahedra and no layers - T by HXT, T1 by gmsh's
#: Delaunay filler (engines/bodyfit/last_rung)
LAST_RUNG_ROUTES = ("T", "T1")
#: the routes whose plain fill is gmsh's Delaunay filler (the rest: HXT)
DELAUNAY_FILL_ROUTES = ("P1", "T1")


#: LAD-cfd-tmp76: a fill that stops naming no point ("two exactly self-intersecting facets") is placed by the surface it
#: was given - its pairs folded flat and its slivers (wall_spot_mend's definitions, the wall stage's WALL-tmp37) - so the
#: stop names the spot: route P lowers the columns there, the last rung mends the wall there
RULE_FLAT_SPOTS = "LAD-cfd-tmp76"
#: the ways a stopped fill is placed that go through the whole surface; what gmsh names itself is the first fault it met
BY_COLUMNS = "the layers' columns, before the fill"
LOOKED_THROUGH = ("crossings", RULE_FLAT_SPOTS, BY_COLUMNS)


def flat_spots(X: np.ndarray, T: np.ndarray, h: float | None = None) -> list[list[float]]:
    """LAD-cfd-tmp76: the centres (mm) of the surface's slivers and of the worse triangle of each pair folded flat."""
    from meshpipeline.engines.bodyfit import wall_spot_mend as WM
    T = np.asarray(T, np.int64)
    if not len(T):
        return []
    bad = WM.bad_triangles(np.asarray(X, float), T, h)
    return np.asarray(X, float)[T[bad]].mean(axis=1).tolist()


def _flat_spots_filler(stack, rec: dict) -> list[list[float]]:
    try:
        P, F = stack.filler_surface()
        pts = flat_spots(P, F)
    except Exception as exc:  # noqa: BLE001 - a look that fails names nothing; the stop stands as it was
        rec["flat_spots_why"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return []
    rec["flat_spots_filler"] = int(len(pts))
    return pts


def _flat_spots_gmsh(gmsh, rec: dict) -> list[list[float]]:
    try:
        X, T = _wall_mesh(gmsh, None)
        used = np.unique(T)
        pts = flat_spots(X, T) if len(used) else []
    except Exception as exc:  # noqa: BLE001 - as above
        rec["flat_spots_why"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return []
    rec["flat_spots_surface"] = int(len(pts))
    return pts


def _all_filled(gmsh) -> None:
    """A FILLER THAT MADE NOTHING HAS FAILED, whatever it said: gmsh's Delaunay filler ends without an error on a volume
    it found no way into, and the empty mesh was only missed at the join, two steps on (22 Dec, two cylinders)."""
    from meshpipeline.engines.bodyfit.fill_skin import volumes
    asked = volumes(gmsh)
    empty = sum(not len(gmsh.model.mesh.getElementTypes(3, v)) for v in asked)
    if empty:
        raise RuntimeError(f"the filler ended with no cells in {empty} of the {len(asked)} volumes")


#: what a stop for grown layers that fold says of itself in the record (spot_fill reads it: a stop in the layers)
LAYERS_FOLD = "layers_fold"


def stop_where_no_layers_stand(ws: Path, spec: dict, V: np.ndarray, T: np.ndarray, U: np.ndarray, s: np.ndarray, heights: np.ndarray,
                               bad: np.ndarray, rec: dict) -> None:
    """GROWN LAYERS THAT CANNOT STAND STOP BEFORE THE FILL, with every place, how high they were left there and why. `U`, `s`:
    the columns as gmsh is given them (grown_layers.columns), kept for a fix at one place to stand on."""
    from meshpipeline.engines.bodyfit import spot_fill as SF
    SF.note_columns(ws, spec, V, T, s, np.concatenate([[0.0], heights]), way=U / np.maximum(s, 1e-300)[:, None])
    if not len(bad):
        return
    rec[LAYERS_FOLD] = int(len(bad))
    place_stop(rec, V[T[bad]].mean(axis=1).tolist(), BY_COLUMNS)
    raise RuntimeError(f"the wall layers cannot stand over {len(bad):,} of the wall's {len(T):,} triangles: "
                       + ("the wall turns so sharply there that no direction leads away from all of its faces"
                          if rec.get("bl_nodes_no_direction") else
                          "their cells fold or run into each other even at the first layer's own height"))


def _generate_named(gmsh, rec: dict, stack=None) -> None:
    """gmsh's 3-D mesh, once. When it stops, where: the points it named, else the nodes it recorded, else the flat spots of the
    surface it was given (route P: of the layer `stack`'s filler surface)
    (rec["fill_points_mm"], place_stop). The stop is raised as it was: nothing is lowered or filled again here. gmsh's own
    words reach the log as it says them (heard)."""
    try:
        with heard(gmsh) as words:
            gmsh.model.mesh.generate(3)
        _all_filled(gmsh)
    except Exception:
        said = _plc_points(words.text)
        nodes = [] if said else _error_nodes(gmsh)
        flat = [] if said or nodes else (_flat_spots_filler(stack, rec) if stack is not None else []) or _flat_spots_gmsh(gmsh, rec)
        pts = said or nodes or flat
        # (its skin is measured with it: spot_fill.name_a_place)
        if pts:
            place_stop(rec, pts, "gmsh's words" if said else RULE_ERROR_NODES if nodes else RULE_FLAT_SPOTS)
        raise


def volume(ws: Path, spec: dict, route: str, rec: dict) -> int:
    import gmsh
    grounded = bool(spec.get("ground"))
    if grounded and route in ("A", "A2"):
        rec["why"] = ("gmsh's own layers cannot end on the ground (their side would cut the floor's mesh); route A is "
                      "not run on a body on the ground")
        return FAILED
    from meshpipeline.engines.bodyfit import fill_skin as FS
    from meshpipeline.engines.bodyfit import spot_fill as SF
    if route in P_ROUTES and not _p_fits(ws, spec, rec):
        return FAILED
    if route in P_ROUTES:
        note_stage(ws, "layers", "adding wall layers")
    stack = layered_wall(ws, spec, rec) if route in P_ROUTES else None
    # THE FILL, for the live line (engines/mesher_stage; the cubes said their own: hexcore_block.build_core)
    note_stage(ws, "cells", route)
    _give_back_memory()
    rec["fill_threads"] = _volume_threads(spec)
    rec["fill_threads_rule"] = RULE_FILL_THREADS
    _start(gmsh, rec["fill_threads"])
    layer_vols: list[int] = []
    try:
        gmsh.model.add("vol")
        geo = gmsh.model.geo
        box_tags: dict[str, int] = {}
        if stack is not None:
            # route P: the filler starts from the stack's closed surface, its nodes numbered as the stack's points
            Pp, F = stack.filler_surface()
            used = np.unique(F)
            base = [(2, t) for t in add_bodies(gmsh, Pp, F)]
            if grounded and not HEXCORE[0]:
                box_tags = _box_entities(gmsh, ws, Pp, used)
        elif grounded:
            # the wall as the surface stage left it (open along the contact), and the box meshed with it
            Vw, Tw = _read_wall(ws)
            base = [(2, t) for t in add_bodies(gmsh, Vw, Tw)]
            if not HEXCORE[0]:
                # (the hex core's band closes on its own piece of floor: engines/bodyfit/hexcore_band)
                box_tags = _box_entities(gmsh, ws, Vw, np.arange(len(Vw)))
        elif route in ("A", "A2"):
            gmsh.merge(str(ws / SURFACE_STL))       # (gmsh's own layers grow from one surface)
            base = list(gmsh.model.getEntities(2))
        else:
            base = [(2, t) for t in add_bodies(gmsh, *_read_wall(ws))]
        hfar = spec["far_m"] * MM
        lo = [v * MM for v in spec["domain_min"]]
        hi = [v * MM for v in spec["domain_max"]]
        inner = [s[1] for s in base]
        grown = None
        if route in ("A", "A2") and int(spec.get("layers") or 0) > 0:
            from meshpipeline.engines.bodyfit import grown_layers as GL
            n, g, h1 = int(spec["layers"]), float(spec["layer_growth"]), float(spec["first_m"]) * MM
            hs = np.cumsum(h1 * g ** np.arange(n))
            rec["layer_total_mm"] = float(hs[-1])
            gmsh.option.setNumber("Geometry.ExtrudeReturnLateralEntities", 0)
            grown = _grow(gmsh, base[0][1], hs, rec, ws, spec, route == "A2")
            vidx = GL.view(gmsh, grown.tags.tolist(), gmsh.model.getCurrent(), grown.U)
            e = geo.extrudeBoundaryLayer(base, [1] * n, hs.tolist(), True, False, vidx)
            inner = [x[1] for x in e if x[0] == 2]
            layer_vols = [x[1] for x in e if x[0] == 3]

        def skin() -> tuple[np.ndarray, np.ndarray]:
            """Every triangle the fill starts from; the top of layers gmsh grows itself where its columns will end."""
            X, T = _wall_mesh(gmsh, None)
            if grown is None:
                return X, T
            return np.vstack([X, grown.V + grown.U * grown.H[-1]]), np.vstack([T, grown.T + len(X)])

        def fill() -> None:
            """The layers gmsh grows itself, where it does, and the fill; where it stopped is recorded."""
            # (the surfaces as the fill is given them, on disk before it starts: a filler that goes silent names nothing)
            SF.note_fill_surface(ws, *_wall_mesh(gmsh, None), rec, FS.of(gmsh, layer_vols))
            try:
                _generate_named(gmsh, rec, stack)
            finally:            # (gmsh makes the layers' top with its 2-D mesh, before the fill can stop. Never that mesh by
                if layer_vols:                          # itself first: it numbers the nodes again, and the heights then miss them)
                    SF.note_tops(ws, gmsh, base[0][1], inner[0])
            if grown is not None:
                GL.keep_first(gmsh, grown, rec)
        if HEXCORE[0]:
            # LAD-cfd-23: the air past a thin band is the hex core's cubes - the band closes on their join, not the box
            # (on a body on the ground, and on its own piece of the floor where the cut reached it)
            from meshpipeline.engines.bodyfit.hexcore_band import close_on_join
            return close_on_join(gmsh, ws, spec, route, rec, base=base, inner=inner, layer_vols=layer_vols, stack=stack, generate=fill,
                                 skin=skin)
        fc: dict = {}
        if grounded:
            # the wall and the box are one closed boundary (the body stands on the floor)
            vfl = geo.addVolume([geo.addSurfaceLoop([*inner, *box_tags.values()])])
            geo.synchronize()
        else:
            p = {}
            for i in range(2):
                for j in range(2):
                    for k in range(2):
                        p[i, j, k] = geo.addPoint([lo, hi][i][0], [lo, hi][j][1], [lo, hi][k][2], hfar)

            def face(corners):
                ls = [geo.addLine(p[a], p[b]) for a, b in zip(corners, corners[1:] + corners[:1], strict=True)]
                return geo.addPlaneSurface([geo.addCurveLoop(ls)])
            fc = {(0, 0): face([(0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1)]),
                  (0, 1): face([(1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0)]),
                  (1, 0): face([(0, 0, 0), (0, 0, 1), (1, 0, 1), (1, 0, 0)]),
                  (1, 1): face([(0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1)]),
                  (2, 0): face([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]),
                  (2, 1): face([(0, 0, 1), (0, 1, 1), (1, 1, 1), (1, 0, 1)])}
            geo.removeAllDuplicates()
            geo.synchronize()
            vfl = geo.addVolume([geo.addSurfaceLoop(list(fc.values())), geo.addSurfaceLoop(inner)])
            geo.synchronize()
        # HXT, except route P1: route P again with gmsh's Delaunay filler, for a fill HXT stopped on (the rotor,
        # lab 30 Nov: a memory fault inside HXT on the layer top)
        # (the filler the engineer chose holds on every way of growing the layers: gmsh's own, route A, has no name for it)
        algorithm = 1 if route in DELAUNAY_FILL_ROUTES else SF.filler(spec)
        fill_sizes(gmsh, spec, inner, rec, graded=stack is not None, algorithm=algorithm, skin=skin())
        SF.fill_by(gmsh, ws, rec, algorithm)
        gmsh.option.setNumber("Mesh.Optimize", 1)
        ax, sign = int(spec["flow_axis"]), int(spec.get("flow_sign") or 1)
        up, down = (ax, 0) if sign > 0 else (ax, 1), (ax, 1) if sign > 0 else (ax, 0)
        gmsh.model.addPhysicalGroup(2, [s[1] for s in base], name=spec["wall_name"])
        if grounded:
            names = {"ground": spec["ground"]["name"], "far": spec["far_name"],
                     "inlet": spec.get("inlet_name"), "outlet": spec.get("outlet_name")}
            for key, tag_ in box_tags.items():
                gmsh.model.addPhysicalGroup(2, [tag_], name=str(names[key]))
        elif spec.get("inlet_name") and spec.get("outlet_name"):
            sides = [fc[(d, s)] for d in range(3) for s in range(2) if d != ax]
            gmsh.model.addPhysicalGroup(2, [fc[up]], name=spec["inlet_name"])
            gmsh.model.addPhysicalGroup(2, [fc[down]], name=spec["outlet_name"])
            gmsh.model.addPhysicalGroup(2, sides, name=spec["far_name"])
        else:
            sides = [fc[(d, s)] for d in range(3) for s in range(2) if d != ax]
            gmsh.model.addPhysicalGroup(2, [fc[up], fc[down], *sides], name=spec["far_name"])
        gmsh.model.addPhysicalGroup(3, [vfl, *layer_vols], name="fluid")
        t = time.monotonic()
        fill()
        if stack is None:
            # (route P's fill: at the end of kept_fill, after gmsh's own optimiser)
            from meshpipeline.engines.bodyfit.straighten import straighten_in
            from meshpipeline.engines.mark_rework import LIMITS
            rec["fill_straightened"] = straighten_in(gmsh, [vfl], LIMITS["non_orthogonality"][1])
        rec["volume_s"] = round(time.monotonic() - t, 1)
        types = {}
        for et, etags in zip(*gmsh.model.mesh.getElements(3)[:2], strict=True):
            types[gmsh.model.mesh.getElementProperties(int(et))[0]] = int(len(etags))
        rec["elements3d"] = types
        rec["cells"] = int(sum(types.values()))
        if stack is not None:
            # the tetrahedra on the layer top: the judged quality pass (kept_fill) runs inside the write
            t = time.monotonic()
            ok = _fill_and_write(gmsh, ws, spec, stack, base[0][1], rec)
            rec["optimise_and_write_s"] = round(time.monotonic() - t, 1)
            return 0 if ok else FAILED
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        gmsh.option.setNumber("Mesh.Binary", 0)
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.option.setNumber("Mesh.ScalingFactor", 1.0 / MM)
        gmsh.write(str(ws / f"bodyfit_{route}.msh"))
        return 0
    except Exception:
        # (the surface gmsh was given, for the spot's pictures - and for its place, where nothing named one)
        try:
            SF.name_a_place(ws, spec, rec, *_wall_mesh(gmsh, None), FS.of(gmsh, layer_vols))
        except Exception as exc2:  # noqa: BLE001 - said; the stop stands as it was
            rec["name_a_place_why"] = f"{type(exc2).__name__}: {str(exc2)[:160]}"
        raise
    finally:
        gmsh.finalize()


def main(argv: list[str]) -> int:
    ws, stage = Path(argv[0]), argv[1]
    if len(argv) > 2 and argv[2].isdigit():
        THREADS[0] = int(argv[2])
    HEXCORE[0] = "hexcore" in argv[3:]
    spec = json.loads((ws / "bodyfit_spec.json").read_text())
    rec: dict = {"stage": stage}
    t0 = time.monotonic()
    rc = FAILED
    leave_marks(ws, stage)
    heard_by.tells = lambda words: note_stage(ws, "cells", stage, words=words)
    try:
        if stage == "surface":
            cad = json.loads((ws / "bodyfit_cad.json").read_text())
            rc = surface(ws, spec, cad, rec)
        elif stage == "wrap":
            rc = wrap(ws, spec, rec)
        else:
            rc = volume(ws, spec, stage, rec)
    except Exception as exc:  # noqa: BLE001 - the stage's failure is its record; the runner decides
        rec["why"] = f"gmsh stopped: {type(exc).__name__}: {str(exc)[:300]}"
        # WALL-tmp1: where it stopped (the last calls), so a failure is classed by its place, not only its words
        import traceback
        rec["where"] = [f"{f.name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-3:]]
        rc = FAILED
    rec["ok"] = rc == 0
    rec["seconds"] = round(time.monotonic() - t0, 1)
    _record(ws, stage, rec)
    print("BODYFIT", json.dumps(rec, default=float), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
