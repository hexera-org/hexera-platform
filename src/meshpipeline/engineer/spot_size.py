# Responsibility: HOW BIG THE FAULT IS WHERE A BUILD STOPPED (Areen, 22 Dec: Opus gets the places, the facts and pictures; a
#   0.7 mm hole was told as a point and drawn 48 mm wide, and Opus read the drawing's own gap as the fault): each place of a
#   stop gets its size across, in mm, and what that was measured from, whatever mesher and step it was.
# Owns: finding the fault itself at a place - the open rim, the triangles that pass through each other, the cell faces the
#   mesh check named - on what the stopped step had, and keeping its lines for the pictures (FAULT).
# Boundaries: it measures and names nothing as a cause. A place where only a point is known says so.
# Collaborates with: engineer/session.py (_reaches_opus: every stop passes here), engineer/spot_pictures.py (what the step had, the pictures).
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

#: the faults' own lines beside a stopped build
FAULT = "spot_fault.npz"
#: the lists of a stop that hold places
LISTS = ("places", "faults_of_that_surface")
RIM, CROSS, NAMED = "open edges (one triangle only)", "triangles that pass through each other", "cell faces the mesh check named"
#: what a size was measured on, one and several
MEASURED = {RIM: ("open edge (one triangle only)", RIM), NAMED: ("cell face the mesh check named", NAMED),
            CROSS: ("line along which two triangles pass through each other", "lines along which two triangles pass through each other")}
#: more points than this are measured by the outermost of them alone
PAIRS = 1500


def widest(P: np.ndarray) -> float:
    """The distance between the farthest two of these points."""
    from scipy.spatial.distance import pdist
    P = np.unique(np.asarray(P, float).reshape(-1, 3), axis=0)
    if len(P) > PAIRS:
        k = np.arange(PAIRS // 2) + 0.5                              # (the outermost points in evenly spread directions)
        z, a = 1.0 - 2.0 * k / len(k), k * np.pi * (1.0 + 5.0 ** 0.5)
        way = np.stack([np.sqrt(1.0 - z * z) * np.cos(a), np.sqrt(1.0 - z * z) * np.sin(a), z])
        P = P[np.unique((P @ way).argmax(axis=0))]
    return float(pdist(P).max()) if len(P) > 1 else 0.0


def open_rims(X: np.ndarray, T: np.ndarray) -> list[np.ndarray]:
    """The open rims of a surface, each as its edges (n, 2, 3); none of one whose triangles mostly hang on no other."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]).astype(np.int64), axis=1)
    e = e[e[:, 0] != e[:, 1]]
    key, n = np.unique(e[:, 0] * len(X) + e[:, 1], return_counts=True)
    once = key[n == 1]
    if not len(once) or len(once) > 2 * len(T):
        return []
    u = np.stack([once // len(X), once % len(X)], axis=1)
    ids, k = np.unique(u, return_inverse=True)
    k = k.reshape(-1, 2)
    _n, of = connected_components(coo_matrix((np.ones(len(k)), (k[:, 0], k[:, 1])), shape=(len(ids),) * 2), directed=False)
    rim = of[k[:, 0]]
    order = np.argsort(rim, kind="stable")
    return [X[u[on]] for on in np.split(order, np.flatnonzero(np.diff(rim[order])) + 1)]


def _touch(lo: np.ndarray, hi: np.ndarray, box: np.ndarray, room: float) -> np.ndarray:
    return ((lo <= box[3:] + room) & (hi >= box[:3] - room)).all(axis=-1)


def named_faces(case: Path, points_mm: np.ndarray, cell_mm: float) -> list[np.ndarray]:
    """The faces of a finished flow mesh whose middles the mesh check gave, each as its corners (mm)."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines import cfd_cell_measures as CM
    if not len(points_mm) or not cell_mm or not CM.fits(case)[0]:
        return []
    m = CM.read(case)
    if m is None:
        return []
    P, first = np.asarray(m["points"], float) * 1e3, np.asarray(m["start"], np.int64)
    # (the faces that start in a room near a point, found by the grid the rooms make: one pass over the mesh)
    room = 4.0 * cell_mm
    base = P.min(axis=0) - 2.0 * room
    n = np.floor((P.max(axis=0) - base) / room).astype(np.int64) + 3

    def at(ijk: np.ndarray) -> np.ndarray:
        return (ijk[..., 0] * n[1] + ijk[..., 1]) * n[2] + ijk[..., 2]
    here = np.floor((points_mm - base) / room).astype(np.int64)
    rooms = np.unique(at(here[:, None] + np.stack(np.meshgrid(*[[-1, 0, 1]] * 3, indexing="ij"), axis=-1).reshape(1, -1, 3)))
    verts = np.asarray(m["verts"], np.int64)
    near = np.flatnonzero(np.isin(at(np.floor((P[verts[first]] - base) / room).astype(np.int64)), rooms))
    if not len(near):
        return []
    size = np.asarray(m["size"], np.int64)
    corners = [P[verts[first[f]:first[f] + size[f]]] for f in near]
    off, k = cKDTree(np.array([c.mean(axis=0) for c in corners])).query(points_mm)
    return [corners[i] for i in np.unique(k[off <= 0.1 * np.array([widest(corners[i]) for i in k])])]


def _crossing(X: np.ndarray, T: np.ndarray, told: list[dict[str, Any]], reach: list[float]) -> list[tuple[np.ndarray, np.ndarray]]:
    """The pairs of triangles that pass through each other at these places: (the points where they do, the two triangles)."""
    from scipy.spatial import cKDTree

    from meshpipeline.cad.crossings import find_crossings
    mid = X[T].mean(axis=1)
    out = np.linalg.norm(X[T] - mid[:, None], axis=2).max(axis=1)
    off, k = cKDTree(np.array([p["at_mm"] for p in told], float)).query(mid)
    at = np.flatnonzero(off <= 2.0 * out + np.asarray(reach)[k])
    if len(at) < 2:
        return []
    ids, t = np.unique(T[at], return_inverse=True)
    got = find_crossings(X[ids], t.reshape(-1, 3), tolerance=1e-7 * float(np.linalg.norm(np.ptp(X, axis=0))))
    if not got.count:
        return []
    two = X[T[at[np.asarray(got.pairs, np.int64).reshape(-1, 2)]]]                             # (n, 2, 3, 3)
    where = _meet(two[:, 0], two[:, 1])
    return [(w[np.isfinite(w[:, 0])], pair) for w, pair in zip(where, two, strict=True) if np.isfinite(w[:, 0]).any()]


def _meet(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """Where the sides of one triangle of each pair go through the other (n, 6, 3); nan where they do not."""
    out = np.full((len(A), 6, 3), np.nan)
    for j, (U, V) in enumerate(((A, B), (B, A))):
        n = np.cross(V[:, 1] - V[:, 0], V[:, 2] - V[:, 0])
        for i in range(3):
            p, q = U[:, i], U[:, (i + 1) % 3]
            a, b = np.einsum("ij,ij->i", n, p - V[:, 0]), np.einsum("ij,ij->i", n, q - V[:, 0])
            on = (a * b <= 0) & (a != b)
            x = p + np.divide(a, a - b, out=np.zeros(len(a)), where=on)[:, None] * (q - p)
            for k in range(3):
                on &= np.einsum("ij,ij->i", n, np.cross(V[:, (k + 1) % 3] - V[:, k], x - V[:, k])) >= -1e-9 * np.einsum("ij,ij->i", n, n)
            out[on, 3 * j + i] = x[on]
    return out


def _off(p: np.ndarray, lines: np.ndarray) -> float:
    """How far a place is from the nearest of these segments (n, 2, 3)."""
    a, d = lines[:, 0], lines[:, 1] - lines[:, 0]
    t = np.clip(np.einsum("ij,ij->i", p - a, d) / np.maximum(np.einsum("ij,ij->i", d, d), 1e-300), 0.0, 1.0)
    return float(np.linalg.norm(a + t[:, None] * d - p, axis=1).min())


def _is_at(kind: str, P: np.ndarray, lines: np.ndarray, p: np.ndarray, reach: float, tol: float) -> bool:
    """Whether this fault is the one at a place: the place's own points lie on it, or the place is the middle of its rim (a
    surface left open on purpose has rims too, and a place inside one is not at it)."""
    if kind == RIM and float(np.linalg.norm((P.min(axis=0) + P.max(axis=0)) / 2 - p)) <= widest(P) / 4:
        return True
    if _off(p, lines) <= reach + tol:
        return True
    if kind != CROSS:
        return False
    from meshpipeline.cad.nearest_triangle import _from
    return bool(_from(p, lines[:, 0].reshape(-1, 3, 3)).min() <= reach + tol)


def _loop(c: np.ndarray) -> np.ndarray:
    return np.stack([c, np.roll(c, -1, axis=0)], axis=1)


def _reaches(told: list[dict[str, Any]], every: np.ndarray) -> list[float]:
    """How far round each place its own points lie: half the size it came with, else to the farthest of the stop's points
    that are nearest to it."""
    from scipy.spatial import cKDTree
    out = [float(p.get("across_mm") or 0.0) / 2 for p in told]
    if len(every) > 1:
        off, k = cKDTree(np.array([p["at_mm"] for p in told], float)).query(every)
        for i, p in enumerate(told):
            if not out[i] and int(p.get("how_many") or 1) > 1:
                out[i] = float(off[k == i].max(initial=0.0))
    return out


def _came_with(p: dict[str, Any]) -> str:
    """What a size the step gave itself is of, by what stands beside it."""
    return ("corner to corner of the box round its open rim" if p.get("rim_mm") else
            "corner to corner of the box round that face" if p.get("wall_face") else
            "corner to corner of the box round that body" if p.get("reaches_out_mm") is not None else
            "twice as far as the farthest of its points lies from their middle")


def measure(out: Path, spot: dict[str, Any], surface: tuple[Any, ...] | None, *, finished: bool = False
            ) -> dict[str, Any]:
    """The stop with the size of the fault beside each of its places, and the faults' lines kept beside the build."""
    rows = {k: [dict(p) for p in spot.get(k) or []] for k in LISTS}
    if not rows["places"]:
        rows["places"] = [{"at_mm": p} for p in spot.get("at_mm") or []]
    told = [p for k in LISTS for p in rows[k] if p.get("at_mm")]
    if not told:
        return spot
    every = np.asarray(spot.get("all_mm") or [p["at_mm"] for p in told], float).reshape(-1, 3)
    X, T = (np.asarray(surface[0], float), np.asarray(surface[1], np.int64)) if surface is not None else (np.zeros((0, 3)), np.zeros((0, 3), np.int64))
    on_surface, reach = bool(len(T)) and not finished, _reaches(told, every)
    faults: list[tuple[str, np.ndarray, np.ndarray]] = [(RIM, r.reshape(-1, 3), r) for r in open_rims(X, T)] if on_surface else []
    if finished:
        faults = [(NAMED, c, _loop(c)) for c in named_faces(Path(out) / "case", every, float(
            spot.get("wall_cell_there_mm") or spot.get("wall_cell_asked_mm") or spot.get("triangles_there_mm") or 0.0))]
    elif on_surface and any(not p.get("rim_mm") for p in told):
        faults += [(CROSS, w, np.concatenate([_loop(c) for c in pair])) for w, pair in _crossing(X, T, told, reach)]
    f_lo = np.array([f[2].min(axis=(0, 1)) for f in faults]).reshape(-1, 3)
    f_hi = np.array([f[2].max(axis=(0, 1)) for f in faults]).reshape(-1, 3)
    lines: list[np.ndarray] = []
    kinds: list[str] = []
    for p, r in zip(told, reach, strict=True):
        at = np.asarray(p["at_mm"], float)
        near = np.array([*(at - r), *(at + r)])
        tol = 1e-3 * r + 1e-3                                         # (a place is written to the micrometre or so)
        here = [f for f in (faults[k] for k in np.flatnonzero(_touch(f_lo, f_hi, near, tol))) if _is_at(f[0], f[1], f[2], at, r, tol)] if faults else []
        lines += [f[2] for f in here]
        kinds += [f[0] for f in here]
        if p.get("across_is"):
            continue                                                  # (the step measured the fault itself)
        mm, was = widest(np.vstack([f[1] for f in here])) if here else 0.0, float(p.get("across_mm") or 2.0 * r)
        if mm and mm >= was * 0.5:
            n = {kind: sum(len(f[2]) if kind == RIM else 1 for f in here if f[0] == kind) for kind in dict.fromkeys(f[0] for f in here)}
            p["across_mm"] = float(f"{mm:.4g}")
            p["across_is"] = "between the farthest two points of its " + " and ".join(f"{k:,} {MEASURED[kind][k > 1]}" for kind, k in n.items())
        elif was:
            p["across_mm"], p["across_is"] = float(f"{was:.4g}"), _came_with(p)
        else:
            p.pop("across_mm", None)
            p["across_is"] = "not known: only this point is"
    if lines:
        with open(Path(out) / FAULT, "wb") as fh:
            np.savez(fh, lines=np.concatenate(lines), kinds=np.array(list(dict.fromkeys(kinds))))
    return {**spot, **{k: v for k, v in rows.items() if v}}


def lines_of(out: Path) -> tuple[np.ndarray, list[str]]:
    """The faults' lines as kept (n, 2, 3), and what they are."""
    try:
        with np.load(Path(out) / FAULT, allow_pickle=False) as z:
            return z["lines"], [str(k) for k in z["kinds"]]
    except (OSError, ValueError, KeyError):
        return np.zeros((0, 2, 3)), []


__all__ = ["CROSS", "FAULT", "LISTS", "NAMED", "RIM", "lines_of", "measure", "named_faces", "open_rims", "widest"]
