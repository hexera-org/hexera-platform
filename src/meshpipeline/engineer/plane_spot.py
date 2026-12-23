# Responsibility: THE 2D SECTION OPUS FIXES WHERE IT STOPS (Areen, 22 Dec: at every failure Opus has every tool and its own script):
#   the section's mesh made face by face with every good face kept, checked as a flat mesh must be, stopped at its places when it is
#   not, and one fix carried out on the mesh that was kept. A finished section is changed the same way, from the same kept mesh.
# Owns: the section alone in gmsh's model, its check (elements folded, sides that meet nothing, nodes off the CAD's edges), the ways
#   at such a stop, and the command each becomes. The sizes, groups and the elements' kind are the route's ordinary commands (set_*).
# Boundaries: gmsh is the caller's (engineer/routes/plane_fea's child); no words of the user's are read; lengths are mm.
# Collaborates with: contracts/fix_spot.py (the one tool), engineer/spot.py (the mesh kept and put back, a script run, a stop told),
#   engineer/routes/plane_rework.py (one place changed), engineer/routes/gmsh_fea.py (which step stopped, a finished mesh).
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.fix_spot import UNFORESEEN, Way
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import spot as SPOT

#: the stop's own mark (engineer/routes/gmsh_fea.unforeseen)
STAGE = "2D section"
#: what stopped: the part has no one flat section; its edges, a face, or the elements themselves; their sides laid on the CAD
NO_SECTION, EDGES, FACE, SHAPE, CURVING, FIX = "section", "edges", "surface", "mesh", "curving", "fix"
OP, FILE, HOWS, read = SPOT.OP, SPOT.FILE, ("draw", "improve"), SPOT.read
#: better shapes at a place: the nodes are moved round after round, as long as a round lifts the worst shape there by this
LIFTS = 1e-3
#: the section a script drew, beside the build
DRAWN = "section.brep"


def problems(c: Mapping[str, Any]) -> list[str]:
    if c.get("how") == "improve":
        try:
            return [] if SPOT.placed(dict(c)) and SPOT.place_of(dict(c)) else ["at_mm with reach_mm, or where: the place"]
        except ValueError as exc:
            return [str(exc)]
    return [] if str(c.get("code") or "").strip() else ["code: the python to run"]


def step(raw: Mapping[str, Any]) -> str:
    kind = raw.get("kind")
    return "finding the part's flat section" if kind == NO_SECTION else "the edges of the 2D section" if kind == EDGES else "the 2D section"


# THE SECTION -------------------------------------------------------------------------------------------------------

def alone(gmsh: Any, faces: list[int], edges: set[int]) -> None:
    """The model holds the section and nothing else of the part: its faces, edges and points keep their numbers."""
    model, occ = gmsh.model, gmsh.model.occ
    points = {t for _d, t in model.getBoundary([(1, e) for e in edges], combined=False, oriented=False)}
    occ.remove(model.getEntities(3))
    for d, mine in ((2, set(faces)), (1, edges), (0, points)):
        occ.remove([(d, t) for _d, t in model.getEntities(d) if t not in mine])
    occ.synchronize()


def drawn(gmsh: Any, code: str, keep: Path) -> str:
    """Opus's script for a part with no one flat section: the flat faces it draws, on the part as it is, kept as `keep`."""
    import tempfile

    from meshpipeline.sandbox import picture_jail as JAIL
    with tempfile.TemporaryDirectory(prefix="section_") as d:
        part = Path(d) / "part.brep"
        gmsh.model.occ.remove(gmsh.model.getEntities(3))
        gmsh.write(str(part))
        n = len(gmsh.model.getEntities(2))
        run = JAIL.run_between(code, part.read_bytes(), {"walls": [f"F{k + 1}" for k in range(n)], "open": {}}, keep)
    if run.printed:
        print(run.printed)
    if run.looked or not run.ok:
        raise SPOT.Stopped(str(run.refused()), [], [], [], kind=FIX)
    return "the section is what the script drew" + (f"; it printed: {run.printed.strip()[-400:]}" if run.printed.strip() else "")


def lying_on(gmsh: Any, refs: list[int], edges: set[int], near: float) -> dict[int, list[int]]:
    """{a face of the part: the drawn section's edges that lie on it}."""
    model, out = gmsh.model, {}
    along = {}
    for e in edges:
        lo, hi = model.getParametrizationBounds(1, e)
        along[e] = list(model.getValue(1, e, np.linspace(lo[0], hi[0], 9).tolist()))
    for f in refs:
        on = [e for e, p in along.items()
              if np.linalg.norm(np.reshape(model.getClosestPoint(2, f, p)[0], (-1, 3)) - np.reshape(p, (-1, 3)), axis=1).max() <= near]
        if on:
            out[f] = sorted(on)
    return out


# THE MESH ----------------------------------------------------------------------------------------------------------

def ready(gmsh: Any, faces: list[int], triangles: bool) -> None:
    """The section's own mesher and elements, on every face of it."""
    gmsh.option.setNumber("Mesh.Algorithm", 6 if triangles else 8)
    if not triangles:
        gmsh.option.setNumber("Mesh.RecombinationAlgorithm", 1)
        for f in faces:
            gmsh.model.mesh.setRecombine(2, f)


def _stop(gmsh: Any, exc: Exception, kind: str) -> SPOT.Stopped:
    stop = SPOT.failed(gmsh, exc)
    return SPOT.Stopped(str(stop), stop.faces, [], stop.at, kind=kind, count=len(stop.faces))


def faces_made(gmsh: Any, faces: list[int], triangles: bool) -> None:
    """These faces meshed, the ones that have a mesh left alone. One the mesher cannot do stops the build with every other made."""
    from meshpipeline.engineer import surface_cross as CROSS
    todo = sorted(SPOT.empty(gmsh) & set(faces))
    if not todo:
        return
    said: dict[int, str] = {}
    try:
        CROSS.again(gmsh, [(2, f) for f in todo])
    except Exception as exc:  # noqa: BLE001 - which face it was is found below
        why = str(exc)
        for f in sorted(SPOT.empty(gmsh) & set(todo)):
            try:
                CROSS.again(gmsh, [(2, f)])
            except Exception as one:  # noqa: BLE001 - told as the stop
                said[f] = str(one)
        said = {f: said.get(f) or why for f in SPOT.empty(gmsh) & set(todo)}
    smooth(gmsh, [f for f in todo if f not in said], triangles)
    if left := sorted(SPOT.empty(gmsh) & set(todo)):
        raise SPOT.Stopped("; ".join(dict.fromkeys(said.get(f) or "the mesher left it with no elements" for f in left)), left, [], [],
                           kind=FACE, count=len(left))


def smooth(gmsh: Any, faces: list[int], triangles: bool) -> None:
    for f in () if triangles else faces:
        gmsh.model.mesh.optimize("Laplace2D", dimTags=[(2, f)])


def _there(gmsh: Any, faces: list[int], place: Mapping[str, Any] | None = None) -> str:
    """The elements on these faces (in the place) in words: how many, and how long their sides are."""
    from meshpipeline.engines.bodyfit.wall_spot import _within
    X, rows = _elements(gmsh, faces)
    n, sides = 0, []
    for conn, _f in rows:
        on = _within(X[conn].mean(axis=1), place) if place else np.ones(len(conn), bool)
        n += int(on.sum())
        sides.append(np.linalg.norm(X[conn[on]] - X[np.roll(conn[on], 1, axis=1)], axis=2).ravel())
    long = np.concatenate(sides) if sides else np.zeros(0)
    return f"{n:,} elements" + (f", sides {long.min():.4g} to {long.max():.4g} mm, middle {np.median(long):.4g} mm" if len(long) else "")


def fix(gmsh: Any, c: Mapping[str, Any], faces: list[int], triangles: bool, cores: int, stop: dict[str, Any] | None = None) -> str:
    """One fix_spot on the section's mesh as it stands; what it did, in words. Raises with why."""
    from meshpipeline.engineer import surface_cross as CROSS
    from meshpipeline.engines.bodyfit import wall_spot as WS
    mine = SPOT.tags_of(c.get("faces"))
    if off := [f"F{f}" for f in mine if f not in faces]:
        raise RuntimeError(f"{', '.join(off)} is not a face of the section ({', '.join(f'F{f}' for f in faces)})")
    if c.get("how") == "improve":
        return improve(gmsh, mine or faces, SPOT.place_of(dict(c)))
    if c.get("how") == "script":
        said = SPOT.scripted(gmsh, mine, str(c.get("code") or ""), cores, stop)
        faces_made(gmsh, faces, triangles)
        return said
    asked = SPOT._asked(gmsh, mine, dict(c))
    curves, place = sorted(SPOT.curves_of(gmsh, mine)) if c.get("size_mm") else [], None
    if SPOT.placed(dict(c)):
        a = SPOT.place_of(dict(c))
        place = {"balls": a.balls, "boxes": a.boxes}
        mine, curves = WS.in_place(gmsh, place, mine)
        if not mine:
            raise RuntimeError(f"no face of the section is {FA.words(a)}")
    redo = {int(f) for e in curves for f in gmsh.model.getAdjacencies(1, e)[0]} | set(mine)
    was = _there(gmsh, mine, place)
    CROSS.again(gmsh, [(2, f) for f in sorted(redo)] + [(1, e) for e in curves])
    smooth(gmsh, sorted(redo), triangles)
    faces_made(gmsh, faces, triangles)
    rest = len(faces) - len(redo)
    return (f"{', '.join(f'F{f}' for f in mine)} meshed again{asked}: {_there(gmsh, mine, place)} (before: {was})"
            + (f"; the other {rest} face(s) as they were" if rest else ""))


def _corners(P: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Each element's worst corner: the sine of its angle there, below 0 where it is folded (`P`: its corners in order)."""
    a, b = np.roll(P, -1, 1) - P, np.roll(P, 1, 1) - P
    long = np.linalg.norm(a, axis=2) * np.linalg.norm(b, axis=2)
    return (np.einsum("ijk,k->ij", np.cross(a, b), normal) / np.maximum(long, np.finfo(float).tiny)).min(axis=1)


def improve(gmsh: Any, faces: list[int], place: FA.Area) -> str:
    """The nodes inside a place moved to where the worst shape round each is better, nothing reconnected, no node on an edge and
    none outside the place touched. Raises when none of them could be moved to a better place."""
    from meshpipeline.engines.bodyfit.wall_spot import _within
    model, mesh, said = gmsh.model, gmsh.model.mesh, []
    for f in faces:
        X, rows = _elements(gmsh, [f])
        tags = np.asarray(mesh.getNodes(2, f)[0], np.int64)
        free = tags[_within(X[tags], {"balls": place.balls, "boxes": place.boxes})] if len(tags) else tags
        if not len(free) or not rows:
            continue
        lo, hi = model.getParametrizationBounds(2, f)
        normal = np.array(model.getNormal(f, [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]), float)
        els = [e for conn, _f in rows for e in conn]
        if sum(float(np.cross(X[conn[:, 1]] - X[conn[:, 0]], X[conn[:, 2]] - X[conn[:, 0]]).sum(axis=0) @ normal) for conn, _f in rows) < 0:
            normal = -normal
        round_: dict[int, list[np.ndarray]] = {int(t): [] for t in free}
        for e in els:
            for t in e.tolist():
                if t in round_:
                    round_[t].append(e)
        beside = {t: np.unique(np.concatenate([[e[(list(e).index(t) + 1) % len(e)], e[list(e).index(t) - 1]] for e in es]))
                  for t, es in round_.items() if es}

        def worst(t: int, X: np.ndarray = X, round_: dict = round_, normal: np.ndarray = normal) -> float:
            return min(float(_corners(X[e][None], normal)[0]) for e in round_[t])
        first = before = min(worst(t) for t in beside)
        start = X.copy()
        while True:
            for t in sorted(beside, key=worst):
                here, now = X[t].copy(), worst(t)
                best = (now, here)
                for share in (1.0, 0.5, 0.25):
                    X[t] = here + share * (X[beside[t]].mean(axis=0) - here)
                    if (got := worst(t)) > best[0]:
                        best = (got, X[t].copy())
                X[t] = best[1]
            after = min(worst(t) for t in beside)
            if after <= before + LIFTS:
                break
            before = after
        moved = [t for t in beside if np.any(X[t] != start[t])]
        if not moved or before <= first:
            continue
        for t in moved:
            p, uv = model.getClosestPoint(2, f, X[t].tolist())
            mesh.setNode(int(t), list(p), list(uv))
        said.append(f"F{f}: {len(moved)} node(s) moved, the worst corner there {first:.3f} -> {before:.3f} (1 is square, below 0 folded)")
    if not said:
        raise RuntimeError(f"no node {FA.words(place)} has a better place: every one stays where it was")
    return "; ".join(said) + "; every other node is where it was"


def _in_its_place(gmsh: Any, c: Mapping[str, Any], faces: list[int]) -> list[int]:
    """The section's faces that reach into the place a fix names; none when it names no place."""
    from meshpipeline.engines.bodyfit import wall_spot as WS
    if not SPOT.placed(dict(c)):
        return []
    a = SPOT.place_of(dict(c))
    return WS.in_place(gmsh, {"balls": a.balls, "boxes": a.boxes}, faces)[0]


def make(gmsh: Any, faces: list[int], triangles: bool, *, script: str = "", fixes: list[dict[str, Any]] | None = None,
         base: Path | None = None, cores: int = 1, stop: dict[str, Any] | None = None) -> list[str]:
    """The section meshed at the sizes in force: by Opus's own `script` for all of it, or by the mesher, with its `fixes`. On a
    `base` (a build's kept mesh) only the last fix is made. `stop`: the one a script is for. What each fix (or the script) did, in words."""
    stop = SPOT.read(base) if stop is None and base is not None else stop
    fixes = list(fixes or [])
    ready(gmsh, faces, triangles)
    kept = base is not None and bool(fixes) and SPOT.restore(gmsh, base)
    if kept:
        c = fixes[-1]
        try:
            return [*("in the mesh this build went on from" for _ in fixes[:-1]), fix(gmsh, c, faces, triangles, cores, stop)]
        except SPOT.Stopped:
            raise
        except Exception as exc:
            SPOT.restore(gmsh, base)
            raise SPOT.Stopped(f"this fix did not work ({exc}); the section is as it was before it", sorted(SPOT.named(c)), [], [],
                               kind=FIX) from exc
    try:
        gmsh.model.mesh.generate(1)
    except Exception as exc:
        raise _stop(gmsh, exc, EDGES) from exc
    if script:
        try:
            return [SPOT.scripted(gmsh, faces, script, cores, stop)]
        except Exception as exc:
            raise SPOT.Stopped(str(exc), [], [], [], kind=FIX) from exc
    # (a face a fix is for may be the very one that stops the mesher: it is made by its fix)
    later = {f for c in fixes for f in SPOT.named(c) or _in_its_place(gmsh, c, faces)}
    faces_made(gmsh, [f for f in faces if f not in later], triangles)
    said = []
    for c in fixes:
        try:
            said.append(fix(gmsh, c, faces, triangles, cores, stop))
        except SPOT.Stopped:
            raise
        except Exception as exc:
            raise SPOT.Stopped(f"this fix did not work ({exc})", sorted(SPOT.named(c)), [], [], kind=FIX) from exc
    faces_made(gmsh, faces, triangles)
    return said


# THE CHECK ---------------------------------------------------------------------------------------------------------

def _elements(gmsh: Any, faces: list[int]) -> tuple[np.ndarray, list[tuple[np.ndarray, int]]]:
    """(every node's place by its own number, [(the corner nodes of a face's elements of one kind, the face)])."""
    mesh = gmsh.model.mesh
    tags, xyz, _ = mesh.getNodes()
    X = np.zeros((int(max(tags, default=0)) + 1, 3))
    X[np.asarray(tags, np.int64)] = np.asarray(xyz, float).reshape(-1, 3)
    rows = []
    for f in faces:
        for kind, _els, nodes in zip(*mesh.getElements(2, f), strict=True):
            _n, _d, _o, k, _l, corners = mesh.getElementProperties(int(kind))
            rows.append((np.asarray(nodes, np.int64).reshape(-1, k)[:, :corners], f))
    return X, rows


def _first(at: np.ndarray) -> str:
    return f"the first at ({', '.join(f'{v:.4g}' for v in at[0])}) mm"


def check(gmsh: Any, faces: list[int], normal: np.ndarray, origin: np.ndarray, diag: float) -> SPOT.Stopped | None:
    """What a flat mesh must be, whatever made it: no element folded or turned over, every side met by its neighbour or on the
    section's own edge, and every node on the CAD. The stop with all the places where it is not, None when it is."""
    model, mesh = gmsh.model, gmsh.model.mesh
    X, rows = _elements(gmsh, faces)
    at: list[np.ndarray] = []
    said, on, long = [], set(), [0.0]

    def told(places: np.ndarray, of: Any, words: str, size: float = 0.0) -> None:
        said.append(f"{len(places)} {words}, {_first(places)}")
        at.append(places)
        on.update(int(f) for f in of)
        long.append(size)
    folded, folded_on, sides, side_on, big = [], [], [], [], 0.0
    for f in faces:
        mine = [conn for conn, g in rows if g == f]
        turn = []
        for conn in mine:
            P = X[conn]
            turn.append(np.einsum("ijk,k->ij", np.cross(np.roll(P, -1, 1) - P, np.roll(P, 1, 1) - P), normal))
            sides.append(np.sort(np.stack([conn, np.roll(conn, -1, 1)], axis=2).reshape(-1, 2), axis=1))
            side_on.append(np.full(len(sides[-1]), f))
        way = np.sign(sum(float(t.sum()) for t in turn)) or 1.0
        for conn, t in zip(mine, turn, strict=True):
            bad = (t * way).min(axis=1) <= 0
            folded += list(X[conn[bad]].mean(axis=1))
            folded_on += [f] * int(bad.sum())
            if bad.any():
                big = max(big, float(np.median(np.linalg.norm(X[conn[bad]] - X[np.roll(conn[bad], 1, axis=1)], axis=2))))
    if folded:
        told(np.array(folded), folded_on, "element(s) folded: a corner of theirs is turned inside out", big)
    lines, line_on, twice, off, off_on = [], [], [], [], []
    for e in sorted(SPOT.curves_of(gmsh, faces)):
        beside = [int(f) for f in model.getAdjacencies(1, e)[0]]
        for kind, _els, nodes in zip(*mesh.getElements(1, e), strict=True):
            got = np.sort(np.asarray(nodes, np.int64).reshape(-1, mesh.getElementProperties(int(kind))[3])[:, :2], axis=1)
            lines.append(got)
            line_on += [beside[0]] * len(got)
            twice += [len(beside) > 1] * len(got)
        tags = np.asarray(mesh.getNodes(1, e)[0], np.int64)
        if len(tags):
            far = np.linalg.norm(np.reshape(model.getClosestPoint(1, e, X[tags].ravel().tolist())[0], (-1, 3)) - X[tags], axis=1)
            off += [(float(v), t, beside[0]) for v, t in zip(far, tags.tolist(), strict=True) if v > SPOT.ON_CAD * diag]
    for conn, f in rows:
        n = np.unique(conn)
        far = np.abs((X[n] - origin) @ normal)
        off += [(float(v), t, f) for v, t in zip(far, n.tolist(), strict=True) if v > SPOT.ON_CAD * diag]
    if off:
        off_on = list({t: (v, f) for v, t, f in off}.items())
        told(np.array([X[t] for t, _ in off_on]), [f for _t, (_v, f) in off_on],
             f"node(s) up to {max(v for v, _t, _f in off):.3g} mm off the CAD of the section")
    if sides:
        S, F = np.concatenate(sides), np.concatenate(side_on)
        base = len(X)
        key, first, times = np.unique(S[:, 0] * base + S[:, 1], return_index=True, return_counts=True)
        L = np.concatenate(lines) if lines else np.zeros((0, 2), np.int64)
        line = L[:, 0] * base + L[:, 1]
        rim = line[~np.asarray(twice, bool)] if len(line) else line
        open_ = (times == 1) & ~np.isin(key, rim) | (times > 2)
        bare = ~np.isin(line, key)
        if open_.any() or bare.any():
            pairs = np.concatenate([S[first[open_]], L[bare]])
            told(X[pairs].mean(axis=1), [*F[first[open_]].tolist(), *np.asarray(line_on, np.int64)[bare].tolist()],
                 "side(s) that meet no neighbour, or lie one on another, where the section goes on",
                 float(np.linalg.norm(X[pairs[:, 0]] - X[pairs[:, 1]], axis=1).max()))
    if not said:
        return None
    places = np.concatenate(at)
    return SPOT.Stopped("; ".join(said), sorted(on), [], places.tolist(), kind=SHAPE, count=len(places), size=max(long) or None)


def bent(X: np.ndarray, blocks: list[dict[str, Any]]) -> SPOT.Stopped | None:
    """The elements that fold once their sides lie on the CAD's curves (the straight ones they came from stand)."""
    at, on, long = [], set(), 0.0
    for b in blocks:
        bad = b["sj"] <= 0
        P = X[b["conn"][bad]]
        at += list(P.mean(axis=1))
        on |= {int(f) for f in b["face"][bad]}
        corners = P[:, :b["corners"]]
        long = max(long, float(np.linalg.norm(corners - np.roll(corners, 1, axis=1), axis=2).max())) if len(P) else long
    return SPOT.Stopped(f"{len(at)} element(s) fold when their sides are laid on the CAD's curves, {_first(np.array(at))}", sorted(on), [],
                        [p.tolist() for p in at], kind=CURVING, count=len(at), size=long or None) if at else None


def gap(gmsh: Any, mesh: Mapping[str, Any], order: int) -> dict[str, Any] | None:
    """How far the section's edges in the mesh stand off the CAD's, mm (engineer/cad_gap's own form): every side on them measured
    at its ends, its middle and between, along the curve it is when it is quadratic."""
    from meshpipeline.engineer.cad_gap import GAP_SHARE, MAX_SPOTS
    X, t = mesh["X"], np.linspace(0.0, 1.0, 9)
    off, at, long = [], [], []
    for e, seg in mesh["edges"].items():
        a, b = X[seg[:, 0]][:, None], X[seg[:, 1]][:, None]
        s = t[None, :, None]
        P = (1 - s) * a + s * b
        if order == 2:
            P = (1 - s) * (1 - 2 * s) * a + s * (2 * s - 1) * b + 4 * s * (1 - s) * X[seg[:, 2]][:, None]
        near = np.reshape(gmsh.model.getClosestPoint(1, int(e), P.ravel().tolist())[0], P.shape)
        d = np.linalg.norm(near - P, axis=2)
        k = d.argmax(axis=1)
        off.append(d[np.arange(len(d)), k])
        at.append(P[np.arange(len(d)), k])
        long.append(np.linalg.norm(a - b, axis=2)[:, 0])
    if not off:
        return None
    d, P, h = np.concatenate(off), np.concatenate(at), np.concatenate(long)
    i, over = int(d.argmax()), d > GAP_SHARE * h
    order_ = np.argsort(d, kind="stable")
    share = np.cumsum(h[order_]) / max(float(h.sum()), np.finfo(float).tiny)

    def within(q: float) -> float:
        return float(f"{d[order_][min(int(np.searchsorted(share, q)), len(d) - 1)]:.4g}")
    return {"max_mm": float(f"{d[i]:.4g}"), "p95_mm": within(0.95), "median_mm": within(0.5), "max_at_mm": np.round(P[i], 4).tolist(),
            "element_size_at_max_mm": float(f"{h[i]:.4g}"), "over_bar_pct": round(100.0 * float(h[over].sum() / h.sum()), 2),
            "bar": f"{GAP_SHARE:g} of the element size there", "against": "the CAD's edges of the section",
            "meaning": "how far the mesh's edges stand off the section's, mm (the largest, and 95% of their length within p95); past "
                       "the bar it is a bad spot",
            "spots": [{"at_mm": np.round(P[j], 4).tolist(), "radius_mm": float(f"{2 * h[j]:.4g}"), "gap_mm": float(f"{d[j]:.4g}"),
                       "element_mm": float(f"{h[j]:.4g}"), "bar_mm": float(f"{GAP_SHARE * h[j]:.4g}")}
                      for j in np.argsort(-d, kind="stable")[:MAX_SPOTS] if over[j]]}


# WHAT OPUS IS OFFERED ----------------------------------------------------------------------------------------------

def base_of(run_dir: Path, controls: list[dict[str, Any]]) -> Path | None:
    """The build whose kept mesh this one goes on from: the last fix's, when nothing but that fix was added since. (The script
    that meshed a whole section is taken off by the next fix: its mesh is the one kept.)"""
    fixes = SPOT.of(controls)
    if not fixes:
        return None
    folder = Path(run_dir) / "builds" / str(fixes[-1].get("base") or "")
    try:
        was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
    except (OSError, ValueError):
        return None

    def rest(rows: list[dict[str, Any]]) -> list[str]:
        return SPOT._plain([c for c in rows if c is not fixes[-1] and c.get("op") != "script"])
    return folder if rest(was) == rest(controls) and (folder / SPOT.SURFACE).exists() else None


def whole(folder: Path) -> bool:
    """Whether a build kept its section meshed whole, to go on from (what became of the files it writes after that is another thing)."""
    from meshpipeline.engineer.routes import plane_fea, plane_rework
    return (Path(folder) / SPOT.SURFACE).exists() and (Path(folder) / plane_fea.WORK / plane_rework.KEPT_FILE).is_file()


def tried(run_dir: Path, builds: list[str], controls: list[dict[str, Any]]) -> str | None:
    return SPOT.tried(run_dir, builds, controls)


def ways(raw: Mapping[str, Any]) -> dict[str, Way]:
    """Everything that can be done to the section, by contracts/fix_spot's names, at every stop."""
    kind, stop = raw.get("kind"), bool(raw.get("faces"))
    whole, none = bool(raw.get("mesh_kept")), kind == NO_SECTION
    fact = "the part has no flat section yet to do it on: script draws one" if none else ""
    theirs = "the stop's faces, or the ones you name" if stop else "the faces you name"
    if none:
        script = Way("it draws the section: gmsh is open on the part (mm), its faces in WALLS (their names, F1...), np is numpy, CORES the "
                     "cores you have. Leave the flat faces the 2D model stands on, all in one plane, as surfaces of your own "
                     "(gmsh.model.occ); they are then meshed at the sizes set, and the part's faces their edges lie on keep their names",
                     needs=("code",))
    elif stop:
        script = Way("gmsh is open on the section alone (mm) with its mesh; FACES are empty (the stop's, or the ones you name, numbered as "
                     "this copy has them), WAS[face] what stood on each: nodes, xyz and elements [(gmsh type, nodes)], to put back "
                     "what was good; CURVES are the edges only they bound, meshed (clear one to make it anew); np is numpy, CORES the "
                     "cores you have. Leave triangles or quads on FACES, joined to the nodes on the edges (generate(2) "
                     "meshes only those)", needs=("code",), takes=("faces",))
    else:
        script = Way("it meshes the section: gmsh is open on it (mm) with its edges meshed at their sizes, FACES (all of it, or those you "
                     "name; empty) and CURVES (the edges only they bound, empty when all of it), np is numpy; leave triangles or quads "
                     "on FACES, joined to the nodes on the edges (generate(2) meshes only those)", needs=("code",), takes=("faces",))
    return {"size": Way(f"{theirs}, meshed whole at it, their edges too; or a place: " + ("only the elements there, everything else kept as it is" if whole and kind != SHAPE
                        else "finer inside it only, its face made again round it"),
                        needs=("size_mm",) if stop else ("size_mm", "faces|at_mm|where"), takes=("faces", *FA.PLACE), cannot=fact),
            "again": Way(f"{theirs}, inside their edges: the nodes on the edges stay where they are, unless a size is given, which lays "
                         "the edges again too", by=tuple(SPOT.MESHERS), needs=("by",) if stop else ("by", "faces"), takes=("faces", "size_mm"),
                         cannot=fact),
            "improve": Way("the nodes inside the faces at the places moved to better shapes, nothing reconnected and everything else, "
                           "the nodes on the edges too, kept as it is",
                           needs=tuple(f"{k}|where" for k in ("at_mm", "reach_mm") if not raw.get(k)),
                           takes=("faces", *FA.PLACE),
                           cannot=fact or ("" if whole else "it works on a whole mesh of the section, and this build kept none")),
            "script": script,
            "repair": Way()}


def _places(a: Mapping[str, Any], raw: Mapping[str, Any]) -> tuple[dict[str, Any], FA.Area]:
    """The places an answer goes to, as given and as read: its own, else the stop's, each with its reach."""
    here = {k: a[k] for k in FA.PLACE if FA.given(a.get(k))}
    if not (here.get("at_mm") or here.get("where")):
        if not raw.get("at_mm"):
            raise ValueError("at_mm or where: no element of this mesh is bad, so say which place")
        here["at_mm"] = [list(p) for p in raw["at_mm"]]
    if here.get("at_mm") and not here.get("reach_mm"):
        if not raw.get("reach_mm"):
            raise ValueError("reach_mm: say how far round each place to go")
        here["reach_mm"] = raw["reach_mm"]
    return here, SPOT.place_of(here, dict(raw))


def _where(got: FA.Area) -> dict[str, Any]:
    """The places as a rework takes them."""
    places = [*({"point": b[:3], "radius_mm": b[3]} for b in got.balls), *({"box": b} for b in got.boxes)]
    return places[0] if len(places) == 1 else {"places": places}


def own(a: Mapping[str, Any], raw: Mapping[str, Any]) -> dict[str, Any]:
    """Opus's answer as this route's command."""
    how, faces = str(a["how"]), list(a.get("faces") or [])
    here = faces or list(raw.get("faces") or [])
    place = {k: a[k] for k in FA.PLACE if FA.given(a.get(k))}
    if how == "script":
        if raw.get("kind") == NO_SECTION:
            return {"op": OP, "how": "draw", "code": a["code"]}
        return {"op": OP, "how": "script", "faces": here, "code": a["code"]} if here else {"op": "script", "code": a["code"], "for": STAGE}
    if how == "improve":
        return {"op": OP, "how": "improve", **({"faces": faces} if faces else {}), **_places(a, raw)[0]}
    if how == "size" and place and not faces and raw.get("mesh_kept") and raw.get("kind") != SHAPE:     # (the ring round a wrong
        #                                                                          element cannot be kept as it is: its face is made again)
        return {"op": "rework", "tool": "remesh_size", "where": _where(_places(a, raw)[1]), "args": {"size_mm": a["size_mm"]}}
    if place:
        round_ = SPOT.place_of(place, dict(raw))        # (refused here when it cannot be read)
        if set(place) == {"reach_mm"}:
            place["at_mm"] = [b[:3] for b in round_.balls]
        return {"op": OP, "how": "remesh", **({"faces": faces} if faces else {}), "size_mm": a["size_mm"], **place}
    return {"op": OP, "how": "remesh", "faces": here, **({"size_mm": a["size_mm"]} if a.get("size_mm") else {}),
            **({"mesher": a["by"]} if a.get("by") else {})}


def bad_places(folder: Path) -> list[dict[str, Any]]:
    """A build's elements past the shape limit, each as a place."""
    from meshpipeline.engineer import picture_set as PIC
    return [{"point": w["at_mm"], "radius_mm": PIC.reach_of(float(w["size_mm"]))} for w in _bad(folder)]


def _bad(folder: Path) -> list[dict[str, Any]]:
    try:
        got = json.loads((Path(folder) / "mesh_facts.json").read_text(encoding="utf-8")).get("bad_elements") or {}
    except (OSError, ValueError):
        return []
    return (got.get("worst") or [])[:int(got.get("under_floor") or 0)]          # (the worst come first)


def finished(folder: Path) -> dict[str, Any] | None:
    """A finished 2D mesh as the stop of this step (engineer/finished_spot, `instead`): its places are the elements past a limit;
    None when the build kept no mesh to go on from."""
    if not (Path(folder) / SPOT.SURFACE).exists():
        return None
    bad = _bad(folder)
    faces = sorted({str(f) for w in bad for f in w.get("touches") or []})
    from meshpipeline.engineer import picture_set as PIC
    return {"stage": STAGE, "kind": "finished", "why": "", "mesh_kept": True, "faces": faces, "at_mm": [w["at_mm"] for w in bad],
            **({"reach_mm": PIC.reach_of(max(float(w["size_mm"]) for w in bad))} if bad else {})}


__all__ = ["DRAWN", "HOWS", "NO_SECTION", "OP", "STAGE", "UNFORESEEN", "alone", "bad_places", "base_of", "bent", "check", "drawn", "finished", "fix", "gap",
           "lying_on", "make", "own", "problems", "step", "tried", "ways", "whole"]
