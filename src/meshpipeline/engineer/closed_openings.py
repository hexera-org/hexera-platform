# Responsibility: THE OPENINGS OF THE PART THAT WERE CLOSED FOR A FLOW MESH: where each is, how large, who closed it, and
#                 the lid that belongs there - so a mesh's wall across one is held to that lid and not to the bore behind
#                 it, and the record names it.
# Owns: places() (what the run's own files say was closed), lids() (each one's rim found on the CAD, and the lid over it).
# Boundaries: the lid is read off the CAD alone, never off what the build made: a closed opening whose rim is not found gets
#             no lid, and a wall that stands off its lid, or bulges from it, is off its place like any other wall. It closes
#             nothing and judges nothing.
# Collaborates with: engineer/cad_gap.py (holds a flow mesh's wall to these lids beside the CAD, and measures how far it is
#                    off each), engines/workspace_facts.py (the openings closed on the card or by Opus), the stagings'
#                    records and the fluid solid's (those the build closed), engineer/session.py (the record).
"""A CLOSED OPENING IS A WALL THE CAD DOES NOT HAVE.

Two of a valve's ports open into one passage; the user closes the second on the card. The mesh then has a wall across
that port, and the nearest place of the CAD to the middle of it is the bore's side, half a diameter away: a sound mesh was
told "off the CAD by 5.92 mm" (23 Dec, a 12 mm port). The wall belongs on the lid: the flat piece inside the opening's
rim. So each closed opening's rim is looked for on the CAD, at the place that was closed: the closed run of the CAD's own
edges round it that has its size."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

#: the closed openings in a build's facts and numbers
KEY = "closed_openings"
#: whose decision a closed opening is
USER, OPUS, BUILD = "the user, on the card", "Opus", "the build"
#: the stagings' records that name what was closed beyond the card: the hex core's and the OpenFOAM meshers', Netgen's,
#: and the shared staging's own
STAGINGS = ("bodyfit_staging.json", "netgen_staging.json", "_internal_stls/internal_surface.json")
#: two places are one opening when they are nearer than this share of its size
SAME = 0.25
#: a rim lies at the place that was closed within this share of the opening's size (and the place's own last digit)
AT_ITS_PLACE, ROUNDED_MM = 0.02, 0.01
#: the rim's area is the closed opening's within this ratio (a slot told by its width and height has round ends)
SAME_SIZE = 0.8
#: a flat rim's nodes are in one plane within this share of its size
FLAT = 1e-3
#: a rim that is not flat (a hole through a pipe's side) leaves its plane by at most this share of its size
SADDLE = 0.35
#: an edge of the CAD: two faces meet there, or its triangles turn by more than this
CREASE = math.cos(math.radians(20.0))
#: edges that turn round one axis agree on it within this
ONE_AXIS = math.cos(math.radians(2.0))
#: at most this many edges are asked which way they turn
VOTES = 1500


@dataclass
class Lid:
    """One closed opening's lid: its triangles (mm), and how far a sound lid may leave them (a rim that is not flat)."""
    place: dict[str, Any]
    tri: np.ndarray
    off: float


def _row(at: Any, area: Any, by: str, name: str = "") -> dict[str, Any] | None:
    try:
        p, a = [float(v) for v in at], float(area)
    except (TypeError, ValueError):
        return None
    if len(p) != 3 or not a > 0.0 or not all(map(math.isfinite, [*p, a])):
        return None
    return {"at_mm": p, "area_mm2": a, "closed_by": by, **({"name": name} if name else {})}


def _json(path: Path) -> dict[str, Any]:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _by_the_build(folder: Path) -> list[dict[str, Any] | None]:
    rows = [s for f in STAGINGS for s in (_json(folder / f).get("sealed") or {}).get("undeclared_openings") or []]
    rows += _json(folder / "bodyfit_fluid.json").get("sealed_at") or []
    return [_row([1000.0 * float(v) for v in s.get("centroid") or ()], 1e6 * float(s.get("area") or 0.0), BUILD)
            for s in rows if isinstance(s, dict)]


def places(folder: str | Path) -> list[dict[str, Any]]:
    """Every opening closed for the mesh made in `folder`, each once: [{"at_mm", "area_mm2", "closed_by", "name"?}] - those
    of the card and those Opus closed since, then those the build closed itself. "or_at": where the build's own record has
    the same one, when that is another place of its mouth."""
    from meshpipeline.engines.workspace_facts import read_closed_holes
    folder = Path(folder)
    rows: list[dict[str, Any] | None] = []
    for h in read_closed_holes(folder):
        w, t, d = (float(h.get(k) or 0.0) for k in ("width_mm", "height_mm", "diameter_mm"))
        rows.append(_row(h["near_mm"], w * t or math.pi * d * d / 4.0, OPUS if h.get("by") == "opus" else USER,
                         str(h.get("name") or "")))
    out: list[dict[str, Any]] = []
    for r in filter(None, [*rows, *_by_the_build(folder)]):
        one = next((q for q in out if math.dist(r["at_mm"], q["at_mm"]) <= SAME * _across(max(r["area_mm2"], q["area_mm2"]))), None)
        if one is None:
            out.append(r)
        elif math.dist(r["at_mm"], one["at_mm"]) > AT_ITS_PLACE * _across(one["area_mm2"]) + ROUNDED_MM:
            # (closed at another edge of the same mouth: the inner one of its chamfer, say)
            one.setdefault("or_at", []).append({k: r[k] for k in ("at_mm", "area_mm2")})
    return out


def of_build(build: str | Path) -> list[dict[str, Any]]:
    """places() for the build kept in `build` (builds/bN): its own case, else the run's folder."""
    build = Path(build)
    return places(build / "case") or (places(build.parents[2]) if len(build.parents) > 2 else [])


def _across(area: float) -> float:
    return 2.0 * math.sqrt(area / math.pi)


def lids(closed: list[dict[str, Any]], X: np.ndarray, T: np.ndarray, face: np.ndarray | None = None) -> list[Lid]:
    """The lid of each closed opening whose rim is found on the part's surface (nodes mm, triangles, the CAD face each is
    on)."""
    if not closed or not len(T):
        return []
    P = np.asarray(X, float)[np.asarray(T, np.int64)]
    lo, hi = P.min(axis=1), P.max(axis=1)
    out = []
    for c, where in ((q, w) for q in closed for w in (q, *q.get("or_at", []))):
        at, size = np.asarray(where["at_mm"], float), _across(where["area_mm2"])
        # (a long slot's ends are farther from its middle than a round hole of its area reaches)
        for reach in (0.75 * size, 3.0 * size):
            near = ((lo <= at + reach) & (hi >= at - reach)).all(axis=1)
            rim = _rim(P[near], None if face is None else np.asarray(face)[near], at, where["area_mm2"], size, reach)
            if rim is not None:
                loop, off = rim
                fan = np.stack([np.repeat(loop.mean(axis=0)[None], len(loop), axis=0), loop, np.roll(loop, -1, axis=0)], axis=1)
                out.append(Lid(c, fan, off))
                break
    return out


def _rim(P: np.ndarray, face: np.ndarray | None, at: np.ndarray, area: float, size: float, reach: float
         ) -> tuple[np.ndarray, float] | None:
    """The run of the CAD's edges that goes once round `at`, there and of that area: its corners in order, and how far it
    leaves its own plane."""
    got = _edges(P, face, at, reach, 1e-6 * size)
    if got is None:
        return None
    X, ends, sharp = got
    X = X - at
    flat = _flat_rim(X, ends, area, size)
    if flat is not None:
        return flat + at, 0.0
    saddle = _saddle_rim(X, ends[sharp], area, size)
    return None if saddle is None else (saddle[0] + at, saddle[1])


def _edges(P: np.ndarray, face: np.ndarray | None, at: np.ndarray, reach: float, same: float
           ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """The CAD's edges within `reach` of a place: their nodes (one where faces meet), their two ends, and which of them are
    creases (or free) and not only where one smooth face goes over into the next."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    if not len(P):
        return None
    pts = P.reshape(-1, 3)
    pair = cKDTree(pts).query_pairs(same, output_type="ndarray")
    n = len(pts)
    _k, node = connected_components(coo_matrix((np.ones(len(pair)), (pair[:, 0], pair[:, 1])), shape=(n, n)), directed=False)
    X = np.zeros((int(node.max()) + 1, 3))
    X[node] = pts
    t = node.reshape(-1, 3)
    normal = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-300)[:, None]
    ends = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    of = np.tile(np.arange(len(t)), 3)
    whole = (ends[:, 0] != ends[:, 1]) & (np.linalg.norm(X[ends] - at, axis=2) <= reach).all(axis=1)
    ends, of = ends[whole], of[whole]
    if not len(ends):
        return None
    edge, back, count = np.unique(ends, axis=0, return_inverse=True, return_counts=True)
    back = back.reshape(-1)
    order = np.argsort(back, kind="stable")
    first = np.concatenate([[0], np.cumsum(count)[:-1]])
    a = of[order[first]]
    turned, other = count == 1, np.zeros(len(edge), bool)
    dot = np.einsum("ij,ij->i", normal[of], normal[a[back]])
    # (a file's triangles may be wound either way: only how far the two planes are apart counts)
    np.logical_or.at(turned, back, np.abs(dot) < CREASE)
    if face is not None:
        np.logical_or.at(other, back, face[of] != face[a[back]])
    rim = turned | other
    return X, edge[rim], turned[rim]


def _flat_rim(X: np.ndarray, ends: np.ndarray, area: float, size: float) -> np.ndarray | None:
    a, b = X[ends[:, 0]], X[ends[:, 1]]
    turn = np.cross(b - a, (a + b) / 2.0)
    length, arm = np.linalg.norm(b - a, axis=1), np.linalg.norm((a + b) / 2.0, axis=1)
    strong = np.nonzero(np.linalg.norm(turn, axis=1) > 0.1 * length * np.maximum(arm, 1e-300))[0]
    if len(strong) > VOTES:
        strong = strong[np.argsort(-length[strong], kind="stable")[:VOTES]]
    unit = turn[strong] / np.linalg.norm(turn[strong], axis=1)[:, None]
    left = np.ones(len(strong), bool)
    # THE AXIS IS THE ONE THE EDGES ROUND THE PLACE TURN ABOUT: each edge's own, the one most of their length agrees on first
    agree = np.abs(unit @ unit.T) >= ONE_AXIS
    for _try in range(3):
        if not left.any():
            return None
        k = int(np.argmax(np.where(left, agree @ (length[strong] * left), -1.0)))
        mine = agree[k] & left
        axis = (unit[mine] * (np.sign(unit[mine] @ unit[k]) * length[strong][mine])[:, None]).sum(axis=0)
        left &= ~agree[k]
        got = _in_planes(X, ends, axis / np.linalg.norm(axis), area, size)
        if got is not None:
            return got
    return None


def _in_planes(X: np.ndarray, ends: np.ndarray, axis: np.ndarray, area: float, size: float) -> np.ndarray | None:
    """The rim in a plane across `axis` at the place: the nearest plane that has one of the opening's size."""
    along = X @ axis
    s = along[ends]
    mid = s.mean(axis=1)
    rows = np.nonzero((np.abs(s[:, 0] - s[:, 1]) <= FLAT * size) & (np.abs(mid) <= AT_ITS_PLACE * size + ROUNDED_MM))[0]
    if not len(rows):
        return None
    rows = rows[np.argsort(mid[rows], kind="stable")]
    levels = np.split(rows, np.nonzero(np.diff(mid[rows]) > FLAT * size)[0] + 1)
    u = np.cross(axis, np.eye(3)[int(np.abs(axis).argmin())])
    u /= np.linalg.norm(u)
    flat = np.column_stack([X @ u, X @ np.cross(axis, u)])
    for level in sorted(levels, key=lambda r: abs(float(mid[r].mean()))):
        best: tuple[float, list[int]] | None = None
        for loop, held in _round_the_place(flat, ends[level]):
            like = min(held, area) / max(held, area)
            if like >= SAME_SIZE and (best is None or like > best[0]):
                best = (like, loop)
        if best is not None:
            return X[best[1]]
    return None


def _round_the_place(Q: np.ndarray, ends: np.ndarray) -> list[tuple[list[int], float]]:
    """The closed runs of edges (in the plane) that go once round the origin, the nearest first: (corners in order, the area
    they hold). Each is the edge of the piece of the plane on the origin's side of an edge the origin sees in one direction."""
    a, b = Q[ends[:, 0]], Q[ends[:, 1]]
    look = np.array([math.cos(0.7321), math.sin(0.7321)])
    side_a, side_b = look[0] * a[:, 1] - look[1] * a[:, 0], look[0] * b[:, 1] - look[1] * b[:, 0]
    cut = np.nonzero((side_a > 0) != (side_b > 0))[0]
    t = side_a[cut] / (side_a[cut] - side_b[cut])
    far = (a[cut] + t[:, None] * (b[cut] - a[cut])) @ look
    cut = cut[far > 0][np.argsort(far[far > 0], kind="stable")]
    meets: dict[int, list[int]] = {}
    for p, q in ends.tolist():
        meets.setdefault(p, []).append(q)
        meets.setdefault(q, []).append(p)
    out: list[tuple[list[int], float]] = []
    seen: set[tuple[int, int]] = set()
    for k in cut.tolist():
        p, q = (int(v) for v in ends[k])
        if Q[p][0] * Q[q][1] - Q[p][1] * Q[q][0] < 0:
            p, q = q, p                     # (the origin on its left)
        if (p, q) in seen:
            continue
        start, loop = (p, q), []
        for _step in range(2 * len(ends) + 1):
            seen.add((p, q))
            loop.append(p)
            back = math.atan2(*(Q[p] - Q[q])[::-1])
            # (the next edge clockwise from the one it came by keeps that piece of the plane on the left)
            turn = {r: (back - math.atan2(*(Q[r] - Q[q])[::-1])) % (2.0 * math.pi) or 2.0 * math.pi for r in meets[q]}
            p, q = q, min(turn, key=lambda r: turn[r])
            if (p, q) == start:
                break
        else:
            continue
        x, y = Q[loop].T
        x1, y1 = np.roll(x, -1), np.roll(y, -1)
        held = 0.5 * float((x * y1 - x1 * y).sum())
        round_ = float(np.arctan2(x * y1 - x1 * y, x * x1 + y * y1).sum()) / (2.0 * math.pi)
        if held > 0 and round(round_) == 1:
            out.append((loop, held))
    return out


def _saddle_rim(X: np.ndarray, ends: np.ndarray, area: float, size: float) -> tuple[np.ndarray, float] | None:
    """The rim of an opening through a curved wall: a run of creases on its own, round the place, of its size."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if not len(ends):
        return None
    n = len(X)
    _k, run = connected_components(coo_matrix((np.ones(len(ends)), (ends[:, 0], ends[:, 1])), shape=(n, n)), directed=False)
    many = np.bincount(ends.ravel(), minlength=n)
    best: tuple[float, np.ndarray, float] | None = None
    for r in np.unique(run[ends[:, 0]]):
        mine = ends[run[ends[:, 0]] == r]
        if len(mine) < 3 or (many[mine] != 2).any():
            continue
        length = np.linalg.norm(X[mine[:, 1]] - X[mine[:, 0]], axis=1)
        centre = (X[mine].mean(axis=1) * length[:, None]).sum(axis=0) / length.sum()
        axis = np.linalg.svd(X[np.unique(mine)] - centre, full_matrices=False)[2][2]
        off = float(np.abs((X[mine] - centre) @ axis).max())
        away = float(np.linalg.norm(centre))
        if away > SAME * size or off > SADDLE * size:
            continue
        loop = _in_order(mine)
        L = X[loop] - centre
        held = 0.5 * abs(float(np.cross(L, np.roll(L, -1, axis=0)).sum(axis=0) @ axis))
        if min(held, area) >= SAME_SIZE * max(held, area) and (best is None or away < best[0]):
            best = (away, X[loop], off)
    return None if best is None else (best[1], best[2])


def _in_order(ends: np.ndarray) -> list[int]:
    meets: dict[int, list[int]] = {}
    for p, q in ends.tolist():
        meets.setdefault(p, []).append(q)
        meets.setdefault(q, []).append(p)
    loop = [int(ends[0, 0]), int(ends[0, 1])]
    while True:
        p, q = loop[-2:]
        nxt = next((r for r in meets[q] if r != p), loop[0])
        if nxt == loop[0]:
            return loop
        loop.append(nxt)


__all__ = ["BUILD", "KEY", "OPUS", "USER", "Lid", "lids", "of_build", "places"]
